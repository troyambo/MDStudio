import sys, tempfile, unittest
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from topology import load_local, gro_names, validate
from engine import build_pipeline, make_modifier, SPECS, style_function, renderer
D=Path(__file__).resolve().parents[1]/'examples'
class TestTopology(unittest.TestCase):
    def test_composition(self):
        top=load_local(D/'demo.top')
        self.assertEqual(len(top.names),9)
        self.assertEqual(top.pairs.tolist(),[[0,1],[1,2],[3,4],[4,5]])
        self.assertEqual(top.molecule_ids.tolist(),[1,1,1,2,2,2,3,4,5])
        validate(top,gro_names(D/'demo.gro'))
        bad=gro_names(D/'demo.gro');bad[0]='bad'
        with self.assertRaises(ValueError):validate(top,bad)
    def test_macros(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'one.itp'
            p.write_text('[ moleculetype ]\nM 1\n[ atoms ]\n1 A 1 M A 1\n2 B 1 M B 1\n#ifdef LINK\n[ constraints ]\n1 2 1\n#endif\n')
            self.assertEqual(len(load_local(p,copies=2).pairs),0)
            self.assertEqual(load_local(p,defines=['LINK'],copies=2).pairs.tolist(),[[0,1],[2,3]])
    def test_max(self):
        with self.assertRaises(ValueError):load_local(D/'demo.top',max_atoms=8)
class TestOVITO(unittest.TestCase):
    def setUp(self):
        self.p=build_pipeline(D/'demo.gro',D/'demo.xtc',load_local(D/'demo.top'))
    def test_trajectory(self):
        self.assertEqual(self.p.num_frames,3)
        a,b=self.p.compute(0),self.p.compute(2)
        self.assertEqual(a.particles.count,9)
        np.testing.assert_allclose(b.particles.positions[:,2]-a.particles.positions[:,2],1,atol=1e-5)
        np.testing.assert_array_equal(a.particles.bonds.pbc_vectors[0],[1,0,0])
        self.assertEqual(a.particles.bonds.count,4)
        self.assertEqual(a.particles.particle_types.types[0].name,'SC1')
    def test_all_modifiers(self):
        for name,(_,params) in SPECS.items():
            with self.subTest(modifier=name):
                self.p.modifiers.append(make_modifier(name,params))
                try:self.p.compute(0)
                finally:del self.p.modifiers[-1]
    def test_style(self):
        self.p.modifiers.append(style_function({1:((1,0,0),1.5)},.8,False,False))
        d=self.p.compute(2)
        self.assertAlmostEqual(d.particles.particle_types.type_by_id(1).radius,1.5)
        self.assertFalse(d.particles.bonds.vis.enabled)
        self.assertAlmostEqual(d.particles.bonds.vis.width,.8,places=5)
    def test_render_classes(self):
        for name in ('Standard','Tachyon','OSPRay','VisRTX'):
            with self.subTest(renderer=name):self.assertIsNotNone(renderer(name))

class TestHiddenLayers(unittest.TestCase):
    def test_hidden_not_deleted(self):
        p=build_pipeline(D/'demo.gro',D/'demo.xtc',load_local(D/'demo.top'))
        p.modifiers.append(style_function({},.9,True,True,{1}))
        for frame in (0,2):
            data=p.compute(frame)
            self.assertEqual(data.particles.count,9)
            self.assertEqual(data.particles.bonds.count,4)
            np.testing.assert_array_equal(data.particles['Hidden'][...],np.asarray(data.particles.particle_types)==1)
        del p.modifiers[-1]
        p.modifiers.append(style_function({},.9,True,True,set()))
        self.assertNotIn('Hidden',p.compute(2).particles)
    def test_existing_hidden_preserved(self):
        p=build_pipeline(D/'demo.gro',D/'demo.xtc',load_local(D/'demo.top'))
        def existing(frame,data):
            data.particles_.create_property('Hidden',data=np.arange(data.particles.count)==8)
        p.modifiers.append(existing);p.modifiers.append(style_function({},.9,True,True,{1}))
        d=p.compute(0);self.assertEqual(np.count_nonzero(d.particles['Hidden'][...]),3)

class TestManualInclude(unittest.TestCase):
    def test_include_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'demo.top').write_text((D/'demo.top').read_text())
            top=load_local(root/'demo.top',overrides={'beads.itp':D/'beads.itp'})
            self.assertEqual(len(top.pairs),4)


