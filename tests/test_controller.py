import os,sys,unittest,tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app
from PySide6.QtWidgets import QApplication,QWidget
from PySide6.QtCore import Qt
D=Path(__file__).resolve().parents[1]/'examples'
class TestController(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.mock=patch('app.create_qwidget',lambda vp:SimpleNamespace(widget=QWidget()));self.mock.start()
        from PySide6.QtCore import QSettings
        self.settings_dir=tempfile.TemporaryDirectory(prefix='mdstudio_test_settings_')
        self.w=app.Studio(settings=QSettings(str(Path(self.settings_dir.name)/'settings.ini'),QSettings.Format.IniFormat))
        # Older visibility regression cases explicitly exercise render-only hiding.
        self.assertTrue(self.w.visible_analysis.isChecked())
        self.w.visible_analysis.setChecked(False)
    def tearDown(self):
        self.w.close();self.mock.stop();self.settings_dir.cleanup()
    def test_load_separately_and_preserve(self):
        w=self.w;w.inputs['gro'].setText(str(D/'demo.gro'));w.load_source('gro')
        w.inputs['top'].setText(str(D/'demo.top'));w.load_source('top')
        w.toggle_type(0,1);w.style_timer.stop();w.apply_style()
        self.assertEqual(w.pipe.compute(0).particles.count,9)
        w.params=lambda *args:{};w.combo.setCurrentText('Wrap periodic images');w.add_mod()
        w.inputs['xtc'].setText(str(D/'demo.xtc'));w.load_source('xtc')
        self.assertEqual(w.slider.maximum(),2);self.assertEqual(len(w.mods),1);self.assertEqual(len(w.hidden),1)
        self.assertIsNone(w.pipe.compute(2).particles.bonds);w.bonds.setChecked(True);w.apply_style();self.assertEqual(w.pipe.compute(2).particles.bonds.count,4)
        w.slider.setValue(2);w.set_all_visible(True);w.style_timer.stop();w.apply_style()
        self.assertNotIn('Hidden',w.pipe.compute(2).particles)
        w.clear_source('xtc');self.assertEqual(w.slider.maximum(),0);self.assertEqual(len(w.mods),1)
    def test_preview_and_render_dialog(self):
        w=self.w;w.example();w.bg=(.2,.4,.6);w.update_background()
        self.assertTrue(w.vp.preview_mode)
        w.render();self.assertTrue(w.render_dialog.isVisible());w.render_dialog.close()
    def test_switch_appearance_modes_keep_per_mode_styles(self):
        w=self.w;w.example()
        w.group_combo.setCurrentText(app.MOL_MODE)
        self.assertIn('SURF / E1',w.type_names.values())
        w.styles[1]=((1.,0.,0.),4.);w.apply_style()
        w.group_combo.setCurrentText(app.GRO_MODE)
        self.assertIn('E1',w.type_names.values())
        w.group_combo.setCurrentText(app.MOL_MODE)
        self.assertEqual(w.styles[1],((1.,0.,0.),4.))
        self.assertEqual(w.pipe.compute(0).particles['Radius'][0],4.)

    def test_color_dialog_transparency_and_style_profiles(self):
        import numpy as np
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QColorDialog
        w=self.w;w.example()
        w.group_combo.setCurrentText(app.FF_MODE)
        init=QColor.fromRgbF(.2,.4,.6,.4)
        with patch.object(QColorDialog,'getColor',return_value=init) as dialog:
            w.choose_color(1)
        args=dialog.call_args.args
        self.assertTrue(args[3]&QColorDialog.ColorDialogOption.ShowAlphaChannel)
        self.assertTrue(args[3]&QColorDialog.ColorDialogOption.DontUseNativeDialog)
        self.assertAlmostEqual(args[0].alphaF(),1.)
        self.assertAlmostEqual(w.styles[1][2],.6,places=4)
        w.radius_changed(1,4.3);w.apply_style()
        for frame in (0,2,1):
            w.slider.setValue(frame)
            data=w.display_pipe.compute().particles
            np.testing.assert_allclose(data['Transparency'],[.6,0,0,.6,0,0,0,0,0],atol=1e-4)
            self.assertAlmostEqual(data['Radius'][0],4.3,places=5)
        w.smooth.setChecked(True)
        np.testing.assert_allclose(w.display_pipe.compute().particles['Transparency'],[.6,0,0,.6,0,0,0,0,0],atol=1e-4)
        w.group_combo.setCurrentText(app.GRO_MODE)
        self.assertNotIn('Transparency',w.pipe.compute(1).particles)
        w.group_combo.setCurrentText(app.FF_MODE)
        self.assertAlmostEqual(w.styles[1][2],.6,places=4)
        # Cancelling preserves the style, reopening starts with the current opacity.
        with patch.object(QColorDialog,'getColor',return_value=QColor()) as dialog:
            w.choose_color(1)
        self.assertAlmostEqual(dialog.call_args.args[0].alphaF(),.4,places=4)
        self.assertAlmostEqual(w.styles[1][2],.6,places=4)
        # Reset opacity and ensure that no particles were deleted by transparency.
        with patch.object(QColorDialog,'getColor',return_value=QColor.fromRgbF(.2,.4,.6,1.)):
            w.choose_color(1)
        w.apply_style()
        np.testing.assert_array_equal(w.pipe.compute(1).particles['Transparency'],np.zeros(9))
        self.assertEqual(w.pipe.compute(1).particles.count,9)

    def test_default_molecule_color_and_filter(self):
        w=self.w;w.inputs['gro'].setText(str(D/'demo.gro'));w.load_source('gro')
        self.assertEqual(w.group_mode,app.GRO_RES_MODE)
        self.assertEqual(set(w.type_names.values()),{'SURF','WAT'})
        w.id_field.setText('2');w.apply_id_filter()
        self.assertEqual(int(sum(w.pipe.compute(0).particles['Hidden'][...])),6)
        w.inputs['top'].setText(str(D/'demo.top'));w.load_source('top')
        self.assertEqual(w.group_mode,app.TOP_MOL_MODE);self.assertEqual(w.molecule_spans,())
        w.id_field.setText('2');w.apply_id_filter();self.assertEqual(int(sum(w.pipe.compute(0).particles['Hidden'][...])),6)
        w.reset_id_filter();self.assertNotIn('Hidden',w.pipe.compute(0).particles)

    def test_cross_mode_visibility_and_mixed_group(self):
        import tempfile,numpy as np
        from topology import load_local
        w=self.w;w.inputs['gro'].setText(str(D/'demo.gro'));w.load_source('gro')
        w.toggle_type(1,1);w.apply_style()
        mask=np.array([0]*6+[1]*3)
        np.testing.assert_array_equal(w.pipe.compute(0).particles['Hidden'],mask)
        with tempfile.TemporaryDirectory() as d:
            d=Path(d)
            (d/'demo.top').write_text((D/'demo.top').read_text())
            (d/'beads.itp').write_text((D/'beads.itp').read_text().replace('1 W 1 WAT W','1 SC1 1 WAT W'))
            top=load_local(d/'demo.top');w.load(w.gro,D/'demo.xtc',top,preserve=True)
            w.group_combo.setCurrentText(app.FF_MODE)
            self.assertEqual(w.table.item(0,0).checkState(),Qt.CheckState.PartiallyChecked)
            np.testing.assert_array_equal(w.pipe.compute(2).particles['Hidden'],mask)
            w.group_combo.setCurrentText(app.MOL_MODE)
            w.toggle_type(1,1);w.apply_style()
            np.testing.assert_array_equal(w.pipe.compute(1).particles['Hidden'],[0,1,0,0,1,0,1,1,1])
            w.group_combo.setCurrentText(app.TOP_MOL_MODE)
            self.assertEqual(w.table.item(0,0).checkState(),Qt.CheckState.PartiallyChecked)
            w.toggle_type(0,1);w.apply_style()
            np.testing.assert_array_equal(w.pipe.compute(0).particles['Hidden'],mask)
            w.set_all_visible(True);w.apply_style()
            self.assertNotIn('Hidden',w.pipe.compute(0).particles)
            w.set_all_visible(False);w.apply_style()
            w.load(D/'demo.gro',None,None,preserve=False)
            self.assertNotIn('Hidden',w.pipe.compute(0).particles)

    def test_progressive_ui_preserves_style_and_frame(self):
        import tempfile,numpy as np
        w=self.w;w.example();w.toggle_type(1,1);w.apply_style()
        w.pending=('xtc',dict(host='cluster.invalid',user='u',port=22),'/demo.xtc')
        w.stream_temp=tempfile.TemporaryDirectory();w.stream_frames=0
        root=Path(w.stream_temp.name);data=(D/'demo.xtc').read_bytes()
        a=root/'a.xtc';b=root/'b.xtc';c=root/'c.xtc'
        a.write_bytes(data[:164]);b.write_bytes(data[164:328]);c.write_bytes(data[328:])
        w.remote_partial(((a,),1,164,len(data)))
        self.assertEqual(w.slider.maximum(),0)
        w.group_combo.setCurrentText(app.FF_MODE)
        w.remote_partial(((a,b),2,328,len(data)))
        self.assertEqual(w.slider.maximum(),1);w.slider.setValue(1)
        w.styles[1]=((1.,0.,0.),4.);w.apply_style()
        w.remote_partial(((a,b,c),3,492,len(data)))
        self.assertEqual(w.slider.maximum(),2);self.assertEqual(w.slider.value(),1)
        self.assertEqual(w.styles[1],((1.,0.,0.),4.))
        np.testing.assert_array_equal(w.pipe.compute(2).particles['Hidden'],[0]*6+[1]*3)
        w.attach_stream((a,b,c),complete=True)
        self.assertEqual(w.labels['xtc'].text(),'Loaded · 3 frames')

    def test_render_save_folder_and_alpha_toggle(self):
        from PySide6 import QtCore,QtGui,QtWidgets
        import tempfile
        w=self.w;w.example()
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/'pictures';folder.mkdir()
            w.settings=QtCore.QSettings(str(root/'settings.ini'),QtCore.QSettings.Format.IniFormat)
            w.render();dialog=w.render_dialog
            controls={b.text():b for b in dialog.findChildren(QtWidgets.QPushButton)}
            preview=controls['Render preview'];save=controls['Save PNG…']
            transparent=next(c for c in dialog.findChildren(QtWidgets.QCheckBox) if c.text()=='Transparent')
            def fake_render(directory,*args,**kwargs):
                im=QtGui.QImage(8,8,QtGui.QImage.Format.Format_RGBA8888);im.fill(QtGui.QColor(0,0,0,0));im.save(str(Path(directory)/"image.png"))
            with patch.object(app,'run_child',side_effect=fake_render):
                preview.click();self.assertTrue(save.isEnabled())
                with patch.object(QtWidgets.QFileDialog,'getSaveFileName',return_value=(str(folder/'render_001.png'),'PNG')):
                    save.click()
                self.assertFalse(QtGui.QImage(str(folder/'render_001.png')).hasAlphaChannel())
                self.assertEqual(w.settings.value('render/last_directory'),str(folder))
                transparent.setChecked(True);self.assertFalse(save.isEnabled())
                preview.click()
                with patch.object(QtWidgets.QFileDialog,'getSaveFileName',return_value=(str(folder/'render_002.png'),'PNG')) as choose:
                    save.click();self.assertEqual(choose.call_args.args[2],str(folder/'render_002.png'))
                self.assertTrue(QtGui.QImage(str(folder/'render_002.png')).hasAlphaChannel())
                transparent.setChecked(False);self.assertFalse(save.isEnabled())
            dialog.close()

    def test_frame_seek_publishes_only_complete_snapshot(self):
        import numpy as np
        w=self.w;w.example()
        self.assertFalse(w.bonds.isChecked());self.assertFalse(w.slider.hasTracking())
        source=w.display_pipe
        self.assertNotIn(w.pipe,app.ovito.scene.pipelines)
        self.assertEqual(list(app.ovito.scene.pipelines),[source])
        for frame in (2,1,0,2):
            w.slider.setValue(frame)
            self.assertEqual(w.frame_number.value(),frame)
            self.assertEqual(w.displayed_frame,frame)
            self.assertIs(w.display_pipe,source)
            np.testing.assert_allclose(source.compute().particles.positions,w.pipe.compute(frame).particles.positions)
        # Failure cannot publish an incomplete frame or change the last snapshot.
        with patch.object(type(w.pipe),'compute',side_effect=RuntimeError('frame failed')):
            with self.assertRaisesRegex(RuntimeError,'frame failed'):w.frame(1)
        self.assertEqual(w.slider.value(),2);self.assertEqual(w.displayed_frame,2)
        w.bonds.setChecked(True);w.apply_style()
        self.assertEqual(w.pipe.compute(2).particles.bonds.count,4)
        w.bonds.setChecked(False);w.apply_style()
        self.assertIsNone(w.pipe.compute(2).particles.bonds)

    def test_visible_analysis_and_expression_and_smoothing_snapshot(self):
        import numpy as np
        from engine import PARTICLE_INDEX
        w=self.w;w.visible_analysis.setChecked(True);w.example()
        w.toggle_type(1,1);w.apply_style()
        for n in (0,1,2):
            w.slider.setValue(n)
            data=w.pipe.compute(n)
            self.assertEqual(data.particles.count,6)
            np.testing.assert_array_equal(data.particles['Selection'],[1]*6)
            np.testing.assert_array_equal(data.particles[PARTICLE_INDEX],np.arange(6))
            self.assertNotIn('Selection',w.display_pipe.compute().particles)
        w.params=lambda *args:{'expression':'ParticleType == 1'}
        w.combo.setCurrentText('Select by expression');w.add_mod()
        data=w.pipe.compute(2)
        np.testing.assert_array_equal(data.particles['Selection'],[1,0,0,1,0,0])
        self.assertIn('Selection',w.display_pipe.compute().particles)
        w.smooth.setChecked(True)
        for n in (1,2,0):
            w.slider.setValue(n)
            self.assertEqual(list(app.ovito.scene.pipelines),[w.display_pipe])
            np.testing.assert_allclose(w.display_pipe.compute().particles.positions,w.pipe.compute(n).particles.positions)
            self.assertEqual(w.display_pipe.compute().particles.count,6)
        w.group_combo.setCurrentText(app.FF_MODE)
        self.assertEqual(w.pipe.compute(1).particles.count,6)
        w.id_field.setText('2');w.apply_id_filter()
        np.testing.assert_array_equal(w.pipe.compute(1).particles[PARTICLE_INDEX],[3,4,5])
        w.id_field.setText('3');w.apply_id_filter()
        self.assertTrue(w.scene_hidden);self.assertIsNone(w.display_pipe)
        self.assertTrue(w.render_config('Tachyon',(32,32),False)['blank_scene'])
        w.reset_id_filter()
        self.assertFalse(w.scene_hidden)
        w.visible_analysis.setChecked(False);w.apply_style()
        self.assertEqual(w.pipe.compute(1).particles.count,9)
        w.visible_analysis.setChecked(True);w.set_all_visible(True)
        self.assertEqual(w.pipe.compute(1).particles.count,9)

    def test_render_defers_partial_final_and_finish(self):
        import tempfile
        from PySide6 import QtCore,QtGui
        w=self.w;w.example();w.render();w.live_updates.setChecked(True)
        temp=tempfile.TemporaryDirectory();w.stream_temp=temp;w.stream_frames=0
        w.pending=('xtc',dict(host='cluster.invalid',user='u',port=22),'/demo.xtc')
        w.worker=QtCore.QObject();w.partial_timer=QtCore.QTimer(w);w.pending_partial=None
        root=Path(temp.name);raw=(D/'demo.xtc').read_bytes()
        a=root/'a.xtc';b=root/'b.xtc';a.write_bytes(raw[:164]);b.write_bytes(raw[164:])
        w.remote_partial(((a,),1,164,492))
        old=w.pipe
        def fake_child(directory,*args,**kwargs):
            self.assertTrue(w.render_busy)
            w.queue_partial(((a,b),3,492,492));w.flush_partial()
            w.remote_result(((a,b),None));w.remote_finished()
            self.assertIs(w.pipe,old);self.assertEqual(w.slider.maximum(),0)
            self.assertIsNotNone(w.worker)
            im=QtGui.QImage(8,8,QtGui.QImage.Format.Format_RGB32);im.fill(QtGui.QColor('white'));im.save(str(Path(directory)/'image.png'))
        with patch.object(app,'run_child',side_effect=fake_child):
            img=w.run_render(w.render_dialog,w.render_config('Tachyon',(8,8),False))
            self.assertFalse(img.isNull())
        self.assertIsNone(w.worker);self.assertFalse(w.render_busy);self.assertEqual(w.slider.maximum(),2)
        self.assertEqual(w.labels['xtc'].text(),'Loaded · 3 frames')
        w.render_dialog.close()

    def test_nested_qt_events_during_xtc_load_cannot_reenter_scene(self):
        import tempfile
        from PySide6 import QtCore,QtWidgets
        w=self.w;w.example();w.render();w.live_updates.setChecked(True)
        controls={b.text():b for b in w.render_dialog.findChildren(QtWidgets.QPushButton)}
        temp=tempfile.TemporaryDirectory();w.stream_temp=temp;w.stream_frames=0
        w.pending=('xtc',dict(host='cluster.invalid',user='u',port=22),'/demo.xtc')
        w.worker=QtCore.QObject();w.partial_timer=QtCore.QTimer(w);w.pending_partial=None
        root=Path(temp.name);raw=(D/'demo.xtc').read_bytes()
        a=root/'a.xtc';b=root/'b.xtc';a.write_bytes(raw[:164]);b.write_bytes(raw[164:])
        original=app.build_pipeline;old_pipe=w.pipe
        nested=[];callback_errors=[]
        def nested_checks():
            nested.append(True)
            self.assertTrue(w.scene_busy)
            self.assertFalse(w.centralWidget().isEnabled())
            self.assertFalse(controls['Render preview'].isEnabled())
            # Force the same nested callbacks seen in the Windows crash stack.
            w.guard(w.apply_style)()
            self.assertTrue(w.style_pending)
            with self.assertRaisesRegex(RuntimeError,'scene update'):
                w.render_config('Tachyon',(64,64),False)
            w.queue_partial(((a,b),3,492,492));w.flush_partial()
            w.remote_result(((a,b),None));w.remote_finished()
            self.assertIs(w.pipe,old_pipe)
            self.assertEqual(len(w.deferred_remote),2)
        def simulate_nested_events():
            try:nested_checks()
            except BaseException as exc:callback_errors.append(exc)
        def build(*args,**kwargs):
            QtCore.QTimer.singleShot(0,simulate_nested_events)
            QApplication.processEvents()
            return original(*args,**kwargs)
        with patch('app.build_pipeline',side_effect=build),patch.object(w,'run_render',side_effect=AssertionError('nested render')):
            w.remote_partial(((a,),1,164,492))
        self.assertEqual(callback_errors,[]);self.assertEqual(nested,[True]);self.assertFalse(w.scene_busy)
        self.assertEqual(w.slider.maximum(),0)
        self.assertTrue(w.centralWidget().isEnabled());self.assertTrue(controls['Render preview'].isEnabled())
        QApplication.processEvents()
        self.assertIsNone(w.worker);self.assertEqual(w.slider.maximum(),2)
        self.assertEqual(w.labels['xtc'].text(),'Loaded · 3 frames')
        w.render_dialog.close()

    def test_scene_lock_released_after_import_error(self):
        w=self.w;w.example();p=w.pipe
        with patch('app.build_pipeline',side_effect=RuntimeError('test failure')):
            with self.assertRaisesRegex(RuntimeError,'test failure'):w.load(w.gro,w.xtc,w.top,preserve=True)
        self.assertFalse(w.scene_busy);self.assertTrue(w.centralWidget().isEnabled());self.assertIs(w.pipe,p)

    def test_recent_paths_playback_and_smoothing(self):
        import tempfile,numpy as np
        from PySide6 import QtCore
        from ovito.modifiers import SmoothTrajectoryModifier
        w=self.w
        with tempfile.TemporaryDirectory() as d:
            w.settings=QtCore.QSettings(str(Path(d)/'settings.ini'),QtCore.QSettings.Format.IniFormat)
            w.inputs['gro'].setText(str(D/'demo.gro'));w.load_source('gro')
            w.inputs['top'].setText(str(D/'demo.top'));w.load_source('top')
            w.inputs['xtc'].setText(str(D/'demo.xtc'));w.load_source('xtc')
            self.assertEqual(w.last_path('gro'),str((D/'demo.gro').resolve()))
            self.assertEqual(w.last_path('top'),str((D/'demo.top').resolve()))
            w.inputs['xtc'].clear();w.open_last('xtc');self.assertEqual(w.slider.maximum(),2)
            w.play_stride.setValue(2);w.play_fps.setValue(20);self.assertEqual(w.timer.interval(),50)
            w.slider.setValue(0);w.advance();self.assertEqual(w.slider.value(),2)
            w.advance();self.assertEqual(w.slider.value(),0)
            raw=np.array(w.pipe.compute(0).particles.positions,copy=True)
            w.smooth_count.setValue(3);w.smooth.setChecked(True)
            stage=next(m for m in w.pipe.modifiers if isinstance(m,SmoothTrajectoryModifier))
            self.assertTrue(stage.enabled);self.assertEqual(stage.window_size,3);self.assertTrue(stage.minimum_image_convention)
            smooth=np.array(w.pipe.compute(0).particles.positions,copy=True)
            self.assertFalse(np.array_equal(smooth,raw))
            self.assertEqual(w.render_config('Tachyon',(64,64),False)['smooth_window'],3)
            w.smooth.setChecked(False);self.assertFalse(stage.enabled)
            np.testing.assert_allclose(w.pipe.compute(0).particles.positions,raw)

    def test_resume_reuses_same_cache_without_deleting(self):
        from recovery import RecoveryCache,write_manifest,read_manifest
        import tempfile
        from PySide6 import QtCore,QtWidgets
        w=self.w;w.example()
        cache=RecoveryCache();root=Path(cache.name);raw=(D/'demo.xtc').read_bytes()
        a=root/'chunk_00000000.xtc';b=root/'chunk_00000001.xtc'
        a.write_bytes(raw[:164])
        source='sftp://u@cluster.invalid/demo.xtc'
        write_manifest(root,source,9,(a,),1,len(raw),complete=False,remote_mtime=123)
        w.attach_recovered(cache,(a,),read_manifest(root,9)[2])
        reopened,paths,data=read_manifest(root,9)
        w.attach_recovered(reopened,paths,data)
        w.stream_temp=reopened;w.pending=('xtc',dict(host='cluster.invalid',user='u',port=22),'/demo.xtc')
        b.write_bytes(raw[164:])
        w.attach_stream((a,b),3,complete=True)
        self.assertTrue(a.exists());self.assertTrue(b.exists());self.assertEqual(w.slider.maximum(),2)
    def test_background_download_keeps_scene_until_explicit_update(self):
        import tempfile,numpy as np
        from PySide6 import QtCore
        w=self.w;w.example()
        w.pending=('xtc',dict(host='cluster.invalid',user='u',port=22),'/demo.xtc')
        w.stream_temp=tempfile.TemporaryDirectory();w.stream_frames=0
        w.worker=QtCore.QObject();w.partial_timer=QtCore.QTimer(w);w.pending_partial=None
        raw=(D/'demo.xtc').read_bytes();root=Path(w.stream_temp.name)
        a=root/'a.xtc';b=root/'b.xtc';c=root/'c.xtc'
        a.write_bytes(raw[:164]);b.write_bytes(raw[164:328]);c.write_bytes(raw[328:])
        w.queue_partial(((a,),1,164,len(raw)));w.flush_partial()
        old=w.pipe
        camera=np.array(w.vp.camera_tm,copy=True)
        with patch('app.build_pipeline',side_effect=AssertionError('unexpected reindex')):
            w.queue_partial(((a,b),2,328,len(raw)));w.flush_partial()
            w.queue_partial(((a,b,c),3,len(raw),len(raw)))
            w.remote_result(((a,b,c),None));w.remote_finished()
            self.assertIs(w.pipe,old)
            self.assertEqual(w.slider.maximum(),0)
            self.assertTrue(w.centralWidget().isEnabled())
            self.assertTrue(w.update_frames_button.isEnabled())
            self.assertIn('3 downloaded',w.downloaded_label.text())
            self.assertIsNone(w.worker)
        w.update_frames()
        self.assertEqual(w.slider.maximum(),2)
        self.assertEqual(w.slider.value(),0)
        np.testing.assert_allclose(w.vp.camera_tm,camera)
        self.assertFalse(w.update_frames_button.isEnabled())
        self.assertTrue(a.exists())
        self.assertEqual(w.labels['xtc'].text(),'Loaded · 3 frames')

    def test_hide_all_detaches_and_skips_render(self):
        import numpy as np
        w=self.w;w.example();w.bonds.setChecked(True);w.apply_style()
        p=w.pipe
        self.assertIn(w.display_pipe,app.ovito.scene.pipelines)
        with patch.object(type(p),'compute',side_effect=AssertionError('hidden scene evaluated')):
            w.set_all_visible(False)
            self.assertTrue(w.scene_hidden)
            self.assertNotIn(p,app.ovito.scene.pipelines)
            w.slider.setValue(2)
            w.apply_style()
            self.assertEqual(w.slider.value(),2)
            config=w.render_config('Tachyon',(64,64),False)
            self.assertTrue(config['blank_scene'])
            with patch.object(app,'run_child',side_effect=AssertionError('blank scene renderer started')):
                image=w.run_render(w,config)
                self.assertEqual(image.pixelColor(0,0).name(),'#ffffff')
                config['alpha']=True
                image=w.run_render(w,config)
                self.assertEqual(image.pixelColor(0,0).alpha(),0)
        self.assertEqual(p.compute(2).particles.count,9)
        w.set_all_visible(True)
        self.assertFalse(w.scene_hidden)
        self.assertIn(w.display_pipe,app.ovito.scene.pipelines)
        self.assertEqual(w.displayed_frame,2)
        self.assertNotIn('Hidden',p.compute(2).particles)
        self.assertTrue(p.compute(2).particles.bonds.vis.enabled)
        self.assertFalse(w.render_config('Tachyon',(64,64),False)['blank_scene'])

    def test_hide_all_pauses_live_indexing(self):
        import tempfile
        from PySide6 import QtCore
        w=self.w;w.example();w.live_updates.setChecked(True)
        w.pending=('xtc',dict(host='cluster.invalid',user='u',port=22),'/demo.xtc')
        w.stream_temp=tempfile.TemporaryDirectory();w.stream_frames=0
        w.partial_timer=QtCore.QTimer(w);w.pending_partial=None
        raw=(D/'demo.xtc').read_bytes();root=Path(w.stream_temp.name)
        a=root/'a.xtc';b=root/'b.xtc'
        a.write_bytes(raw[:164]);b.write_bytes(raw[164:])
        w.queue_partial(((a,),1,164,len(raw)));w.flush_partial()
        w.set_all_visible(False);old=w.pipe
        with patch('app.build_pipeline',side_effect=AssertionError('hidden scene indexed automatically')):
            w.queue_partial(((a,b),3,len(raw),len(raw)))
            w.remote_result(((a,b),None))
            self.assertIs(w.pipe,old);self.assertNotIn(old,app.ovito.scene.pipelines)
        w.update_frames();self.assertEqual(w.slider.maximum(),2);self.assertTrue(w.scene_hidden)
        self.assertNotIn(w.pipe,app.ovito.scene.pipelines)
        w.set_all_visible(True);self.assertIn(w.display_pipe,app.ovito.scene.pipelines)

    def test_real_worker_routes_xtc_from_wrong_slot_and_enables_button_during_transfer(self):
        import io,threading,time,tempfile
        from PySide6 import QtCore
        w=self.w
        w.load(D/'demo.gro',None,None)
        raw=(D/'demo.xtc').read_bytes()
        release=threading.Event()
        class Reader(io.BytesIO):
            def read(self,n=-1):
                if self.tell()>=164 and not release.wait(5):
                    raise RuntimeError('test transfer timed out')
                return super().read(n)
        class Remote:
            def stat(self,path):return SimpleNamespace(st_size=len(raw),st_mtime=123)
            def open(self,path,mode):return Reader(raw)
        class Session:
            def open(self,cfg,progress):return Remote()
            def close(self):pass
        def until(pred):
            deadline=time.monotonic()+5
            while not pred() and time.monotonic()<deadline:
                QApplication.processEvents();time.sleep(.005)
            self.assertTrue(pred())
        with tempfile.TemporaryDirectory() as directory:
            w.settings=QtCore.QSettings(str(Path(directory)/'settings.ini'),QtCore.QSettings.Format.IniFormat)
            w.sftp_session=Session()
            w.inputs['itp'].setText('sftp://u@cluster.invalid/run/md.XTC')
            try:
                w.load_source('itp')
                self.assertEqual(w.pending[0],'xtc')
                self.assertIsNotNone(w.stream_temp)
                self.assertEqual(w.worker.kind,'xtc')
                self.assertEqual(w.inputs['itp'].text(),'')
                until(lambda:w.update_frames_button.isEnabled())
                self.assertIn('1 downloaded',w.downloaded_label.text())
                self.assertTrue(w.worker.isRunning())
                # Click the real button before the automatic 200 ms update timer fires.
                w.update_frames_button.click()
                self.assertEqual(w.pipe.num_frames,1)
                self.assertIsInstance(w.xtc,tuple)
                self.assertFalse(w.update_frames_button.isEnabled())
            finally:
                release.set()
                until(lambda:w.worker is None)
            self.assertTrue(w.update_frames_button.isEnabled())
            self.assertIn('3 downloaded',w.downloaded_label.text())
            w.update_frames_button.click()
            self.assertEqual(w.slider.maximum(),2)
            self.assertEqual(w.labels['xtc'].text(),'Loaded · 3 frames')

    def test_failed_first_auto_import_keeps_manual_retry_available(self):
        import tempfile
        from PySide6 import QtCore
        w=self.w;w.load(D/'demo.gro',None,None)
        w.pending=('xtc',dict(host='cluster.invalid',user='u',port=22),'/md.xtc')
        w.stream_temp=tempfile.TemporaryDirectory();w.stream_frames=0
        w.partial_timer=QtCore.QTimer(w);w.pending_partial=None
        raw=(D/'demo.xtc').read_bytes();root=Path(w.stream_temp.name)
        a=root/'a.xtc';b=root/'b.xtc';a.write_bytes(raw[:164]);b.write_bytes(raw[164:])
        w.queue_partial(((a,),1,164,len(raw)))
        self.assertTrue(w.update_frames_button.isEnabled())
        with patch.object(w,'attach_stream',side_effect=RuntimeError('First preview failed')):
            w.flush_partial()
        self.assertTrue(w.update_frames_button.isEnabled())
        self.assertIn('retry available',w.downloaded_label.text())
        self.assertIn('First preview failed',w.update_frames_button.toolTip())
        w.queue_partial(((a,b),3,len(raw),len(raw)))
        self.assertTrue(w.update_frames_button.isEnabled())
        w.update_frames_button.click()
        self.assertEqual(w.slider.maximum(),2)
        self.assertIsNone(w.stream_error)
        self.assertFalse(w.update_frames_button.isEnabled())

    def test_no_preliminary_updates_after_smoothing_or_reload(self):
        w=self.w;w.example()
        self.assertFalse(w.pipe.preliminary_updates)
        w.toggle_type(1,1);w.apply_style();w.smooth.setChecked(True)
        for n in range(w.pipe.num_frames):
            data=w.pipe.compute(n)
            self.assertTrue((data.particles['Hidden'][...]!=0).any())
            self.assertFalse(w.pipe.preliminary_updates)
        w.load(w.gro,w.xtc,w.top,preserve=True)
        self.assertFalse(w.pipe.preliminary_updates)
        self.assertEqual(len(app.ovito.scene.pipelines),1)

    def test_cancel_candidate_modifier_retains_scene(self):
        w=self.w;w.example();before=list(w.pipe.modifiers)
        w.params=lambda *args:{};w.combo.setCurrentText('Wrap periodic images')
        with patch.object(app,'run_child',side_effect=app.ExportCancelled()):
            w.add_mod()
        self.assertEqual(w.mods,[])
        self.assertEqual(list(w.pipe.modifiers),before)
        self.assertFalse(w.operations_busy)
        self.assertIn('cancelled',w.statusBar().currentMessage())

    def test_completed_cache_offers_resume(self):
        from recovery import RecoveryCache,write_manifest
        from PySide6 import QtWidgets,QtCore
        import tempfile
        w=self.w;w.example();cache=RecoveryCache();root=Path(cache.name)
        raw=(D/'demo.xtc').read_bytes();a=root/'chunk_00000000.xtc';a.write_bytes(raw)
        source='sftp://u@cluster.invalid/demo.xtc'
        write_manifest(root,source,9,(a,),3,len(raw),True,123)
        try:
            with tempfile.TemporaryDirectory() as d:
                w.settings=QtCore.QSettings(str(Path(d)/'settings.ini'),QtCore.QSettings.Format.IniFormat)
                w.settings.setValue('recovery/xtc_directory',cache.name)
                with patch.object(QtWidgets.QMessageBox,'question',return_value=QtWidgets.QMessageBox.StandardButton.Yes),patch.object(w,'start_remote') as start:
                    self.assertTrue(w.offer_resume(dict(host='cluster.invalid',user='u',port=22),'/demo.xtc'))
                    self.assertTrue(start.call_args.args[3][2]['complete'])
        finally:cache.cleanup()

    def test_stop_download_button_cancels_real_worker_and_preserves_checkpoint(self):
        import io,threading,time,tempfile
        from PySide6 import QtCore
        from recovery import read_manifest
        w=self.w;w.load(D/'demo.gro',None,None)
        raw=(D/'demo.xtc').read_bytes();release=threading.Event()
        class Reader(io.BytesIO):
            def read(self,n=-1):
                if self.tell()>=164:release.wait(5)
                return super().read(n)
        class Remote:
            def stat(self,path):return SimpleNamespace(st_size=len(raw),st_mtime=123)
            def open(self,path,mode):return Reader(raw)
        class Session:
            def open(self,cfg,progress):return Remote()
            def close(self):pass
        def until(pred):
            end=time.monotonic()+5
            while not pred() and time.monotonic()<end:
                QApplication.processEvents();time.sleep(.005)
            self.assertTrue(pred())
        with tempfile.TemporaryDirectory() as d:
            w.settings=QtCore.QSettings(str(Path(d)/'settings.ini'),QtCore.QSettings.Format.IniFormat)
            w.sftp_session=Session()
            try:
                w.start_remote('xtc',dict(host='cluster.invalid',user='u',port=22),'/demo.xtc')
                cache=w.stream_temp
                until(lambda:w.update_frames_button.isEnabled())
                self.assertTrue(w.stop_transfer_button.isEnabled())
                w.stop_transfer_button.click();release.set()
                until(lambda:w.worker is None)
                _,paths,data=read_manifest(cache.name,9)
                self.assertGreaterEqual(data['frames'],1)
                self.assertLess(data['frames'],3)
                self.assertEqual(b''.join(p.read_bytes() for p in paths),raw[:data['received']])
                self.assertFalse(w.stop_transfer_button.isEnabled())
                self.assertIn('stopped',w.statusBar().currentMessage())
            finally:
                release.set()
                if w.worker is not None:until(lambda:w.worker is None)
                cache.cleanup()
