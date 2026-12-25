"""Native format conversion with a small, validated, self-describing manifest.

No source data mutation. Tables are long tables with explicit zero-based indices;
heterogeneous variables never get joined or broadcast. Numeric/native precision
and decoded CF values are retained; metadata carries original dimensions/names.
"""
from __future__ import annotations
import base64,csv,json,math,re,os
from pathlib import Path
import numpy as np
from .data import Problem,Var,MAX_CELLS,MAX_UNPACK,_xlsx_guard

MAGIC='OceanDataStudioExchange/1'
TEXT_PREFIX='# '+MAGIC+' '
MAT_META='ods_exchange_meta'
NC_META='ods_exchange_manifest'
XLS_META='_ODS_META'
TARGETS={'nc','mat','csv','txt','xlsx'}
TABLES={'csv','txt','xlsx'}
MAX_TABLE_ROWS=250000
MAX_NATIVE_VALUES=1000000
MAX_META=512*1024
MAX_BYTES=96*1024**2
MAX_VARS=256
MAX_RANK=16

def metadata_text(meta):
    s=json.dumps(meta,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    if len(s.encode('utf8'))>MAX_META:raise Problem('转换元数据过大，请减少变量数量')
    return s

def parse_meta(s):
    if not isinstance(s,str) or len(s.encode('utf8'))>MAX_META:raise Problem('转换元数据过大')
    try:m=json.loads(s)
    except (ValueError,TypeError):raise Problem('结构化转换元数据损坏')
    if not isinstance(m,dict) or m.get('schema')!=MAGIC:raise Problem('不支持的转换元数据版本')
    vv=m.get('variables')
    if not isinstance(vv,list) or not 1<=len(vv)<=MAX_VARS:raise Problem('转换变量数量无效')
    names=set();ids=set();native=set();total=0;allocated=0
    for v in vv:
        if not isinstance(v,dict):raise Problem('转换变量元数据无效')
        try:
            name=v['name'];key=v['id'];n=v['native'];sh=v['shape'];dims=v['dims'];d=np.dtype(v['dtype']);kind=v['kind']
            if not isinstance(name,str) or not name or len(name)>1024 or name in names:raise ValueError
            if not re.fullmatch(r'v[0-9]{4}',key) or key in ids:raise ValueError
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,62}',n) or n in native or n==MAT_META or n.startswith('ods_mask_'):raise ValueError
            if not isinstance(sh,list) or len(sh)>MAX_RANK or any(type(x) is not int or x<0 for x in sh):raise ValueError
            if not isinstance(dims,list) or len(dims)!=len(sh) or any(not isinstance(x,str) for x in dims):raise ValueError
            if not isinstance(v.get('attrs',{}),dict) or d.kind not in 'biufOUSMm' or d.itemsize>MAX_BYTES:raise ValueError
            if kind!=kind_for(d):raise ValueError
            if type(v.get('masked',False)) is not bool or v.get('masked',False) and v.get('mask_native')!='ods_mask_'+key:raise ValueError
            count=math.prod(sh);total+=count
            if count>MAX_CELLS or total>MAX_NATIVE_VALUES:raise ValueError
            allocated+=count*(max(d.itemsize,8)+int(v.get('masked',False)))
            if allocated>MAX_BYTES:raise ValueError
            names.add(name);ids.add(key);native.add(n)
        except (TypeError,ValueError,KeyError,OverflowError):raise Problem('转换变量元数据无效或超出读取限制')
    return m

def kind_for(dtype):
    return {'b':'numeric','i':'numeric','u':'numeric','f':'numeric','U':'text','O':'text','S':'bytes','M':'datetime','m':'timedelta'}.get(np.dtype(dtype).kind,'unsupported')

