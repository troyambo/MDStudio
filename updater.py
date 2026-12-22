"""MDStudio Windows release updater. Only Python's standard library is required."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen
import zipfile

REPO = "troyambo/MDStudio"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
BASE = f"https://github.com/{REPO}/releases/download/"
MAX_ARCHIVE = 256 * 1024 * 1024
MAX_EXPANDED = 512 * 1024 * 1024
MAX_FILES = 10000
VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)\Z")
APP_VERSION = re.compile(r"MDStudio (\d+\.\d+\.\d+)\s*·")
ROOT_FILES = {
    "app.py", "engine.py", "topology.py", "remote.py", "recovery.py",
    "render_export.py", "render_job.py", "diagnose.py", "launch.pyw",
    "create_desktop_entry.py", "create_shortcuts.ps1", "check_renderers.bat",
    "install.bat", "run.bat", "install.sh", "run.sh", "requirements.txt",
    "README.md", "LICENSE", "THIRD_PARTY.md", "TEST_RESULTS.txt",
    "pyproject.toml", "VERSION", "updater.py",
}
REQUIRED = {"app.py", "engine.py", "topology.py", "remote.py", "render_job.py",
            "requirements.txt", "launch.pyw", "run.bat"}
SAMPLE_FILES = {"demo.gro", "demo.top", "beads.itp", "demo.xtc", "compressed_test.xtc"}
DIR_EXTENSIONS = {
    "assets": {".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico"},
    "docs": {".md", ".txt", ".png", ".jpg", ".jpeg", ".webp", ".svg"},
    "tests": {".py", ".json", ".txt"},
}


class UpdateError(RuntimeError):
    pass


def version(text: str) -> tuple[int, int, int]:
    match = VERSION.fullmatch(text.strip())
    if not match:
        raise UpdateError(f"Unsupported release version: {text!r}")
    return tuple(map(int, match.groups()))


def app_version(root: Path) -> str:
    match = APP_VERSION.search((root / "app.py").read_text(encoding="utf-8"))
    if not match:
        raise UpdateError("Cannot determine MDStudio version from app.py.")
    return match.group(1)


def get_latest_release() -> dict:
    req = Request(API, headers={"Accept": "application/vnd.github+json",
                                "User-Agent": "MDStudio-Updater/1"})
    with urlopen(req, timeout=30) as response:
        return json.load(response)


def choose_asset(release: dict) -> tuple[str, dict]:
    tag = release["tag_name"]
    version(tag)
    if release.get("draft") or release.get("prerelease"):
        raise UpdateError("Not a published stable release.")
    number = tag.removeprefix("v")
    name = f"MDStudio-{number}-Windows.zip"
    matches = [a for a in release.get("assets", []) if a.get("name") == name]
    if len(matches) != 1:
        raise UpdateError(f"Expected release asset {name} was not found. Try the Releases page.")
    asset = matches[0]
    if asset.get("state") != "uploaded":
        raise UpdateError("Release asset is not ready.")
    if asset.get("browser_download_url") != BASE + tag + "/" + name:
        raise UpdateError("Unexpected download URL; refusing to install.")
    size = asset.get("size")
    if not isinstance(size, int) or not 0 < size <= MAX_ARCHIVE:
        raise UpdateError("Invalid or oversized release asset.")
    digest = asset.get("digest") or ""
    if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        raise UpdateError("The release does not expose a valid SHA-256 digest. Download it manually.")
    return number, asset


def download(asset: dict, destination: Path) -> None:
    digest = hashlib.sha256()
    count = 0
    req = Request(asset["browser_download_url"], headers={"User-Agent": "MDStudio-Updater/1"})
    with urlopen(req, timeout=45) as response, destination.open("wb") as out:
        if not response.geturl().startswith("https://"):
            raise UpdateError("Download did not use HTTPS.")
        while chunk := response.read(1024 * 1024):
            count += len(chunk)
            if count > asset["size"] or count > MAX_ARCHIVE:
                raise UpdateError("Downloaded file exceeds expected size.")
            out.write(chunk)
            digest.update(chunk)
    if count != asset["size"] or "sha256:" + digest.hexdigest() != asset["digest"].lower():
        raise UpdateError("Release size or SHA-256 mismatch. Nothing was installed.")


def safe_parts(name: str) -> tuple[str, ...]:
    if "\\" in name or ":" in name or name.startswith("/") or "\x00" in name:
        raise UpdateError(f"Unsafe ZIP entry: {name!r}")
    raw = name.rstrip("/").split("/")
    if any(not p or p in {".", ".."} or p.endswith((".", " ")) or
           re.search(r'[<>|?*"\x00-\x1f]', p) or
           re.fullmatch(r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", p, re.I)
           for p in raw):
        raise UpdateError(f"Unsafe ZIP entry: {name!r}")
    return tuple(raw)


def managed(parts: tuple[str, ...]) -> bool:
    if not parts:return False
    if len(parts) == 1:
        # Never overwrite the running update.bat. Keep this stable shim for old releases too.
        return parts[0] in ROOT_FILES or PurePosixPath(parts[0]).suffix.lower() in {".py", ".pyw"}
    if parts[0] == "examples":
        return len(parts) == 2 and parts[1] in SAMPLE_FILES
    if parts[0] not in DIR_EXTENSIONS or any(p.startswith(".") or p == "__pycache__" for p in parts):
        return False
    return PurePosixPath(parts[-1]).suffix.lower() in DIR_EXTENSIONS[parts[0]]


def prepare_archive(archive: Path, stage: Path, target_version: str) -> list[Path]:
    entries = {}
    total = 0
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            parts = safe_parts(info.filename)
            mode = info.external_attr >> 16
            if stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise UpdateError(f"Unsupported ZIP entry type: {info.filename}")
            key = tuple(p.casefold() for p in parts)
            if key in entries:
                raise UpdateError("Duplicate ZIP entry.")
            entries[key] = (parts, info)
            total += info.file_size
            if len(entries) > MAX_FILES or total > MAX_EXPANDED:
                raise UpdateError("Release archive exceeds extraction limits.")
        files = {parts: info for parts, info in entries.values() if not info.is_dir()}
        candidates = [p[:-1] for p in files if p[-1] == "app.py"
                      and p[:-1] + ("requirements.txt",) in files]
        if len(candidates) != 1:
            raise UpdateError("Cannot find a unique MDStudio application root in archive.")
        prefix = candidates[0]
        selected = {p[len(prefix):]: info for p, info in files.items()
                    if p[:len(prefix)] == prefix and managed(p[len(prefix):])}
        if not REQUIRED.issubset({p[0] for p in selected if len(p) == 1}):
            raise UpdateError("Release archive is missing required program files.")
        if not any(p[0] == "tests" for p in selected):
            raise UpdateError("Release archive does not contain regression tests.")
        for parts, info in selected.items():
            target = stage.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as source, target.open("wb") as out:
                shutil.copyfileobj(source, out, 1024 * 1024)
    if version(app_version(stage)) != version(target_version):
        raise UpdateError("Application version inside ZIP differs from release tag.")
    return [Path(*parts) for parts in selected]


def protected_destination(root: Path, rel: Path) -> Path:
    dest = root / rel
    for part in (dest, *dest.parents):
        if part == root:
            break
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise UpdateError(f"Refusing to update a symbolic link or junction: {part}")
    if not dest.resolve().is_relative_to(root.resolve()):
        raise UpdateError("Update path escapes installation directory.")
    if dest.exists() and not dest.is_file():
        raise UpdateError(f"Expected a file, not a directory: {dest}")
    return dest


def run_tests(stage: Path) -> None:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1")
    print("Testing new application before replacing installed files...", flush=True)
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                   cwd=stage, env=env, check=True, timeout=300)


def install_files(root: Path, stage: Path, backup: Path, files: list[Path]) -> None:
    """Back up original files first. Each replacement is atomic on the same volume."""
    destinations = {rel: protected_destination(root, rel) for rel in files}
    original = {rel for rel, dest in destinations.items() if dest.exists()}
    for rel in original:
        saved = backup / rel
        saved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(destinations[rel], saved)
    applied = []
    try:
        for rel, dest in destinations.items():
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(stage / rel, dest)
            applied.append(rel)
    except BaseException:
        errors = []
        for rel in reversed(applied):
            try:
                if rel in original:
                    os.replace(backup / rel, destinations[rel])
                else:
                    destinations[rel].unlink(missing_ok=True)
            except OSError as exc:
                errors.append(str(exc))
        if errors:
            raise UpdateError(f"Rollback incomplete. Keep this backup: {backup}. " + "; ".join(errors))
        raise


def check_running(root: Path) -> None:
    if sys.platform != "win32":
        return
    # The venv interpreter may be a launcher; check both ExecutablePath and CommandLine.
    command = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" | "
        "Select-Object ProcessId,ExecutablePath,CommandLine | ConvertTo-Json -Compress"
    )
    try:
        output = subprocess.check_output(["powershell.exe", "-NoProfile", "-Command", command],
                                         timeout=15, encoding="utf-8").strip()
        processes = (json.loads(output) or []) if output else []
        if isinstance(processes, dict):
            processes = [processes]
    except (OSError, subprocess.SubprocessError, ValueError):
        print("Close all MDStudio windows before continuing; process check unavailable.", flush=True)
        if input("Is MDStudio closed? [y/N] ").strip().lower() != "y":
            raise UpdateError("Update cancelled.")
        return
    root_norm = str(root.resolve()).casefold().replace("/", "\\")
    for process in processes:
        if process.get("ProcessId") == os.getpid():
            continue
        line = (process.get("CommandLine") or "").casefold().replace("/", "\\")
        exe = (process.get("ExecutablePath") or "").casefold().replace("/", "\\")
        if root_norm in (line + " " + exe) and re.search(r"(?:app\.py|launch\.pyw|render_job\.py)(?:[\"\s]|$)", line):
            raise UpdateError("MDStudio or its renderer is still running. Close it and retry.")


def update(root: Path, *, allow_git_checkout: bool = False) -> bool:
    if (root / ".git" / "MERGE_HEAD").exists() or (root / ".git" / "rebase-merge").exists() or (root / ".git" / "rebase-apply").exists():
        raise UpdateError("Git has an unfinished merge or rebase. Finish it before updating.")
    if (root / ".git").exists() and not allow_git_checkout:
        raise UpdateError("This is a Git working copy. Use git pull for development, or run update.bat --allow-git-checkout to intentionally replace its working files.")
    current = app_version(root)
    print(f"Installed version: {current}", flush=True)
    release = get_latest_release()
    latest = release["tag_name"].removeprefix("v")
    if version(latest) <= version(current):
        print(f"Already up to date (latest release: {latest}).")
        return False
    latest, asset = choose_asset(release)
    check_running(root)
    work = Path(tempfile.mkdtemp(prefix=".mdstudio-update-", dir=root))
    keep_backup = False
    try:
        archive = work / "release.zip"
        print(f"Downloading MDStudio {latest}...", flush=True)
        download(asset, archive)
        stage = work / "staged"
        stage.mkdir()
        files = prepare_archive(archive, stage, latest)
        if (stage / "requirements.txt").read_text(encoding="utf-8-sig").splitlines() != (root / "requirements.txt").read_text(encoding="utf-8-sig").splitlines():
            raise UpdateError("This release changes Python dependencies. For safety, install the new release manually with install.bat. Existing application files were not changed.")
        run_tests(stage)
        check_running(root)
        print("Installing checked files...", flush=True)
        try:
            install_files(root, stage, work / "backup", files)
        except UpdateError as exc:
            if "Rollback incomplete" in str(exc):
                keep_backup = True
            raise
    finally:
        if not keep_backup:
            shutil.rmtree(work, ignore_errors=True)
    print(f"Updated to MDStudio {latest}. Start MDStudio using your existing shortcut.", flush=True)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-git-checkout", action="store_true")
    args = parser.parse_args()
    try:
        update(Path(__file__).resolve().parent, allow_git_checkout=args.allow_git_checkout)
        return 0
    except (UpdateError, OSError, ValueError, KeyError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        print(f"Update failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
