#!/usr/bin/env bash
# User-level installation into this extracted/cloned folder, no sudo needed.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
PYTHON="${PYTHON:-python3.12}"
if [[ ! -x .venv/bin/python ]]; then
    if ! command -v "$PYTHON" >/dev/null; then
        echo "Install Python 3.12 and python3.12-venv (or set PYTHON to a Python 3.12 executable)." >&2
        exit 1
    fi
    "$PYTHON" -c 'import sys,struct; assert sys.version_info[:2] == (3,12) and struct.calcsize("P")==8, "Python 3.12 x64 required"'
    "$PYTHON" -m venv .venv
fi
.venv/bin/python -c 'import sys,struct; assert sys.version_info[:2] == (3,12) and struct.calcsize("P")==8, "Python 3.12 x64 required"'
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v
if [[ "${1:-}" != "--no-shortcuts" ]]; then
    .venv/bin/python create_desktop_entry.py
fi
echo "Installed. Launch MDStudio from the application menu or run ./run.sh"
