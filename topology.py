"""Read the connectivity subset of GROMACS TOP/ITP, failing on ambiguity."""
from dataclasses import dataclass, field
from pathlib import Path
import re
import numpy as np

@dataclass
class Molecule:
    atoms: list = field(default_factory=list)
    bonds: list = field(default_factory=list)

@dataclass
class Topology:
    names: list
    types: list
    molecule_ids: np.ndarray
    pairs: np.ndarray
    qualified_names: list = field(default_factory=list)
    molecule_types: list = field(default_factory=list)

def preprocess(path, read, resolve, defines=(), stack=()):
    macros = {x.split('=', 1)[0]: x.split('=', 1)[1] if '=' in x else '1' for x in defines}
    def expand(p, chain):
        if p in chain or len(chain)>=128:
            raise ValueError(f'Circular include or include depth exceeded: {p}')
        active = True
        levels = []
        for n, raw in enumerate(read(p).splitlines(), 1):
            line = raw.split(';', 1)[0].strip()
            if not line: continue
            if line.startswith('#'):
                directive = line[1:].strip().split(None, 1)
                k, arg = directive[0], directive[1].strip() if len(directive)>1 else ''
                if k in ('ifdef','ifndef','if'):
                    if k=='if':
                        m = re.fullmatch(r'(!?)\s*defined\s*\(?\s*(\w+)\s*\)?',arg)
                        if not m: raise ValueError(f'{p}:{n}: unsupported #if; use gmx grompp -pp.')
                        cond = (m[2] in macros) != bool(m[1])
                    else: cond = (arg in macros) == (k=='ifdef')
                    levels.append((active,cond,False)); active = active and cond
                elif k=='else':
                    if not levels or levels[-1][2]: raise ValueError(f'{p}:{n}: invalid #else')
                    parent, cond, _ = levels[-1]; levels[-1]=(parent,cond,True); active=parent and not cond
                elif k=='endif':
                    if not levels: raise ValueError(f'{p}:{n}: stray #endif')
                    active=levels.pop()[0]
                elif active:
                    if k=='include':
                        m=re.fullmatch(r'["<]([^">]+)[">]',arg)
                        if not m: raise ValueError(f'{p}:{n}: invalid include')
                        yield from expand(resolve(p,m[1]),(*chain,p))
                    elif k=='define':
                        bits=arg.split(None,1)
                        if not bits or not re.fullmatch(r'\w+',bits[0]): raise ValueError(f'{p}:{n}: unsupported macro')
                        macros[bits[0]]=bits[1] if len(bits)>1 else '1'
                    elif k=='undef': macros.pop(arg,None)
                    else: raise ValueError(f'{p}:{n}: unsupported #{k}; use gmx grompp -pp.')
                continue
            if active:
                for _ in range(10 if macros else 0):
                    expanded=re.sub(r'\b[A-Za-z_]\w*\b',lambda m:macros.get(m[0],m[0]),line)
                    if expanded==line: break
                    line=expanded
                yield p,n,line
        if levels: raise ValueError(f'{p}: unclosed conditional')
    yield from expand(path,stack)

