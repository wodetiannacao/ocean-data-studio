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

def role(name,attrs):
    words=[name.split('/')[-1].lower().strip(),str(attrs.get('standard_name','')).lower()]
    for k,lst in ALIASES.items():
        if any(w in lst for w in words):return k
    if ' since ' in str(attrs.get('units','')).lower():return 'time'
    return ''

class Var:
    def __init__(self,name,dims,shape,dtype,attrs,reader):
        self.name,self.dims,self.shape,self.dtype,self.attrs,self.reader=name,list(dims),tuple(shape),str(dtype),attrs,reader
    def meta(self):return dict(name=self.name,dims=self.dims,shape=self.shape,dtype=self.dtype,attrs=self.attrs,role=role(self.name,self.attrs))
    def take(self,ranges=None):
        ranges=ranges or {}; ix=[]
        for d,n in zip(self.dims,self.shape):
            v=ranges.get(d, [0,n,1])
            if not isinstance(v,list) or len(v) not in (2,3):raise Problem('每个维度范围格式：[起点, 终点(不含), 步长]')
            a,b,s=[int(x) for x in (v if len(v)==3 else [*v,1])]
            if not(0<=a<=b<=n and s>0):raise Problem(f'{d} 的索引超界或步长无效')
            ix.append(slice(a,b,s))
        if math.prod(len(range(x.start,x.stop,x.step)) for x in ix)>MAX_CELLS:raise Problem('选区超过 100 万值，请缩小范围或增加步长')
        val=self.reader(tuple(ix))
        if np.ma.isMaskedArray(val):val=val.astype(float).filled(np.nan) if val.dtype.kind in 'iuf' else val.filled('')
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
def _table(path,out,sheet):
    ext=path.suffix.lower(); sheets=[]
    if ext in ['.xlsx','.xls']:
        if ext=='.xlsx':_xlsx_guard(path)
        if ext=='.xls':
            import xlrd
            b=xlrd.open_workbook(path,on_demand=True)
            try:
                sheets=b.sheet_names()
                if sheet and sheet not in sheets:raise Problem('工作表不存在')
                tab=b.sheet_by_name(sheet or sheets[0])
                if tab.nrows*tab.ncols>MAX_CELLS:raise Problem('工作表过大')
                def xval(v):
                    if v.ctype==xlrd.XL_CELL_DATE:return xlrd.xldate_as_datetime(v.value,b.datemode)
                    if v.ctype in (xlrd.XL_CELL_EMPTY,xlrd.XL_CELL_BLANK,xlrd.XL_CELL_ERROR):return None
                    return v.value
                if not tab.nrows:raise Problem('工作表为空')
                df=pd.DataFrame([[xval(cell) for cell in tab.row(i)] for i in range(1,tab.nrows)],columns=[str(xval(cell)) for cell in tab.row(0)])
                if not df.columns.is_unique:raise Problem('请为重复表头设置唯一名称')
            finally:b.release_resources()
        else:
            with pd.ExcelFile(path,engine='openpyxl') as book:
                sheets=book.sheet_names
                if sheet and sheet not in sheets:raise Problem('工作表不存在')
                df=pd.read_excel(book,sheet_name=sheet or sheets[0],nrows=MAX_CELLS+1)
    else:
        raw=path.read_bytes()
        try:t=raw.decode('utf-8-sig')
        except UnicodeDecodeError:t=raw.decode('gb18030')
        try:sep=csv.Sniffer().sniff(t[:8192],delimiters=',\t;|').delimiter
        except csv.Error:sep=r'\s+' if any(' ' in q.strip() for q in t[:8192].splitlines()[:2]) else ','
        df=pd.read_csv(io.StringIO(t),sep=sep,skipinitialspace=True)
    if df.size>MAX_CELLS:raise Problem('表格超过 100 万单元格，请先按文件拆分')
    for n in df:
        a=df[n].to_numpy()
        if a.dtype.kind=='O':a=df[n].map(lambda x: None if pd.isna(x) else str(x)).to_numpy()
        add_array(out,str(n),a,dims=['record'])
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
        out[n]=Var(n,[f'axis{i}' for i in range(len(dimshape))],dimshape,obj.dtype,{},read)
    walk(f,'',0,set())

@contextlib.contextmanager
def opened(path,sheet=None):
    path=Path(path); ext=path.suffix.lower();out={};sheets=[]
    with contextlib.ExitStack() as stack:
        if ext in ['.nc','.nc4','.cdf','.mat']:stack.enter_context(NATIVE_READ_LOCK)
        if ext in ['.nc','.nc4','.cdf']:
            import netCDF4
            f=stack.enter_context(netCDF4.Dataset(path))
            def walk(g,p=''):
                for n,v in g.variables.items():
                    if np.dtype(v.dtype).kind not in 'biufSU':continue
                    attrs={k:plain(getattr(v,k)) for k in ['units','calendar','standard_name','long_name','_FillValue','missing_value','scale_factor','add_offset'] if k in v.ncattrs()}
                    out[p+n]=Var(p+n,v.dimensions,v.shape,v.dtype,attrs,lambda ix,v=v:v[ix])
                for k,gg in g.groups.items():walk(gg,p+k+'/')
            walk(f)
        elif ext=='.mat':
            import h5py
            _hmat(path,out,stack) if h5py.is_hdf5(path) else _classic(path,out)
        elif ext in ['.txt','.csv','.tsv','.xlsx','.xls']:sheets=_table(path,out,sheet)
        else:raise Problem('格式不支持')
        if not out:raise Problem('未找到可用变量')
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
