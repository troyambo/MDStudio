import sys,unittest,tempfile
from pathlib import Path
from types import SimpleNamespace
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from remote import stream_xtc
from ovito.modifiers import LoadTrajectoryModifier
D=Path(__file__).resolve().parents[1]/'examples'

class SFTP:
    def __init__(self,src):self.src=src
    def stat(self,path):return self.src.stat()
    def open(self,path,mode):return self.src.open(mode)

class TestStream(unittest.TestCase):
    def test_compressed_and_uncompressed(self):
        for name,n,frames in [('demo.xtc',9,3),('compressed_test.xtc',30,4)]:
            with self.subTest(name=name),tempfile.TemporaryDirectory() as d:
                src=D/name;updates=[]
                def publish(update):
                    paths,count,received,total=update
                    self.assertEqual(sum(p.stat().st_size for p in paths),received)
                    self.assertFalse((Path(d)/'pending.part').exists())
                    m=LoadTrajectoryModifier();m.source.load([str(p) for p in paths])
                    self.assertEqual(m.source.num_frames,count)
                    self.assertEqual(m.source.compute(count-1).particles.count,n)
                    updates.append(update)
                paths=stream_xtc(SFTP(src),'/remote',d,n,publish)
                self.assertEqual(updates[0][1],1)
                self.assertLess(updates[0][2],src.stat().st_size)
                self.assertEqual(updates[-1][1],frames)
                self.assertEqual(b''.join(p.read_bytes() for p in paths),src.read_bytes())
                a=LoadTrajectoryModifier();a.source.load(str(src))
                b=LoadTrajectoryModifier();b.source.load([str(p) for p in paths])
                for i in range(frames):
                    np.testing.assert_array_equal(a.source.compute(i).particles.positions,b.source.compute(i).particles.positions)
    def test_truncated_and_wrong_atom_count(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);src=d/'broken.xtc';src.write_bytes((D/'demo.xtc').read_bytes()[:-3]);updates=[]
            paths=stream_xtc(SFTP(src),'/remote',d,9,updates.append)
            self.assertEqual(updates[-1][1:3],(2,328))
            self.assertEqual(b''.join(p.read_bytes() for p in paths),src.read_bytes()[:328])
            self.assertEqual(updates[0][1],1)
            self.assertEqual(len(list(d.glob('chunk*.xtc'))),2)
            self.assertFalse((d/'pending.part').exists())
            with self.assertRaises(ValueError):stream_xtc(SFTP(src),'/remote',d,10,lambda _:None)

    def test_resume_only_suffix_and_check_identity(self):
        from recovery import write_manifest
        from types import SimpleNamespace
        import io
        raw=(D/'demo.xtc').read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);a=d/'chunk_00000000.xtc';a.write_bytes(raw[:164])
            data=dict(atoms=9,total=len(raw),received=164,frames=1,complete=False,remote_mtime=123)
            reads=[]
            class Reader(io.BytesIO):
                def read(self,n=-1):
                    start=self.tell();out=super().read(n);reads.append((start,len(out)));return out
            class Remote:
                def __init__(self,content,mtime=123):self.content=content;self.mtime=mtime
                def stat(self,path):return SimpleNamespace(st_size=len(self.content),st_mtime=self.mtime)
                def open(self,path,mode):return Reader(self.content)
            updates=[]
            result=stream_xtc(Remote(raw),'/remote',d,9,updates.append,resume=((a,),data))
            self.assertEqual(result[0],a);self.assertEqual(a.read_bytes(),raw[:164])
            self.assertEqual(b''.join(p.read_bytes() for p in result),raw)
            self.assertEqual(updates[-1][1],3)
            # Only two bounded verification samples from cached prefix; actual transfer starts at offset.
            self.assertEqual(reads[:2],[(0,164),(0,164)])
            self.assertTrue(all(start>=164 for start,n in reads[2:]))
            with self.assertRaisesRegex(ValueError,'modification time changed'):
                stream_xtc(Remote(raw,124),'/remote',d,9,lambda _:None,resume=((a,),data))
            modified=bytes([raw[0]^1])+raw[1:]
            with self.assertRaisesRegex(ValueError,'does not match'):
                stream_xtc(Remote(modified),'/remote',d,9,lambda _:None,resume=((a,),data))
            with self.assertRaisesRegex(ValueError,'size/particle count differs'):
                stream_xtc(Remote(raw[:-1]),'/remote',d,9,lambda _:None,resume=((a,),data))

    def test_resume_compressed_checkpoint(self):
        from types import SimpleNamespace
        import io
        source=D/'compressed_test.xtc';raw=source.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);first=[]
            stream_xtc(SFTP(source),'/remote',d,30,first.append,interval=0)
            paths=first[0][0];offset=first[0][2];frames=first[0][1]
            for p in d.glob('chunk_*.xtc'):
                if p not in paths:p.unlink()
            data=dict(atoms=30,total=len(raw),received=offset,frames=frames,complete=False)
            result=stream_xtc(SFTP(source),'/remote',d,30,lambda _:None,resume=(paths,data))
            self.assertEqual(b''.join(p.read_bytes() for p in result),raw)
            m=LoadTrajectoryModifier();m.source.load([str(p) for p in result]);self.assertEqual(m.source.num_frames,4)

    def test_interrupted_transfer_then_resume_manifest(self):
        import io
        from recovery import write_manifest,read_manifest,RecoveryCache
        from remote import fetch_xtc_progressive,remote_url
        raw=(D/'demo.xtc').read_bytes()
        cfg=dict(host='cluster.example',user='user',port=22)
        source='/remote/traj.xtc';url=remote_url(cfg,source)
        class Reader(io.BytesIO):
            def read(self,n=-1):
                if self.tell()>=200:raise ConnectionError('Simulated disconnect')
                return super().read(min(n,200-self.tell()))
        class Remote:
            def __init__(self,fail):self.fail=fail
            def stat(self,path):return SimpleNamespace(st_size=len(raw),st_mtime=123)
            def open(self,path,mode):return Reader(raw) if self.fail else io.BytesIO(raw)
        class Session:
            def __init__(self,fail):self.fail=fail;self.closed=False
            def open(self,cfg,progress):return Remote(self.fail)
            def close(self):self.closed=True
        cache=RecoveryCache()
        try:
            mtime=[None]
            def publish(update):
                paths,frames,received,total=update
                write_manifest(cache.name,url,9,paths,frames,total,received==total,mtime[0])
            def identity(m):mtime[0]=m
            session=Session(True)
            with self.assertRaises(ConnectionError):
                fetch_xtc_progressive(cfg,source,cache.name,9,session,publish,lambda _:None,identity_callback=identity)
            self.assertTrue(session.closed)
            _,paths,data=read_manifest(cache.name,9)
            self.assertEqual(data['received'],164)
            self.assertFalse(data['complete'])
            fetch_xtc_progressive(cfg,source,cache.name,9,Session(False),publish,lambda _:None,resume=(paths,data),identity_callback=identity)
            _,paths,data=read_manifest(cache.name,9)
            self.assertTrue(data['complete'])
            self.assertEqual(data['frames'],3)
            self.assertEqual(b''.join(p.read_bytes() for p in paths),raw)
        finally:cache.cleanup()

    def test_completed_snapshot_can_grow_and_incomplete_tail_is_saved(self):
        from recovery import RecoveryCache,write_manifest,read_manifest
        raw=(D/'demo.xtc').read_bytes()
        cache=RecoveryCache();root=Path(cache.name)
        try:
            source=root/'remote.xtc';source.write_bytes(raw[:164])
            mtime=[None]
            def publish(update):
                paths,frames,received,total=update
                write_manifest(root,'sftp://u@cluster/run.xtc',9,paths,frames,total,received==total,mtime[0])
            def identity(m):mtime[0]=m
            stream_xtc(SFTP(source),'/remote',root,9,publish,identity_callback=identity)
            _,paths,data=read_manifest(root,9);self.assertTrue(data['complete'])
            # One additional complete frame and a partially written third frame.
            source.write_bytes(raw[:-3])
            stream_xtc(SFTP(source),'/remote',root,9,publish,resume=(paths,data),identity_callback=identity)
            _,paths,data=read_manifest(root,9)
            self.assertFalse(data['complete']);self.assertEqual(data['frames'],2)
            self.assertEqual(data['received'],328);self.assertFalse((root/'completed.json').exists())
            self.assertEqual(b''.join(p.read_bytes() for p in paths),raw[:328])
            source.write_bytes(raw)
            stream_xtc(SFTP(source),'/remote',root,9,publish,resume=(paths,data),identity_callback=identity)
            _,paths,data=read_manifest(root,9)
            self.assertTrue(data['complete']);self.assertEqual(data['frames'],3)
            self.assertEqual(b''.join(p.read_bytes() for p in paths),raw)
            # No growth is a successful no-op.
            final=stream_xtc(SFTP(source),'/remote',root,9,publish,resume=(paths,data),identity_callback=identity)
            self.assertEqual(final,paths)
        finally:cache.cleanup()

    def test_cancel_mid_frame_flushes_only_complete_frames(self):
        import io
        from remote import TransferCancelled
        from recovery import RecoveryCache,write_manifest,read_manifest
        raw=(D/'demo.xtc').read_bytes();stop=[False]
        class Reader(io.BytesIO):
            def read(self,n=-1):
                if self.tell()>=328:
                    stop[0]=True
                    return super().read(min(n,10))
                return super().read(n)
        class Remote:
            def stat(self,path):return SimpleNamespace(st_size=len(raw),st_mtime=123)
            def open(self,path,mode):return Reader(raw)
        cache=RecoveryCache();root=Path(cache.name)
        try:
            def publish(update):
                paths,frames,received,total=update
                write_manifest(root,'sftp://u@cluster/run.xtc',9,paths,frames,total,received==total,123)
            with self.assertRaises(TransferCancelled):
                stream_xtc(Remote(),'/remote',root,9,publish,cancel=lambda:stop[0])
            _,paths,data=read_manifest(root,9)
            self.assertEqual(data['frames'],2);self.assertEqual(data['received'],328)
            self.assertEqual(b''.join(p.read_bytes() for p in paths),raw[:328])
            self.assertFalse((root/'pending.part').exists())
        finally:cache.cleanup()
