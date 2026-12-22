"""Independent secure SFTP file imports; OpenSSH known_hosts verification required."""
from pathlib import Path
import posixpath, tempfile, time, getpass, stat
from urllib.parse import urlsplit, unquote, quote
import paramiko
from topology import preprocess, parse, gro_names

def endpoint(raw, previous=None):
    """Return connection information and absolute remote path. No password in URLs."""
    raw=raw.strip()
    previous=previous or {}
    if raw.startswith('sftp://'):
        u=urlsplit(raw)
        if not u.hostname or not u.path.startswith('/') or u.password is not None or u.query or u.fragment:
            raise ValueError('Use sftp://user@host[:port]/absolute/path (no password, query or fragment).')
        user=unquote(u.username) if u.username else (previous.get('user') if previous.get('host')==u.hostname else '')
        return dict(host=u.hostname,user=user or '',port=u.port or 22),unquote(u.path)
    if raw.startswith('/') and previous.get('host'):
        return dict(host=previous['host'],user=previous.get('user',''),port=int(previous.get('port',22))),raw
    raise ValueError('Enter an SFTP URL or an absolute cluster path after opening an SFTP file.')

def source_kind(requested,path):
    # Never download an XTC as a GRO/ITP just because the wrong Open button was used.
    raw=str(path).strip()
    name=unquote(urlsplit(raw).path) if raw.startswith('sftp://') else raw
    if name.lower().endswith('.xtc'):return 'xtc'
    return requested

def remote_url(cfg,path):
    host=cfg['host'];host=f'[{host}]' if ':' in host else host
    return 'sftp://'+(quote(cfg['user'],safe='')+'@' if cfg.get('user') else '')+host+(f":{cfg['port']}" if int(cfg.get('port',22))!=22 else '')+quote(path,safe='/')

def connect(cfg):
    client=paramiko.SSHClient()
    client.load_system_host_keys()
    known=Path.home()/'.ssh'/'known_hosts'
    if known.exists(): client.load_host_keys(str(known))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    conf={}
    config_path=Path.home()/'.ssh'/'config'
    if config_path.exists():
        with config_path.open(encoding='utf-8') as f: conf=paramiko.SSHConfig.from_file(f).lookup(cfg['host'])
    host=conf.get('hostname',cfg['host'])
    username=cfg.get('user') or conf.get('user') or getpass.getuser()
    port=int(cfg.get('port',22))
    if port==22:port=int(conf.get('port',22))
    kwargs=dict(hostname=host,port=port,username=username,timeout=20,auth_timeout=30,banner_timeout=30,allow_agent=True,look_for_keys=True)
    keys=cfg.get('key') or conf.get('identityfile')
    if keys:kwargs['key_filename']=[str(Path(k).expanduser()) for k in keys] if isinstance(keys,list) else str(Path(keys).expanduser())
    if cfg.get('password'):kwargs['password']=cfg['password']
    try:
        client.connect(**kwargs)
        return client
    except BaseException:
        client.close();raise

class SFTPSession:
    """One authenticated connection per endpoint, reused across independent loads."""
    def __init__(self):
        self.client=None;self.sftp=None;self.identity=None
    def close(self):
        for obj in (self.sftp,self.client):
            if obj:
                try:obj.close()
                except Exception:pass
        self.client=None;self.sftp=None;self.identity=None
    def open(self,cfg,progress):
        key=(cfg['host'],cfg.get('user',''),int(cfg.get('port',22)),cfg.get('key',''))
        if self.client and self.identity==key:
            try:
                if self.client.get_transport().is_active() and not self.sftp.get_channel().closed:
                    progress('Reusing SSH connection')
                    return self.sftp
            except Exception:pass
        self.close();progress('Connecting securely…')
        self.client=connect(cfg)
        try:
            transport=self.client.get_transport();transport.set_keepalive(30)
            # Larger window for high-latency links; 64 outstanding 32-KiB reads per transfer.
            self.sftp=paramiko.SFTPClient.from_transport(transport,window_size=16*1024*1024)
            self.sftp.get_channel().settimeout(60);self.identity=key
            return self.sftp
        except BaseException:self.close();raise

