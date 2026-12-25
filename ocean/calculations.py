"""Explicit, bounded oceanographic derivations. All outputs are independent arrays."""
import math,re
import numpy as np
from .data import Problem,Var,numeric,role,MAX_CELLS
from .timeaxis import convert
from .quality import optional_number

# SI canonical factors and offsets; no approximate hydrographic equivalence.
_UNIT_GROUPS={
 'speed':{'m/s':(1,0),'cm/s':(.01,0),'mm/s':(.001,0),'km/h':(1/3.6,0),'kn':(1852/3600,0)},
 'length':{'m':(1,0),'cm':(.01,0),'mm':(.001,0),'km':(1000,0)},
 'pressure':{'Pa':(1,0),'hPa':(100,0),'kPa':(1000,0),'bar':(100000,0),'dbar':(10000,0)},
 'temperature':{'K':(1,0),'°C':(1,273.15),'°F':(5/9,273.15-32*5/9)},
 'duration':{'s':(1,0),'min':(60,0),'h':(3600,0),'day':(86400,0)},
 'angle':{'degree':(1,0),'rad':(180/math.pi,0)}
}
_ALIAS={
 'm s-1':'m/s','m s^-1':'m/s','m s**-1':'m/s','m/sec':'m/s','ms-1':'m/s','m s−1':'m/s','m·s⁻¹':'m/s',
 'cm s-1':'cm/s','cm s^-1':'cm/s','cms-1':'cm/s','cm s**-1':'cm/s','cm/sec':'cm/s',
 'mm s-1':'mm/s','mm s^-1':'mm/s','mms-1':'mm/s','mm s**-1':'mm/s','mm/sec':'mm/s',
 'knot':'kn','knots':'kn','kt':'kn','kts':'kn','meter':'m','meters':'m','metre':'m','metres':'m',
 'centimeter':'cm','centimeters':'cm','millimeter':'mm','millimeters':'mm','kilometer':'km','kilometers':'km',
 'decibar':'dbar','decibars':'dbar','pascal':'Pa','pascals':'Pa','pa':'Pa','hpa':'hPa','kpa':'kPa',
 'kelvin':'K','k':'K','degc':'°C','degree_celsius':'°C','degrees_celsius':'°C','celsius':'°C','℃':'°C','°c':'°C',
 'degf':'°F','fahrenheit':'°F','°f':'°F','second':'s','seconds':'s','sec':'s','minute':'min','minutes':'min',
 'hour':'h','hours':'h','hr':'h','days':'day','d':'day','degrees':'degree','deg':'degree','radian':'rad','radians':'rad'
}

def unit_info(s):
    raw=str(s or '').strip()
    if ' since ' in raw.lower():raise Problem('绝对时间基准不能作为普通单位换算，请使用时间转换')
    key=_ALIAS.get(raw.lower(),raw)
    for group,units in _UNIT_GROUPS.items():
        if key in units:return group,key,units[key]
    raise Problem('未支持或未明确单位：'+(raw or '空白'))

def transform(a,source,target):
    g,s,(sf,so)=unit_info(source);h,t,(tf,to)=unit_info(target)
    if g!=h:raise Problem('单位物理意义不同，不能直接换算（压力不等于深度）')
    result=a*(sf/tf)+(so-to)/tf
    return np.where(np.isfinite(result),result,np.nan),t

def get_var(vs,name):
    v=vs.get(name)
    if v is None:raise Problem('请指定有效变量')
    return v

def clean_attrs(v):
    return {k:x for k,x in v.attrs.items() if k not in ('_FillValue','missing_value','scale_factor','add_offset')}

def new_var(out,name,a,dims,attrs):
    a=np.asanyarray(a).copy()
    if a.size>MAX_CELLS:raise Problem('派生变量超过100万值')
    if name in out:raise Problem('派生输出与坐标变量同名，请选择其他坐标')
    out[name]=Var(name,dims,a.shape,a.dtype,attrs,lambda ix,a=a:a[ix])

def dim_coord(vs,target,dim,name,ranges):
    c=get_var(vs,name)
    if c.dims!=[dim] or c.shape!=(target.shape[target.dims.index(dim)],):raise Problem('坐标变量未与 '+dim+' 对齐')
    return c,c.take_preserved(ranges)

