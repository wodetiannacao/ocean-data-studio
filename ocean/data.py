"""Read-only adapters: labelled variables, no in-place changes."""
from __future__ import annotations
import threading
NATIVE_READ_LOCK=threading.RLock()
import io, re, zipfile, csv, itertools, math, datetime, contextlib
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.io import loadmat, whosmat

MAX_CELLS=1_000_000
MAX_UNPACK=128*1024**2
class Problem(ValueError): pass

def plain(a):
    if isinstance(a,bytes):return a.decode("utf8","replace")
    if isinstance(a,(list,tuple,np.ndarray)): return [plain(b) for b in np.asarray(a).ravel()[:100]]
    if isinstance(a,(np.integer,int)):return int(a)
    if isinstance(a,(np.floating,float)):return float(a) if np.isfinite(a) else None
    return str(a)

ALIASES={"time":["time","timestamp","datetime","date","juld","mtime","时间","日期"],"depth":["depth","dep","z","深度"],"pressure":["pressure","pres","p","压强","压力"],"temperature":["temperature","temp","thetao","sea_water_temperature","温度","水温"],"salinity":["salinity","salt","psal","so","盐度"],"lon":["lon","longitude","long","经度"],"lat":["lat","latitude","纬度"],"u":["u","uo","uvel","eastward_sea_water_velocity","东向流速"],"v":["v","vo","vvel","northward_sea_water_velocity","北向流速"]}

def role(name,attrs,shape=None):
    words=[name.split('/')[-1].lower().strip(),str(attrs.get('standard_name','')).lower()]
    unit=str(attrs.get('units','')).lower().replace(' ','_');axis=str(attrs.get('axis','')).upper()
    if 'grid_mapping_name' in attrs or words[0] in ('crs','spatial_ref','grid_mapping'):return 'crs'
    if words[1] in ('longitude',) or unit in ('degrees_east','degree_east','degrees_e','degree_e','degreese','degreee'):return 'lon'
    if words[1] in ('latitude',) or unit in ('degrees_north','degree_north','degrees_n','degree_n','degreesn','degreen'):return 'lat'
    if ' since ' in str(attrs.get('units','')).lower() or axis=='T':return 'time'
    if words[1] in ('sea_floor_depth_below_geoid','sea_floor_depth_below_sea_level','sea_floor_depth_below_sea_surface','height_above_reference_ellipsoid','height_above_mean_sea_level','bedrock_altitude') or words[0] in ('elevation','bathymetry','topography','bed','bedrock','地形','高程','水深地形'):return 'elevation'
    for k,lst in ALIASES.items():
        if any(w in lst for w in words):
            # A 2-D z field is never the 1-D vertical coordinate.
            if k=='depth' and shape is not None and len(shape)!=1:return ''
            return k
    if words[1] in ('sea_water_pressure','sea_water_pressure_due_to_sea_water'):return 'pressure'
    if axis=='Z' and (shape is None or len(shape)==1):
        if unit in ('pa','hpa','kpa','bar','dbar','decibar','decibars'):return 'pressure'
        if unit in ('m','cm','mm','km','meter','meters','metre','metres') or str(attrs.get('positive','')).lower() in ('up','down'):return 'depth'
    return ''

def dimension_identity(v):
    return tuple(getattr(v,'dim_ids',v.dims))