class MissingInclude(FileNotFoundError):
    def __init__(self,name,parent,candidates,suggestions):
        self.name=name;self.parent=parent;self.candidates=candidates;self.suggestions=suggestions
        message=f'Include {name} from {parent}\nResolved paths (server reported not found):\n'+'\n'.join(candidates)
        if suggestions:message+='\nExisting nearby candidates (confirmation required):\n'+'\n'.join(suggestions)
        else:message+='\nCheck the actual file location on the cluster or set a force-field include folder.'
        super().__init__(message)

def nearby_include(sftp,parent,name,candidates):
    """Check exact suffixes in a few ancestor directories on failure; never auto-substitute."""
    if parent.startswith('local-itp:') or posixpath.isabs(name) or not hasattr(sftp,'stat'):return []
    suffix=name.split('/')
    while suffix and suffix[0] in ('..','.'):suffix.pop(0)
    if not suffix or '..' in suffix:return []
    d=posixpath.dirname(posixpath.normpath(parent));seen=set(candidates);found=[]
    for _ in range(5):
        d=posixpath.dirname(d)
        if d in ('','/','/home'):break
        candidate=posixpath.join(d,*suffix)
        if candidate in seen:continue
        seen.add(candidate)
        try:
            attrs=sftp.stat(candidate)
            if stat.S_ISREG(attrs.st_mode):found.append(candidate)
        except (OSError,AttributeError,TypeError):pass
    return found

def read_topology(sftp,path,cfg,progress,max_atoms=None):
    overrides=cfg.get('itp_overrides',{});cache={};path=posixpath.normpath(path)
    def read(remote):
        if remote in cache:return cache[remote]
        if remote.startswith('local-itp:'):
            data=Path(overrides[remote[len('local-itp:'):]]).read_text(encoding='utf-8-sig')
        else:
            progress('Reading '+remote)
            with sftp.open(remote,'rb') as f:
                # SFTPFile.prefetch pipelines reads instead of waiting for one round trip per block.
                first=f.read(32768)
                if len(first)==32768:
                    if hasattr(f,'prefetch'):
                        size=f.stat().st_size
                        if size>32768:f.prefetch(size,max_concurrent_requests=32)
                    first+=f.read()
                data=first.decode('utf-8-sig')
        cache[remote]=data
        return data
    def resolve(parent,name):
        # Normalize POSIX paths explicitly: Windows os.path must never resolve cluster paths.
        # If normalization changes symlink semantics, try the unnormalized path as fallback.
        dirs=list(cfg.get('includes',()))
        if parent.startswith('local-itp:'):
            local=Path(overrides[parent[len('local-itp:'):]]).parent/name
            if local.is_file():
                key='local-itp:'+str(local.resolve());overrides[str(local.resolve())]=local
                return key
            bases=dirs
        else:bases=[posixpath.dirname(parent),*dirs]
        candidates=list(dict.fromkeys([posixpath.join(d,name) for d in bases]+[posixpath.join(d,posixpath.basename(name)) for d in dirs]))
        if posixpath.isabs(name) and name not in candidates:candidates.insert(0,name)
        candidates=list(dict.fromkeys(v for candidate in candidates for v in (posixpath.normpath(candidate),candidate)))
        explicit=cfg.get('remote_include_overrides',{}).get((posixpath.normpath(parent),name))
        if explicit:candidates.insert(0,explicit)
        for candidate in candidates:
            try:
                read(candidate)  # one open, no redundant stat-then-open; content reused in preprocess
                return candidate
            except FileNotFoundError:pass
        override=posixpath.basename(name)
        if override in overrides:return 'local-itp:'+override
        raise MissingInclude(name,parent,candidates,nearby_include(sftp,parent,name,candidates))
    return parse(preprocess(path,read,resolve,cfg.get('defines',())),cfg.get('copies',1),max_atoms)

