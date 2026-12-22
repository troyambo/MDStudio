# Third-party software

MDStudio is an independent application. The MDStudio MIT license applies to its own code and assets, not third-party dependencies.

The installers fetch Python wheels from the official Python Package Index. They do not redistribute them in the source archive. Each dependency's distribution includes its own license terms and notices.

| Dependency | Upstream license information |
|---|---|
| OVITO Python module | [OVITO license page](https://docs.ovito.org/licenses/index.html) — MIT for the standalone Python package; OVITO Pro is separate proprietary software |
| PySide6 / Shiboken / Qt | [Qt for Python licensing](https://doc.qt.io/qtforpython-6/licenses.html) |
| NumPy | [NumPy license](https://numpy.org/doc/stable/license.html) |
| Paramiko | [Paramiko license](https://github.com/paramiko/paramiko/blob/main/LICENSE) |
| imageio-ffmpeg | [Project license](https://github.com/imageio/imageio-ffmpeg/blob/main/LICENSE) and [FFmpeg licensing](https://ffmpeg.org/legal.html); FFmpeg executable licensing depends on its build |

No OVITO Pro binaries or licenses, GROMACS force-field files from third parties, real simulation trajectories, or SSH secrets are included. The files in examples/ were generated as small synthetic test data.