def grid_candidates(vs):
    # Metadata-only detection. Never read the large field to determine shape.
    xx=[v for v in vs.values() if len(v.shape)==1 and role(v.name,v.attrs,v.shape)=='lon']
    yy=[v for v in vs.values() if len(v.shape)==1 and role(v.name,v.attrs,v.shape)=='lat']
    # MATLAB arrays may lack dimension labels. Infer only a unique rectilinear
    # layout with different longitude/latitude lengths; ambiguous equal-size
    # axes are deliberately not guessed. Restrict inference to generic shapes.
    if len(xx)==len(yy)==1:
        x,y=xx[0],yy[0]
        generic=lambda v:bool(v.dims) and all(re.fullmatch(r'axis\d+',d) for d in v.dims) and not getattr(v,'labelled_dims',False)
        if x.shape!=y.shape and generic(x) and generic(y):
            candidates=[]
            for z in vs.values():
                if generic(z) and len(z.shape)>=2 and z.shape.count(x.shape[0])==z.shape.count(y.shape[0])==1:
                    candidates.append(z)
            if candidates:
                x.dims=[x.name];y.dims=[y.name]
                x.dim_ids=tuple(x.dims);y.dim_ids=tuple(y.dims)
                for z in candidates:
                    z.dims=[x.name if n==x.shape[0] else y.name if n==y.shape[0] else d for d,n in zip(z.dims,z.shape)]
                    z.dim_ids=tuple(z.dims);z.grid_inferred=True
    for z in vs.values():
        if len(z.shape)<2 or role(z.name,z.attrs,z.shape)=='crs':continue
        zz=dimension_identity(z);items=[]
        for x in xx:
            for y in yy:
                dx,dy=dimension_identity(x)[0],dimension_identity(y)[0]
                if dx==dy or zz.count(dx)!=1 or zz.count(dy)!=1:continue
                ix,iy=zz.index(dx),zz.index(dy)
                if z.shape[ix]!=x.shape[0] or z.shape[iy]!=y.shape[0]:continue
                items.append(dict(x=x.name,y=y.name,x_dim=z.dims[ix],y_dim=z.dims[iy],
                                  shape=[y.shape[0],x.shape[0]],transpose=ix<iy,
                                  inferred=bool(getattr(z,'grid_inferred',False))))
                if len(items)>=16:break
            if len(items)>=16:break
        if items:z.grid_candidates=items

class Var:
    def __init__(self,name,dims,shape,dtype,attrs,reader):
        self.name,self.dims,self.shape,self.dtype,self.attrs,self.reader=name,list(dims),tuple(shape),str(dtype),attrs,reader
    def meta(self):
        r=role(self.name,self.attrs,self.shape);c=getattr(self,'grid_candidates',[])
        unit=str(self.attrs.get('units','')).strip().lower()
        terrain=bool(re.search(r'\b(elevation|bathymetry|topography|bedrock|seafloor|sea floor|bed elevation)\b',str(self.attrs.get('long_name','')),re.I))
        if c and self.name.split('/')[-1].lower()=='z' and not r and (unit in ('m','cm','mm','km','meter','meters','metre','metres') or terrain):r='elevation'
        return dict(name=self.name,dims=self.dims,shape=self.shape,dtype=self.dtype,attrs=self.attrs,role=r,grid_candidates=c)
    def take_preserved(self,ranges=None):
        ranges=ranges or {}; ix=[]
        for d,n in zip(self.dims,self.shape):
            v=ranges.get(d, [0,n,1])
            if not isinstance(v,list) or len(v) not in (2,3):raise Problem('每个维度范围格式：[起点, 终点(不含), 步长]')
            a,b,s=[int(x) for x in (v if len(v)==3 else [*v,1])]
            if not(0<=a<=b<=n and s>0):raise Problem(f'{d} 的索引超界或步长无效')
            ix.append(slice(a,b,s))
        if math.prod(len(range(x.start,x.stop,x.step)) for x in ix)>MAX_CELLS:raise Problem('选区超过 100 万值，请缩小范围或增加步长')
        return self.reader(tuple(ix))
    def take(self,ranges=None):
        val=self.take_preserved(ranges)
        if np.ma.isMaskedArray(val):
            if not np.any(np.ma.getmaskarray(val)):return np.asarray(val.data)
            if val.dtype.kind in 'biuf':val=val.astype(float).filled(np.nan)
            elif val.dtype.kind in 'Mm':
                a=np.array(val.data,copy=True);a[np.ma.getmaskarray(val)]=np.asarray('NaT',dtype=a.dtype);val=a
            else:
                a=np.array(val.data,dtype=object,copy=True);a[np.ma.getmaskarray(val)]=None;val=a
        return np.asarray(val)

def add_array(out,name,a,attrs=None,dims=None):
    a=np.asarray(a)
    if a.dtype.kind not in 'biufSUOMm':return
    # A MATLAB column/row vector represents a single series. Keep matrices unsqueezed.
    if dims is None and a.ndim==2 and 1 in a.shape:a=a.reshape(-1,order='F')
    dims=dims if dims is not None else [f'axis{i}' for i in range(a.ndim)]
    out[name]=Var(name,dims,a.shape,a.dtype,attrs or {},lambda ix,a=a:a[ix])