class TestBeadGroups(unittest.TestCase):
    def test_groups_and_style_per_bead(self):
        from engine import display_groups,default_styles,GRO_MODE,FF_MODE,MOL_MODE
        t=load_local(D/'demo.top');groups=display_groups(gro_names(D/'demo.gro'),t)
        self.assertEqual(list(groups[GRO_MODE]['names'].values())[:3],['C1','E1','OH'])
        self.assertEqual(list(groups[FF_MODE]['names'].values())[:3],['SC1','SN3a','TP1'])
        self.assertEqual(list(groups[MOL_MODE]['names'].values())[:3],['SURF / C1','SURF / E1','SURF / OH'])
        p=build_pipeline(D/'demo.gro',D/'demo.xtc',t,groups=groups)
        g=groups[MOL_MODE];styles={1:((1,0,0),2),2:((0,1,0),3),3:((0,0,1),4),4:((.5,.5,.5),1)}
        p.modifiers.append(style_function(styles,.9,True,True,{2},g['property']))
        for frame in (0,2):
            d=p.compute(frame)
            np.testing.assert_allclose(d.particles['Color'][:3],np.eye(3))
            np.testing.assert_allclose(d.particles['Radius'][:3],[2,3,4])
            np.testing.assert_array_equal(d.particles['Hidden'][:3],[0,1,0])
            self.assertEqual(d.particles.particle_types.types[0].name,'SC1')
            self.assertEqual(d.particles.count,9)
    def test_reuse_trajectory(self):
        t=load_local(D/'demo.top');p=build_pipeline(D/'demo.gro',D/'demo.xtc')
        q=build_pipeline(D/'demo.gro',D/'demo.xtc',t,previous=p,reuse_trajectory=True)
        self.assertIs(q.source,p.source)
        self.assertIs(q.modifiers[0],p.modifiers[0])
        self.assertEqual(q.compute(2).particles.bonds.count,4)

class TestMoleculeAppearance(unittest.TestCase):
    def test_gro_residue_groups_top_types_and_id_filter(self):
        from engine import display_groups,default_styles,GRO_RES_MODE,TOP_MOL_MODE,MOLECULE_INDEX,parse_molecule_ids
        g=gro_names(D/'demo.gro');t=load_local(D/'demo.top')
        self.assertEqual(g.residue_names,['SURF']*6+['WAT']*3)
        np.testing.assert_array_equal(g.residue_ids,[1,1,1,2,2,2,3,4,5])
        self.assertEqual(t.molecule_types,['SURF']*6+['WATER']*3)
        for topology,mode in [(None,GRO_RES_MODE),(t,TOP_MOL_MODE)]:
            groups=display_groups(g,topology);group=groups[mode]
            self.assertEqual(len(group['names']),2)
            p=build_pipeline(D/'demo.gro',D/'demo.xtc',topology,gro_labels=g,groups=groups)
            style=style_function(default_styles(group),.9,True,True,display_property=group['property'])
            p.modifiers.append(style);d=p.compute(1);colors=d.particles['Color'][...]
            np.testing.assert_allclose(colors[:6],np.tile(colors[0],(6,1)))
            np.testing.assert_allclose(colors[6:],np.tile(colors[6],(3,1)))
            self.assertFalse(np.allclose(colors[0],colors[6]))
            del p.modifiers[-1]
            p.modifiers.append(style_function(default_styles(group),.9,True,True,display_property=group['property'],molecule_spans=parse_molecule_ids('2,4-5',5),color_by_molecule=True))
            d=p.compute(2);np.testing.assert_array_equal(d.particles[MOLECULE_INDEX][...],[1,1,1,2,2,2,3,4,5])
            np.testing.assert_array_equal(d.particles['Hidden'][...],[1,1,1,0,0,0,1,0,0])
            np.testing.assert_allclose(d.particles['Color'][:3],np.tile(d.particles['Color'][0],(3,1)))
            self.assertFalse(np.allclose(d.particles['Color'][0],d.particles['Color'][3]))
            self.assertEqual(d.particles.count,9)
    def test_invalid_ids(self):
        from engine import parse_molecule_ids
        self.assertEqual(parse_molecule_ids('1,2-3,3-5',5),((1,5),))
        for bad in ('0','6','4-2','foo','1,'):
            with self.subTest(bad=bad),self.assertRaises(ValueError):parse_molecule_ids(bad,5)

if __name__=='__main__':unittest.main(verbosity=2)