def fetch_one(cfg,kind,path,progress=lambda msg:None,max_atoms=None,session=None):
    """Download a single GRO/XTC or parse TOP with recursively resolved includes."""
    if source_kind(kind,path)!=kind:raise ValueError('XTC trajectory requires the XTC loader.')
    temp=tempfile.TemporaryDirectory(prefix='mdstudio_') if kind!='top' else None
    client=None;sftp=None;started=time.monotonic()
    try:
        if session:sftp=session.open(cfg,progress)
        else:
            client=connect(cfg);sftp=client.open_sftp();sftp.get_channel().settimeout(60)
        if kind=='top':
            result=read_topology(sftp,path,cfg,progress,max_atoms)
        else:
            target=Path(temp.name)/posixpath.basename(path);last=[0.];transfer_start=time.monotonic()
            def report(a,b):
                now=time.monotonic()
                if a==b or now-last[0]>.2:
                    last[0]=now;rate=a/1048576/max(.001,now-transfer_start)
                    progress(f'{target.name}: {a/1048576:.1f}/{b/1048576:.1f} MiB · {rate:.1f} MiB/s')
            progress('Downloading '+path)
            sftp.get(path,str(target),callback=report,prefetch=True,max_concurrent_prefetch_requests=64)
            result=target
        progress(f'{kind.upper()} read in {time.monotonic()-started:.2f} s')
        return result,temp
    except BaseException as exc:
        if temp:temp.cleanup()
        if session and isinstance(exc,(EOFError,ConnectionError,TimeoutError,paramiko.SSHException,TransferCancelled)):session.close()
        raise
    finally:
        if client:
            try:
                if sftp:sftp.close()
            finally:client.close()

def fetch(config,progress=lambda msg:None):
    """Legacy test/API compatibility. Use fetch_one for interactive sessions."""
    from types import SimpleNamespace
    caches=[]
    try:
        gro,t=fetch_one(config,'gro',config['gro'],progress);caches.append(t)
        xtc=None;top=None
        if config.get('xtc'):
            xtc,t=fetch_one(config,'xtc',config['xtc'],progress);caches.append(t)
        if config.get('top'):top,_=fetch_one(config,'top',config['top'],progress,len(gro_names(gro)))
        return gro,xtc,top,SimpleNamespace(cleanup=lambda:[t.cleanup() for t in caches])
    except BaseException:
        for t in caches:t.cleanup()
        raise

class TransferCancelled(Exception):pass

