import hashlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

import updater


class TestUpdater(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'installed'
        self.root.mkdir()
        (self.root / 'app.py').write_text("MDStudio 0.13.1 · Molecular dynamics", encoding='utf-8')
        (self.root / 'requirements.txt').write_bytes(b'ovito==3.17.2\n')
        (self.root / 'update.bat').write_text('new updater shim')
        (self.root / '.venv').mkdir()
        (self.root / '.venv' / 'keep.txt').write_text('keep')
        (self.root / 'my-run.xtc').write_bytes(b'my data')
        self.zip = self.base / 'release.zip'

    def archive(self, extras=None, requirements=b'ovito==3.17.2\n'):
        entries = {f'MDStudio/{f}': b'new content' for f in updater.REQUIRED}
        entries['MDStudio/app.py'] = "MDStudio 0.13.3 · Molecular dynamics".encode()
        entries['MDStudio/requirements.txt'] = requirements
        entries['MDStudio/tests/test_demo.py'] = b'# test'
        entries['MDStudio/update.bat'] = b'legacy updater shim'
        entries['MDStudio/.venv/keep.txt'] = b'bad'
        entries['MDStudio/my-run.xtc'] = b'bad'
        entries.update(extras or {})
        with zipfile.ZipFile(self.zip, 'w') as z:
            for name, value in entries.items():
                z.writestr(name, value)

    def release(self):
        data = self.zip.read_bytes()
        name = 'MDStudio-0.13.3-Windows.zip'
        return dict(tag_name='v0.13.3', draft=False, prerelease=False, assets=[
            dict(name=name, state='uploaded', browser_download_url=updater.BASE+'v0.13.3/'+name,
                 digest='sha256:'+hashlib.sha256(data).hexdigest(), size=len(data))])

    def run_update(self, release):
        with patch('updater.get_latest_release', return_value=release), \
             patch('updater.download', side_effect=lambda asset, path:shutil.copyfile(self.zip,path)), \
             patch('updater.run_tests'), patch('updater.check_running'):
            return updater.update(self.root)

    def test_update_preserves_local_files_and_shim(self):
        self.archive()
        (self.root / 'requirements.txt').write_bytes(b'ovito==3.17.2\r\n')
        self.assertTrue(self.run_update(self.release()))
        self.assertEqual(updater.app_version(self.root),'0.13.3')
        self.assertEqual((self.root / 'update.bat').read_text(),'new updater shim')
        self.assertEqual((self.root / '.venv' / 'keep.txt').read_text(),'keep')
        self.assertEqual((self.root / 'my-run.xtc').read_bytes(),b'my data')
        self.assertFalse(list(self.root.glob('.mdstudio-update-*')))
        self.assertFalse(self.run_update(self.release()))

    def test_requirements_change_stops_before_replacement(self):
        self.archive(requirements=b'ovito==3.18.0\n')
        with self.assertRaisesRegex(updater.UpdateError,'changes Python dependencies'):
            self.run_update(self.release())
        self.assertEqual(updater.app_version(self.root),'0.13.1')

    def test_zip_path_traversal_and_digest_rejection(self):
        self.archive({'MDStudio/../../evil.py':b'bad'})
        with self.assertRaisesRegex(updater.UpdateError,'Unsafe ZIP'):
            self.run_update(self.release())
        self.assertEqual(updater.app_version(self.root),'0.13.1')
        self.archive()
        release = self.release()
        release['assets'][0]['digest'] = None
        with self.assertRaisesRegex(updater.UpdateError,'SHA-256'):
            self.run_update(release)

    def test_download_verified(self):
        self.archive()
        data=self.zip.read_bytes()
        asset=self.release()['assets'][0]
        class Response(io.BytesIO):
            def geturl(self): return 'https://release-assets.githubusercontent.com/file'
        out=self.base / 'download.zip'
        with patch('updater.urlopen',return_value=Response(data)):
            updater.download(asset,out)
        self.assertEqual(out.read_bytes(),data)
        with patch('updater.urlopen',return_value=Response(b'x'*len(data))):
            with self.assertRaisesRegex(updater.UpdateError,'SHA-256 mismatch'):
                updater.download(asset,out)

    def test_replace_rollback(self):
        stage=self.base / 'stage'
        stage.mkdir()
        (stage/'app.py').write_text('new')
        (stage/'requirements.txt').write_text('new')
        real_replace=updater.os.replace
        def fail_second(src,dest):
            if src==stage/'requirements.txt': raise PermissionError("locked")
            return real_replace(src,dest)
        with patch('updater.os.replace',side_effect=fail_second):
            with self.assertRaises(PermissionError):
                updater.install_files(self.root,stage,self.base/'backup',[Path('app.py'),Path('requirements.txt')])
        self.assertEqual(updater.app_version(self.root),'0.13.1')

    def test_git_checkout_requires_explicit_option(self):
        (self.root / '.git').mkdir()
        with self.assertRaisesRegex(updater.UpdateError,'Git working copy'):
            updater.update(self.root)