class TestDynamicBonds(unittest.TestCase):
    def test_on_demand_and_boundary_mask(self):
        p=build_pipeline(D/'demo.gro',D/'demo.xtc',load_local(D/'demo.top'),topology_bonds=False)
        stage=p.modifiers[-1]
        self.assertIsNone(p.compute(2).particles.bonds)
        stage.enabled=True
        p.modifiers.append(style_function({},.9,True,True,bond_limit=7,show_periodic=False))
        for frame in (0,2):
            b=p.compute(frame).particles.bonds
            self.assertEqual(b.count,4)
            self.assertEqual(int(b['Hidden'][0]),1)
            self.assertEqual(int(b['Hidden'][1]),0)
        p.modifiers[-1]=style_function({},.9,True,True,bond_limit=7,show_periodic=True)
        b=p.compute(0).particles.bonds
        self.assertEqual(int(b['Hidden'][0]),0)
        np.testing.assert_array_equal(b.pbc_vectors[0],[1,0,0])
        stage.enabled=False
        self.assertIsNone(p.compute(1).particles.bonds)
    def test_recompute_after_motion_and_distance_guard(self):
        p=build_pipeline(D/'demo.gro',D/'demo.xtc',load_local(D/'demo.top'))
        def motion(frame,data):
            pos=data.particles_.positions_
            with pos:
                pos[0]=[10,-5,-5] if frame==1 else [-14,-5,-5]
                if frame==2:pos[1]=[0,-5,-5]
        p.modifiers.append(motion)
        p.modifiers.append(style_function({},.9,True,True,bond_limit=7,show_periodic=False))
        self.assertEqual(int(p.compute(0).particles.bonds['Hidden'][0]),1)
        self.assertEqual(int(p.compute(1).particles.bonds['Hidden'][0]),0)
        self.assertEqual(int(p.compute(2).particles.bonds['Hidden'][0]),1)

    def test_long_trajectory_direct_random_access(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'long.xtc';data=(D/'demo.xtc').read_bytes()
            path.write_bytes(data*5000)
            p=build_pipeline(D/'demo.gro',path,load_local(D/'demo.top'),topology_bonds=False)
            self.assertEqual(p.num_frames,15000)
            first=np.array(p.compute(0).particles.positions,copy=True)
            end=p.compute(14999)
            np.testing.assert_allclose(end.particles.positions[:,2]-first[:,2],1,atol=1e-5)
            self.assertIsNone(end.particles.bonds)
            np.testing.assert_allclose(p.compute(0).particles.positions,first)

class TestAnalysisScope(unittest.TestCase):
    def test_hidden_particles_deleted_before_analysis_and_reversible(self):
        from engine import analysis_scope,PARTICLE_INDEX
        top=load_local(D/'demo.top')
        p=build_pipeline(D/'demo.gro',D/'demo.xtc',top)
        mask=np.array([False]*6+[True]*3)
        p.modifiers.append(analysis_scope(mask,(),True))
        p.modifiers.append(make_modifier('Construct surface',{'radius':5.,'smoothing_level':0,'only_selected':True}))
        for frame in (0,2):
            d=p.compute(frame)
            self.assertEqual(d.particles.count,6)
            np.testing.assert_array_equal(d.particles['Selection'],np.ones(6))
            self.assertEqual(d.particles.bonds.count,4)
            self.assertTrue(d.surfaces)
        del p.modifiers[-1]
        p.modifiers.append(make_modifier('Select by expression',{'expression':'ParticleType == 1'}))
        d=p.compute(2)
        np.testing.assert_array_equal(d.particles['Selection'],[1,0,0,1,0,0])
        p.modifiers[-2]=analysis_scope(mask,((2,2),),True)
        d=p.compute(2)
        np.testing.assert_array_equal(d.particles[PARTICLE_INDEX],[3,4,5])
        self.assertEqual(d.particles.bonds.count,2)
        p.modifiers[-2]=analysis_scope(mask,(),False)
        self.assertEqual(p.compute(0).particles.count,9)

class TestParticleTransparency(unittest.TestCase):
    def test_per_type_transparency_and_modifier_override(self):
        from engine import display_groups, FF_MODE
        top=load_local(D/'demo.top')
        groups=display_groups(gro_names(D/'demo.gro'),top)
        p=build_pipeline(D/'demo.gro',D/'demo.xtc',top,groups=groups)
        def set_transparency(frame,data):
            data.particles_.create_property('Transparency',data=np.full(data.particles.count,.2))
        p.modifiers.append(set_transparency)
        styles={1:((1.,0.,0.),2.,.75),2:((0.,1.,0.),2.,0.)}
        p.modifiers.append(style_function(styles,.9,False,False,display_property=groups[FF_MODE]['property'],modifier_colors=True))
        for frame in (0,2):
            d=p.compute(frame)
            np.testing.assert_allclose(d.particles['Transparency'],[.75,0,.2,.75,0,.2,.2,.2,.2],atol=1e-6)
            self.assertEqual(d.particles.count,9)
        p.modifiers[-1]=style_function({1:((1.,0.,0.),2.,1.)},.9,False,False)
        np.testing.assert_allclose(p.compute(2).particles['Transparency'],[1,.2,.2,1,.2,.2,.2,.2,.2])
