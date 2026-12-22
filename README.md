<p align="center">
  <img src="assets/mdstudio-readme.png" width="144" alt="MDStudio logo">
</p>

<h1 align="center">MDStudio</h1>

<p align="center">
  An open-source desktop application for molecular dynamics visualization and analysis,
  built on the <a href="https://docs.ovito.org/python/">OVITO Python API</a> and PySide6,
  with a focus on GROMACS and Martini simulations.
</p>

<p align="center">
  <a href="#features">Features</a> ·
  <a href="#install">Installation</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#development">Development</a> ·
  <a href="#license">License</a> ·
  <a href="#acknowledgements">Acknowledgements</a>
</p>

<p align="center">
  <a href="https://github.com/troyambo/MDStudio/releases/download/v0.13.1/MDStudio-0.13.1-Windows.zip"><img src="assets/download-windows.svg" width="245" alt="Download MDStudio for Windows 10 / 11 (ZIP)"></a>
  <a href="https://github.com/troyambo/MDStudio/releases/download/v0.13.1/MDStudio-0.13.1-Linux.tar.gz"><img src="assets/download-linux.svg" width="245" alt="Download MDStudio for Linux (TAR.GZ)"></a>
</p>

<p align="center">
  <a href="https://github.com/troyambo/MDStudio/releases/latest">All release assets</a> ·
  <a href="docs/USER_GUIDE.ru.md">Русская инструкция</a>
</p>

<p align="center"><sub>Version 0.13.1 · Python 3.12 (64-bit) and internet access required for installation.</sub></p>

## Features

- Interactive 3D viewing of **GRO** coordinates and **XTC** trajectories.
- GROMACS **TOP/ITP** parsing, including nested relative includes and topology-based bonds.
- Particle colors, radii, and visibility by molecule type, bead name, force-field type, or molecule ID.
- A configurable OVITO analysis pipeline, periodic-cell-aware trajectory smoothing, and playback stride/FPS.
- SFTP imports using your existing SSH key/agent, with host-key verification, progressive XTC loading, cancellation and resumption, including growing trajectories.
- PNG rendering and GIF/MP4 export; available renderers include Tachyon, OSPRay, Standard and VisRTX (hardware/driver dependent).

**Status:** research prototype, version 0.13.1. Native graphics, performance and renderer availability depend on the operating system and GPU. GROMACS topology support covers common molecular models; complex preprocessor expressions and special interactions may require an externally processed topology. Always verify that GRO and XTC have identical particle order.

![MDStudio Interface](assets/MDS_Interface.png)

## Install

Requirements: 64-bit Python 3.12, a supported desktop environment and GPU drivers (Vulkan support), internet access to install Python dependencies, and enough disk space for the XTC cache. The installer creates a local virtual environment and downloads dependencies from PyPI; no OVITO Pro installation or license is required.

### Windows 10 / 11 (x64)

1. Install [Python 3.12 for Windows](https://www.python.org/downloads/windows/) (64-bit, enable the Python launcher).
2. [Download the Windows ZIP](https://github.com/troyambo/MDStudio/releases/download/v0.13.1/MDStudio-0.13.1-Windows.zip) or clone the repository. Extract into a **permanent writable folder**; do not run scripts inside a ZIP.
3. Double-click **`install.bat`**. It installs the dependencies, runs tests, and creates **MDStudio** shortcuts on your desktop and in the Start menu.
4. Start MDStudio from its icon. Alternatively, double-click `run.bat`.

The Windows installer uses PowerShell to create ordinary per-user shortcuts; it does not change system-wide execution policy or require administrator rights. If shortcut creation fails, run `run.bat`.

To add shortcuts to an existing 0.13 installation without reinstalling the libraries, run in the project directory:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\create_shortcuts.ps1
```

### Linux (x86_64)

Recommended baseline: Ubuntu 24.04 or another desktop distribution with Python 3.12 and glibc 2.34 or newer. Linux support is based on the upstream OVITO wheels; the native Linux desktop viewport is not yet verified across distributions.

If necessary, on Ubuntu 24.04 install the system prerequisites:

```bash
sudo apt update
sudo apt install python3.12 python3.12-venv libxcb-cursor0 libgl1 libvulkan1
```

[Download the Linux archive](https://github.com/troyambo/MDStudio/releases/download/v0.13.1/MDStudio-0.13.1-Linux.tar.gz) or clone the repository. Extract into a **permanent writable folder**, then from that folder:

```bash
chmod +x install.sh run.sh
./install.sh
```

The installer registers MDStudio with the desktop application menu. Search for **MDStudio** to launch it, or use `./run.sh` in the terminal. To skip menu registration, run `./install.sh --no-shortcuts`. If Qt reports a missing system library, install the package named by the error for your distribution. A working X11/Wayland desktop and GPU driver are necessary to display the window.

### Update and uninstall

Close the application before updating. When replacing the source files in the same folder, retain `.venv` and rerun the installer only if dependencies or shortcuts need to be refreshed. Do not move the installed folder: shortcuts and virtual environments contain absolute paths.

To remove the shortcuts, run:

- Windows: `powershell -NoProfile -ExecutionPolicy Bypass -File .\create_shortcuts.ps1 -Remove`
- Linux: `./.venv/bin/python create_desktop_entry.py --remove`

Then delete the application folder **only if you no longer need it**. Local preferences and resumable trajectory caches are stored separately and may be retained. Delete them separately only after confirming you no longer need the cached data.

## Quick start

1. Select **Example** to open a bundled synthetic system.
2. Open GRO, optionally TOP, then XTC.
3. Configure particle types, bonds, smoothing and modifiers.
4. For remote XTC, **Load new frames** adds cached frames to the viewport; **Fetch new frames from cluster** downloads appended data from the same remote XTC.

For exact SSH setup, topology limitations, controls and troubleshooting, see the [Russian guide](docs/USER_GUIDE.ru.md).

## Development

[Publishing a release](docs/PUBLISHING.ru.md)

```bash
python3.12 -m venv .venv
# Linux:
.venv/bin/python -m pip install -r requirements.txt
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v
```

On Windows, use `.venv\Scripts\python.exe` and set `$env:QT_QPA_PLATFORM="offscreen"` in PowerShell for automated tests. The tests use synthetic examples and mocked SFTP, rather than a real cluster or GPU.

Please do not attach SSH private keys, credentials, real trajectories or other confidential simulation data to public issues. If needed, provide a small synthetic example and sanitized logs.

## License

MDStudio's original source code and synthetic examples are provided under the [MIT License](LICENSE). External dependencies retain their own licenses: the free [OVITO Python package](https://docs.ovito.org/licenses/index.html) (MIT), PySide6/Qt (LGPL/GPL/commercial options), NumPy, Paramiko and imageio-ffmpeg. The repository does not bundle those dependencies or their binaries, and does not provide any license for OVITO Pro. See [THIRD_PARTY.md](THIRD_PARTY.md).


## Acknowledgements

MDStudio relies on the OVITO Python module developed by
Alexander Stukowski and the OVITO development team.

The core visualization and particle analysis capabilities
are provided by OVITO, while MDStudio implements a dedicated
graphical interface and GROMACS-oriented workflows.

MDStudio is an independent project and is not affiliated
with or endorsed by OVITO GmbH.

- Official website: https://www.ovito.org/
- Python API: https://docs.ovito.org/python/
- OVITO source code: https://gitlab.com/stuko/ovito/