def read_metadata(path):
    path=Path(path);ext=path.suffix.lower()
    if ext in ('.csv','.txt','.tsv'):
        with path.open('rb') as f:
            raw=f.readline(MAX_META+len(TEXT_PREFIX)+16)
        if raw.startswith(b'\xef\xbb\xbf'):raw=raw[3:]
        prefix=TEXT_PREFIX.encode()
        if raw.startswith(prefix):
            try:return parse_meta(raw[len(prefix):].decode('utf8').strip())
            except UnicodeDecodeError:raise Problem('转换文本元数据编码错误')
        return None
    if ext=='.xlsx':
        import openpyxl
        _xlsx_guard(path)
        w=openpyxl.load_workbook(path,read_only=True,data_only=True,keep_links=False)
        try:
            if XLS_META not in w.sheetnames:return None
            sheet=w[XLS_META]
            if sheet.cell(1,1).value!=MAGIC:return None
            parts=[];n=0
            for r in sheet.iter_rows(min_row=2,max_col=1,values_only=True):
                if r[0] is None:continue
                if not isinstance(r[0],str):raise Problem('工作簿转换元数据错误')
                n+=len(r[0].encode('utf8'))
                if n>MAX_META:raise Problem('工作簿转换元数据过大')
                parts.append(r[0])
            return parse_meta(''.join(parts))
        finally:w.close()
    if ext in ('.nc','.nc4','.cdf'):
        import netCDF4
        with netCDF4.Dataset(path,'r') as f:
            if NC_META not in f.ncattrs():return None
            return parse_meta(f.getncattr(NC_META))
    if ext=='.mat':
        import h5py
        from scipy.io import whosmat,loadmat
        if h5py.is_hdf5(path):return None
        found=next((x for x in whosmat(path) if x[0]==MAT_META),None)
        if found is None:return None
        if math.prod(found[1])>MAX_META:raise Problem('MAT转换元数据过大')
        raw=loadmat(path,variable_names=[MAT_META])[MAT_META]
        if raw.dtype!=np.uint8:return None
        raw=raw.tobytes()
        prefix=(MAGIC+'\n').encode()
        if not raw.startswith(prefix):return None
        try:return parse_meta(raw[len(prefix):].decode('utf8'))
        except UnicodeDecodeError:raise Problem('MAT转换元数据编码错误')
    return None

def unsupported(path,vs):
    """Explicitly report source structures the normal adapter did not retain."""
    ext=Path(path).suffix.lower();notes=[]
    if read_metadata(path) is not None:return notes
    if ext in ('.nc','.nc4','.cdf'):
        import netCDF4
        with netCDF4.Dataset(path) as f:
            def walk(g,p=''):
                for n in g.variables:
                    if p+n not in vs:notes.append(p+n+'（不支持的NetCDF变量类型）')
                for n,gg in g.groups.items():walk(gg,p+n+'/')
            walk(f)
    if ext=='.mat':
        import h5py
        from scipy.io import whosmat
        if h5py.is_hdf5(path):
            with h5py.File(path,'r') as f:
                def check(n,obj):
                    if n.startswith('#'):return
                    if isinstance(obj,h5py.Dataset):
                        if h5py.check_dtype(ref=obj.dtype):notes.append(n+'（对象引用已按可识别叶变量展开）')
                        elif n not in vs and not any(k.startswith(n+'/') or k.startswith(n+'[') for k in vs):notes.append(n+'（未识别的数据集）')
                f.visititems(check)
        else:
            for n,sh,k in whosmat(path):
                if k in ('struct','cell','sparse','object','opaque','function'):notes.append(n+'（'+k+'结构不能完整保留；只转换已识别叶变量）')
                elif not any(q==n or q.startswith(n+'/') or q.startswith(n+'[') for q in vs):notes.append(n+'（未识别的MAT变量）')
    return notes[:100]+(['其余未识别结构未逐项列出'] if len(notes)>100 else [])

