"""MDStudio: a standalone GROMACS-oriented interface using OVITO's public API."""
import sys, json, traceback, time, tempfile, faulthandler
import numpy as np
from pathlib import Path
from functools import partial, wraps
from contextlib import contextmanager
import ovito
from ovito.vis import Viewport
from ovito.modifiers import SmoothTrajectoryModifier
from ovito.gui import create_qwidget
from ovito.pipeline import Pipeline, StaticSource
from PySide6 import QtCore as C, QtGui as G, QtWidgets as Q
from engine import build_pipeline, analysis_scope, viewport_data, style_function, SPECS, make_modifier, renderers, renderer, display_groups, default_styles, GRO_MODE, FF_MODE, MOL_MODE, GRO_RES_MODE, TOP_MOL_MODE, parse_molecule_ids, molecule_mask, style_values
from topology import load_local, gro_names, gro_count
from recovery import RecoveryCache, write_manifest, read_manifest, read_legacy_chunks
from render_job import write_job, run_child
from render_export import next_output, with_background, save_png, publish_new, ExportCancelled
from remote import fetch_one, endpoint, remote_url, SFTPSession, MissingInclude, fetch_xtc_progressive, source_kind, TransferCancelled
import paramiko

ROOT=Path(__file__).resolve().parent
def button(text, callback):
    b=Q.QPushButton(text); b.clicked.connect(lambda checked=False: callback()); return b
def filepick(parent,title,filters):
    return Q.QFileDialog.getOpenFileName(parent,title,'',filters)[0]