def copy_coordinates(out,vs,target,dims,ranges,q,forced=None):
    mapping=q.get('output_coordinates',q.get('coordinates',{})) or {}
    # The drawing selection also uses a list called coordinates; don't interpret
    # it as an explicit output map.
    if isinstance(mapping,list):mapping={}
    if not isinstance(mapping,dict):raise Problem('输出坐标映射无效')
    mapping={**mapping,**(forced or {})}
    for dim in dims:
        explicit=mapping.get(dim)
        if explicit:c,a=dim_coord(vs,target,dim,explicit,ranges)
        else:
            candidates=[v for v in vs.values() if v.dims==[dim] and v.shape==(target.shape[target.dims.index(dim)],) and (v.name==dim or v.name.rsplit('/',1)[-1]==dim)]
            if len(candidates)!=1:
                candidates=[v for v in vs.values() if v.dims==[dim] and v.shape==(target.shape[target.dims.index(dim)],) and role(v.name,v.attrs) in ('time','depth','pressure','lon','lat')]
            # Never choose an ambiguous coordinate by length alone.
            if len(candidates)!=1:continue
            c=candidates[0];a=c.take_preserved(ranges)
        if c.name not in out:new_var(out,c.name,a,[dim],clean_attrs(c))

def values(v,ranges,q):
    a=v.take(ranges)
    if a.dtype.kind not in 'biuf':raise Problem('海洋计算需要数值变量')
    return numeric(a,q.get('missing') or [])

def describe(out,method,extra=None,warnings=None,derived=None):
    rv={}
    for n in derived or list(out):
        v=out[n];a=numeric(v.take());z=a[np.isfinite(a)]
        rv[n]={'shape':list(v.shape),'dims':v.dims,'units':v.attrs.get('units',''),'total':int(a.size),'valid':int(z.size),'missing':int(a.size-z.size),'min':float(z.min()) if z.size else None,'max':float(z.max()) if z.size else None,'mean':float(z.mean()) if z.size else None}
    if not out or sum(math.prod(v.shape) for v in out.values())>MAX_CELLS:raise Problem('派生输出总值数超过100万，请缩小选区')
    return out,{'method':method,'outputs':rv,'variables':[v.meta() for v in out.values()],'details':extra or {},'warnings':warnings or []}

def coord_equal(c,d,a,b,q):
    if role(c.name,c.attrs)=='time' or role(d.name,d.attrs)=='time' or a.dtype.kind=='M' or b.dtype.kind=='M':
        ca=convert(np.asarray(a),q.get('time',{}),c.attrs);cb=convert(np.asarray(b),q.get('time',{}),d.attrs)
        x=np.asarray(ca['seconds'],dtype=float);y=np.asarray(cb['seconds'],dtype=float)
        if ca['calendar']!=cb['calendar'] or ca['timezone']!=cb['timezone']:return False
    elif a.dtype.kind in 'biuf' and b.dtype.kind in 'biuf':
        if a.dtype.kind in 'biu' and b.dtype.kind in 'biu' and c.attrs.get('units','')==d.attrs.get('units',''):
            return all(int(x)==int(y) for x,y in zip(a,b))
        x=numeric(a);y=numeric(b)
        if c.attrs.get('units','')!=d.attrs.get('units',''):
            try:y,_=transform(y,d.attrs.get('units'),c.attrs.get('units'))
            except Problem:return False
    else:
        return not np.ma.getmaskarray(a).any() and not np.ma.getmaskarray(b).any() and np.array_equal(a,b) and c.attrs.get('units','')==d.attrs.get('units','')
    return np.isfinite(x).all() and np.isfinite(y).all() and np.array_equal(x,y)