def plan(path,vs,q):
    target=q.get('target')
    if target not in TARGETS:raise Problem('请选择 NC、MAT、TXT、CSV 或 Excel XLSX')
    selected=q.get('variables')
    if selected is None:selected=list(vs)
    if not isinstance(selected,list) or any(not isinstance(n,str) for n in selected) or len(set(selected))!=len(selected) or not 1<=len(selected)<=MAX_VARS or any(n not in vs for n in selected):raise Problem('选择1至256个有效变量')
    vmeta=[];total=0;estimated=0;warnings=[];errors=[]
    limit=MAX_TABLE_ROWS if target in TABLES else MAX_NATIVE_VALUES
    for n in selected:
        v=vs[n];count=math.prod(v.shape);total+=count
        try:d=np.dtype(v.dtype);item=max(8,d.itemsize)
        except TypeError:item=16
        estimated+=count*item
        vmeta.append({'name':n,'shape':list(v.shape),'dims':list(v.dims),'dtype':v.dtype,'units':v.attrs.get('units',''),'count':count})
        if len(v.shape)>MAX_RANK:errors.append(n+' 维度数过多')
        if count>MAX_CELLS:errors.append(n+' 超过单变量100万值上限')
    if total>limit:errors.append(f'选定变量共 {total:,} 个值，超过本次 {limit:,} 个值的转换上限；请选择更少变量')
    if estimated>MAX_BYTES:errors.append('预计解码数组过大，请减少变量')
    omitted=unsupported(path,vs)
    if omitted:warnings.append('源文件含不能完整保留的结构或未识别变量；仅转换所选可识别变量，须明确同意。')
    warnings.append('转换保留读取后的原始选定变量与维度、已声明单位和时间基准；源文件封装、压缩布局、表格样式、公式及未识别元数据不保证原样保留。数值缺测标识与已声明单位随结构化元数据保留。')
    if target in TABLES:
        warnings.append('输出为零起始索引的长表；各变量独立记录，不做笛卡尔积。TXT/CSV首行为JSON元数据；Excel每个变量独立工作表，精确值列保障数值精度。')
    else:
        warnings.append('NC/MAT采用本机格式的独立变量和内嵌元数据；不安全的变量名转为有效名称，原名称仍保留在元数据。整数缺测使用独立 ods_mask_ 掩码变量（1为缺测），需与数据一起读取。')
    if Path(path).suffix.lower() in ('.xls','.xlsx','.txt','.csv','.tsv') and read_metadata(path) is None:
        warnings.append('普通表格按当前已确认导入规则读取；跳过的说明行、合并结构、样式及公式不作为观测变量。')
    return {'target':target,'variables':vmeta,'total_values':total,'limit':limit,'estimated_bytes':estimated,'warnings':warnings,'unsupported':omitted,'errors':errors,'requires_ack':bool(omitted),'ready':not errors and (not omitted or bool(q.get('allow_partial')))}

def valid_native(name,ident,used):
    n=name if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,62}',name) and name not in used and name!=MAT_META and not name.startswith('ods_mask_') else ident
    while n in used or n==MAT_META:n='x'+n
    used.add(n);return n

def missing(v,kind):
    if kind=='numeric':return bool(np.isnan(v)) if isinstance(v,(float,np.floating)) else False
    if kind in ('datetime','timedelta'):return bool(np.isnat(v))
    return v is None or isinstance(v,(float,np.floating)) and np.isnan(v)

def encode_cell(v,m):
    kind=m['kind'];dt=np.dtype(m['dtype'])
    if missing(v,kind):return '',1
    if kind=='numeric':
        if dt.kind=='f':return repr(float(v)),0
        return str(int(v)),0
    if kind in ('datetime','timedelta'):return str(int(v.astype('int64'))),0
    if kind=='bytes':return base64.b64encode(bytes(v)).decode('ascii'),0
    return json.dumps(str(v),ensure_ascii=False),0

def decode_cell(raw,miss,m):
    dt=np.dtype(m['dtype']);kind=m['kind']
    if miss:
        if dt.kind=='f':return np.nan
        if dt.kind in 'Mm':return np.asarray('NaT',dtype=dt)[()]
        if dt.kind=='O':return None
        if m.get('masked') and dt.kind in 'biuUS':return 0 if dt.kind in 'biu' else ''
        raise Problem('转换缺测标识与变量类型不一致')
    try:
        if kind=='numeric':return float(raw) if dt.kind=='f' else int(raw)
        if kind in ('datetime','timedelta'):return np.asarray(int(raw),dtype='int64').astype(dt)[()]
        if kind=='bytes':return base64.b64decode(raw,validate=True)
        val=json.loads(raw)
        if not isinstance(val,str):raise ValueError
        return val
    except (ValueError,TypeError,OverflowError):raise Problem('转换记录的数值或文本编码无效')

