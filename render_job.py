"""Render in a disposable child process: a native renderer crash cannot kill the UI."""
import json
import sys
import subprocess
import tempfile
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parent

def write_job(directory,config,topology,mask):
    import numpy as np
    directory=Path(directory)
    data={'mask':np.asarray(mask,dtype=bool)}
    if topology is not None:
        for name in ('names','types','molecule_ids','pairs','qualified_names','molecule_types'):
            data[name]=np.asarray(getattr(topology,name))
    np.savez(directory/'arrays.npz',**data)
    config=dict(config,has_topology=topology is not None)
    (directory/'job.json').write_text(json.dumps(config),encoding='utf-8')

def build_job(directory):
    import numpy as np
    from topology import Topology,gro_names
    from engine import build_pipeline,display_groups,style_function,make_modifier,analysis_scope
    from ovito.vis import Viewport
    directory=Path(directory)
    config=json.loads((directory/'job.json').read_text(encoding='utf-8'))
    with np.load(directory/'arrays.npz',allow_pickle=False) as arrays:
        top=Topology(arrays['names'].tolist(),arrays['types'].tolist(),arrays['molecule_ids'],arrays['pairs'],arrays['qualified_names'].tolist(),arrays['molecule_types'].tolist()) if config['has_topology'] else None
        mask=arrays['mask']
    labels=gro_names(config['gro']);groups=display_groups(labels,top)
    opts=config['style'];styles={int(k):(tuple(v[0]),*v[1:]) for k,v in config['styles'].items()}
    pipe=build_pipeline(config['gro'],config['xtc'],top,labels,groups,topology_bonds=opts['show_bonds'],smooth_window=config.get('smooth_window'))
    pipe.modifiers.append(analysis_scope(mask,opts.get('molecule_spans',()),config.get('visible_analysis',False)))
    for entry in config['modifiers']:
        obj=make_modifier(entry['name'],entry['params']);obj.enabled=entry['enabled'];pipe.modifiers.append(obj)
    pipe.modifiers.append(style_function(styles,display_property=groups[config['group_mode']]['property'],particle_hidden=mask,**opts))
    vp=Viewport(type=getattr(Viewport.Type,config['camera']['type']))
    vp.camera_tm=np.asarray(config['camera']['tm'],dtype=float)
    vp.fov=config['camera']['fov']
    return config,pipe,vp

def child(directory):
    import faulthandler
    faulthandler.enable(all_threads=True)
    from engine import renderer
    from render_export import with_background,export_animation,blank_image
    directory=Path(directory)
    config=json.loads((directory/'job.json').read_text(encoding='utf-8'))
    if config['kind']=='validate':
        config,pipe,_=build_job(directory)
        pipe.compute(config['frame'])
        print('Modifier calculation completed',flush=True)
        return
    size=tuple(config['size']);bg=tuple(config['background'])
    if config.get('blank_scene'):
        print('All hidden: encoding blank frames without OVITO rendering',flush=True)
        empty=blank_image(size,bg,config['alpha'])
        def get_frame(frame):return empty
    else:
        print('Loading frozen render inputs',flush=True)
        config,pipe,vp=build_job(directory)
        pipe.add_to_scene()
        print('Rendering',config['renderer'],size,flush=True)
        obj=renderer(config['renderer'])
        def get_frame(frame):
            return vp.render_image(size=size,frame=frame,background=bg,alpha=config['alpha'],renderer=obj)
    if config['kind']=='image':
        img=with_background(get_frame(config['frame']),bg,config['alpha'])
        if not img.save(str(directory/'image.png'),'PNG'):raise RuntimeError('Could not write render PNG.')
    else:
        frames=range(*config['frames'])
        def report(done,total):
            (directory/'progress.txt').write_text(f'{done:,} / {total:,} frames',encoding='utf-8')
            return not (directory/'cancel').exists()
        export_animation(directory/('animation.'+config['extension']),frames,size,config['fps'],get_frame,bg,report)
    print('Render completed',flush=True)

def run_child(directory,progress=lambda message:True,command=None,log_path=None):
    """Poll without blocking the Qt event loop; reap a failed or cancelled process."""
    from render_export import ExportCancelled
    directory=Path(directory);log=directory/'child.log'
    executable=Path(sys.executable)
    if sys.platform=='win32' and executable.name.lower()=='pythonw.exe':
        executable=executable.with_name('python.exe')
    cmd=command or [str(executable),str(ROOT/'render_job.py'),str(directory)]
    process=None
    try:
        with log.open('wb') as output:
            process=subprocess.Popen(cmd,stdout=output,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            while process.poll() is None:
                detail='Rendering in a separate process…'
                try:
                    if (directory/'progress.txt').exists():detail=(directory/'progress.txt').read_text(encoding='utf-8')
                except OSError:pass
                if not progress(detail):
                    (directory/'cancel').touch()
                    # Let animation encoder clean up at a frame boundary, then force stop.
                    try:process.wait(timeout=2)
                    except subprocess.TimeoutExpired:process.kill();process.wait()
                    raise ExportCancelled()
                time.sleep(.05)
        if process.returncode:
            tail=log.read_text(encoding='utf-8',errors='replace')[-1500:].strip()
            raise RuntimeError(f'Render process exited with code {process.returncode}. Main window remains open.\n{tail}')
    finally:
        if process is not None and process.poll() is None:process.kill();process.wait()
        if log_path is not None and log.exists():
            try:
                with Path(log_path).open('ab') as out:
                    out.write(f'\nRender job {time.strftime("%Y-%m-%d %H:%M:%S")}\n'.encode())
                    out.write(log.read_bytes())
                    out.write(f'\nExit: {process.returncode if process else "not started"}\n'.encode())
            except OSError:pass

if __name__=='__main__':
    try:child(sys.argv[1])
    except Exception:
        import traceback
        traceback.print_exc();sys.exit(1)