def velocity(vs,q,ranges):
    u=get_var(vs,q.get('u'));v=get_var(vs,q.get('v'))
    if u.name==v.name:raise Problem('请选择不同的东向、北向流速变量')
    if u.dims!=v.dims or u.shape!=v.shape:raise Problem('U/V 原始维度或形状不同，禁止按长度配对')
    um=q.get('u_coordinates') or {};vm=q.get('v_coordinates') or {}
    if not isinstance(um,dict) or not isinstance(vm,dict) or set(um)!=set(vm):raise Problem('U/V 必须为相同维度各自提供坐标映射')
    forced={}
    for dim,name in um.items():
        if dim not in u.dims:raise Problem('U/V 坐标维度无效')
        c,a=dim_coord(vs,u,dim,name,ranges);d,b=dim_coord(vs,v,dim,vm[dim],ranges)
        if np.ma.getmaskarray(a).any() or np.ma.getmaskarray(b).any() or not coord_equal(c,d,a,b,q):raise Problem('U/V 坐标不一致或含无效坐标：'+dim)
        forced[dim]=name
    common_group=u.name.rpartition('/')[0]==v.name.rpartition('/')[0]
    unresolved=[d for d in u.dims if d not in forced and (re.fullmatch(r'axis\d+',d) or not common_group)]
    if unresolved and not q.get('confirm_aligned'):raise Problem('通用或不同组维度缺少独立坐标证据；请选择各自坐标，或明确确认逐点同位')
    a=values(u,ranges,q);b=values(v,ranges,q)
    us=q.get('u_unit') or u.attrs.get('units');vs_unit=q.get('v_unit') or v.attrs.get('units')
    aa,_=transform(a,us,'m/s');bb,_=transform(b,vs_unit,'m/s')
    ok=np.isfinite(aa)&np.isfinite(bb);speed=np.where(ok,np.hypot(aa,bb),np.nan)
    direction=np.where(ok&(speed>0),(np.degrees(np.arctan2(aa,bb))+360)%360,np.nan)
    out={}
    new_var(out,'current_speed',speed,u.dims,{'units':'m/s','long_name':'水平合流速 sqrt(U²+V²)','method':'paired finite U/V'})
    new_var(out,'current_direction',direction,u.dims,{'units':'degree','long_name':'海流去向角：正北0°，顺时针，零速无方向'})
    # Mean vector and mean scalar speed are distinct, both computed over paired valid samples.
    mean_speed=float(np.mean(speed[ok])) if ok.any() else None
    mean_vector_speed=float(np.hypot(np.mean(aa[ok]),np.mean(bb[ok]))) if ok.any() else None
    copy_coordinates(out,vs,u,u.dims,ranges,q,forced)
    warns=['流向是流去方向，不是气象风来向；静止方向缺测。']
    if unresolved:warns.append('部分通用维度依据用户明确的逐点同位确认，而非独立坐标证据。')
    return describe(out,'velocity',{'paired_valid':int(ok.sum()),'mean_speed':mean_speed,'mean_vector_speed':mean_vector_speed},warns,['current_speed','current_direction'])

def time_bound(value,tc,cfg):
    if value in ('',None):raise Problem('须输入基准时间的起止')
    if tc['calendar'] not in ('standard','gregorian','proleptic_gregorian'):
        import cftime
        m=re.fullmatch(r'(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d):(\d\d)(?::(\d\d))?)?',str(value))
        if not m:raise Problem('非公历日期格式 YYYY-MM-DD HH:MM:SS')
        try:
            y,mo,d,h,mi,s=[int(x or 0) for x in m.groups()]
            return float(cftime.date2num(cftime.datetime(y,mo,d,h,mi,s,calendar=tc['calendar']),'seconds since 1970-01-01',calendar=tc['calendar']))
        except (ValueError,TypeError):raise Problem('基准日期不符合该日历')
    aware=tc['timezone']!='未知 / 未换算'
    src=cfg.get('zone') or cfg.get('source_zone') or ''
    # If actual timestamps are timezone-aware and no configured zone, an
    # explicit offset in the input avoids guessing the source's civil timezone.
    if aware and not src:
        sample=next((x for x in tc['labels'] if x), '')
        if sample.endswith('+00:00') or sample.endswith('Z'):src='UTC'
        elif not re.search(r'(?:Z|[+-]\d\d:\d\d)$',str(value)):raise Problem('有时区的基准边界请提供明确偏移或设置时区')
    if not aware and re.search(r'(?:Z|[+-]\d\d:\d\d)$',str(value)):raise Problem('源时间时区未知，基准时间不可混用带时区的边界')
    c=convert([str(value)],{'format':'iso','source_zone':src})['seconds'][0]
    if c is None:raise Problem('基准日期无效')
    return float(c)