def build_arrays(vs,q,preview):
    records=[];arrays=[];used=set();size=0
    for i,v in enumerate(preview['variables'],1):
        var=vs[v['name']];source=var.take_preserved();a=np.asarray(np.ma.getdata(source));mask=np.ma.getmaskarray(source)
        # Numeric packing has been decoded by the source adapter. Keep integers
        # exact and store a separate validity mask instead of coercing them to float.
        d=a.dtype;k=kind_for(d)
        if d.kind=='O':
            # Object arrays admitted by the adapters contain scalar text/None.
            # Do not serialize arbitrary Python objects as misleading text.
            if any(not isinstance(x,(str,np.str_)) and not missing(x,'text') for x in a.flat):raise Problem(var.name+' 含不支持的对象内容')
            mask=mask|np.fromiter((missing(x,'text') for x in a.flat),dtype=bool,count=a.size).reshape(a.shape)
        masked=bool(mask.any())
        if masked and d.kind=='f':a=a.copy();a[mask]=np.nan
        if k=='unsupported' or d.kind=='f' and d.itemsize>8:raise Problem(var.name+' 数据类型不能在所有目标格式中安全转换')
        if a.shape!=var.shape:raise Problem('变量实际形状与元数据不一致')
        size+=a.nbytes+(mask.nbytes if masked else 0)
        if k not in ('numeric','datetime','timedelta'):
            for x in a.ravel():
                raw,miss=encode_cell(x,{'kind':k,'dtype':d.str})
                size+=len(raw.encode('utf8'))
                if size>MAX_BYTES:raise Problem('转换文本内容过大，请减少变量')
        if size>MAX_BYTES:raise Problem('转换解码内容过大，请减少变量')
        ident=f'v{i:04d}';attrs=dict(var.attrs)
        # Values read by the NC adapter are already unpacked. Original packing
        # parameters are documented separately, never applied a second time.
        clean={k:v for k,v in attrs.items() if k not in ('_FillValue','missing_value','scale_factor','add_offset')}
        records.append({'id':ident,'name':var.name,'native':valid_native(var.name,ident,used),'dims':var.dims,'shape':list(a.shape),'dtype':d.str,'kind':k,'attrs':clean,'source_attrs':getattr(var,'exchange_source_attrs',attrs),'source_dtype':getattr(var,'exchange_source_dtype',var.dtype),'masked':masked,'mask_native':'ods_mask_'+ident if masked else None,'native_text_plain':k=='text'})
        arrays.append((a,mask))
    meta={'schema':MAGIC,'variables':records,'warnings':preview['warnings'],'source_format':q.get('_source_format',''),'source_reading':'decoded values; no interpolation or unit/time conversion'}
    return meta,arrays

def masked_cell(a,mask,ix,m):
    return ('',1) if mask[ix] else encode_cell(a[ix],m)

def native_text(a,mask,m):
    out=np.empty(a.shape,dtype=object)
    for ix in np.ndindex(a.shape):
        x,miss=masked_cell(a,mask,ix,m)
        out[ix]=('' if miss else str(a[ix])) if m.get('native_text_plain') else ('~' if miss else x)
    return out

def write_nc(dest,meta,arrays):
    import netCDF4
    used=set();mapping={}
    # Native coordinate dimensions shared only for NC or aligned table input.
    shared=meta['source_format'] in ('nc','nc4','cdf','csv','txt','tsv','xlsx','xls')
    with netCDF4.Dataset(dest,'w',format='NETCDF4') as f:
        for m,(a,mask) in zip(meta['variables'],arrays):
            vd=[]
            for j,(n,size) in enumerate(zip(m['dims'],m['shape'])):
                key=(n,size) if shared else (m['id'],j)
                if key not in mapping:
                    dname=valid_native(n if shared else m['native']+'_'+str(j+1),'d'+str(len(mapping)+1),used)
                    f.createDimension(dname,size);mapping[key]=dname
                vd.append(mapping[key])
            m['native_dims']=vd
            if m['kind']=='numeric':
                dt=a.dtype
                native='u1' if dt.kind=='b' else 'f4' if dt.kind=='f' and dt.itemsize<4 else dt.str[1:]
                vv=f.createVariable(m['native'],native,tuple(vd),fill_value=False)
                vv[...] = a
            else:
                vv=f.createVariable(m['native'],str,tuple(vd))
                encoded=native_text(a,mask,m)
                if not a.ndim:vv[()]=encoded.item()
                else:vv[...] = encoded
                vv.setncattr('ods_value_encoding','plain text' if m.get('native_text_plain') else 'exact text; ~ indicates missing')
            if m.get('masked'):
                f.createVariable(m['mask_native'],'u1',tuple(vd),fill_value=False)[...] = mask.astype('u1')
                vv.setncattr('ods_missing_mask',m['mask_native'])
            for key in ('units','calendar','standard_name','long_name'):
                val=m['attrs'].get(key)
                if isinstance(val,(str,int,float)):vv.setncattr(key,val)
        f.setncattr(NC_META,metadata_text(meta))

def write_mat(dest,meta,arrays):
    from scipy.io import savemat
    d={MAT_META:np.frombuffer((MAGIC+'\n'+metadata_text(meta)).encode('utf8'),dtype=np.uint8)}
    for m,(a,mask) in zip(meta['variables'],arrays):
        d[m['native']]=a if m['kind']=='numeric' else native_text(a,mask,m)
        if m.get('masked'):d[m['mask_native']]=mask.astype('u1')
    savemat(dest,d,long_field_names=True,do_compression=True,oned_as='row',appendmat=False)