def dlg_form(parent,title,fields):
    d=Q.QDialog(parent); d.setWindowTitle(title); d.resize(620,400)
    f=Q.QFormLayout(d); edits={}
    for key,label,value in fields:
        edit=Q.QLineEdit(str(value)); edits[key]=edit
        if key=='password': edit.setEchoMode(Q.QLineEdit.EchoMode.Password)
        f.addRow(label,edit)
    buttons=Q.QDialogButtonBox(Q.QDialogButtonBox.StandardButton.Ok|Q.QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(d.accept); buttons.rejected.connect(d.reject); f.addRow(buttons)
    if d.exec(): return {k:v.text().strip() if k!='password' else v.text() for k,v in edits.items()}
def words(s):return [v.strip() for v in s.split(';') if v.strip()]
def scene_operation(fn):
    @wraps(fn)
    def wrapped(self,*args,**kwargs):
        with self.scene_transaction(lock_ui=fn.__name__!='frame'):
            return fn(self,*args,**kwargs)
    return wrapped

class RemoteWorker(C.QThread):
    progress=C.Signal(str); result=C.Signal(object); error=C.Signal(object); partial=C.Signal(object)
    def __init__(self,kind,cfg,path,max_atoms,session,parent=None,directory=None,resume=None):
        super().__init__(parent); self.kind=kind;self.config=cfg;self.path=path;self.max_atoms=max_atoms;self.session=session;self.directory=directory;self.resume=resume
    def run(self):
        def report(message):
            if self.isInterruptionRequested():raise TransferCancelled('Download stopped; cached frames are retained.')
            self.progress.emit(message)
        try:
            if source_kind(self.kind,self.path)!=self.kind:raise ValueError('XTC must be handled by the progressive trajectory reader.')
            if self.kind=='xtc':
                if not self.directory:raise ValueError('Missing XTC cache directory; progressive load cannot start.')
                remote_mtime=[None]
                def identity(mtime):remote_mtime[0]=mtime
                def publish(update):
                    paths,frames,received,total=update
                    write_manifest(self.directory,remote_url(self.config,self.path),self.max_atoms,paths,frames,total,complete=received==total,remote_mtime=remote_mtime[0])
                    self.partial.emit(update)
                paths=fetch_xtc_progressive(self.config,self.path,self.directory,self.max_atoms,self.session,publish,self.progress.emit,resume=self.resume,identity_callback=identity,cancel=self.isInterruptionRequested)
                self.result.emit((paths,None))
            else:self.result.emit(fetch_one(self.config,self.kind,self.path,report,self.max_atoms,self.session))
        except Exception as e:self.error.emit(e)

class Studio(Q.QMainWindow):
    def __init__(self,settings=None):
        super().__init__(); self.setWindowTitle('MDStudio 0.13.3 · Molecular dynamics'); self.resize(1450,850)
        self.pipe=None; self.display_pipe=None; self.displayed_frame=0; self.base=0; self.styles={}; self.mods=[]; self.caches={}; self.worker=None
        self.hidden=set();self.partial_hidden=set();self.particle_hidden=np.zeros(0,dtype=bool);self.type_names={};self.group_mode=GRO_RES_MODE;self.molecule_spans=();self.molecule_max=0;self.groups={};self.group_profiles={};self.gro_labels=None;self.sftp_session=SFTPSession();self.confirmed_includes={};self.settings=settings if settings is not None else C.QSettings('MDStudio','MDStudio')
        self.ssh={k:self.settings.value('ssh/'+k,default) for k,default in [('host',''),('user',''),('port','22')]}
        self.top_options={k:self.settings.value('top/'+k,default) for k,default in [('includes',''),('defines',''),('copies','1')]}
        self.key='';self.auth_cache={};self.bg=(1.,1.,1.);self.render_dialog=None;self.render_busy=False;self.render_invalidate=None;self.deferred_remote=[];self.scene_depth=0;self.draining_remote=False;self.style_pending=False
        self.render_width=1920;self.render_height=1080;self.render_engine='Tachyon'
        self.buffered_stream=None;self.scene_hidden=False;self.gro=None;self.xtc=None;self.top=None;self.sources={};self.itp_files={};self.itp_caches={}
        self.style_timer=C.QTimer(self);self.style_timer.setSingleShot(True);self.style_timer.setInterval(90);self.style_timer.timeout.connect(self.guard(self.apply_style))
        self.scene_drain_timer=C.QTimer(self);self.scene_drain_timer.setSingleShot(True);self.scene_drain_timer.timeout.connect(self.drain_remote)
        self.vp=Viewport(type=Viewport.Type.Perspective,camera_dir=(2,1,-0.8))
        self.vpw=create_qwidget(self.vp); self.view=self.vpw.widget
        root=Q.QWidget(); self.setCentralWidget(root); outer=Q.QVBoxLayout(root)
        header=Q.QHBoxLayout(); title=Q.QLabel('MDStudio'); title.setObjectName('brand');header.addWidget(title)
        header.addStretch()
        self.example_button=button('Example',self.guard(self.example));header.addWidget(self.example_button)
        header.addWidget(button('SSH / topology options',self.guard(self.ssh_options)))
        render_button=button('Render window',self.guard(self.render));render_button.setObjectName('primary');header.addWidget(render_button)
        outer.addLayout(header)
        split=Q.QSplitter();outer.addWidget(split,1)
        left=Q.QWidget();ll=Q.QVBoxLayout(left)
        ll.setContentsMargins(4,4,4,4);ll.setSpacing(5)
        section=Q.QLabel('Files');section.setObjectName('section');ll.addWidget(section)
        self.file_panel=Q.QWidget();files=Q.QGridLayout(self.file_panel);files.setContentsMargins(0,0,0,0)
        files.setColumnStretch(1,1);self.inputs={};self.labels={}
        for row,(kind,label) in enumerate([('gro','GRO'),('top','TOP'),('xtc','XTC'),('itp','ITP (extra)')]):
            edit=Q.QLineEdit();edit.hide();self.inputs[kind]=edit
            files.addWidget(Q.QLabel(label),row,0)
            status=Q.QLabel('Not loaded');status.setMinimumWidth(75);self.labels[kind]=status;files.addWidget(status,row,1)
            b=button('Open…',self.guard(partial(self.source_dialog,kind)));b.setToolTip('Open local file or SFTP path');files.addWidget(b,row,2)
            recent=button('↻',self.guard(partial(self.open_last,kind)));recent.setFixedWidth(28);recent.setToolTip('Open last entered path');files.addWidget(recent,row,4)
            if kind!='gro':
                clear=button('×',self.guard(partial(self.clear_source,kind)));clear.setFixedWidth(27);clear.setToolTip('Detach file');files.addWidget(clear,row,3)
        files.addWidget(button('Recover / Resume XTC…',self.guard(self.recover_xtc)),4,1,1,4)
        files.addWidget(button('Fetch new frames from cluster',self.guard(self.fetch_more_xtc)),5,1,1,4)
        ll.addWidget(self.file_panel)
        section=Q.QLabel('Particle appearance');section.setObjectName('section');ll.addWidget(section)
        self.info=Q.QLabel('Load a GRO to begin.');self.info.setWordWrap(True);ll.addWidget(self.info)
        self.group_combo=Q.QComboBox();self.group_combo.addItem(GRO_RES_MODE)
        self.group_combo.currentTextChanged.connect(self.guard(self.change_group));ll.addWidget(self.group_combo)
        self.group_hint=Q.QLabel('Visibility persists across coloring modes. Mixed groups show a dash.');self.group_hint.setWordWrap(True);self.group_hint.setStyleSheet('color:#666666;font-size:11px;');ll.addWidget(self.group_hint)
        self.visible_analysis=Q.QCheckBox('Analyze visible particles only');self.visible_analysis.setChecked(True)
        self.visible_analysis.setToolTip('Exclude unchecked types and filtered molecule IDs from every analysis modifier. All remaining particles start selected; Select by expression can refine the selection. Uncheck to keep hidden particles in analysis.')
        self.visible_analysis.toggled.connect(self.queue_style);ll.addWidget(self.visible_analysis)
        self.modifier_colors=Q.QCheckBox('Use modifier colors when available');self.modifier_colors.toggled.connect(self.queue_style);ll.addWidget(self.modifier_colors)
        self.table=Q.QTableWidget(0,4);self.table.setHorizontalHeaderLabels(['Show','Type','Color / α','Radius (Å)'])
        self.table.horizontalHeader().setSectionResizeMode(Q.QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0,Q.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2,Q.QHeaderView.ResizeMode.Fixed);self.table.setColumnWidth(2,54)
        self.table.horizontalHeader().setSectionResizeMode(3,Q.QHeaderView.ResizeMode.Fixed);self.table.setColumnWidth(3,86)
        self.table.verticalHeader().hide();self.table.itemChanged.connect(self.guard(self.visibility_changed));self.table.cellDoubleClicked.connect(self.guard(self.toggle_type))
        self.table.setEditTriggers(Q.QAbstractItemView.EditTrigger.NoEditTriggers);ll.addWidget(self.table,1)
        self.id_color=Q.QCheckBox('Color by molecule ID');self.id_color.setToolTip('One color for all beads in each molecule; 64-color palette repeats. Overrides type colors while checked.');self.id_color.toggled.connect(self.queue_style);ll.addWidget(self.id_color)
        self.id_label=Q.QLabel('Show only molecule IDs');ll.addWidget(self.id_label)
        ids=Q.QHBoxLayout();self.id_field=Q.QLineEdit();self.id_field.setPlaceholderText('All · e.g. 1, 5, 10-20');self.id_field.returnPressed.connect(self.guard(self.apply_id_filter));ids.addWidget(self.id_field,1)
        ids.addWidget(button('Apply',self.guard(self.apply_id_filter)));ids.addWidget(button('Reset',self.guard(self.reset_id_filter)));ll.addLayout(ids)
        ll.addWidget(Q.QLabel('Bond diameter (Å)'))
        self.width=Q.QDoubleSpinBox();self.width.setRange(.01,20);self.width.setValue(.9); self.width.setDecimals(2);ll.addWidget(self.width)
        self.bonds=Q.QCheckBox('Show dynamic bonds');self.bonds.setChecked(False);self.bonds.setToolTip('Use TOP pairs, recalculated per frame. Without TOP, add Create bonds (cutoff) explicitly.');ll.addWidget(self.bonds)
        bondrow=Q.QHBoxLayout();bondrow.addWidget(Q.QLabel('Max length (Å)'))
        self.bond_limit=Q.QDoubleSpinBox();self.bond_limit.setRange(.1,1000);self.bond_limit.setValue(7.0);bondrow.addWidget(self.bond_limit);ll.addLayout(bondrow)
        self.periodic_bonds=Q.QCheckBox('Show bonds across PBC');self.periodic_bonds.setToolTip('Off: hide bonds crossing the primary cell boundary. On: show minimum-image segments.');ll.addWidget(self.periodic_bonds)
        self.cell=Q.QCheckBox('Show simulation cell');self.cell.setChecked(True);ll.addWidget(self.cell)
        row=Q.QHBoxLayout();row.addWidget(button('Show all',self.guard(partial(self.set_all_visible,True))));row.addWidget(button('Hide all',self.guard(partial(self.set_all_visible,False))));ll.addLayout(row)
        self.width.valueChanged.connect(self.queue_style);self.bonds.toggled.connect(self.queue_style);self.cell.toggled.connect(self.queue_style);self.bond_limit.valueChanged.connect(self.queue_style);self.periodic_bonds.toggled.connect(self.queue_style)
        split.addWidget(left)
        middle=Q.QWidget(); ml=Q.QVBoxLayout(middle); ml.setContentsMargins(0,0,0,0)
        camera=Q.QHBoxLayout()
        for text,direction in [('Fit',None),('XY',(0,0,-1)),('XZ',(0,1,0)),('YZ',(-1,0,0))]:
            camera.addWidget(button(text,self.guard(partial(self.camera,direction))))
        camera.addStretch()
        camera.addWidget(button('Background…',self.guard(self.choose_background)))
        self.preview=Q.QCheckBox('Render preview');self.preview.setChecked(True);self.preview.toggled.connect(self.guard(self.preview_changed));camera.addWidget(self.preview)
        self.persp=Q.QCheckBox('Perspective');self.persp.setChecked(True);self.persp.toggled.connect(self.guard(self.projection));camera.addWidget(self.persp);ml.addLayout(camera)
        ml.addWidget(self.view,1)
        time=Q.QHBoxLayout();self.play=button('▶',self.toggle_play);time.addWidget(self.play)
        self.slider=Q.QSlider(C.Qt.Orientation.Horizontal);self.slider.setRange(0,0);self.slider.setTracking(False);self.slider.valueChanged.connect(self.guard(self.frame));self.slider.sliderPressed.connect(self.pause_playback);time.addWidget(self.slider,1)
        self.frame_number=Q.QSpinBox();self.frame_number.setRange(0,0);self.frame_number.setKeyboardTracking(False);self.frame_number.setToolTip('Enter frame number and press Enter');self.frame_number.valueChanged.connect(self.seek_number);time.addWidget(self.frame_number)
        time.addWidget(button('Last',self.guard(self.seek_last)))
        self.frame_label=Q.QLabel('0 / 0');time.addWidget(self.frame_label);ml.addLayout(time)
        controls=Q.QHBoxLayout();controls.addWidget(Q.QLabel('Stride'))
        self.play_stride=Q.QSpinBox();self.play_stride.setRange(1,100000);self.play_stride.setValue(int(self.settings.value('playback/stride',1)));self.play_stride.setToolTip('Advance by this many input frames');controls.addWidget(self.play_stride)
        controls.addWidget(Q.QLabel('FPS'));self.play_fps=Q.QSpinBox();self.play_fps.setRange(1,60);self.play_fps.setValue(int(self.settings.value('playback/fps',7)));self.play_fps.setToolTip('Target displayed frames per second');controls.addWidget(self.play_fps)
        controls.addStretch();self.smooth=Q.QCheckBox('Smooth trajectory');self.smooth.setToolTip('OVITO temporal coordinate averaging, minimum-image PBC');controls.addWidget(self.smooth)
        self.smooth_count=Q.QSpinBox();self.smooth_count.setRange(2,101);self.smooth_count.setValue(int(self.settings.value('playback/smooth_window',5)));self.smooth_count.setSuffix(' frames');self.smooth_count.setEnabled(False);controls.addWidget(self.smooth_count)
        ml.addLayout(controls)
        loading=Q.QHBoxLayout();self.downloaded_label=Q.QLabel('');loading.addWidget(self.downloaded_label,1)
        self.update_frames_button=button('Load new frames',self.guard(self.update_frames));self.update_frames_button.setEnabled(False);loading.addWidget(self.update_frames_button)
        self.live_updates=Q.QCheckBox('Live updates');self.live_updates.setToolTip('Automatically index new downloaded blocks (may briefly pause the viewport). Off: keep the current scene untouched.');self.live_updates.toggled.connect(self.live_changed);loading.addWidget(self.live_updates);ml.addLayout(loading)
        self.timer=C.QTimer(self);self.timer.setTimerType(C.Qt.TimerType.PreciseTimer);self.timer.setInterval(round(1000/self.play_fps.value()));self.timer.timeout.connect(self.advance)
        self.play_fps.valueChanged.connect(self.playback_settings);self.play_stride.valueChanged.connect(self.playback_settings)
        self.smooth.toggled.connect(self.guard(self.change_smoothing));self.smooth_count.valueChanged.connect(self.guard(self.change_smoothing))
        split.addWidget(middle)
        right=Q.QWidget();rl=Q.QVBoxLayout(right);rl.addWidget(Q.QLabel('ANALYSIS PIPELINE'))
        self.combo=Q.QComboBox();self.combo.addItems(SPECS);rl.addWidget(self.combo)
        rl.addWidget(button('Add modifier',self.guard(self.add_mod)))
        self.list=Q.QListWidget();rl.addWidget(self.list,1)
        self.list.itemChanged.connect(self.guard(self.toggle_mod))
        row=Q.QHBoxLayout()
        for label,fn in [('Edit',self.edit_mod),('↑',partial(self.move,-1)),('↓',partial(self.move,1)),('Remove',self.remove_mod)]:row.addWidget(button(label,self.guard(fn)))
        rl.addLayout(row)
        rl.addWidget(button('Inspect current frame',self.guard(self.inspect)))
        rl.addWidget(Q.QLabel('Lengths in Å · 1 nm = 10 Å'))
        split.addWidget(right);split.setSizes([360,795,280]);self.update_background()
        self.stop_transfer_button=button('Stop download',self.stop_transfer);self.stop_transfer_button.setEnabled(False)
        self.statusBar().addPermanentWidget(self.stop_transfer_button)
        self.statusBar().showMessage('Ready · OVITO '+ovito.version_string)
        self.setStyleSheet("""
        QMainWindow,QDialog,QWidget {background:#ffffff;color:#20252a;font-family:"Segoe UI",sans-serif;font-size:13px;}
        QLabel#section {font-weight:600;font-size:14px;color:#b95710;padding-top:6px;}
        QLabel#brand {font-size:22px;font-weight:600;color:#e06d1c;padding:4px 8px;}
        QPushButton {background:#ffffff;border:1px solid #cfd5db;border-radius:3px;padding:6px 10px;}
        QPushButton:hover {background:#fff0e3;border-color:#e58b45;}
        QPushButton#primary {background:#e77924;color:white;border-color:#e77924;font-weight:600;}
        QPushButton#primary:hover {background:#cc6517;}
        QPushButton:disabled {color:#a0a5aa;background:#f5f5f5;}
        QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox,QListWidget,QTableWidget,QPlainTextEdit {background:white;border:1px solid #cfd5db;border-radius:2px;selection-background-color:#deedff;selection-color:#163e6d;padding:3px;}
        QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QDoubleSpinBox:focus {border-color:#2378bd;}
        QHeaderView::section {background:#f3f4f5;color:#30363d;border:0;padding:6px;}
        QSplitter::handle {background:#e3e5e7;width:4px;}
        QStatusBar {background:#f3f4f5;}
        QSlider::handle:horizontal {background:#2378bd;border:1px solid #2378bd;width:12px;margin:-4px 0;border-radius:2px;}
        QSlider::groove:horizontal {height:4px;background:#dce2e8;}
        """)
    @property
    def scene_busy(self):return self.scene_depth>0
    @property
    def operations_busy(self):return self.scene_busy or self.render_busy
    @contextmanager
    def scene_transaction(self,lock_ui=True):
        # FileSource.load/compute may run Qt's nested event loop. A Python thread
        # lock is insufficient: callbacks re-enter on the same GUI thread.
        outer=self.scene_depth==0;self.scene_depth+=1
        widgets=[];view_updates=None
        try:
            if outer:
                if getattr(self,'partial_timer',None):self.partial_timer.stop()
                if self.style_timer.isActive():self.style_timer.stop();self.style_pending=True
                if lock_ui:
                    for widget in (self.centralWidget(),self.render_dialog):
                        if widget is not None:
                            widgets.append((widget,widget.isEnabled()));widget.setEnabled(False)
                    view_updates=self.view.updatesEnabled();self.view.setUpdatesEnabled(False)
            yield
        finally:
            if outer:
                for widget,enabled in widgets:widget.setEnabled(enabled)
                if view_updates is not None:self.view.setUpdatesEnabled(view_updates)
            self.scene_depth-=1
            if outer:
                # Do not execute deferred work from inside an OVITO call stack.
                self.schedule_deferred()
    def schedule_deferred(self):
        if not self.operations_busy and not self.draining_remote:
            if self.deferred_remote or self.style_pending or (getattr(self,'pending_partial',None) is not None and self.worker is not None):
                self.scene_drain_timer.start(0)
    def drain_remote(self):
        if self.operations_busy or self.draining_remote:return
        self.draining_remote=True
        try:
            while self.deferred_remote and not self.operations_busy:
                func,args=self.deferred_remote.pop(0);func(*args)
            if self.style_pending:
                self.style_pending=False
                if self.pipe:self.style_timer.start()
            if getattr(self,'pending_partial',None) is not None and self.worker is not None:self.partial_timer.start()
        finally:
            self.draining_remote=False
            if self.deferred_remote:self.schedule_deferred()
    def defer_terminal(self,fn,args):
        if self.operations_busy or (self.deferred_remote and not self.draining_remote):
            self.deferred_remote.append((fn,args));self.schedule_deferred();return True
        return False
    def guard(self,fn):
        def call(*args):
            if self.operations_busy:
                if fn==self.apply_style:self.style_pending=True
                return
            try:
                # Clicked sends bool; slots without args use explicit wrapper.
                if fn in (self.projection,self.frame,self.toggle_mod,self.visibility_changed,self.toggle_type,self.preview_changed,self.change_group):return fn(*args)
                return fn()
            except Exception as e:
                self.timer.stop();self.play.setText('▶');traceback.print_exc();Q.QMessageBox.critical(self,'MDStudio',str(e));self.statusBar().showMessage('Operation failed')
        return call
    def require(self):
        if self.pipe is None: raise ValueError('Open a system first.')
    def ssh_options(self):
        cfg=dlg_form(self,'SSH / topology options',[
            ('host','Default cluster host',self.ssh.get('host','')),('user','SSH username',self.ssh.get('user','')),
            ('port','SSH port',self.ssh.get('port','22')),('key','Custom key (optional; normally automatic)',self.key),
            ('includes','Include folders (; separated)',self.top_options['includes']),
            ('defines','Defines (; separated)',self.top_options['defines']),('copies','Copies for standalone ITP',self.top_options['copies'])])
        if not cfg:return
        if not 1<=int(cfg['port'])<=65535 or int(cfg['copies'])<1:raise ValueError('Invalid port or molecule count')
        self.ssh={k:cfg[k] for k in ('host','user','port')};self.key=cfg['key']
        self.top_options={k:cfg[k] for k in ('includes','defines','copies')}
        self.save_settings()
    def save_settings(self):
        for k,v in self.ssh.items():self.settings.setValue('ssh/'+k,v)
        for k,v in self.top_options.items():self.settings.setValue('top/'+k,v)
    def last_path(self,kind):
        return str(self.settings.value('recent/'+kind,'') or self.inputs[kind].text())
    def remember_path(self,kind,path):
        if path:
            self.settings.setValue('recent/'+kind,str(path));self.settings.sync()
    def open_last(self,kind):
        path=self.last_path(kind)
        if not path:raise ValueError('No previous path for '+kind.upper())
        self.inputs[kind].setText(path);self.load_source(kind)
    def source_dialog(self,kind):
        if kind not in ('gro','itp'):self.require()
        d=Q.QDialog(self);d.setWindowTitle({'gro':'Open coordinates (GRO)','top':'Attach topology (TOP / ITP)','xtc':'Attach trajectory (XTC)','itp':'Optional extra ITP include'}[kind]);d.resize(660,145)
        layout=Q.QVBoxLayout(d)
        if kind=='top':
            hint=Q.QLabel('ITP dependencies are located automatically relative to each #include.');hint.setWordWrap(True);layout.addWidget(hint)
        edit=Q.QLineEdit(self.last_path(kind));edit.setPlaceholderText('Local path or sftp://user@host/absolute/path');layout.addWidget(edit)
        if self.ssh.get('host'):
            hint=Q.QLabel('Active cluster: '+self.ssh['host']+' · absolute remote paths also work');layout.addWidget(hint)
        row=Q.QHBoxLayout();layout.addLayout(row)
        def local():
            initial=edit.text() if not edit.text().startswith('sftp://') else ''
            path=Q.QFileDialog.getOpenFileName(d,'Choose file',initial,{'gro':'GROMACS (*.gro)','top':'Topology (*.top *.itp)','itp':'Include (*.itp)','xtc':'Trajectory (*.xtc)'}[kind])[0]
            if path:edit.setText(path)
        row.addWidget(button('Browse local…',local));row.addStretch();bb=Q.QDialogButtonBox(Q.QDialogButtonBox.StandardButton.Ok|Q.QDialogButtonBox.StandardButton.Cancel)
        bb.button(Q.QDialogButtonBox.StandardButton.Ok).setText('Load');bb.accepted.connect(d.accept);bb.rejected.connect(d.reject);row.addWidget(bb);edit.returnPressed.connect(d.accept)
        if d.exec() and edit.text().strip():
            self.inputs[kind].setText(edit.text().strip());self.load_source(kind)
    def browse(self,kind):
        if kind not in ('gro','itp'):self.require()
        path=filepick(self,'Choose '+kind.upper(),{'gro':'GROMACS (*.gro)','top':'Topology (*.top *.itp)','itp':'Include (*.itp)','xtc':'Trajectory (*.xtc)'}[kind])
        if path:self.inputs[kind].setText(path);self.load_source(kind)
    def clear_source(self,kind):
        if kind=='itp':
            self.clean_itps();self.inputs['itp'].clear();self.labels['itp'].setText('Not loaded');return
        self.require()
        self.commit(kind,None,None,'')
    def opts(self):
        return dict(includes=words(self.top_options['includes']),defines=words(self.top_options['defines']),copies=int(self.top_options['copies']))
    def load_source(self,kind):
        if self.worker is not None:raise ValueError('Wait for the current transfer.')
        if kind not in ('gro','itp'):self.require()
        raw=self.inputs[kind].text().strip()
        if not raw:raise ValueError('Enter a path first.')
        actual=source_kind(kind,raw)
        if actual!=kind:
            self.inputs[actual].setText(raw);self.inputs[kind].setText(self.sources.get(kind,''))
            kind=actual
        if kind=='xtc':self.require()
        path=Path(raw).expanduser()
        if not raw.startswith('sftp://') and path.is_file():
            path=path.resolve();self.remember_path(kind,path)
            if kind=='top':
                o=self.opts();result=load_local(path,o['includes'],o['defines'],o['copies'],len(self.gro_labels),self.itp_files)
            else:result=path
            self.commit(kind,result,None,str(path));return
        if raw.startswith('sftp://') or (raw.startswith('/') and self.ssh.get('host')):
            cfg,path=endpoint(raw,self.ssh);cfg.update(self.opts());cfg['itp_overrides']=dict(self.itp_files)
            if kind=='top':cfg['remote_include_overrides']=dict(self.confirmed_includes.get((cfg['host'],cfg['user'],int(cfg['port']),path),{}))
            if self.key and cfg['host']==self.ssh.get('host'):cfg['key']=self.key
            identity=(cfg['host'],cfg['user'],int(cfg['port']))
            if identity in self.auth_cache:cfg['password']=self.auth_cache[identity]
            source=remote_url(cfg,path);self.remember_path(kind,source)
            if kind=='xtc' and self.offer_resume(cfg,path):return
            self.start_remote(kind,cfg,path);return
        raise FileNotFoundError('File not found. For a cluster file use sftp://user@host/absolute/path.')
    def start_remote(self,kind,cfg,path,resume=None):
        kind=source_kind(kind,path)
        if kind=='xtc':self.require();self.clear_buffer()
        max_atoms=len(self.gro_labels) if kind in ('top','xtc') else None
        self.stream_temp=(resume[0] if resume else RecoveryCache()) if kind=='xtc' else None
        self.pending_resume=resume
        if self.stream_temp:
            self.settings.setValue('recovery/xtc_directory',self.stream_temp.name);self.settings.sync()
        self.stream_frames=resume[2]['frames'] if resume else 0;self.stream_error=None
        if kind=='xtc':
            self.downloaded_label.setText('Waiting for first complete XTC frame…' if not resume else f'{self.stream_frames:,} frames restored · downloading…')
            self.update_frames_button.setToolTip('Available as soon as a complete XTC block is saved.')
        self.pending=(kind,cfg,path)
        self.worker=RemoteWorker(kind,cfg,path,max_atoms,self.sftp_session,self,directory=self.stream_temp.name if self.stream_temp else None,resume=(resume[1],resume[2]) if resume else None)
        self.pending_partial=None
        self.partial_timer=C.QTimer(self);self.partial_timer.setSingleShot(True);self.partial_timer.setInterval(200)
        self.partial_timer.timeout.connect(self.flush_partial)
        self.worker.partial.connect(self.queue_partial)
        self.worker.progress.connect(self.statusBar().showMessage)
        self.worker.result.connect(self.remote_result)
        self.worker.error.connect(self.remote_error)
        self.worker.finished.connect(self.remote_finished)
        self.file_panel.setEnabled(False);self.example_button.setEnabled(False)
        self.stop_transfer_button.setEnabled(True);self.statusBar().showMessage('Connecting securely…');self.worker.start()
    def stop_transfer(self):
        if self.worker is not None and hasattr(self.worker,'requestInterruption'):
            self.worker.requestInterruption();self.stop_transfer_button.setEnabled(False)
            self.statusBar().showMessage('Stopping download after current network read…')
    def fetch_more_xtc(self):
        self.require()
        source=self.sources.get('xtc') or self.last_path('xtc')
        if self.buffered_stream:source=self.buffered_stream[5]
        if not source.startswith('sftp://'):raise ValueError('Open an SFTP XTC first.')
        self.inputs['xtc'].setText(source);self.load_source('xtc')
    def remote_finished(self):
        if self.defer_terminal(self.remote_finished,()):return
        if getattr(self,'partial_timer',None):self.partial_timer.stop()
        worker=self.worker;self.worker=None
        temp=self.stream_temp;self.stream_temp=None
        if temp and self.caches.get('xtc') is not temp and not any((Path(temp.name)/n).exists() for n in ('checkpoint.json','completed.json')):temp.cleanup()
        if worker:worker.deleteLater()
        self.file_panel.setEnabled(True);self.example_button.setEnabled(True);self.stop_transfer_button.setEnabled(False)
        if getattr(self,'retry',None):
            args=self.retry;self.retry=None;self.start_remote(*args)
    @scene_operation
    def attach_stream(self,paths,frames=None,complete=False,cache=None,source=None):
        if cache is None:cache=self.stream_temp
        if source is None:
            kind,cfg,path=self.pending
            source=remote_url(cfg,path)
        if getattr(self.caches.get('xtc'),'name',None)!=getattr(cache,'name',None) or self.xtc!=paths:
            playing=self.timer.isActive()
            self.load(self.gro,paths,self.top,preserve=True)
            old=self.caches.get('xtc')
            self.caches['xtc']=cache
            if old is not None and getattr(old,'name',None)!=getattr(cache,'name',None):old.cleanup()
            self.sources['xtc']=source;self.sync_sources('xtc')
            if playing:self.timer.start();self.play.setText('Ⅱ')
        self.stream_frames=self.pipe.num_frames
        if frames is not None and self.stream_frames!=frames:
            raise ValueError(f'OVITO detected {self.stream_frames} frames, expected {frames}.')
        self.labels['xtc'].setText(('Loaded · ' if complete else 'Loading · ')+f'{self.stream_frames:,} frames')
        self.labels['xtc'].setToolTip(self.sources['xtc'])
        self.update_downloaded_label()
    def clear_buffer(self):
        self.buffered_stream=None;self.update_downloaded_label()
    def update_downloaded_label(self):
        b=self.buffered_stream
        self.update_frames_button.setEnabled(b is not None)
        self.update_frames_button.setToolTip('Open downloaded XTC frames' if b else 'No new complete frames yet')
        if b:
            n=b[1];total=b[3];received=b[2];complete=b[6]
            count=self.stream_frames if self.caches.get('xtc') is b[4] else 0
            error=getattr(self,'stream_error',None)
            self.downloaded_label.setText(f'{n:,} downloaded · {count:,} open · {received/1048576:.1f}/{total/1048576:.1f} MiB'+(' · complete' if complete else '')+(' · retry available' if error else ''))
            self.downloaded_label.setToolTip(str(error or ''))
            if error:self.update_frames_button.setToolTip('Retry opening cached frames: '+str(error))
        else:self.downloaded_label.setText('')
    def buffer_update(self,update,complete=False):
        kind,cfg,path=self.pending
        old=self.buffered_stream
        if old and old[4] is self.stream_temp and old[1]>update[1]:return
        self.buffered_stream=(*update,self.stream_temp,remote_url(cfg,path),complete)
        self.update_downloaded_label()
        if complete:self.labels['xtc'].setText(f'Cached · {update[1]:,} frames')
    def live_changed(self,checked):
        if checked and self.buffered_stream and not self.operations_busy and not self.scene_hidden:self.guard(self.update_frames)()
    def can_auto_attach(self):
        return not getattr(self,'stream_error',None) and (not self.stream_frames or (self.live_updates.isChecked() and not self.scene_hidden))
    def update_frames(self):
        b=self.buffered_stream
        if not b:return
        paths,frames,received,total,cache,source,complete=b
        if getattr(self,'partial_timer',None):self.partial_timer.stop()
        pending=getattr(self,'pending_partial',None)
        if pending and pending[1]<=frames:self.pending_partial=None
        try:self.attach_stream(paths,frames,complete,cache,source)
        except Exception as exc:
            self.stream_error=str(exc);self.update_downloaded_label();raise
        self.stream_error=None
        if self.buffered_stream is b:self.clear_buffer()
        else:self.update_downloaded_label()
        self.statusBar().showMessage(f'{frames:,} frames available · '+('download complete' if complete else 'cached trajectory'))
    @C.Slot(object)
    def queue_partial(self,update):
        # The button must be usable even BEFORE the first auto-indexing attempt.
        self.buffer_update(update,update[2]==update[3])
        if self.can_auto_attach():
            self.pending_partial=update
            if not self.operations_busy and not self.deferred_remote and not self.partial_timer.isActive():self.partial_timer.start()
    def flush_partial(self):
        if self.operations_busy or self.deferred_remote:return
        if self.slider.isSliderDown():
            self.partial_timer.start();return
        update=self.pending_partial;self.pending_partial=None
        if update is not None:
            if self.can_auto_attach():self.remote_partial(update)
            else:self.buffer_update(update,update[2]==update[3])
    def attach_recovered(self,cache,paths,data):
        if getattr(self.caches.get('xtc'),'name',None)!=cache.name or self.xtc!=paths:
            self.commit('xtc',paths,cache,data['source'])
        self.labels['xtc'].setText(('Recovered · ' if data.get('complete') else 'Partial · ')+f'{self.pipe.num_frames:,} frames')
        self.statusBar().showMessage(f"Recovered {self.pipe.num_frames:,} frames without downloading.")
    def offer_resume(self,cfg,path):
        directory=self.settings.value('recovery/xtc_directory','')
        if not directory or not Path(directory).is_dir():return False
        try:cache,paths,data=read_manifest(directory,len(self.gro_labels))
        except (OSError,ValueError,KeyError):return False
        if data['source']!=remote_url(cfg,path):return False
        answer=Q.QMessageBox.question(self,'Resume XTC',f"{data['frames']:,} frames are cached. Check for appended frames from {data['received']/1048576:.1f} MiB? Only continue if the GRO order is unchanged and the XTC was only appended to.\n\nYes: resume · No: start over · Cancel: keep cache unchanged.",Q.QMessageBox.StandardButton.Yes|Q.QMessageBox.StandardButton.No|Q.QMessageBox.StandardButton.Cancel,Q.QMessageBox.StandardButton.Yes)
        if answer==Q.QMessageBox.StandardButton.No:return False
        if answer!=Q.QMessageBox.StandardButton.Yes:return True
        self.attach_recovered(cache,paths,data);self.start_remote('xtc',cfg,path,(cache,paths,data));return True
    def recover_xtc(self):
        self.require()
        if self.worker is not None:raise RuntimeError('Wait for current transfer.')
        directory=self.settings.value('recovery/xtc_directory','')
        if not directory or not Path(directory).is_dir():
            directory=Q.QFileDialog.getExistingDirectory(self,'Choose MDStudio XTC recovery folder',tempfile.gettempdir())
            if not directory:return
        try:cache,paths,data=read_manifest(directory,len(self.gro_labels))
        except FileNotFoundError:cache,paths,data=read_legacy_chunks(directory,len(self.gro_labels))
        if Q.QMessageBox.question(self,'Recover trajectory',f"Restore {data['frames']:,} {'complete' if data.get('complete') else 'partial'} cached frames from:\n{data['source']}\n\nOnly continue if the open GRO has exactly the same particle order.")!=Q.QMessageBox.StandardButton.Yes:return
        self.attach_recovered(cache,paths,data)
        if data['source'].startswith('sftp://'):self.remember_path('xtc',data['source'])
        if data['source'].startswith('sftp://'):
            if Q.QMessageBox.question(self,'Continue download','Check for additional frames appended to the same cluster file?')==Q.QMessageBox.StandardButton.Yes:
                cfg,path=endpoint(data['source'],self.ssh)
                if self.key and cfg['host']==self.ssh.get('host'):cfg['key']=self.key
                identity=(cfg['host'],cfg['user'],int(cfg['port']))
                if identity in self.auth_cache:cfg['password']=self.auth_cache[identity]
                self.remember_path('xtc',data['source']);self.start_remote('xtc',cfg,path,(cache,paths,data))
    @C.Slot(object)
    def remote_partial(self,update):
        if self.operations_busy:self.pending_partial=update;return
        paths,frames,received,size=update
        try:
            self.attach_stream(paths,frames,complete=received==size)
            self.stream_error=None
            if self.buffered_stream and self.buffered_stream[1]<=frames:self.clear_buffer()
            self.statusBar().showMessage(f'XTC: {frames:,} frames available · {received/1048576:.1f}/{size/1048576:.1f} MiB')
        except Exception as exc:
            # Keep the previous successful preview alive; retry with the next complete batch.
            self.stream_error=str(exc)
            self.buffer_update(update,received==size)
            self.statusBar().showMessage('XTC preview failed; Load new frames can retry: '+str(exc))
    @C.Slot(object)
    def remote_error(self,error):
        if self.defer_terminal(self.remote_error,(error,)):return
        kind,cfg,path=self.pending
        if isinstance(error,TransferCancelled):
            if kind=='xtc' and getattr(self,'pending_partial',None):
                self.partial_timer.stop();update=self.pending_partial;self.pending_partial=None
                self.buffer_update(update,update[2]==update[3])
            self.statusBar().showMessage('Download stopped · cached frames retained. Fetch new frames from cluster to continue.')
            if not self.buffered_stream:self.downloaded_label.setText('Download stopped')
            return
        if kind=='xtc' and getattr(self,'pending_partial',None):
            self.partial_timer.stop();update=self.pending_partial;self.pending_partial=None
            if self.can_auto_attach():self.remote_partial(update)
            else:self.buffer_update(update)
        if isinstance(error,(paramiko.AuthenticationException,paramiko.PasswordRequiredException)):
            identity=(cfg['host'],cfg['user'],int(cfg['port']))
            self.auth_cache.pop(identity,None)
            pwd,ok=Q.QInputDialog.getText(self,'SSH authentication','Password or private-key passphrase:',Q.QLineEdit.EchoMode.Password)
            if ok:
                new=dict(cfg,password=pwd)
                if self.worker is None:self.start_remote(kind,new,path,getattr(self,'pending_resume',None))
                else:self.retry=(kind,new,path,getattr(self,'pending_resume',None))
                return
        if isinstance(error,MissingInclude) and error.suggestions:
            chosen,ok=Q.QInputDialog.getItem(self,'ITP found in another directory',
                'The exact relative path is missing. Confirm the correct alternative file (no automatic substitution):',error.suggestions,0,False)
            if ok:
                new=dict(cfg);overrides=dict(cfg.get('remote_include_overrides',{}))
                import posixpath
                overrides[(posixpath.normpath(error.parent),error.name)]=chosen
                new['remote_include_overrides']=overrides
                if self.worker is None:self.start_remote(kind,new,path)
                else:self.retry=(kind,new,path)
                return
        if kind=='xtc' and self.stream_frames:
            self.labels['xtc'].setText(f'Partial · {self.stream_frames:,} frames')
            self.statusBar().showMessage('Transfer interrupted; downloaded frames remain available.')
        else:self.statusBar().showMessage('Transfer failed')
        Q.QMessageBox.critical(self,'SFTP failed',str(error))
    @C.Slot(object)
    def remote_result(self,result):
        if self.defer_terminal(self.remote_result,(result,)):return
        value,temp=result;kind,cfg,path=self.pending;remote_timing=self.statusBar().currentMessage()
        try:
            if kind=='xtc' and self.stream_temp:
                self.partial_timer.stop();pending=self.pending_partial;self.pending_partial=None
                update=next((u for u in (pending,self.buffered_stream[:4] if self.buffered_stream else None) if u is not None and u[0]==value),None)
                if update is None:
                    try:
                        _,paths,data=read_manifest(self.stream_temp.name,len(self.gro_labels))
                        update=(paths,data['frames'],data['received'],data['total'])
                    except FileNotFoundError:
                        if self.xtc!=value:raise
                complete=update is None or update[2]==update[3]
                if self.xtc==value:
                    self.attach_stream(value,complete=complete);self.clear_buffer()
                    if not complete:self.downloaded_label.setText('Incomplete trailing frame · fetch again later')
                else:
                    self.buffer_update(update,complete)
                    if self.can_auto_attach():self.update_frames()
            else:self.commit(kind,value,temp,remote_url(cfg,path))
            if kind=='top' and cfg.get('remote_include_overrides'):
                self.confirmed_includes[(cfg['host'],cfg['user'],int(cfg['port']),path)]=dict(cfg['remote_include_overrides'])
            self.statusBar().showMessage(remote_timing+' · '+self.statusBar().currentMessage())
            self.ssh={k:cfg[k] for k in ('host','user','port')};self.save_settings()
            if cfg.get('password'):self.auth_cache[(cfg['host'],cfg['user'],int(cfg['port']))]=cfg['password']
        except Exception as e:
            if temp:temp.cleanup()
            if kind=='xtc':
                self.stream_error=str(e);self.update_downloaded_label()
                if self.stream_frames:self.labels['xtc'].setText(f'Partial · {self.stream_frames:,} frames')
            Q.QMessageBox.critical(self,'Remote import failed',str(e))
    def example(self):
        self.clear_buffer()
        gro=ROOT/'examples'/'demo.gro';xtc=ROOT/'examples'/'demo.xtc';top_path=ROOT/'examples'/'demo.top'
        top=load_local(top_path,max_atoms=gro_count(gro))
        self.load(gro,xtc,top,preserve=False)
        self.clean_caches();self.clean_itps()
        self.sources={'gro':str(gro),'xtc':str(xtc),'top':str(top_path)};self.sync_sources()
    def clean_caches(self):
        for cache in self.caches.values():cache.cleanup()
        self.caches={}
    def clean_itps(self):
        for cache in self.itp_caches.values():cache.cleanup()
        self.itp_caches={};self.itp_files={}
    def sync_sources(self,only=None):
        for k in self.inputs:
            if only is not None and k!=only:continue
            if k=='itp':
                if not self.itp_files:self.inputs[k].clear()
                self.labels[k].setText(f'{len(self.itp_files)} registered' if self.itp_files else 'Not loaded');continue
            self.inputs[k].setText(self.sources.get(k,''))
            loaded=bool(self.sources.get(k));source=self.sources.get(k,'');name=source.replace('\\','/').rsplit('/',1)[-1]
            self.labels[k].setText((name[:17]+'…' if len(name)>18 else name) if loaded else 'Not loaded');self.labels[k].setToolTip(source)
            self.labels[k].setStyleSheet('color:#2378bd' if loaded else 'color:#777777')
    @scene_operation
    def commit(self,kind,value,temp,source):
        if kind=='itp':
            name=Path(value).name
            if name in self.itp_caches:self.itp_caches.pop(name).cleanup()
            self.itp_files[name]=value
            if temp:self.itp_caches[name]=temp
            self.inputs[kind].setText(source);self.sync_sources('itp');self.statusBar().showMessage('Registered '+name+' — load TOP to use it');return
        if kind in ('gro','xtc'):self.clear_buffer()
        if kind=='gro':
            first=self.gro is None
            self.load(value,None,None,preserve=False)
            self.clean_caches();self.sources={'gro':source}
        else:
            self.require()
            self.load(self.gro,value if kind=='xtc' else self.xtc,value if kind=='top' else self.top,preserve=True)
            old=self.caches.pop(kind,None)
            if old and getattr(old,'name',None)!=getattr(temp,'name',None):old.cleanup()
            self.sources[kind]=source
        if temp:self.caches[kind]=temp
        self.sync_sources(None if kind=='gro' and not first else kind)
    def save_group_profile(self):
        if self.type_names:
            self.group_profiles[self.group_mode]={self.type_names[i]:v for i,v in self.styles.items()}
    def group_state(self,group,profiles,mode):
        names=group['names'];styles=default_styles(group);prior=profiles.get(mode,{})
        for i,name in names.items():
            if name in prior:styles[i]=prior[name]
        return styles,names
    def sync_visibility(self):
        group=self.groups[self.group_mode];ids=group['ids']
        total=np.bincount(ids,minlength=len(group['names'])+1)
        hidden=np.bincount(ids[self.particle_hidden],minlength=len(total))
        self.hidden={i for i in group['names'] if hidden[i]==total[i]}
        self.partial_hidden={i for i in group['names'] if 0<hidden[i]<total[i]}
    def check_state(self,i):
        if i in self.hidden:return C.Qt.CheckState.Unchecked
        if i in self.partial_hidden:return C.Qt.CheckState.PartiallyChecked
        return C.Qt.CheckState.Checked
    def change_group(self,mode):
        if not self.pipe or mode not in self.groups:return
        self.style_timer.stop();self.save_group_profile();self.group_mode=mode
        self.styles,self.type_names=self.group_state(self.groups[mode],self.group_profiles,mode)
        self.sync_visibility();self.populate_types();self.apply_style()
    def visual_style(self,styles=None,mask=None,group=None,spans=None,color_by_id=None,show_bonds=None):
        group=group or self.groups[self.group_mode]
        return style_function(self.styles if styles is None else styles,self.width.value(),self.bonds.isChecked() if show_bonds is None else show_bonds,self.cell.isChecked(),(),group['property'],self.modifier_colors.isChecked(),self.molecule_spans if spans is None else spans,self.id_color.isChecked() if color_by_id is None else color_by_id,particle_hidden=self.particle_hidden if mask is None else mask,bond_limit=self.bond_limit.value(),show_periodic=self.periodic_bonds.isChecked())
    def scope_options(self,mask=None,spans=None):
        return self.visible_analysis.isChecked(),(self.particle_hidden if mask is None else mask).copy(),tuple(self.molecule_spans if spans is None else spans)
    def all_particles_hidden(self,mask=None,spans=None,ids=None):
        mask=self.particle_hidden if mask is None else mask
        spans=self.molecule_spans if spans is None else spans
        if not mask.size:return False
        if mask.all():return True
        if not spans:return False
        if ids is None:ids=self.top.molecule_ids if self.top is not None else self.gro_labels.residue_ids
        return not np.any((~mask)&molecule_mask(np.asarray(ids),spans))
    def make_scope(self,options):
        enabled,mask,spans=options
        return analysis_scope(mask,spans,enabled)
    def automatic_selection(self,mods=None):
        # Keep explicit selection highlights, but never tint every visible atom red.
        return self.visible_analysis.isChecked() and not any(
            e['obj'].enabled and e['name'] in ('Select by expression','Invert selection','Clear selection')
            for e in (self.mods if mods is None else mods))
    def detach_snapshot(self):
        if self.display_pipe is not None:
            self.display_pipe.remove_from_scene();self.display_pipe=None
    def publish_snapshot(self,data,frame):
        # The viewport never receives the GRO or any intermediate trajectory stage.
        # Keep the previous complete frame on screen while the next one computes.
        data=viewport_data(data,self.automatic_selection())
        if self.display_pipe is None:
            self.display_pipe=Pipeline(source=StaticSource(data=data))
            self.display_pipe.preliminary_updates=False
            self.display_pipe.add_to_scene()
        else:
            self.display_pipe.source.data=data
        self.displayed_frame=frame
        self.view.update()
    @scene_operation
    def load(self,gro,xtc,top,preserve=False):
        started=time.perf_counter()
        labels=self.gro_labels if preserve and self.gro_labels is not None else gro_names(gro)
        # Cache labels for all later attachments to this GRO.
        groups=self.groups if preserve and self.top is top and self.groups else display_groups(labels,top)
        if preserve:self.save_group_profile()
        profiles=dict(self.group_profiles) if preserve else {}
        if preserve and self.group_mode in groups and not (self.top is None and top is not None and self.group_mode==GRO_RES_MODE):mode=self.group_mode
        elif top is not None:mode=TOP_MOL_MODE
        else:mode=GRO_RES_MODE
        # On source/topology changes molecule numbering may change. Keep filters only for the same topology.
        same_ids=preserve and self.top is top
        spans=self.molecule_spans if same_ids else ()
        color_ids=self.id_color.isChecked() if preserve else False
        molecule_ids=top.molecule_ids if top is not None else labels.residue_ids
        molecule_max=int(molecule_ids.max()) if len(molecule_ids) else 0
        styles,names=self.group_state(groups[mode],profiles,mode)
        mask=self.particle_hidden.copy() if preserve else np.zeros(len(labels),dtype=bool)
        show_bonds=self.bonds.isChecked() if preserve else False
        p=build_pipeline(gro,xtc,top,gro_labels=labels,groups=groups,previous=self.pipe if preserve else None,reuse_trajectory=preserve and xtc==self.xtc,topology_bonds=show_bonds,smooth_window=self.smooth_window())
        base=len(p.modifiers)
        scope_options=self.scope_options(mask,spans)
        p.modifiers.append(self.make_scope(scope_options))
        mods=[]
        if preserve:
            for entry in self.mods:
                obj=make_modifier(entry['name'],entry['params']);obj.enabled=entry['obj'].enabled
                mods.append(dict(name=entry['name'],params=entry['params'],obj=obj));p.modifiers.append(obj)
        style=self.visual_style(styles,mask,groups[mode],spans,color_ids,show_bonds)
        p.modifiers.append(style);frame=min(self.slider.value(),p.num_frames-1) if preserve else 0
        hide=self.all_particles_hidden(mask,spans,molecule_ids)
        data=None if hide else p.compute(frame)
        self.style_timer.stop();self.timer.stop();self.play.setText('▶')
        self.bonds.blockSignals(True);self.bonds.setChecked(show_bonds);self.bonds.blockSignals(False)
        self.pipe=p;self.gro=gro;self.xtc=xtc;self.top=top;self.base=base;self.mods=mods;self.scope_state=scope_options
        self.gro_labels=labels;self.groups=groups;self.group_mode=mode;self.group_profiles=profiles;self.molecule_spans=spans;self.molecule_max=molecule_max
        self.id_color.blockSignals(True);self.id_color.setChecked(color_ids);self.id_color.blockSignals(False)
        if not same_ids:self.id_field.clear()
        self.id_label.setText(f'Show only IDs (1–{molecule_max:,}) · '+('TOP molecules' if top else 'GRO residues'))
        self.styles=styles;self.particle_hidden=mask;self.type_names=names;self.style=style;self.sync_visibility()
        self.group_combo.blockSignals(True);self.group_combo.clear();self.group_combo.addItems(groups);self.group_combo.setCurrentText(mode);self.group_combo.blockSignals(False)
        self.refresh_list();self.populate_types()
        self.scene_hidden=hide
        if hide:self.detach_snapshot();self.displayed_frame=frame
        else:self.publish_snapshot(data,frame)
        self.slider.blockSignals(True);self.slider.setRange(0,max(0,p.num_frames-1));self.slider.setValue(frame);self.slider.blockSignals(False)
        self.frame_number.blockSignals(True);self.frame_number.setRange(0,self.slider.maximum());self.frame_number.setValue(frame);self.frame_number.blockSignals(False)
        self.frame_label.setText(f'{frame} / {self.slider.maximum()}');self.view.update()
        self.info.setText(f'{Path(gro).name} · {len(labels):,} particles\n{p.num_frames:,} frames · '+(f'{len(top.pairs):,} bonds' if top else 'No topology'))
        if not preserve:self.camera(None)
        self.statusBar().showMessage(f'Loaded {Path(gro).name} · local setup {time.perf_counter()-started:.2f} s')
    def populate_types(self):
        self.table.blockSignals(True);self.table.setRowCount(0)
        for i,entry in self.styles.items():
            color,radius,transparency=style_values(entry)
            r=self.table.rowCount();self.table.insertRow(r)
            check=Q.QTableWidgetItem();check.setData(C.Qt.ItemDataRole.UserRole,i);check.setFlags(C.Qt.ItemFlag.ItemIsEnabled|C.Qt.ItemFlag.ItemIsUserCheckable)
            check.setCheckState(self.check_state(i));check.setToolTip("Unchecked: hidden; dash: partly hidden; checked: visible. Click to change the entire group.");self.table.setItem(r,0,check)
            name=Q.QTableWidgetItem(self.type_names[i]);name.setToolTip(self.type_names[i]+f' · display group {i}');self.table.setItem(r,1,name)
            b=button('',self.guard(partial(self.choose_color,i)));b.setMinimumHeight(20);self.table.setCellWidget(r,2,b);self.paint(b,color,transparency)
            spin=Q.QDoubleSpinBox();spin.setRange(.01,99);spin.setDecimals(2);spin.setValue(radius);spin.valueChanged.connect(partial(self.radius_changed,i));self.table.setCellWidget(r,3,spin)
        self.table.blockSignals(False)
    def visibility_changed(self,item):
        if item.column()!=0:return
        i=item.data(C.Qt.ItemDataRole.UserRole)
        self.particle_hidden[self.groups[self.group_mode]['ids']==i]=item.checkState()!=C.Qt.CheckState.Checked
        self.sync_visibility()
        self.queue_style()
    def toggle_type(self,row,col):
        if col!=1:return
        item=self.table.item(row,0);item.setCheckState(C.Qt.CheckState.Unchecked if item.checkState()==C.Qt.CheckState.Checked else C.Qt.CheckState.Checked)
    def set_all_visible(self,visible):
        if not self.pipe:return
        self.particle_hidden[:]=not visible;self.sync_visibility()
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):self.table.item(r,0).setCheckState(self.check_state(self.table.item(r,0).data(C.Qt.ItemDataRole.UserRole)))
        self.table.blockSignals(False);self.style_timer.stop();self.apply_style()
    def paint(self,b,color,transparency=0.):
        # Show transparency composited over the white table background; tooltip is exact.
        rgb=[round(255*(c*(1-transparency)+transparency)) for c in color]
        b.setStyleSheet(f'background:rgb({rgb[0]},{rgb[1]},{rgb[2]});border:1px solid #b4b4b4;')
        b.setText(f'{round(transparency*100)}%' if transparency>0 else '')
        b.setToolTip(f'Change color and transparency · {transparency*100:.1f}% transparent')
    def choose_color(self,i):
        color,radius,transparency=style_values(self.styles[i])
        options=Q.QColorDialog.ColorDialogOption.ShowAlphaChannel|Q.QColorDialog.ColorDialogOption.DontUseNativeDialog
        col=Q.QColorDialog.getColor(G.QColor.fromRgbF(*color,1-transparency),self,
            'Particle color and opacity (Alpha: 255 opaque, 0 transparent)',options)
        if col.isValid():
            r,g,b,alpha=col.getRgbF()
            self.styles[i]=((r,g,b),radius,1-alpha)
            swatch=next(self.table.cellWidget(row,2) for row in range(self.table.rowCount()) if self.table.item(row,0).data(C.Qt.ItemDataRole.UserRole)==i)
            self.paint(swatch,(r,g,b),1-alpha);self.queue_style()
    def radius_changed(self,i,val):
        entry=self.styles[i]
        self.styles[i]=(entry[0],val,*entry[2:])
        self.queue_style()
    def apply_id_filter(self):
        self.require()
        spans=parse_molecule_ids(self.id_field.text(),self.molecule_max)
        old=self.molecule_spans;self.molecule_spans=spans
        try:self.apply_style()
        except Exception:self.molecule_spans=old;raise
    def reset_id_filter(self):
        if not self.pipe:return
        self.id_field.clear();self.molecule_spans=();self.apply_style()
    def queue_style(self,*args):
        if self.operations_busy:self.style_pending=True;return
        if self.pipe:self.style_timer.start()
    @scene_operation
    def apply_style(self):
        if not self.pipe:return
        self.save_group_profile();new=self.visual_style()
        hide=self.all_particles_hidden()
        old=self.pipe.modifiers[-1]
        old_scope=self.pipe.modifiers[self.base]
        opts=self.scope_options()
        prior=self.scope_state
        scope_changed=opts[0]!=prior[0] or opts[2]!=prior[2] or not np.array_equal(opts[1],prior[1])
        # Enable the separate topology stage only on demand; disabled means no bond allocation.
        stage=self.pipe.modifiers[self.base-1] if self.top is not None else None
        old_enabled=stage.enabled if stage is not None else None
        enabled=self.bonds.isChecked()
        if stage is not None and stage.enabled!=enabled:stage.enabled=enabled
        # Only replace the appearance stage for color/radius changes.
        self.pipe.modifiers[-1]=new
        if scope_changed:self.pipe.modifiers[self.base]=self.make_scope(opts)
        try:
            if hide:
                self.detach_snapshot();self.scene_hidden=True
            else:
                data=self.pipe.compute(self.slider.value())
                self.publish_snapshot(data,self.slider.value());self.scene_hidden=False
        except Exception:
            self.pipe.modifiers[-1]=old
            if scope_changed:
                self.pipe.modifiers[self.base]=old_scope
                enabled,mask,spans=prior
                self.particle_hidden=mask.copy();self.molecule_spans=spans
                self.visible_analysis.blockSignals(True);self.visible_analysis.setChecked(enabled);self.visible_analysis.blockSignals(False)
                self.sync_visibility();self.populate_types()
            if stage is not None:stage.enabled=old_enabled
            raise
        self.style=new;self.scope_state=opts;self.style_pending=False;self.view.update()
        if self.render_dialog and self.render_dialog.isVisible() and self.render_invalidate:self.render_invalidate()
    def choose_background(self):
        color=Q.QColorDialog.getColor(G.QColor.fromRgbF(*self.bg),self,'Viewport and render background')
        if color.isValid():
            self.bg=color.getRgbF()[:3];self.preview.setChecked(True);self.update_background()
            if self.render_dialog and self.render_dialog.isVisible() and self.render_invalidate:self.render_invalidate()
    def preview_changed(self,enabled):self.update_background()
    @scene_operation
    def update_background(self):
        settings=ovito.scene.render_settings;settings.background_color=self.bg
        settings.output_image_width=self.render_width;settings.output_image_height=self.render_height
        self.vp.preview_mode=self.preview.isChecked();self.view.update()
    def validate_modifiers(self):
        # Native OVITO compute is not safely interruptible through the public Python API.
        # Evaluate the candidate pipeline in a child process; cancel kills only that process.
        config=self.render_config('Tachyon',(64,64),False,kind='validate')
        self.pause_playback()
        self.render_busy=True
        progress=Q.QProgressDialog('Calculating candidate modifiers…','Stop calculation',0,0,self)
        progress.setWindowModality(C.Qt.WindowModality.ApplicationModal);progress.setMinimumDuration(0);progress.setAutoClose(False);progress.show()
        try:
            with tempfile.TemporaryDirectory(prefix='mdstudio_analysis_') as directory:
                write_job(directory,config,self.top,self.particle_hidden)
                def report(message):
                    Q.QApplication.processEvents()
                    return not progress.wasCanceled()
                run_child(directory,report,log_path=ROOT/'MDStudio-analysis.log')
        finally:
            progress.close();self.render_busy=False;self.schedule_deferred()
    @scene_operation
    def rebuild(self,validate=True):
        p=self.pipe
        old=list(p.modifiers)
        try:
            while len(p.modifiers)>self.base+1:del p.modifiers[-1]
            # Geometry modifiers apply before final visual controls (including bonds created by cutoff).
            for entry in self.mods:p.modifiers.append(entry['obj'])
            p.modifiers.append(self.style)
            if not self.scene_hidden:self.publish_snapshot(p.compute(self.slider.value()),self.slider.value())
            elif validate:p.compute(self.slider.value())
        except Exception:
            while len(p.modifiers)>self.base+1:del p.modifiers[-1]
            for obj in old[self.base+1:]:p.modifiers.append(obj)
            raise
        self.view.update()
    def params(self,name,initial):
        # JSON gives exact native property names and values, no eval or arbitrary code execution.
        s,ok=Q.QInputDialog.getMultiLineText(self,name,'Modifier parameters (JSON; lengths in Å)',json.dumps(initial,indent=2))
        if not ok:return None
        v=json.loads(s)
        if not isinstance(v,dict):raise ValueError('Expected a JSON object.')
        return v
    def refresh_list(self):
        self.list.blockSignals(True);self.list.clear()
        for entry in self.mods:
            it=Q.QListWidgetItem(entry['name']);it.setFlags(it.flags()|C.Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(C.Qt.CheckState.Checked if entry['obj'].enabled else C.Qt.CheckState.Unchecked);self.list.addItem(it)
        self.list.blockSignals(False)
    def add_mod(self):
        self.require();name=self.combo.currentText();params=self.params(name,SPECS[name][1])
        if params is None:return
        obj=make_modifier(name,params);self.mods.append(dict(name=name,params=params,obj=obj))
        try:self.validate_modifiers();self.rebuild(validate=False)
        except ExportCancelled:
            self.mods.pop();self.statusBar().showMessage('Calculation cancelled · modifier not added');return
        except Exception:self.mods.pop();raise
        self.refresh_list()
    def edit_mod(self):
        self.require();i=self.list.currentRow()
        if i<0:return
        old=self.mods[i];params=self.params(old['name'],old['params'])
        if params is None:return
        obj=make_modifier(old['name'],params);obj.enabled=old['obj'].enabled
        self.mods[i]=dict(name=old['name'],params=params,obj=obj)
        try:self.validate_modifiers();self.rebuild(validate=False)
        except ExportCancelled:
            self.mods[i]=old;self.statusBar().showMessage('Calculation cancelled · previous modifier retained');return
        except Exception:self.mods[i]=old;raise
        self.refresh_list();self.list.setCurrentRow(i)
    def toggle_mod(self,item):
        i=self.list.row(item);entry=self.mods[i];enabled=item.checkState()==C.Qt.CheckState.Checked
        old=entry['obj']
        if old.enabled==enabled:return
        obj=make_modifier(entry['name'],entry['params']);obj.enabled=enabled
        entry['obj']=obj
        try:
            if enabled:self.validate_modifiers()
            self.rebuild(validate=False)
        except ExportCancelled:
            entry['obj']=old;self.refresh_list();self.statusBar().showMessage('Calculation cancelled');return
        except Exception:
            entry['obj']=old;self.refresh_list();raise
        self.view.update()
    def move(self,step):
        i=self.list.currentRow();j=i+step
        if i<0 or not 0<=j<len(self.mods):return
        self.mods[i],self.mods[j]=self.mods[j],self.mods[i]
        try:self.validate_modifiers();self.rebuild(validate=False)
        except ExportCancelled:
            self.mods[i],self.mods[j]=self.mods[j],self.mods[i];self.statusBar().showMessage('Calculation cancelled');return
        except Exception:self.mods[i],self.mods[j]=self.mods[j],self.mods[i];raise
        self.refresh_list();self.list.setCurrentRow(j)
    def remove_mod(self):
        i=self.list.currentRow()
        if i<0:return
        entry=self.mods.pop(i)
        try:self.rebuild(validate=False)
        except Exception:self.mods.insert(i,entry);raise
        self.refresh_list()
    @scene_operation
    def frame(self,n):
        if self.pipe is None:return
        old_frame=self.displayed_frame
        # A nested Qt event loop cannot advance the timer during this computation.
        # Keep the last complete snapshot and only publish the final calculated frame.
        controls=(self.slider,self.frame_number)
        enabled=[w.isEnabled() for w in controls]
        try:
            for w in controls:w.setEnabled(False)
            if not self.scene_hidden:self.publish_snapshot(self.pipe.compute(n),n)
            else:self.displayed_frame=n
        except Exception:
            self.pause_playback()
            self.slider.blockSignals(True);self.slider.setValue(old_frame);self.slider.blockSignals(False)
            self.frame_number.blockSignals(True);self.frame_number.setValue(old_frame);self.frame_number.blockSignals(False)
            self.frame_label.setText(f'{old_frame} / {self.slider.maximum()}')
            raise
        finally:
            for w,on in zip(controls,enabled):w.setEnabled(on)
        self.frame_number.blockSignals(True);self.frame_number.setValue(n);self.frame_number.blockSignals(False)
        self.frame_label.setText(f'{n} / {self.slider.maximum()}')
    def pause_playback(self):
        self.timer.stop();self.play.setText('▶')
    def seek_number(self,n):
        if self.operations_busy:return
        self.pause_playback();self.slider.setValue(n)
    def seek_last(self):
        self.pause_playback();self.update_frames();self.slider.setValue(self.slider.maximum())
    def playback_settings(self,*args):
        self.timer.setInterval(max(1,round(1000/self.play_fps.value())))
        self.settings.setValue('playback/fps',self.play_fps.value());self.settings.setValue('playback/stride',self.play_stride.value());self.settings.sync()
    def smooth_window(self):
        return self.smooth_count.value() if self.smooth.isChecked() else 0
    @scene_operation
    def change_smoothing(self):
        self.smooth_count.setEnabled(self.smooth.isChecked())
        self.settings.setValue('playback/smooth_window',self.smooth_count.value());self.settings.sync()
        if not self.pipe or self.xtc is None:return
        stage=next((m for m in list(self.pipe.modifiers)[:self.base] if isinstance(m,SmoothTrajectoryModifier)),None)
        if stage is None:return
        old=(stage.enabled,stage.window_size)
        try:
            stage.window_size=self.smooth_count.value();stage.enabled=self.smooth.isChecked() and self.pipe.num_frames>1
            if not self.scene_hidden:self.publish_snapshot(self.pipe.compute(self.slider.value()),self.slider.value())
            self.view.update()
        except Exception:
            stage.window_size=old[1];stage.enabled=old[0]
            self.smooth.blockSignals(True);self.smooth.setChecked(old[0]);self.smooth.blockSignals(False);self.smooth_count.setEnabled(old[0])
            self.smooth_count.blockSignals(True);self.smooth_count.setValue(old[1]);self.smooth_count.blockSignals(False)
            self.settings.setValue('playback/smooth_window',old[1]);self.settings.sync()
            raise
    def advance(self):
        if not self.operations_busy:
            next_frame=self.slider.value()+self.play_stride.value()
            self.slider.setValue(next_frame if next_frame<=self.slider.maximum() else 0)
    def toggle_play(self):
        if self.operations_busy or self.slider.maximum()==0:return
        if self.timer.isActive():self.timer.stop();self.play.setText('▶')
        else:
            if self.style_timer.isActive() or self.style_pending:self.style_timer.stop();self.apply_style()
            self.timer.start();self.play.setText('Ⅱ')
    @scene_operation
    def camera(self,direction):
        self.require()
        if direction is not None:self.vp.camera_dir=direction
        if not self.scene_hidden:self.vp.zoom_all((max(1,self.view.width()),max(1,self.view.height())))
        self.view.update()
    @scene_operation
    def projection(self,checked):
        self.vp.type=Viewport.Type.Perspective if checked else Viewport.Type.Ortho
        if self.pipe:self.camera(None)
    @scene_operation
    def inspect(self):
        self.require();data=self.pipe.compute(self.slider.value())
        n=data.particles.count if data.particles else 0
        b=data.particles.bonds.count if data.particles and data.particles.bonds else 0
        selected=int(np.count_nonzero(data.particles['Selection'])) if data.particles is not None and 'Selection' in data.particles else 0
        txt=f'Particles: {n:,}\nSelected: {selected:,}\nBonds: {b:,}\n\n'+ '\n'.join(f'{k}: {v}' for k,v in data.attributes.items())
        txt+='\n\nData tables: '+', '.join(data.tables.keys())
        Q.QMessageBox.information(self,'Frame information',txt)
    def output_path(self,parent,stem,extension):
        directory=Path(self.settings.value('render/last_directory','') or (C.QStandardPaths.writableLocation(C.QStandardPaths.StandardLocation.PicturesLocation) or Path.home()))
        if not directory.is_dir():directory=Path.home()
        suggested=next_output(directory,stem,extension)
        path=Q.QFileDialog.getSaveFileName(parent,'Save '+extension.upper(),str(suggested),f'{extension.upper()} (*.{extension})')[0]
        if not path:return None
        result=Path(path)
        if result.suffix.lower()!='.'+extension:result=Path(str(result)+'.'+extension)
        if result.exists():raise FileExistsError('File already exists. Choose a new filename; existing renders are never overwritten.')
        return result
    def remember_output(self,path):
        self.settings.setValue('render/last_directory',str(Path(path).parent));self.settings.sync()
    def animation_options(self,parent):
        d=Q.QDialog(parent);d.setWindowTitle('Export trajectory');form=Q.QFormLayout(d)
        maximum=self.slider.maximum()
        def spin(label,low,high,value):
            field=Q.QSpinBox();field.setRange(low,high);field.setValue(value);form.addRow(label,field);return field
        fmt=Q.QComboBox();fmt.addItems(['MP4','GIF']);form.addRow('Format',fmt)
        first=spin('First frame',0,maximum,0);last=spin('Last frame (inclusive)',0,maximum,maximum)
        stride=spin('Every Nth frame',1,max(1,maximum),self.play_stride.value());fps=spin('FPS',1,60,self.play_fps.value())
        detail=Q.QLabel();detail.setWordWrap(True);form.addRow(detail)
        buttons=Q.QDialogButtonBox(Q.QDialogButtonBox.StandardButton.Ok|Q.QDialogButtonBox.StandardButton.Cancel);form.addRow(buttons)
        def refresh(*args):
            valid=first.value()<=last.value()
            n=len(range(first.value(),last.value()+1,stride.value())) if valid else 0
            detail.setText(f'{n:,} frames · {n/fps.value():.2f} s · fixed camera, opaque background')
            buttons.button(Q.QDialogButtonBox.StandardButton.Ok).setEnabled(valid)
        for field in (first,last,stride,fps):field.valueChanged.connect(refresh)
        refresh();buttons.accepted.connect(d.accept);buttons.rejected.connect(d.reject)
        if d.exec():return fmt.currentText().lower(),range(first.value(),last.value()+1,stride.value()),fps.value()
        return None
    def render_config(self,engine,size,alpha,kind='image'):
        if self.operations_busy:raise RuntimeError('Wait for the current scene update to finish.')
        if self.style_timer.isActive() or self.style_pending:self.style_timer.stop();self.apply_style()
        xtc=self.xtc
        if isinstance(xtc,(tuple,list)):xtc=[str(Path(x).resolve()) for x in xtc]
        elif xtc is not None:xtc=str(Path(xtc).resolve())
        return dict(kind=kind,gro=str(Path(self.gro).resolve()),xtc=xtc,renderer=engine,size=list(size),
            alpha=bool(alpha),background=list(self.bg),visible_analysis=self.visible_analysis.isChecked(),blank_scene=self.all_particles_hidden(),frame=self.slider.value(),group_mode=self.group_mode,smooth_window=self.smooth_window(),
            camera=dict(type=self.vp.type.name,tm=self.vp.camera_tm.tolist(),fov=self.vp.fov),
            styles=self.styles,modifiers=[dict(name=m['name'],params=m['params'],enabled=bool(m['obj'].enabled)) for m in self.mods],
            style=dict(bond_width=self.width.value(),show_bonds=self.bonds.isChecked(),show_cell=self.cell.isChecked(),
                modifier_colors=self.modifier_colors.isChecked(),molecule_spans=self.molecule_spans,color_by_molecule=self.id_color.isChecked(),
                bond_limit=self.bond_limit.value(),show_periodic=self.periodic_bonds.isChecked()))
    def finish_render(self):
        self.render_busy=False
        self.drain_remote()
    def run_render(self,parent,config,target=None):
        # Freeze scene attachment while the renderer is running. The SFTP reader
        # continues writing immutable chunks; Qt callbacks only queue updates.
        if self.operations_busy:raise RuntimeError('Wait for the current scene update to finish.')
        if config.get('blank_scene') and target is None:
            from render_export import blank_image
            return blank_image(tuple(config['size']),config['background'],config['alpha'])
        self.pause_playback();pending_style=self.style_timer.isActive();self.style_timer.stop()
        if getattr(self,'partial_timer',None):self.partial_timer.stop()
        self.render_busy=True;self.view.setUpdatesEnabled(False)
        progress=Q.QProgressDialog('Starting separate renderer…','Cancel',0,0,parent)
        progress.setWindowModality(C.Qt.WindowModality.ApplicationModal);progress.setMinimumDuration(0);progress.setAutoClose(False);progress.show()
        try:
            with tempfile.TemporaryDirectory(prefix='mdstudio_render_') as directory:
                write_job(directory,config,None if config.get('blank_scene') else self.top,np.zeros(0,dtype=bool) if config.get('blank_scene') else self.particle_hidden)
                def report(message):
                    progress.setLabelText(message);Q.QApplication.processEvents()
                    return not progress.wasCanceled()
                run_child(directory,report,log_path=ROOT/'MDStudio-render.log')
                if target is not None:
                    output=Path(directory)/('animation.'+config['extension'])
                    if not output.is_file() or not output.stat().st_size:raise RuntimeError('Renderer returned no animation.')
                    publish_new(output,target)
                    return None
                result=G.QImage(str(Path(directory)/'image.png'))
                if result.isNull():raise RuntimeError('Renderer returned no image.')
                return with_background(result,config['background'],config['alpha'])
        finally:
            progress.close();self.view.setUpdatesEnabled(True);self.finish_render();self.view.update()
            if pending_style:self.queue_style()
    def render(self):
        self.require()
        if self.render_dialog and self.render_dialog.isVisible():self.render_dialog.raise_();return
        d=Q.QDialog(self);d.setWindowTitle('MDStudio — Render');d.resize(900,690);self.render_dialog=d
        layout=Q.QVBoxLayout(d);form=Q.QHBoxLayout()
        r=Q.QComboBox();r.addItems([n for n,c in renderers().items() if c]);r.setCurrentText(self.render_engine);form.addWidget(Q.QLabel('Renderer'));form.addWidget(r)
        w=Q.QSpinBox();w.setRange(64,10000);w.setValue(self.render_width);form.addWidget(Q.QLabel('Width'));form.addWidget(w)
        h=Q.QSpinBox();h.setRange(64,10000);h.setValue(self.render_height);form.addWidget(Q.QLabel('Height'));form.addWidget(h)
        transparent=Q.QCheckBox('Transparent');form.addWidget(transparent);layout.addLayout(form)
        image=Q.QLabel('Click Render preview to generate an image.');image.setAlignment(C.Qt.AlignmentFlag.AlignCenter)
        area=Q.QScrollArea();area.setWidgetResizable(True);area.setWidget(image);layout.addWidget(area,1)
        saved={'image':None}
        actions=Q.QHBoxLayout();layout.addLayout(actions)
        status=Q.QLabel('');layout.addWidget(status)
        def invalidate(*args):
            saved['image']=None;save.setEnabled(False)
            image.clear();image.setText('Settings changed. Render a new preview.');status.clear()
        self.render_invalidate=invalidate
        def update_size(*args):
            self.render_width=w.value();self.render_height=h.value();self.render_engine=r.currentText();self.update_background()
        def changed(*args):
            update_size();invalidate()
        def generate():
            if self.operations_busy:return
            self.require();invalidate();config=self.render_config(r.currentText(),(w.value(),h.value()),transparent.isChecked())
            status.setText(f"Rendering frame {config['frame']}…")
            go.setEnabled(False);animate.setEnabled(False)
            try:
                result=self.run_render(d,config)
                saved['image']=result
                pix=G.QPixmap.fromImage(result);image.setPixmap(pix.scaled(max(1,area.viewport().width()-8),max(1,area.viewport().height()-8),C.Qt.AspectRatioMode.KeepAspectRatio,C.Qt.TransformationMode.SmoothTransformation))
                status.setText(f"{result.width()} × {result.height()} px · frame {config['frame']} · "+('transparent' if config['alpha'] else 'opaque background'));save.setEnabled(True)
            except ExportCancelled:status.setText('Render cancelled.')
            except Exception as e:status.setText('Render failed: '+str(e));Q.QMessageBox.critical(d,'Render failed',str(e)+'\nSee MDStudio-render.log for details.')
            finally:go.setEnabled(True);animate.setEnabled(True)
        def write():
            if saved['image'] is None or self.operations_busy:return
            path=self.output_path(d,'render','png')
            if path:
                save_png(saved['image'],path);self.remember_output(path);status.setText('Saved '+str(path))
        def animation():
            if self.operations_busy:return
            if self.worker is not None:raise RuntimeError('Wait until the trajectory transfer finishes before exporting animation.')
            self.update_frames()
            options=self.animation_options(d)
            if options is None:return
            extension,frames,fps=options;size=(w.value(),h.value())
            if extension=='mp4' and (size[0]%2 or size[1]%2):
                raise ValueError('MP4 requires even width and height. Change the resolution and try again.')
            path=self.output_path(d,'trajectory',extension)
            if path is None:return
            config=self.render_config(r.currentText(),size,False,kind='animation')
            config.update(extension=extension,frames=[frames.start,frames.stop,frames.step],fps=fps)
            go.setEnabled(False);animate.setEnabled(False)
            try:
                self.run_render(d,config,path)
                self.remember_output(path);status.setText('Saved '+str(path))
            except ExportCancelled:status.setText('Animation export cancelled.')
            finally:go.setEnabled(True);animate.setEnabled(True)
        actions.addWidget(button('Background…',self.guard(self.choose_background)))
        go=button('Render preview',self.guard(generate));go.setObjectName('primary');actions.addWidget(go)
        save=button('Save PNG…',self.guard(write));save.setEnabled(False);actions.addWidget(save)
        animate=button('Export animation…',self.guard(animation));actions.addWidget(animate)
        actions.addStretch();actions.addWidget(button('Close',d.close))
        w.valueChanged.connect(changed);h.valueChanged.connect(changed);r.currentTextChanged.connect(changed);transparent.toggled.connect(invalidate)
        d.show()
    def closeEvent(self,event):
        if self.operations_busy:event.ignore();return
        if self.worker is not None and self.worker.isRunning():
            Q.QMessageBox.information(self,'Transfer active','Wait until the SFTP transfer completes.');event.ignore();return
        self.pause_playback();self.detach_snapshot();self.pipe=None
        cache=self.caches.get('xtc')
        if isinstance(cache,RecoveryCache) and any((Path(cache.name)/n).is_file() for n in ('checkpoint.json','completed.json')):self.caches.pop('xtc')
        self.clean_caches();self.clean_itps();self.sftp_session.close()
        event.accept()

def main():
    app=Q.QApplication.instance() or Q.QApplication(sys.argv)
    app.setWindowIcon(G.QIcon(str(ROOT/'assets'/'mdstudio.png')))
    crash_log=None
    try:
        crash_log=(ROOT/'MDStudio-crash.log').open('a',encoding='utf-8')
        crash_log.write(f'\nMDStudio 0.13.3 startup {time.strftime("%Y-%m-%d %H:%M:%S")}\n');crash_log.flush()
        faulthandler.enable(file=crash_log,all_threads=True)
    except OSError:pass
    try:
        window=Studio();window.show();return app.exec()
    except RuntimeError as e:
        traceback.print_exc();Q.QMessageBox.critical(None,'MDStudio startup failed',str(e));return 1
    finally:
        if crash_log:faulthandler.disable();crash_log.close()
if __name__=='__main__':sys.exit(main())
