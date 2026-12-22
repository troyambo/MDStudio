"""Run on target Windows PC: python diagnose.py [--render] [--gui]."""
import argparse, sys, traceback
from pathlib import Path
import ovito, PySide6
from engine import build_pipeline, renderer, renderers
from topology import load_local
from ovito.vis import Viewport
def main():
    a=argparse.ArgumentParser();a.add_argument('--render',action='store_true');a.add_argument('--gui',action='store_true');args=a.parse_args()
    print('Python:',sys.version,'\nOVITO:',ovito.version_string,'\nPySide6:',PySide6.__version__)
    base=Path(__file__).resolve().parent/'examples'
    p=build_pipeline(base/'demo.gro',base/'demo.xtc',load_local(base/'demo.top'))
    print('Frames:',p.num_frames,'Bonds:',p.compute(2).particles.bonds.count)
    for name,cls in renderers().items():
        try:print(name, 'class OK',renderer(name))
        except Exception as e:print(name,'ERROR',e)
    if args.render:
        # Isolate each renderer (a native GPU driver failure should not kill the GUI).
        import subprocess
        for name in renderers():
            result=subprocess.run([sys.executable,str(Path(__file__).resolve()),'--one',name])
            print(name,'exit code',result.returncode,flush=True)
    if args.gui:
        from app import main as launch
        return launch()
    return 0
if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--one':
        try:
            base=Path(__file__).resolve().parent/'examples'
            p=build_pipeline(base/'demo.gro',base/'demo.xtc',load_local(base/'demo.top'));p.add_to_scene()
            vp=Viewport(type=Viewport.Type.Perspective,camera_dir=(2,1,-1));vp.zoom_all()
            path=Path(__file__).resolve().parent/'diagnostic_output';path.mkdir(exist_ok=True)
            vp.render_image(filename=str(path/(sys.argv[2]+'.png')),size=(640,480),frame=1,renderer=renderer(sys.argv[2]))
            print('Rendered',sys.argv[2],flush=True)
        except Exception:traceback.print_exc();sys.exit(1)
    else:sys.exit(main())