def write_text(dest,meta,arrays,target):
    rank=max(len(m['shape']) for m in meta['variables'])
    with open(dest,'w',encoding='utf-8-sig',newline='') as f:
        f.write(TEXT_PREFIX+metadata_text(meta)+'\n')
        w=csv.writer(f,delimiter=',' if target=='csv' else '\t')
        w.writerow(['variable']+[f'index_{i}' for i in range(rank)]+['value','missing'])
        for m,(a,mask) in zip(meta['variables'],arrays):
            for ix in np.ndindex(a.shape):
                value,miss=masked_cell(a,mask,ix,m)
                if len(value)>120000:raise Problem('文本单元格过长，请减少变量或改用NC/MAT')
                w.writerow([m['id'],*ix,*(['']*(rank-len(ix))),value,miss])

def write_xlsx(dest,meta,arrays):
    import openpyxl
    from openpyxl.cell import WriteOnlyCell
    w=openpyxl.Workbook(write_only=True);sm=w.create_sheet(XLS_META);sm.append([MAGIC])
    for i in range(0,len(metadata_text(meta)),20000):
        v=WriteOnlyCell(sm,value=metadata_text(meta)[i:i+20000]);v.data_type='s';sm.append([v])
    for m,(a,mask) in zip(meta['variables'],arrays):
        ws=w.create_sheet(m['id']);ws.append([f'index_{i}' for i in range(a.ndim)]+['value','exact_value','missing'])
        if a.size>1048575:raise Problem('Excel 单个工作表的行数超限；请选择更少数据')
        for ix in np.ndindex(a.shape):
            raw,miss=masked_cell(a,mask,ix,m)
            v=a[ix];visible=None
            if len(raw)>32767:raise Problem('Excel 精确值超过单元格长度，请改用NC/MAT')
            if not miss:
                if m['kind']=='numeric':
                    if np.dtype(m['dtype']).kind=='f' and np.isfinite(v):visible=float(v)
                    elif np.dtype(m['dtype']).kind in 'biu' and abs(int(v))<=2**53:visible=int(v)
                    else:visible=raw
                elif m['kind']=='text':visible=str(v)
                elif m['kind']=='datetime':visible=str(v)
                else:visible=raw
            def string_safe(val):
                if isinstance(val,str):
                    cell=WriteOnlyCell(ws,value=val);cell.data_type='s';return cell
                return val
            ws.append([*ix,string_safe(visible),string_safe(raw),miss])
    w.save(dest);_xlsx_guard(dest)

def convert_file(path,vs,q,dest):
    p=plan(path,vs,q)
    if not p['ready']:raise Problem('；'.join(p['errors']) or '请确认只转换可识别变量，不保留列出的结构')
    source=read_metadata(path);source_format=source.get('source_format','') if source else Path(path).suffix.lstrip('.').lower()
    meta,arrays=build_arrays(vs,{**q,'_source_format':source_format},p)
    target=p['target']
    if target=='nc':write_nc(dest,meta,arrays)
    elif target=='mat':write_mat(dest,meta,arrays)
    elif target=='xlsx':write_xlsx(dest,meta,arrays)
    else:write_text(dest,meta,arrays,target)
    if Path(dest).stat().st_size>MAX_UNPACK:raise Problem('转换产物超过读取安全范围，请减少变量')
    return meta

def native_decoded(raw,m):
    dt=np.dtype(m['dtype']);sh=tuple(m['shape'])
    if m['kind']=='numeric':return np.asarray(raw,dtype=dt).reshape(sh)
    r=np.asarray(raw,dtype=object).reshape(sh);out=np.empty(sh,dtype=dt)
    for ix in np.ndindex(sh):
        x=r[ix]
        if isinstance(x,np.ndarray):x=''.join(str(z) for z in x.ravel())
        x=str(x)
        out[ix]=x if m.get('native_text_plain') else decode_cell(x,x=='~',m)
    return out

def restore_mask(a,raw,m):
    if not m.get('masked'):return a
    mask=np.asarray(raw)
    if mask.size!=a.size or not np.all((mask==0)|(mask==1)):raise Problem('转换缺测掩码损坏')
    return np.ma.array(a,mask=mask.reshape(a.shape).astype(bool),copy=False)

