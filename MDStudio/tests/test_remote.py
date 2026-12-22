import sys, unittest, shutil
from pathlib import Path
from unittest.mock import patch, MagicMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from remote import fetch
D=Path(__file__).resolve().parents[1]/'examples'
class TestRemote(unittest.TestCase):
    def test_fetch_with_mock_sftp(self):
        class SFTP:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def get_channel(self):return MagicMock()
            def close(self):pass
            def get(self,src,dst,callback,**kwargs):
                assert kwargs["max_concurrent_prefetch_requests"]==64
                shutil.copyfile(D/Path(src).name,dst);callback(Path(dst).stat().st_size,Path(dst).stat().st_size)
            def open(self,src,mode):return (D/Path(src).name).open(mode)
            def stat(self,src):return (D/Path(src).name).stat()
        with patch('remote.paramiko.SSHClient') as client:
            instance=client.return_value;instance.open_sftp.return_value=SFTP()
            g,x,t,temp=fetch(dict(host='cluster.invalid',port=22,user='scientist',gro='/work/demo.gro',xtc='/work/demo.xtc',top='/work/demo.top'))
            try:
                self.assertTrue(g.exists() and x.exists());self.assertEqual(len(t.pairs),4)
                self.assertEqual(instance.set_missing_host_key_policy.call_count,3)
                self.assertEqual(instance.connect.call_args.kwargs['hostname'],'cluster.invalid')
                self.assertEqual(instance.close.call_count,3)
            finally:temp.cleanup()

class TestURLs(unittest.TestCase):
    def test_url(self):
        from remote import endpoint,remote_url
        c,p=endpoint('sftp://scientist@cluster.invalid:2222/work/with%20spaces/a.gro')
        self.assertEqual(c,dict(host='cluster.invalid',user='scientist',port=2222))
        self.assertEqual(p,'/work/with spaces/a.gro')
        self.assertEqual(remote_url(c,p),'sftp://scientist@cluster.invalid:2222/work/with%20spaces/a.gro')
        self.assertEqual(endpoint('/work/traj.xtc',c),(c,'/work/traj.xtc'))
    def test_no_password_url(self):
        from remote import endpoint
        with self.assertRaises(ValueError):endpoint('sftp://user:secret@host/a.gro')


class TestNestedRemote(unittest.TestCase):
    def test_relative_nested_and_no_stat_open_duplicates(self):
        import io,posixpath
        from remote import read_topology
        base='/home/user/projects/C10E6'
        top=base+'/2mks/system.top'
        files={top:'#include "../martini_v300/forcefield.itp"\n[ molecules ]\nSURF 1\n',
               base+'/martini_v300/forcefield.itp':'#include "../molecules/surf.itp"\n',
               base+'/molecules/surf.itp':'[ moleculetype ]\nSURF 1\n[ atoms ]\n1 SC1 1 SURF C1 1 0\n2 SN3a 1 SURF E1 2 0\n[ bonds ]\n1 2 1\n'}
        opened=[]
        class SFTP:
            def open(self,path,mode):
                opened.append(path)
                if path not in files:raise FileNotFoundError(path)
                return io.BytesIO(files[path].encode())
        parsed=read_topology(SFTP(),top,{},lambda _:None,2)
        self.assertEqual(parsed.types,['SC1','SN3a']);self.assertEqual(len(parsed.pairs),1);self.assertEqual(len(opened),3)
        self.assertEqual(opened[1],base+'/martini_v300/forcefield.itp');self.assertTrue(all('..' not in p for p in opened))
    def test_explicit_forcefield_dir_fallback(self):
        import io,posixpath
        from remote import read_topology
        files={'/a/top.top':'#include "../missing/beads.itp"\n[ molecules ]\nSURF 1\n',
               '/ff/beads.itp':'[ moleculetype ]\nSURF 1\n[ atoms ]\n1 SC1 1 SURF C1 1 0\n'}
        class SFTP:
            def open(self,path,mode):
                if posixpath.normpath(path) not in files:raise FileNotFoundError(path)
                return io.BytesIO(files[posixpath.normpath(path)].encode())
        result=read_topology(SFTP(),'/a/top.top',{'includes':['/ff']},lambda _:None,1)
        self.assertEqual(result.names,['C1'])
    def test_connection_reuse(self):
        from remote import SFTPSession
        cfg=dict(host='cluster.invalid',port=22,user='scientist')
        with patch('remote.connect') as connect, patch('remote.paramiko.SFTPClient.from_transport') as opening:
            transport=connect.return_value.get_transport.return_value
            transport.is_active.return_value=True
            opening.return_value.get_channel.return_value.closed=False
            sess=SFTPSession();self.assertIs(sess.open(cfg,lambda _:None),sess.open(cfg,lambda _:None))
            connect.assert_called_once();opening.assert_called_once()
            self.assertEqual(opening.call_args.kwargs['window_size'],16*1024*1024)
            sess.close();connect.return_value.close.assert_called_once()

class TestMissingInclude(unittest.TestCase):
    def test_suggest_nearby_only_with_confirmation(self):
        import io,stat
        from types import SimpleNamespace
        from remote import read_topology,MissingInclude
        top='/home/u/projects/C10E6/2mks/top.top'
        actual='/home/u/projects/martini_v300/martini_v3.0.0.itp'
        name='../martini_v300/martini_v3.0.0.itp'
        files={top:f'#include "{name}"\n[ molecules ]\nSURF 1\n',actual:'[ moleculetype ]\nSURF 1\n[ atoms ]\n1 SC1 1 SURF C1 1 0\n'}
        class SFTP:
            def open(self,path,mode):
                if path not in files:raise FileNotFoundError(path)
                return io.BytesIO(files[path].encode())
            def stat(self,path):
                if path not in files:raise FileNotFoundError(path)
                return SimpleNamespace(st_mode=stat.S_IFREG)
        with self.assertRaises(MissingInclude) as error:read_topology(SFTP(),top,{},lambda _:None,1)
        self.assertEqual(error.exception.suggestions,[actual])
        self.assertEqual(error.exception.candidates[0],'/home/u/projects/C10E6/martini_v300/martini_v3.0.0.itp')
        result=read_topology(SFTP(),top,{'remote_include_overrides':{(top,name):actual}},lambda _:None,1)
        self.assertEqual(result.names,['C1'])

if __name__=='__main__':unittest.main()