def parse(lines, copies=1, max_atoms=None):
    molecules={}; composition=[]; section=''; mol=None
    for path,n,line in lines:
        try:
            if line.startswith('['):
                section=line.strip('[] ').lower()
                if section=='intermolecular_interactions': raise ValueError('Intermolecular interactions are not supported.')
                continue
            fields=line.split()
            if section=='moleculetype':
                name=fields[0]
                if name in molecules: raise ValueError(f'Duplicate molecule {name}')
                mol=molecules[name]=Molecule()
            elif section=='atoms':
                if mol is None: raise ValueError('Atoms without moleculetype')
                i=int(fields[0])
                if i!=len(mol.atoms)+1: raise ValueError('Expected sequential atom numbers')
                mol.atoms.append((fields[4],fields[1]))
            elif section in ('bonds','constraints'):
                if mol is None: raise ValueError('Bonds without moleculetype')
                mol.bonds.append((int(fields[0])-1,int(fields[1])-1))
            elif section=='settles':
                # GROMACS SETTLE: oxygen followed by two hydrogen atoms.
                i=int(fields[0])-1; mol.bonds.extend([(i,i+1),(i,i+2)])
            elif section=='molecules':
                composition.append((fields[0],int(fields[1])))
        except (IndexError,ValueError,AttributeError) as e:
            raise ValueError(f'{path}:{n}: {e}') from e
    if not composition:
        if len(molecules)!=1: raise ValueError('ITP without [molecules] must contain exactly one molecule type.')
        composition=[(next(iter(molecules)),copies)]
    names=[]; types=[]; qualified=[]; molecule_types=[]; ids=[]; pairs=[]; mid=0
    for name,count in composition:
        if name not in molecules or count<0: raise ValueError(f'Invalid molecule entry: {name} {count}')
        mol=molecules[name]; size=len(mol.atoms)
        if not size: raise ValueError(f'Empty molecule {name}')
        local=sorted(set(tuple(sorted((i,j))) for i,j in mol.bonds))
        if any(i<0 or j>=size or i==j for i,j in local): raise ValueError(f'Invalid bond in {name}')
        if max_atoms is not None and len(names)+size*count>max_atoms: raise ValueError('Topology has more atoms than coordinates.')
        offset=len(names)
        names.extend([a[0] for a in mol.atoms]*count); types.extend([a[1] for a in mol.atoms]*count)
        qualified.extend([f'{name} / {a[0]}' for a in mol.atoms]*count)
        molecule_types.extend([name]*(size*count))
        ids.append(np.repeat(np.arange(mid+1,mid+count+1,dtype=np.int64),size)); mid+=count
        if local and count:
            arr=np.asarray(local,dtype=np.int64)
            pairs.append((arr[None,:,:]+(offset+np.arange(count)*size)[:,None,None]).reshape(-1,2))
    return Topology(names,types,np.concatenate(ids) if ids else np.empty(0,dtype=np.int64),np.concatenate(pairs) if pairs else np.empty((0,2),dtype=np.int64),qualified,molecule_types)

def load_local(path, includes=(), defines=(), copies=1, max_atoms=None, overrides=None):
    overrides=overrides or {}
    def resolve(parent,name):
        dirs=[Path(x).expanduser() for x in includes]
        candidates=[parent.parent/name,*[d/name for d in dirs],*[d/Path(name).name for d in dirs]]
        for p in candidates:
            if p.is_file():return p.resolve()
        if Path(name).name in overrides:return Path(overrides[Path(name).name]).resolve()
        raise FileNotFoundError(f'{name} included from {parent}\nTried:\n'+ '\n'.join(str(p) for p in candidates))
    return parse(preprocess(Path(path).resolve(),lambda p:p.read_text(encoding='utf-8-sig'),resolve,defines),copies,max_atoms)

def gro_count(path):
    with open(path,encoding='utf-8',errors='replace') as f:
        f.readline();return int(f.readline())

class GroLabels(list):
    """GRO atom names plus residue names and 1-based contiguous residue IDs."""
    def __init__(self, names, residue_names, residue_ids):
        super().__init__(names);self.residue_names=residue_names;self.residue_ids=residue_ids

def gro_names(path):
    with open(path,encoding='utf-8',errors='replace') as f:
        f.readline(); count=int(f.readline())
        result=[];residues=[];ids=np.empty(count,dtype=np.int64);last=None;rid=0
        for i in range(count):
            line=f.readline()
            if len(line)<20:raise ValueError(f'Invalid GRO atom line {i+3}')
            residue=line[5:10].strip()
            key=(line[:5],residue)
            if key!=last:rid+=1;last=key
            result.append(line[10:15].strip())
            residues.append(residue);ids[i]=rid
    return GroLabels(result,residues,ids)

def validate(top, names):
    if len(top.names)!=len(names): raise ValueError(f'Atom count mismatch: topology {len(top.names)}, GRO {len(names)}.')
    # GRO truncates atom names to five characters.
    for i,(a,b) in enumerate(zip(top.names,names)):
        if a[:5]!=b: raise ValueError(f'Atom order/name mismatch at atom {i+1}: TOP {a}, GRO {b}. Use matching files.')
