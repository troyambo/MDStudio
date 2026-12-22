from pathlib import Path
import numpy as np
import colorsys, re
import ovito
from ovito.io import import_file
from ovito import modifiers as m, vis
from ovito.data import ParticleType
from ovito.pipeline import Pipeline
from topology import gro_names, validate

PALETTE={'W':(.28,.62,.90),'C1':(.78,.70,.49),'SC1':(.94,.65,.25),'SN3a':(.35,.82,.64),'TP1':(.93,.35,.38)}
EXTRA_COLORS=[(.22,.53,.81),(.95,.58,.19),(.37,.68,.42),(.84,.28,.36),(.55,.39,.76),(.20,.68,.70),(.76,.48,.25),(.61,.61,.66)]
GRO_RES_MODE='Molecule type (GRO residue)'
TOP_MOL_MODE='Molecule type (TOP)'
GRO_MODE='Bead name (GRO)'
MOLECULE_INDEX='MDStudio molecule index'
PARTICLE_INDEX='MDStudio particle index'
FF_MODE='Force-field type (TOP)'
MOL_MODE='Molecule / bead name (TOP)'

def pack_group(names, prop):
    mapping={name:i+1 for i,name in enumerate(dict.fromkeys(names))}
    ids=np.fromiter((mapping[name] for name in names),dtype=np.int32,count=len(names))
    return dict(property=prop,names={i:name for name,i in mapping.items()},ids=ids)

def display_groups(gro_labels,topology=None):
    groups={}
    if hasattr(gro_labels,'residue_names'):
        groups[GRO_RES_MODE]=pack_group(gro_labels.residue_names,'MDStudio GRO residue group')
    groups[GRO_MODE]=pack_group(gro_labels,'MDStudio GRO group')
    if topology is not None:
        if topology.molecule_types:groups[TOP_MOL_MODE]=pack_group(topology.molecule_types,'MDStudio TOP molecule type group')
        groups[FF_MODE]=pack_group(topology.types,'MDStudio FF group')
        if topology.qualified_names:
            groups[MOL_MODE]=pack_group(topology.qualified_names,'MDStudio molecule bead group')
    return groups

def default_styles(group):
    def color(name,i):
        key=name.upper()
        if key in ('W','WAT','SOL','HOH','WATER'):return (.28,.62,.90)
        if key in ('DOD','DODC','DODE','DODECANE','C12','NC12','OIL'):return (.92,.66,.24)
        if key.startswith('SURF') or re.fullmatch(r'C\d+E\d+',key):return (.37,.70,.44)
        if group['property'] in ('MDStudio GRO residue group','MDStudio TOP molecule type group'):
            return [(.58,.38,.76),(.85,.30,.39),(.20,.68,.68),(.67,.59,.30),(.55,.55,.60)][(i-1)%5]
        return PALETTE.get(name,EXTRA_COLORS[(i-1)%len(EXTRA_COLORS)])
    return {i:(color(name,i),2.3) for i,name in group['names'].items()}

def parse_molecule_ids(text,maximum):
    text=text.strip()
    if not text:return ()
    spans=[]
    for part in text.split(','):
        m=re.fullmatch(r'\s*(\d+)\s*(?:-\s*(\d+)\s*)?',part)
        if not m:raise ValueError('Use numbers or ranges separated by commas, e.g. 1, 5, 10-20.')
        a=int(m[1]);b=int(m[2] or a)
        if a<1 or b<a or b>maximum:raise ValueError(f'Molecule numbers must be between 1 and {maximum}.')
        spans.append((a,b))
    merged=[]
    for a,b in sorted(spans):
        if merged and a<=merged[-1][1]+1:merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
        else:merged.append((a,b))
    return tuple(merged)

def molecule_mask(ids,spans):
    starts=np.array([a for a,b in spans],dtype=np.int64)
    ends=np.array([b for a,b in spans],dtype=np.int64)
    idx=np.searchsorted(starts,ids,side='right')-1
    return (idx>=0)&(ids<=ends[np.maximum(idx,0)])

ID_COLORS=np.array([colorsys.hsv_to_rgb((i*.61803398875)%1,.62,.85) for i in range(64)],dtype=np.float32)

