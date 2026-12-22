"""Install/remove the application's user-level freedesktop launcher."""
from pathlib import Path
import argparse
import os

ROOT = Path(__file__).resolve().parent

def _value(text):
    # Desktop Entry string escaping (before Exec-specific processing).
    if "\n" in text or "\r" in text:
        raise ValueError("Install MDStudio in a folder without newline characters.")
    return text.replace("\\", "\\\\")

def _exec_arg(path):
    text = str(path).replace("%", "%%")
    for char in ('\\', '"', '`', '$'):
        text = text.replace(char, '\\' + char)
    return '"' + _value(text) + '"'

def install(root=ROOT, data_home=None, remove=False):
    root = Path(root).resolve()
    if data_home is None:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")
    target = Path(data_home)/"applications"/"mdstudio.desktop"
    if remove:
        target.unlink(missing_ok=True)
        return target
    python = root/".venv/bin/python"
    if not python.is_file(): raise FileNotFoundError("Run install.sh first.")
    icon = root/"assets/mdstudio.png"
    launcher = root/"launch.pyw"
    target.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join([
        "[Desktop Entry]", "Type=Application", "Name=MDStudio",
        "Comment=Molecular dynamics visualization",
        "Exec=" + _exec_arg(python) + " " + _exec_arg(launcher),
        "Icon=" + _value(str(icon)), "Path=" + _value(str(root)),
        "Terminal=false", "Categories=Science;Education;", "StartupNotify=true", ""
    ])
    target.write_text(text, encoding="utf-8")
    target.chmod(0o644)
    return target

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args()
    print(install(remove=args.remove))