def stream_xtc(sftp,path,directory,expected_atoms,publish,progress=lambda msg:None,interval=5.0,resume=None,identity_callback=None,cancel=None):
    """Publish immutable XTC chunks containing only whole frames, in original order."""
    import struct
    import os
    directory=Path(directory)
    attrs=sftp.stat(path);size=attrs.st_size;mtime=getattr(attrs,'st_mtime',None)
    paths=[];frames=0;received=0;start=time.monotonic();last=start;last_report=start
    if resume:
        saved_paths,data=resume
        if data['atoms']!=expected_atoms or size<data['total']:
            raise ValueError('Remote XTC size/particle count differs from checkpoint. Resume refused; cached frames remain available.')
        old_mtime=data.get('remote_mtime')
        if size==data['total'] and old_mtime is not None and old_mtime!=mtime:
            raise ValueError('Remote XTC modification time changed. Resume refused; cached frames remain available.')
        paths=list(saved_paths);frames=int(data['frames']);received=int(data['received'])
        if not paths or sum(p.stat().st_size for p in paths)!=received or not 0<received<=size:
            raise ValueError('Invalid resume checkpoint.')
    offset=received;last_good=received;last_good_frames=frames
    if identity_callback:identity_callback(mtime)
    part=directory/'pending.part';out=None
    def check_cancel():
        if cancel and cancel():raise TransferCancelled('Download stopped; complete frames are cached.')
    try:
        with sftp.open(path,'rb') as src:
            check_cancel()
            if resume:
                # First/last samples are especially important for older checkpoints
                # (0.8/0.9 did not record remote modification time).
                for p,start_at,tail in ((paths[0],0,False),(paths[-1],received,True)):
                    n=min(65536,p.stat().st_size)
                    with p.open('rb') as local:
                        if tail:local.seek(-n,2)
                        expected=local.read(n)
                    src.seek(start_at-n if tail else start_at)
                    check_cancel();actual=src.read(n)
                    if actual!=expected:raise ValueError('Remote file does not match cached XTC bytes. Resume refused.')
                src.seek(received)
                progress(f'Resuming XTC at {received/1048576:.1f} MiB · {frames:,} cached frames')
            # Restrict prefetch windows to avoid a gigantic request list for huge trajectories.
            window_end=received
            def read_exact(n):
                nonlocal received,window_end,last_report
                blocks=[]
                while n:
                    check_cancel()
                    if received>=window_end:
                        window_end=min(size,received+64*1024*1024)
                        if hasattr(src,'prefetch') and window_end>received:
                            src.prefetch(window_end,max_concurrent_requests=64)
                    amount=min(n,1024*1024,max(1,window_end-received))
                    block=src.read(amount)
                    if not block:raise EOFError(f'Incomplete XTC frame {frames+1} at byte {received}.')
                    blocks.append(block);received+=len(block);n-=len(block)
                    now=time.monotonic()
                    if now-last_report>=.25:
                        last_report=now
                        progress(f'XTC: {received/1048576:.1f}/{size/1048576:.1f} MiB · {(received-offset)/1048576/max(.001,now-start):.1f} MiB/s · {frames:,} complete frames')
                return b''.join(blocks)
            def flush():
                nonlocal out,last
                out.close();out=None
                dest=directory/f'chunk_{len(paths):08d}.xtc'
                os.replace(part,dest);paths.append(dest);last=time.monotonic()
                if received==size:
                    end=sftp.stat(path)
                    if end.st_size<size or (end.st_size==size and getattr(end,'st_mtime',None)!=mtime):raise ValueError('Remote XTC changed during download; completion refused.')
                publish((tuple(paths),frames,received,size))
            # A running GROMACS job can append while we read. Download only this
            # finite snapshot. Never treat its incomplete trailing frame as usable.
            while received<size:
                check_cancel()
                if size-received<56:break
                header=read_exact(56)
                magic,natoms=struct.unpack_from('>ii',header)
                count=struct.unpack_from('>i',header,52)[0]
                if magic!=1995 or natoms<=0 or count!=natoms or (expected_atoms is not None and natoms!=expected_atoms):
                    raise ValueError(f'Invalid XTC frame {frames+1} or XTC/GRO particle count mismatch.')
                if count<=9:payload=12*count
                else:
                    if size-received<36:break
                    extra=read_exact(36);header+=extra
                    compressed=struct.unpack_from('>i',extra,32)[0]
                    if compressed<=0:raise ValueError(f'Invalid compressed XTC frame {frames+1}.')
                    payload=(compressed+3)&~3
                if received+payload>size:break
                if out is None:out=part.open('wb')
                out.write(header)
                while payload:
                    n=min(payload,1024*1024);out.write(read_exact(n));payload-=n
                frames+=1;last_good=received;last_good_frames=frames
                # First frame immediately; later batches throttled to avoid repeated OVITO scans.
                if frames==1 or received==size or time.monotonic()-last>=max(interval,min(30,len(paths)*.25)):
                    flush()
            # Header bytes of an unfinished frame were read but never written.
            received=last_good
            if out is not None:flush()
            if not frames:raise ValueError('No complete XTC frame available yet. Try again after GROMACS writes a frame.')
            if received==offset:publish((tuple(paths),frames,received,size))
            if received<size:
                progress(f'XTC: {frames:,} complete frames · unfinished tail left for next update')
            else:
                progress(f'XTC: {frames:,} frames · snapshot downloaded in {time.monotonic()-start:.2f} s')
        return tuple(paths)
    except TransferCancelled:
        # Keep whole frames accumulated since the previous checkpoint. Discard
        # any bytes of the in-progress frame, preserving the exact resume offset.
        if out is not None:
            out.truncate(last_good-sum(p.stat().st_size for p in paths));out.close();out=None
            if part.stat().st_size:
                dest=directory/f'chunk_{len(paths):08d}.xtc';os.replace(part,dest);paths.append(dest)
        if paths:publish((tuple(paths),last_good_frames,last_good,size))
        raise
    finally:
        if out is not None:out.close()
        part.unlink(missing_ok=True)

def fetch_xtc_progressive(cfg,path,directory,expected_atoms,session,publish,progress,resume=None,identity_callback=None,cancel=None):
    if resume and resume[1].get('source')!=remote_url(cfg,path):raise ValueError('Resume URL differs from the checkpoint.')
    try:
        return stream_xtc(session.open(cfg,progress),path,directory,expected_atoms,publish,progress,resume=resume,identity_callback=identity_callback,cancel=cancel)
    except BaseException as exc:
        if isinstance(exc,(EOFError,ConnectionError,TimeoutError,paramiko.SSHException,TransferCancelled)):session.close()
        raise