def build_pipeline(gro, xtc=None, topology=None, gro_labels=None, groups=None, previous=None, reuse_trajectory=False, topology_bonds=True, smooth_window=None):
    if gro_labels is None:gro_labels=gro_names(gro)
    if groups is None:groups=display_groups(gro_labels,topology)
    if topology is not None:
        if not str(gro).lower().endswith('.gro'): raise ValueError('A matching GRO is required for topology validation.')
        validate(topology,gro_labels)
    pipe=Pipeline(source=previous.source) if previous is not None else import_file(str(gro))
    # OVITO otherwise redraws intermediate stages before the final visibility
    # mask and radii are applied (particularly during temporal smoothing).
    pipe.preliminary_updates=False
    original=pipe.source.compute(0)
    if original.particles is None: raise ValueError('No particles.')
    count=original.particles.count
    if xtc:
        traj=next((mod for mod in previous.modifiers if isinstance(mod,m.LoadTrajectoryModifier)),None) if previous is not None and reuse_trajectory else None
        if traj is None:
            traj=m.LoadTrajectoryModifier()
            # One trajectory source load only; XTC has no types/order metadata.
            traj.source.load([str(x) for x in xtc] if isinstance(xtc,(tuple,list)) else str(xtc))
            if traj.source.compute(0).particles.count!=count:raise ValueError('XTC and GRO particle counts differ.')
        pipe.modifiers.append(traj)
        if smooth_window is not None:
            smooth=m.SmoothTrajectoryModifier(window_size=max(2,int(smooth_window)),minimum_image_convention=True)
            smooth.enabled=smooth_window>1 and pipe.num_frames>1
            pipe.modifiers.append(smooth)
    canonical=groups[FF_MODE] if topology is not None else groups[GRO_MODE]
    pairs=topology.pairs if topology is not None else None
    molecule_index=topology.molecule_ids if topology is not None else (gro_labels.residue_ids if hasattr(gro_labels,'residue_ids') else np.arange(1,count+1,dtype=np.int64))
    particle_index=np.arange(count,dtype=np.int64)
    def add_topology(frame,data):
        p=data.particles_
        if p.count!=count:raise ValueError('Trajectory particle count changed.')
        prop=p.create_property('Particle Type',data=canonical['ids'])
        prop.types.clear()
        for i,name in canonical['names'].items():
            prop.types.append(ParticleType(id=i,name=name,color=PALETTE.get(name,EXTRA_COLORS[(i-1)%len(EXTRA_COLORS)]),radius=2.3))
        for group in groups.values():
            p.create_property(group['property'],data=group['ids'])
        p.create_property(MOLECULE_INDEX,data=molecule_index)
        p.create_property(PARTICLE_INDEX,data=particle_index)
        if topology is not None:
            p.create_property('Molecule Identifier',data=topology.molecule_ids)
    pipe.modifiers.append(add_topology)
    if topology is not None:
        def add_bonds(frame,data):
            if not len(pairs):return
            p=data.particles_
            bonds=p.create_bonds(count=len(pairs),vis_params={'width':0.9})
            bonds.create_property('Topology',data=pairs)
            if data.cell is not None:
                images=np.empty((len(pairs),3),dtype=np.int32)
                pos=p.positions
                for start in range(0,len(pairs),131072):
                    part=pairs[start:start+131072]
                    _,images[start:start+len(part)]=data.cell.delta_vector(pos[part[:,0]],pos[part[:,1]],return_pbcvec=True)
                # OVITO stores signed int8 shifts. Avoid silent overflow for unwrapped coordinates.
                bonds.create_property('Periodic Image',data=np.clip(images,-127,127).astype(np.int8))
        stage=m.PythonModifier(function=add_bonds)
        stage.enabled=topology_bonds
        pipe.modifiers.append(stage)
    return pipe

def analysis_scope(particle_hidden=None, molecule_spans=(), enabled=True):
    """An independent, reversible filter on the analysis pipeline, not the source.
    It runs after topology/trajectory stages and BEFORE every user modifier.
    OVITO remaps bonds and references when deleting particle elements.
    """
    mask=np.asarray(particle_hidden,dtype=bool).copy() if particle_hidden is not None else None
    spans=tuple(tuple(span) for span in molecule_spans)
    def apply(frame,data):
        if not enabled or data.particles is None:return
        p=data.particles_
        hidden=np.zeros(p.count,dtype=bool)
        if mask is not None and mask.size:
            hidden |= mask[np.asarray(p[PARTICLE_INDEX])]
        if spans:
            hidden |= ~molecule_mask(np.asarray(p[MOLECULE_INDEX]),spans)
        if 'Hidden' in p:hidden |= np.asarray(p['Hidden'])!=0
        if np.any(hidden):p.delete_elements(hidden)
        # Seed selection; a subsequent expression/invert/clear modifier can replace it.
        p.create_property('Selection',data=np.ones(p.count,dtype=np.int32))
    return apply