def anomaly(vs,q,ranges):
    v=get_var(vs,q.get('var'));t=get_var(vs,q.get('time_var'))
    kind,temperature_unit,_=unit_info(q.get('temperature_unit') or v.attrs.get('units'))
    if kind!='temperature':raise Problem('温度距平需要明确的温度单位；未知单位请先设置')
    if len(t.dims)!=1 or t.dims[0] not in v.dims or t.shape[0]!=v.shape[v.dims.index(t.dims[0])]:raise Problem('一维时间坐标未与温度变量对齐')
    dim=t.dims[0];axis=v.dims.index(dim);tcfg=q.get('time') or {}
    raw=t.take({});tc=convert(raw,tcfg,t.attrs);seconds=np.asarray(tc['seconds'],dtype=float)
    tz=[bool(re.search(r'(?:Z|[+-]\d\d:\d\d)$',str(v))) for v in tc['labels'] if v is not None]
    if any(tz) and not all(tz):raise Problem('时间混有带时区和无时区记录，请明确源时区后计算距平')
    lo=time_bound(q.get('baseline_start'),tc,tcfg);hi=time_bound(q.get('baseline_end'),tc,tcfg)
    if hi<lo:raise Problem('基准结束时间不能早于开始时间')
    idx=np.flatnonzero(np.isfinite(seconds)&(seconds>=lo)&(seconds<=hi))
    if not idx.size:raise Problem('基准时间范围没有有效时间记录')
    minimum=optional_number(q,'min_samples',True) or 3
    if int(minimum)!=minimum:raise Problem('基准最少样本数必须为整数')
    # Preserve non-time selection; always use full resolution in the independently
    # specified baseline time span, even if display windows/stride are different.
    br={**ranges,dim:[int(idx[0]),int(idx[-1])+1,1]}
    baseline=np.take(values(v,br,q),idx-idx[0],axis=axis)
    counts=np.isfinite(baseline).sum(axis=axis);sums=np.nansum(baseline,axis=axis)
    mean=np.divide(sums,counts,out=np.full(counts.shape,np.nan),where=counts>=int(minimum))
    a=values(v,ranges,q);derived=a-np.expand_dims(mean,axis)
    tview=t.take(ranges);tv=convert(tview,tcfg,t.attrs);valid_t=np.asarray([x is not None for x in tv['seconds']],dtype=bool)
    shape=[1]*a.ndim;shape[axis]=len(valid_t);derived=np.where(valid_t.reshape(shape),derived,np.nan)
    dims=[d for d in v.dims if d!=dim];units=temperature_unit
    attrs={'units':units,'baseline_start':str(q['baseline_start']),'baseline_end':str(q['baseline_end']),'calendar':tc['calendar'],'min_samples':int(minimum)}
    out={}
    new_var(out,'temperature_anomaly',derived,v.dims,{**attrs,'long_name':'相对指定同层基准均值的温度距平'})
    new_var(out,'baseline_mean',mean,dims,{**attrs,'long_name':'基准期同层有效样本算术均值'})
    new_var(out,'baseline_count',counts,dims,{'units':'1','long_name':'基准期各层有效样本数'})
    copy_coordinates(out,vs,v,v.dims,ranges,q,{dim:t.name})
    return describe(out,'anomaly',{'baseline_records':int(idx.size),'minimum_samples':int(minimum),'insufficient_cells':int((counts<minimum).sum()),'baseline_start':str(q['baseline_start']),'baseline_end':str(q['baseline_end'])},['基准按时间范围独立选取，不受绘图时间窗口和绘图步长改变；无效时间、原始缺测及基准不足的层不产生距平。重复时次未擅自去重，每个有效记录作为一份样本。'],['temperature_anomaly','baseline_mean','baseline_count'])

def unit_convert(vs,q,ranges):
    v=get_var(vs,q.get('var'));a=values(v,ranges,q);source=q.get('source_unit') or v.attrs.get('units');result,target=transform(a,source,q.get('target_unit'))
    out={};new_var(out,'converted',result,v.dims,{'units':target,'long_name':v.name+' 单位换算','source_unit':str(source)})
    copy_coordinates(out,vs,v,v.dims,ranges,q)
    return describe(out,'convert',{'source_unit':source,'target_unit':target},[],['converted'])

