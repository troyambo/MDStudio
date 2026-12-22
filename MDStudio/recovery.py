"""Published SFTP trajectory chunks can survive abnormal process termination.
Normal detach/close removes the temporary data, as before.
"""
from pathlib import Path
import json, shutil, tempfile

class RecoveryCache:
    prefix='mdstudio_xtc_'
    def __init__(self, directory=None):
        self.name=str(Path(directory).resolve()) if directory is not None else str(Path(tempfile.mkdtemp(prefix=self.prefix)).resolve())
        root=Path(self.name)
        if root.parent!=Path(tempfile.gettempdir()).resolve() or not root.name.startswith(self.prefix):
            raise ValueError('Invalid MDStudio recovery directory.')
    def cleanup(self):
        shutil.rmtree(self.name,ignore_errors=True)

def write_manifest(directory,source,atoms,paths,frames,total,complete=True,remote_mtime=None):
    root=Path(directory)
    parts=[dict(name=Path(p).name,size=Path(p).stat().st_size) for p in paths]
    received=sum(x['size'] for x in parts)
    if received>total or (complete and received!=total):raise ValueError('Incomplete trajectory cache.')
    marker=root/('completed.json' if complete else 'checkpoint.json')
    temporary=root/'manifest.part'
    temporary.write_text(json.dumps(dict(version=1,source=source,atoms=atoms,frames=frames,total=total,received=received,complete=complete,remote_mtime=remote_mtime,parts=parts)),encoding='utf-8')
    temporary.replace(marker)
    # A completed snapshot may later grow. Do not let its old marker hide
    # a newer partial checkpoint.
    (root/('checkpoint.json' if complete else 'completed.json')).unlink(missing_ok=True)

def read_manifest(directory,atoms):
    cache=RecoveryCache(directory);root=Path(cache.name)
    markers=[p for p in (root/'completed.json',root/'checkpoint.json') if p.is_file()]
    marker=max(markers,key=lambda p:p.stat().st_mtime_ns) if markers else root/'checkpoint.json'
    if not marker.is_file():raise FileNotFoundError('No cached trajectory checkpoint is available.')
    data=json.loads(marker.read_text(encoding='utf-8'))
    if data.get('version')!=1 or data.get('atoms')!=atoms:raise ValueError('Cache does not match the number of particles in the open GRO.')
    paths=[]
    for index,part in enumerate(data['parts']):
        if part['name']!=f'chunk_{index:08d}.xtc':raise ValueError('Invalid cache sequence.')
        p=root/part['name']
        if not p.is_file() or p.is_symlink() or p.stat().st_size!=part['size']:raise ValueError('A cached trajectory chunk is missing or damaged.')
        paths.append(p)
    data.setdefault('received',data['total']);data.setdefault('complete',True)
    if not paths or sum(p.stat().st_size for p in paths)!=data['received'] or not 0<data['received']<=data['total'] or (data['complete'] and data['received']!=data['total']) or data['frames']<1:raise ValueError('Incomplete cache.')
    return cache,tuple(paths),data

def read_legacy_chunks(directory,atoms):
    import struct
    cache=RecoveryCache(directory);root=Path(cache.name)
    paths=sorted(root.glob('chunk_*.xtc'));frames=0;received=0
    if not paths:raise FileNotFoundError('No complete downloaded XTC chunks found.')
    for i,p in enumerate(paths):
        if p.name!=f'chunk_{i:08d}.xtc' or p.is_symlink() or not p.is_file():raise ValueError('Invalid cache sequence.')
        size=p.stat().st_size
        with p.open('rb') as f:
            while f.tell()<size:
                header=f.read(56)
                if len(header)!=56:raise ValueError('Truncated XTC frame.')
                magic,natoms=struct.unpack_from('>ii',header)
                count=struct.unpack_from('>i',header,52)[0]
                if magic!=1995 or natoms!=atoms or count!=atoms:raise ValueError('XTC/GRO particle count mismatch or invalid frame.')
                if count<=9:payload=12*count
                else:
                    extra=f.read(36)
                    if len(extra)!=36:raise ValueError('Truncated XTC frame.')
                    n=struct.unpack_from('>i',extra,32)[0]
                    if n<=0:raise ValueError('Invalid compressed XTC frame.')
                    payload=(n+3)&~3
                if f.tell()+payload>size:raise ValueError('Truncated XTC frame.')
                f.seek(payload,1);frames+=1
        received+=size
    if not frames:raise ValueError('Empty trajectory cache.')
    return cache,tuple(paths),dict(source='Recovered local XTC chunks (original source unknown)',atoms=atoms,frames=frames,received=received,total=received,complete=False)