def read_exchange(path,out,meta):
    ext=Path(path).suffix.lower();arrays={};items=meta['variables']
    if ext in ('.txt','.csv','.tsv','.xlsx') and sum(math.prod(m['shape']) for m in items)>MAX_TABLE_ROWS:raise Problem('转换长表超过读取上限')
    if ext in ('.nc','.nc4','.cdf'):
        import netCDF4
        with netCDF4.Dataset(path) as f:
            for m in items:
                if m['native'] not in f.variables:raise Problem('转换文件缺少变量')
                v=f.variables[m['native']];v.set_auto_maskandscale(False)
                if tuple(v.shape)!=tuple(m['shape']):raise Problem('转换文件原生变量形状不一致')
                a=native_decoded(v[...],m)
                if m.get('masked'):
                    if m['mask_native'] not in f.variables:raise Problem('转换文件缺少缺测掩码')
                    mask=f.variables[m['mask_native']];mask.set_auto_maskandscale(False);a=restore_mask(a,mask[...],m)
                arrays[m['id']]=a
    elif ext=='.mat':
        from scipy.io import loadmat,whosmat
        found={n:sh for n,sh,k in whosmat(path)}
        if any(m['native'] not in found or math.prod(found[m['native']])!=math.prod(m['shape']) for m in items):raise Problem('MAT转换变量形状不一致')
        names=[m['native'] for m in items]+[m['mask_native'] for m in items if m.get('masked')]
        d=loadmat(path,variable_names=names,squeeze_me=False)
        for m in items:
            a=native_decoded(d[m['native']],m)
            if m.get('masked'):
                if m['mask_native'] not in d:raise Problem('MAT转换缺少缺测掩码')
                a=restore_mask(a,d[m['mask_native']],m)
            arrays[m['id']]=a
    elif ext in ('.csv','.txt','.tsv'):
        rank=max(len(m['shape']) for m in items)
        with open(path,'r',encoding='utf-8-sig',newline='') as f:
            f.readline();r=csv.reader(f,delimiter=',' if ext=='.csv' else '\t')
            if next(r,None)!=['variable']+[f'index_{i}' for i in range(rank)]+['value','missing']:raise Problem('转换长表头不匹配')
            for m in items:
                a=np.empty(m['shape'],dtype=np.dtype(m['dtype']));mask=np.zeros(a.shape,dtype=bool)
                for ix in np.ndindex(a.shape):
                    row=next(r,None)
                    if not row or len(row)!=rank+3 or row[0]!=m['id'] or row[1:1+rank]!=[str(i) for i in ix]+['']*(rank-len(ix)) or row[-1] not in ('0','1'):raise Problem('转换长表记录缺失、乱序或索引不一致')
                    mask[ix]=row[-1]=='1';a[ix]=decode_cell(row[-2],mask[ix],m)
                arrays[m['id']]=restore_mask(a,mask,m)
            if next(r,None) is not None:raise Problem('转换长表存在额外记录')
    elif ext=='.xlsx':
        import openpyxl
        _xlsx_guard(path);w=openpyxl.load_workbook(path,read_only=True,data_only=True,keep_links=False)
        try:
            for m in items:
                if m['id'] not in w.sheetnames:raise Problem('转换工作簿缺少变量工作表')
                a=np.empty(m['shape'],dtype=np.dtype(m['dtype']));mask=np.zeros(a.shape,dtype=bool);r=w[m['id']].iter_rows(values_only=True)
                if list(next(r,()))!=[f'index_{i}' for i in range(a.ndim)]+['value','exact_value','missing']:raise Problem('转换工作表头不一致')
                for ix in np.ndindex(a.shape):
                    row=next(r,None)
                    if row is None or len(row)!=a.ndim+3 or tuple(row[:a.ndim])!=ix or row[-1] not in (0,1):raise Problem('转换工作簿记录缺失或索引不一致')
                    mask[ix]=bool(row[-1]);a[ix]=decode_cell(row[-2] or '',mask[ix],m)
                if next(r,None) is not None:raise Problem('转换工作表存在额外记录')
                arrays[m['id']]=restore_mask(a,mask,m)
        finally:w.close()
    else:raise Problem('转换文件格式无效')
    for m in items:
        a=arrays[m['id']]
        v=Var(m['name'],m['dims'],a.shape,a.dtype,m['attrs'],lambda ix,a=a:a[ix]);v.exchange_source_attrs=m.get('source_attrs',m['attrs']);v.exchange_source_dtype=m.get('source_dtype',m['dtype']);out[m['name']]=v