def viewport_data(data, auto_selection=False):
    """Suppress only the automatic selection tint in the display copy.
    The real analysis output (including Selection) is preserved.
    """
    if auto_selection and data.particles is not None and 'Selection' in data.particles:
        data=data.clone()
        del data.particles_['Selection']
    return data

def style_values(style):
    """Read legacy (RGB, radius) and new (RGB, radius, transparency) styles.
    OVITO transparency runs from 0 (opaque) to 1 (invisible).
    """
    return tuple(style[0]),float(style[1]),float(np.clip(style[2],0.,1.)) if len(style)>2 else 0.

def apply_group_transparency(p,indices,lookup):
    values=lookup[indices]
    explicit=np.isfinite(values)
    if not np.any(explicit):return
    # Unconfigured groups retain any Transparency provided by an analysis modifier.
    result=np.array(p['Transparency'],copy=True) if 'Transparency' in p else np.zeros(p.count,dtype=np.float32)
    result[explicit]=values[explicit]
    p.create_property('Transparency',data=result)

def style_function(styles, bond_width, show_bonds, show_cell, hidden_types=(), display_property=None, modifier_colors=False, molecule_spans=(), color_by_molecule=False, particle_hidden=None, bond_limit=None, show_periodic=False):
    styles=dict(styles); hidden_types=tuple(hidden_types)
    mask=np.asarray(particle_hidden,dtype=bool).copy() if particle_hidden is not None and np.any(particle_hidden) else None
    all_hidden=mask is not None and bool(mask.all())
    if display_property and styles:
        maximum=max(styles)
        colors=np.full((maximum+1,3),.65,dtype=np.float32)
        radii=np.full(maximum+1,2.3,dtype=np.float32)
        transparency=np.full(maximum+1,np.nan,dtype=np.float32)
        for i,entry in styles.items():
            color,radius,t=style_values(entry)
            colors[i]=color;radii[i]=radius
            if len(entry)>2:transparency[i]=t
        explicit_transparency=bool(np.isfinite(transparency).any())
    def apply(frame,data):
        if data.particles is not None:
            p=data.particles_
            # An entirely hidden original system also hides replicated descendants.
            # Keep particle/bond data intact for explicit analysis; don't allocate colors/radii
            # or compute a display-only bond mask for a blank scene.
            if all_hidden and PARTICLE_INDEX in p:
                p.create_property('Hidden',data=np.ones(p.count,dtype=np.int32))
                if p.bonds is not None:p.bonds.vis.enabled=False
                if data.cell is not None:data.cell.vis.enabled=False
                return
            if display_property:
                idx=np.asarray(p[display_property])
                if styles:
                    # Vectorized group lookups, no Python loop over particles.
                    safe=idx if len(idx)==0 or (idx.min()>=0 and idx.max()<=maximum) else np.where((idx>=0)&(idx<=maximum),idx,0)
                    if not modifier_colors or 'Color' not in p:p.create_property('Color',data=colors[safe])
                    p.create_property('Radius',data=radii[safe])
                    if explicit_transparency:apply_group_transparency(p,safe,transparency)
                if hidden_types:
                    hidden=np.isin(idx,hidden_types)
                    if 'Hidden' in p:hidden |= np.asarray(p['Hidden'])!=0
                    p.create_property('Hidden',data=hidden.astype(np.int32))
            elif p.particle_types is not None:
                t=p.particle_types_
                for i,entry in styles.items():
                    color,radius,_=style_values(entry)
                    if i not in {typ.id for typ in t.types}: continue
                    typ=t.type_by_id_(i)
                    if typ is not None: typ.color=color; typ.radius=radius
                # Legacy callers without a display property still support transparency.
                explicit={i:style_values(entry)[2] for i,entry in styles.items() if len(entry)>2}
                if explicit:
                    indices=np.asarray(p.particle_types)
                    result=np.array(p['Transparency'],copy=True) if 'Transparency' in p else np.zeros(p.count,dtype=np.float32)
                    for i,t in explicit.items():result[indices==i]=t
                    p.create_property('Transparency',data=result)
                if hidden_types:
                    hidden=np.isin(p.particle_types,hidden_types)
                    if 'Hidden' in p: hidden |= np.asarray(p['Hidden'])!=0
                    p.create_property('Hidden',data=hidden.astype(np.int32))
            if (molecule_spans or color_by_molecule) and MOLECULE_INDEX in p:
                ids=np.asarray(p[MOLECULE_INDEX])
                if color_by_molecule:p.create_property('Color',data=ID_COLORS[(ids-1)%len(ID_COLORS)])
                if molecule_spans:
                    hidden=~molecule_mask(ids,molecule_spans)
                    if 'Hidden' in p:hidden |= np.asarray(p['Hidden'])!=0
                    p.create_property('Hidden',data=hidden.astype(np.int32))
            if mask is not None:
                hidden=mask[np.asarray(p[PARTICLE_INDEX])]
                if 'Hidden' in p:hidden |= np.asarray(p['Hidden'])!=0
                p.create_property('Hidden',data=hidden.astype(np.int32))
            if p.bonds is not None:
                p.bonds.vis.width=bond_width; p.bonds.vis.enabled=show_bonds
                if show_bonds and bond_limit is not None:
                    filter_display_bonds(data,p,bond_limit,show_periodic)
        if data.cell is not None: data.cell.vis.enabled=show_cell
    return apply

