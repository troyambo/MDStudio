import os,sys,tempfile,unittest
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from render_job import write_job,build_job,run_child
from render_export import ExportCancelled
from engine import TOP_MOL_MODE,display_groups,default_styles
from topology import load_local,gro_names
D=Path(__file__).resolve().parents[1]/'examples'

class TestIsolatedRender(unittest.TestCase):
    def test_reconstruct_snapshot(self):
        top=load_local(D/'demo.top');group=display_groups(gro_names(D/'demo.gro'),top)[TOP_MOL_MODE]
        config=dict(kind='image',gro=str(D/'demo.gro'),xtc=str(D/'demo.xtc'),frame=2,renderer='Tachyon',size=[64,64],alpha=False,
            background=[1,1,1],camera=dict(type='Perspective',tm=[[1,0,0,0],[0,1,0,0],[0,0,1,100]],fov=.6),
            group_mode=TOP_MOL_MODE,styles=default_styles(group),modifiers=[dict(name='Wrap periodic images',params={},enabled=True)],
            style=dict(bond_width=.9,show_bonds=True,show_cell=True,modifier_colors=False,molecule_spans=[],color_by_molecule=False,bond_limit=7,show_periodic=False))
        with tempfile.TemporaryDirectory() as d:
            mask=np.array([False]*6+[True]*3)
            write_job(d,config,top,mask)
            data,p,vp=build_job(d)
            self.assertEqual(p.num_frames,3);self.assertEqual(data['frame'],2)
            np.testing.assert_allclose(vp.camera_tm,config['camera']['tm'])
            self.assertAlmostEqual(vp.fov,.6)
            frame=p.compute(2)
            np.testing.assert_array_equal(frame.particles['Hidden'],mask)
            self.assertEqual(frame.particles.bonds.count,4)
            raw=np.array(p.compute(0).particles.positions,copy=True)
            config['smooth_window']=3
            write_job(d,config,top,mask)
            _,smooth,_=build_job(d)
            from ovito.modifiers import SmoothTrajectoryModifier
            stage=next(m for m in smooth.modifiers if isinstance(m,SmoothTrajectoryModifier))
            self.assertTrue(stage.enabled)
            self.assertEqual(stage.window_size,3)
            self.assertTrue(stage.minimum_image_convention)
            self.assertFalse(np.allclose(raw,smooth.compute(0).particles.positions))
            config['visible_analysis']=True
            config['modifiers']=[dict(name='Select by expression',params={'expression':'ParticleType == 1'},enabled=True)]
            write_job(d,config,top,mask)
            _,scoped,_=build_job(d)
            particles=scoped.compute(2).particles
            self.assertEqual(particles.count,6)
            np.testing.assert_array_equal(particles['Selection'],[1,0,0,1,0,0])
            # The exact GUI transparency survives JSON serialization for both
            # single images and animation frames, independent of background alpha.
            config['styles'][1]=((.3,.8,.4),2.3,.65)
            for alpha in (False,True):
                config['alpha']=alpha
                write_job(d,config,top,mask)
                _,scoped,_=build_job(d)
                for n in (0,2):
                    np.testing.assert_allclose(scoped.compute(n).particles['Transparency'],[.65]*6,atol=1e-6)


    def test_child_failure_and_cancel(self):
        with tempfile.TemporaryDirectory() as d:
            log=Path(d)/'diagnostic.log'
            with self.assertRaisesRegex(RuntimeError,'exited with code 42'):
                run_child(d,command=[sys.executable,'-c','import os; print("native failure",flush=True); os._exit(42)'],log_path=log)
            self.assertIn('native failure',log.read_text())
            self.assertIn('Exit: 42',log.read_text())
            with self.assertRaises(ExportCancelled):
                run_child(d,progress=lambda _:False,command=[sys.executable,'-c','import time;time.sleep(30)'])