def _xlsx_guard(path):
    with zipfile.ZipFile(path) as z:
        if len(z.infolist())>3000 or sum(x.file_size for x in z.infolist())>MAX_UNPACK:raise Problem('工作簿解压后超过安全限制')
def _table(path,out,sheet,settings=None):
    from .tableio import read_table,derived_time,time_name
    opts=dict(settings or {})
    if sheet:opts['sheet']=sheet
    df,cfg,sheets=read_table(path,opts)
    for n in df:
        col=df[n]
        if str(col.dtype) in ('Int64','UInt64'):
            dtype=np.dtype('i8' if str(col.dtype)=='Int64' else 'u8')
            a=np.ma.array(col.to_numpy(dtype=dtype,na_value=0),mask=col.isna().to_numpy())
            out[str(n)]=Var(str(n),['record'],a.shape,dtype,{},lambda ix,a=a:a[ix]);continue
        a=col.to_numpy()
        if a.dtype.kind=='O':a=df[n].map(lambda x: None if pd.isna(x) else str(x)).to_numpy()
        add_array(out,str(n),a,dims=['record'])
    if cfg['time_mode']!='none':
        name=time_name(df)
        out[name]=Var(name,['record'],(len(df),),'object',{'standard_name':'time','long_name':'导入时派生的时间坐标（原列保留）'},lambda ix:derived_time(df.iloc[ix[0]],cfg))
    return sheets

def _classic(path,out):
    for n,sh,_ in whosmat(path):
        if math.prod(sh)>MAX_CELLS:raise Problem('普通 MAT 的变量过大，请按变量拆分或转换为 NC')
    mat=loadmat(path,struct_as_record=False,squeeze_me=False)
    todo=[(k,v,0) for k,v in mat.items() if not k.startswith('__')]; size=0
    while todo:
        n,a,level=todo.pop()
        if level>16 or len(out)+len(todo)>4096:raise Problem('MAT 嵌套过深或变量过多')
        if hasattr(a,'_fieldnames'):
            todo.extend((f'{n}/{k}',getattr(a,k),level+1) for k in a._fieldnames);continue
        a=np.asarray(a)
        if a.dtype.kind=='O':
            if a.size>4096:raise Problem('MAT 引用过多，请拆分文件')
            todo.extend(((n if a.size==1 else f'{n}[{i}]'),v,level+1) for i,v in enumerate(a.ravel(order='F')));continue
        size+=a.nbytes
        if size>MAX_UNPACK:raise Problem('MAT 解压数据过大')
        add_array(out,n,a)

def _hmat(path,out,stack):
    import h5py
    f=stack.enter_context(h5py.File(path,'r')); visits=0
    def walk(obj,n,depth,trail):
        nonlocal visits
        visits+=1
        if visits>4000 or depth>18:raise Problem('HDF5 嵌套或引用过多')
        if obj.name in trail:return
        if isinstance(obj,h5py.Group):
            for key in obj:
                if key.startswith('#'):continue
                link=obj.get(key,getlink=True)
                if not isinstance(link,h5py.HardLink):raise Problem('不读取 HDF5 外部或符号链接')
                walk(obj[key],f'{n}/{key}'.lstrip('/'),depth+1,trail|{obj.name})
            return
        if getattr(obj,'is_virtual',False) or obj.external:raise Problem('不读取 HDF5 外部数据')
        if h5py.check_dtype(ref=obj.dtype):
            if obj.size>1024:raise Problem('MAT 引用数组过大')
            for i,r in enumerate(obj[()].T.ravel(order='F')):
                if r:walk(f[r], n if obj.size==1 else f'{n}[{i}]',depth+1,trail|{obj.name})
            return
        if obj.dtype.kind not in 'biufS':return
        rev='MATLAB_class' in obj.attrs; sh=obj.shape[::-1] if rev else obj.shape
        col=len(sh)==2 and 1 in sh
        dimshape=(math.prod(sh),) if col else sh
        def read(ix):
            ix=tuple(ix)
            if col:ix=(slice(None),ix[0]) if sh[0]==1 else (ix[0],slice(None))
            a=obj[ix[::-1] if rev else ix]
            if rev:a=a.T
            return a.reshape(-1,order='F') if col else a
        attrs={k:plain(obj.attrs[k]) for k in ('units','calendar','standard_name','long_name','axis','positive','grid_mapping','grid_mapping_name','coordinates','_FillValue','missing_value','scale_factor','add_offset') if k in obj.attrs}
        out[n]=Var(n,[f'axis{i}' for i in range(len(dimshape))],dimshape,obj.dtype,attrs,read)
    walk(f,'',0,set())

