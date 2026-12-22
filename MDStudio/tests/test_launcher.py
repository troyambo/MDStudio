import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from create_desktop_entry import install, _exec_arg

@unittest.skipUnless(sys.platform.startswith("linux"), "freedesktop launcher is Linux-specific")
class TestDesktopEntry(unittest.TestCase):
    def test_menu_entry_with_spaces_and_uninstall(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/"MD Studio"
            (root/".venv/bin").mkdir(parents=True)
            (root/".venv/bin/python").touch()
            data = Path(d)/"data"
            target = install(root, data)
            content = target.read_text(encoding="utf-8")
            self.assertIn('Exec="' + str(root/".venv/bin/python") + '" "' + str(root/"launch.pyw") + '"', content)
            self.assertIn("Icon=" + str(root/"assets/mdstudio.png"), content)
            self.assertIn("Terminal=false", content)
            self.assertEqual(install(root, data, remove=True), target)
            self.assertFalse(target.exists())
    def test_percent_is_literal(self):
        self.assertIn("100%%", _exec_arg(Path("/tmp/100%")))
