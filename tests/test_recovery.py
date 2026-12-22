import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from recovery import RecoveryCache,write_manifest,read_manifest
from engine import build_pipeline
from topology import load_local
D=Path(__file__).resolve().parents[1]/'examples'

class TestRecovery(unittest.TestCase):
    def test_recover_completed_chunks_and_validate(self):
        cache=RecoveryCache()
        try:
            root=Path(cache.name);data=(D/'demo.xtc').read_bytes()
            a=root/'chunk_00000000.xtc';b=root/'chunk_00000001.xtc'
            a.write_bytes(data[:164]);b.write_bytes(data[164:])
            with self.assertRaises(FileNotFoundError):read_manifest(root,9)
            write_manifest(root,'sftp://user@cluster/demo.xtc',9,(a,b),3,len(data))
            recovered,paths,manifest=read_manifest(root,9)
            self.assertEqual(manifest['frames'],3)
            p=build_pipeline(D/'demo.gro',paths,load_local(D/'demo.top'),topology_bonds=False)
            self.assertEqual(p.num_frames,3);self.assertEqual(p.compute(2).particles.count,9)
            with self.assertRaises(ValueError):read_manifest(root,10)
            b.write_bytes(b'broken')
            with self.assertRaises(ValueError):read_manifest(root,9)
        finally:cache.cleanup()

    def test_partial_and_legacy_cache(self):
        from recovery import read_legacy_chunks
        cache=RecoveryCache()
        try:
            root=Path(cache.name);raw=(D/'demo.xtc').read_bytes()
            a=root/'chunk_00000000.xtc';a.write_bytes(raw[:164])
            (root/'pending.part').write_bytes(raw[164:200])
            _,paths,legacy=read_legacy_chunks(root,9)
            self.assertEqual(paths,(a,));self.assertEqual(legacy['frames'],1);self.assertFalse(legacy['complete'])
            write_manifest(root,'sftp://user@cluster/demo.xtc',9,(a,),1,len(raw),complete=False)
            _,paths,data=read_manifest(root,9)
            self.assertEqual(paths,(a,));self.assertEqual(data['received'],164);self.assertFalse(data['complete'])
        finally:cache.cleanup()