def filter_display_bonds(data,p,limit,show_periodic=False):
    """Refresh the display mask and PBC shifts after all geometry modifiers.
    Never delete physical topology or invent bonds between neighboring molecules.
    """
    b=p.bonds_;pairs=np.asarray(b.topology);positions=p.positions
    hidden=np.zeros(len(pairs),dtype=bool)
    images=np.zeros((len(pairs),3),dtype=np.int8)
    if 'Hidden' in b:hidden |= np.asarray(b['Hidden'])!=0
    particle_hidden=np.asarray(p['Hidden'])!=0 if 'Hidden' in p else None
    for start in range(0,len(pairs),131072):
        end=min(start+131072,len(pairs));part=pairs[start:end]
        a=positions[part[:,0]];z=positions[part[:,1]]
        if data.cell is not None:
            delta,shift=data.cell.delta_vector(a,z,return_pbcvec=True)
            hidden[start:end] |= np.any(np.abs(shift)>127,axis=1)
            if not show_periodic:hidden[start:end] |= np.any(shift!=0,axis=1)
            images[start:end]=np.clip(shift,-127,127)
        else:delta=z-a
        hidden[start:end] |= (~np.isfinite(delta).all(axis=1)) | (np.einsum('ij,ij->i',delta,delta)>limit*limit)
        if particle_hidden is not None:hidden[start:end] |= particle_hidden[part[:,0]] | particle_hidden[part[:,1]]
    b.create_property('Periodic Image',data=images)
    b.create_property('Hidden',data=hidden.astype(np.int8))

# Parameters use native OVITO units: angstrom, not nm.
SPECS={
 'Wrap periodic images':('WrapPeriodicImagesModifier',{}),
 'Unwrap trajectories':('UnwrapTrajectoriesModifier',{}),
 'Create bonds (cutoff)':('CreateBondsModifier',{'cutoff':5.0}),
 'Slice':('SliceModifier',{'normal':[0,0,1],'distance':0.0,'slab_width':0.0,'inverse':False}),
 'Select by expression':('ExpressionSelectionModifier',{'expression':'ParticleType == 1'}),
 'Invert selection':('InvertSelectionModifier',{}),
 'Clear selection':('ClearSelectionModifier',{}),
 'Delete selected':('DeleteSelectedModifier',{}),
 'Hide selected':('HideSelectedModifier',{}),
 'Assign color':('AssignColorModifier',{'color':[1.0,0.3,0.1],'keep_selection':True}),
 'Color by type':('ColorByTypeModifier',{}),
 'Color coding':('ColorCodingModifier',{'property':'Position.Z','start_value':0.0,'end_value':100.0}),
 'Cluster analysis':('ClusterAnalysisModifier',{'cutoff':6.0,'sort_by_size':True,'only_selected':False}),
 'Construct surface':('ConstructSurfaceModifier',{'radius':5.0,'smoothing_level':8,'only_selected':False}),
 'Replicate':('ReplicateModifier',{'num_x':2,'num_y':1,'num_z':1}),
 'Coordination analysis / RDF':('CoordinationAnalysisModifier',{'cutoff':10.0,'number_of_bins':100}),
 'Spatial binning':('SpatialBinningModifier',{'property':'Position.Z','bin_count_x':50}),
 'Compute property':('ComputePropertyModifier',{'output_property':'Custom','expressions':['Position.Z']}),
}
def make_modifier(name, params):
    klass,_=SPECS[name]
    return getattr(m,klass)(**params)

def renderers():
    return {key:getattr(vis,cls,None) for key,cls in [('Standard','StandardRenderer'),('Tachyon','TachyonRenderer'),('OSPRay','OSPRayRenderer'),('VisRTX','VisRTXRenderer')]}

def renderer(name):
    cls=renderers()[name]
    if cls is None: raise RuntimeError(f'{name} unavailable in this OVITO package.')
    return cls(ambient_occlusion=True,shadows=True) if name=='Tachyon' else cls()