@contextlib.contextmanager
def opened(path,sheet=None,settings=None):
    path=Path(path); ext=path.suffix.lower();out={};sheets=[]
    with contextlib.ExitStack() as stack:
        if ext in ['.nc','.nc4','.cdf','.mat']:stack.enter_context(NATIVE_READ_LOCK)
        from .exchange import read_metadata,read_exchange
        exchange=read_metadata(path)
        if exchange is not None:read_exchange(path,out,exchange)
        elif ext in ['.nc','.nc4','.cdf']:
            import netCDF4
            f=stack.enter_context(netCDF4.Dataset(path))
            def walk(g,p=''):
                for n,v in g.variables.items():
                    if np.dtype(v.dtype).kind not in 'biufSU':continue
                    attrs={k:plain(getattr(v,k)) for k in ['units','calendar','standard_name','long_name','axis','positive','grid_mapping','grid_mapping_name','coordinates','_FillValue','missing_value','scale_factor','add_offset'] if k in v.ncattrs()}
                    var=Var(p+n,v.dimensions,v.shape,v.dtype,attrs,lambda ix,v=v:v[ix])
                    # Same dimension names in different NetCDF groups need not
                    # represent the same physical axis. Resolve declared scope.
                    ids=[]
                    for d in v.dimensions:
                        group=g
                        while d not in group.dimensions and group.parent is not None:group=group.parent
                        ids.append((group.path,d))
                    var.dim_ids=tuple(ids);var.labelled_dims=True;out[p+n]=var
                for k,gg in g.groups.items():walk(gg,p+k+'/')
            walk(f)
        elif ext=='.mat':
            import h5py
            _hmat(path,out,stack) if h5py.is_hdf5(path) else _classic(path,out)
        elif ext in ['.txt','.csv','.tsv','.xlsx','.xls']:sheets=_table(path,out,sheet,settings)
        else:raise Problem('格式不支持')
        if not out:raise Problem('未找到可用变量')
        grid_candidates(out)
        yield out,sheets

def numeric(a,missing=()):
    a=np.asarray(a)
    if a.dtype.kind in 'mM':raise Problem('日期不能作为连续测量值统计')
    b=pd.to_numeric(pd.Series(a.ravel()),errors='coerce').to_numpy(dtype=float,na_value=np.nan).reshape(a.shape)
    b=np.array(b,copy=True);b[~np.isfinite(b)]=np.nan
    for v in missing:b[b==float(v)]=np.nan
    return b

def summarize(a,custom=(10,90)):
    a=np.asarray(a);v=a[np.isfinite(a)]
    if len(custom)>30 or any(not 0<=float(p)<=100 for p in custom):raise Problem('自定义分位数须为 0 至 100')
    out={'total':a.size,'valid':v.size,'missing':a.size-v.size,'mean':None,'median':None,'min':None,'max':None,'std':None,'bands':{},'quantiles':{}}
    if not v.size:return out
    out.update(mean=float(v.mean()),median=float(np.median(v)),min=float(v.min()),max=float(v.max()),std=float(v.std(ddof=0)))
    for k,lo,hi in [('90',5,95),('95',2.5,97.5)]:
        l,h=np.percentile(v,[lo,hi],method='linear');w=v[(v>=l)&(v<=h)]
        out['bands'][k]={'lo':float(l),'hi':float(h),'n':int(w.size),'mean':float(w.mean()) if w.size else None}
    out['quantiles']={str(p):float(np.percentile(v,p,method='linear')) for p in custom}
    return out