def layer_mean(vs,q,ranges):
    v=get_var(vs,q.get('var'));z=get_var(vs,q.get('depth_var'))
    if len(z.dims)!=1 or z.dims[0] not in v.dims or z.shape[0]!=v.shape[v.dims.index(z.dims[0])]:raise Problem('请选择与原变量维度对齐的一维垂向坐标')
    zone_unit=q.get('depth_unit') or z.attrs.get('units','')
    group,canonical,_=unit_info(zone_unit)
    if group not in ('length','pressure'):raise Problem('垂向坐标需要明确长度或压力单位')
    lo=optional_number(q,'lower');hi=optional_number(q,'upper')
    if lo is None or hi is None or hi<=lo:raise Problem('请指定有效垂向区间，上界须大于下界')
    dim=z.dims[0];axis=v.dims.index(dim);zr=numeric(z.take(ranges));a=np.moveaxis(values(v,ranges,q),axis,0)
    if len(zr)!=len(a) or len(zr)==0 or not np.isfinite(zr).all():raise Problem('垂向坐标为空、含缺测或与选区不对齐')
    if len(zr)>1 and np.all(np.diff(zr)<0):zr=zr[::-1];a=a[::-1];reverse=True
    elif len(zr)==1 or np.all(np.diff(zr)>0):reverse=False
    else:raise Problem('垂向坐标须严格单调，不自动排序或去重')
    shape=a.shape[1:];mode=q.get('weight','sample')
    if mode not in ('sample','thickness','integral'):raise Problem('未知层平均方式')
    if mode=='sample':
        select=(zr>=lo)&(zr<=hi);data=a[select];count=np.isfinite(data).sum(axis=0)
        avg=np.divide(np.nansum(data,axis=0),count,out=np.full(shape,np.nan),where=count>0)
        coverage=count/float(select.sum()) if select.any() else np.full(shape,np.nan);warnings=['样本均值不代表物理层厚加权；覆盖率是目标区间内有效样本数/所选样本数，而非有效层厚。']
    elif mode=='thickness':
        h=get_var(vs,q.get('thickness_var'))
        if h.dims!=[dim] or h.shape!=z.shape:raise Problem('层厚变量须与垂向坐标逐层对齐')
        thickness,_=transform(numeric(h.take(ranges)),q.get('thickness_unit') or h.attrs.get('units'),canonical)
        if reverse:thickness=thickness[::-1]
        if not np.isfinite(thickness).all() or np.any(thickness<=0):raise Problem('层厚须为有限正值')
        left=zr-thickness/2;right=zr+thickness/2
        if np.any(left[1:]<right[:-1]-1e-9):raise Problem('以采样深度为中心的给定层厚存在重叠，拒绝重复加权')
        w=np.maximum(0,np.minimum(right,hi)-np.maximum(left,lo))
        broad=w.reshape((len(w),)+(1,)*len(shape));valid=np.isfinite(a)&(broad>0);covered=np.sum(np.where(valid,broad,0),axis=0);count=valid.sum(axis=0)
        avg=np.divide(np.sum(np.where(valid,a,0)*broad,axis=0),covered,out=np.full(shape,np.nan),where=covered>0)
        coverage=np.clip(covered/(hi-lo),0,1);warnings=['厚度方式把输入坐标视为层中心，按明确层厚与目标区间的相交厚度加权，未覆盖或缺测部分不填补。']
    else:
        if len(zr)<2:raise Problem('相邻区间积分至少需要两层坐标')
        if int((ranges.get(dim,[0,z.shape[0],1])+[1])[2])!=1:raise Problem('相邻区间积分要求垂向选区步长为1，防止跨过未读取层')
        dz=np.diff(zr);gap=optional_number(q,'gap_threshold',True)
        if gap is None:gap=3*float(np.median(dz))
        sums=np.zeros(shape);covered=np.zeros(shape);count=np.zeros(shape,dtype=int)
        for j,step in enumerate(dz):
            left=max(lo,zr[j]);right=min(hi,zr[j+1]);length=right-left
            if length<=0 or step>gap:continue
            ok=np.isfinite(a[j])&np.isfinite(a[j+1]);av=a[j]+(a[j+1]-a[j])*(left-zr[j])/step;bv=a[j]+(a[j+1]-a[j])*(right-zr[j])/step
            sums+=np.where(ok,(av+bv)*length/2,0);covered+=np.where(ok,length,0);count+=ok
        avg=np.divide(sums,covered,out=np.full(shape,np.nan),where=covered>0);coverage=np.clip(covered/(hi-lo),0,1)
        warnings=[f'积分只使用相邻有效端点间的线性梯形积分，不外推、不跨缺测或超过 {gap:g} {canonical} 的坐标空档；数量为有效区间数。']
    dims=[d for d in v.dims if d!=dim];out={};meta={'lower':lo,'upper':hi,'depth_units':canonical,'weight':mode,'coverage_basis':'valid samples / selected samples' if mode=='sample' else 'valid thickness / requested thickness'}
    new_var(out,'layer_average',avg,dims,{'units':v.attrs.get('units',''),'long_name':'指定垂向区间平均',**meta})
    new_var(out,'layer_valid_count',count,dims,{'units':'1','long_name':'有效区间数' if mode=='integral' else '有效样本数'})
    new_var(out,'layer_coverage',coverage,dims,{'units':'1','long_name':'有效样本数/所选样本数' if mode=='sample' else '有效厚度/目标总厚度'})
    copy_coordinates(out,vs,v,dims,ranges,q)
    return describe(out,'layer_mean',meta,warnings,['layer_average','layer_valid_count','layer_coverage'])

def calculate(vs,q):
    method=q.get('method');ranges=q.get('ranges') or {}
    if not isinstance(ranges,dict):raise Problem('选区参数无效')
    fun={'velocity':velocity,'anomaly':anomaly,'convert':unit_convert,'layer_mean':layer_mean}.get(method)
    if fun is None:raise Problem('未知海洋计算方法')
    return fun(vs,q,ranges)
