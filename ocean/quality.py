"""Observation quality diagnostics: classify, never mutate, interpolate or infer coverage."""
import math,re
import numpy as np
import pandas as pd
from .data import Problem,numeric,role
from .timeaxis import convert

TIME_UNITS={'s':1.,'sec':1.,'min':60.,'h':3600.,'day':86400.,'d':86400.,'native':1.}

def optional_number(q,key,positive=False):
    val=q.get(key)
    if val in ('',None):return None
    try:v=float(val)
    except (ValueError,TypeError,OverflowError):raise Problem(key+' 必须为有限数值')
    if not math.isfinite(v) or positive and v<=0:raise Problem(key+' 必须为有效数值'+('且大于零' if positive else ''))
    return v

def coordinate_for(vs,target,name,ranges,q):
    if not name:return None
    v=vs.get(name)
    if v is None or len(v.shape)!=1 or v.dims[0] not in target.dims:
        raise Problem('请指定目标变量维度上的一维坐标')
    axis=target.dims.index(v.dims[0])
    if v.shape[0]!=target.shape[axis]:raise Problem('坐标与变量原始维度长度不一致')
    a=v.take(ranges)
    if len(a)>100000:raise Problem('单次坐标质检最多10万条，请缩小选区')
    kind=q.get('coordinate_kind','auto')
    if kind=='auto':kind='time' if role(v.name,v.attrs)=='time' or a.dtype.kind=='M' else 'number'
    if kind=='time':
        meta=convert(a,q.get('time',{}),v.attrs)
        t=np.asarray(meta['seconds'],dtype=float);labels=meta['labels'];unit='s'
        tz=[bool(re.search(r'(?:Z|[+-]\d\d:\d\d)$',str(v))) for v in labels if v is not None]
        if any(tz) and not all(tz):raise Problem('时间坐标混有带时区和无时区记录，请明确源时区后质检')
    elif kind=='number':
        if a.dtype.kind in 'iu' and a.size and any(abs(int(x))>2**53 for x in a.flat):raise Problem('此数值坐标含超过双精度精确范围的整数；请先选用实际时间/物理坐标，避免错误判断重复或空档')
        t=numeric(a);labels=[float(x) if np.isfinite(x) else None for x in t];unit=v.attrs.get('units','样本坐标单位');meta=None
    else:raise Problem('坐标类型无效')
    return {'axis':axis,'dim':v.dims[0],'x':t,'labels':labels,'kind':kind,'unit':unit,'time':meta,'name':name}

def check(vs,q):
    v=vs.get(q.get('var'))
    if v is None:raise Problem('请选择质检变量')
    ranges=q.get('ranges') or {};src=v.take(ranges);lower=optional_number(q,'lower');upper=optional_number(q,'upper')
    if lower is not None and upper is not None and lower>upper:raise Problem('异常下限不能大于上限')
    if src.dtype.kind in 'biuf':
        a=numeric(src,q.get('missing') or []);valid=np.isfinite(a)
    else:
        if lower is not None or upper is not None:raise Problem('数值异常范围只用于数值变量')
        a=src;valid=~np.asarray(pd.isna(a));valid&=(a!='') if a.dtype.kind in 'SUO' else True
        if q.get('missing') and a.dtype.kind in 'SUO':
            for m in q['missing']:valid&=a!=str(m)
    below=np.zeros(a.shape,dtype=bool) if lower is None else valid&(a<lower)
    above=np.zeros(a.shape,dtype=bool) if upper is None else valid&(a>upper)
    total=int(a.size);good=int(valid.sum());bad=int((below|above).sum())
    summary={'variable':v.name,'shape':list(a.shape),'units':v.attrs.get('units',''),'total':total,'valid':good,'missing':total-good,'below':int(below.sum()),'above':int(above.sum()),'anomalies':bad,'lower':lower,'upper':upper,
             'coordinate_records':None,'coordinate_invalid':None,'duplicate_records':None,'reversals':None,'positive_intervals':None,'long_gaps':None,'all_missing_records':None,'missing_runs':None}
    result={'summary':summary,'intervals':None,'gaps':[],'missing_runs':[],'duplicates':[],'nominal':None,'warnings':['异常阈值用于标记；有效数含阈值异常，不改变原始数据。']}
    co=coordinate_for(vs,v,q.get('coordinate'),ranges,q)
    if co is None:
        result['warnings'].append('未指定对齐坐标。不计算重复坐标、采样间隔或应获格点。')
        return result
    axis=co['axis'];dim=co['dim'];x=co['x'];labels=co['labels'];unit=co['unit'];finite=np.isfinite(x)
    if len(x)!=a.shape[axis]:raise Problem('坐标与质检选区不对齐')
    if co['kind']=='time':
        iu=q.get('interval_unit','h')
        if iu not in TIME_UNITS:raise Problem('未知间隔单位')
        factor=TIME_UNITS[iu];display_unit='s' if iu=='native' else iu
    else:
        iu=q.get('interval_unit','native')
        if iu not in ('native','',None):raise Problem('普通数值坐标的间隔请使用原坐标单位')
        factor=1.;display_unit=unit
    threshold=optional_number(q,'gap_threshold',True);nominal=optional_number(q,'nominal_interval',True)
    n=len(x);raw_start,_,stride=(ranges.get(dim,[0,v.shape[axis],1])+[1])[:3]
    def record(i):
        i=int(i);return {'row':i,'source_index':int(raw_start+stride*i),'coordinate':labels[i]}
    pairs=finite[:-1]&finite[1:];ds=np.diff(x);pos=pairs&(ds>0);neg=pairs&(ds<0)
    intervals=ds[pos]/factor;median=float(np.median(intervals)) if len(intervals) else None
    lim=threshold if threshold is not None else (3*median if median is not None else None)
    result['intervals']={'coordinate':co['name'],'kind':co['kind'],'unit':display_unit,'count':int(pos.sum()),'min':float(intervals.min()) if len(intervals) else None,'median':median,'mean':float(intervals.mean()) if len(intervals) else None,'p05':float(np.percentile(intervals,5)) if len(intervals) else None,'p95':float(np.percentile(intervals,95)) if len(intervals) else None,'max':float(intervals.max()) if len(intervals) else None,'gap_threshold':lim,'gap_threshold_source':'manual' if threshold is not None else '3x_median','time':({k:co['time'][k] for k in ('calendar','format','timezone')} if co['time'] else None)}
    seen={}
    for i,y in enumerate(x):
        if not finite[i]:continue
        if float(y) in seen:result['duplicates'].append({**record(i),'first_row':seen[float(y)],'first_source_index':int(raw_start+stride*seen[float(y)])})
        else:seen[float(y)]=i
    if lim is not None:
        for i in np.flatnonzero(pos&(ds/factor>lim)):
            result['gaps'].append({'before':record(i),'after':record(i+1),'interval':float(ds[i]/factor)})
    # All depth/remaining dimension samples invalid at an observed coordinate row.
    rows=np.moveaxis(valid,axis,0).reshape(n,math.prod([l for j,l in enumerate(a.shape) if j!=axis]))
    all_missing=~rows.any(axis=1)
    min_run=optional_number(q,'missing_run_threshold',True) or 2
    if int(min_run)!=min_run:raise Problem('缺测连续记录阈值必须为整数')
    edges=np.flatnonzero(np.diff(np.r_[False,all_missing,False].astype(int)))
    for start,end in zip(edges[::2],edges[1::2]):
        if end-start<int(min_run):continue
        duration=None
        if finite[start:end].all() and np.all(np.diff(x[start:end])>=0):duration=float((x[end-1]-x[start])/factor)
        result['missing_runs'].append({'start':record(start),'end':record(end-1),'records':int(end-start),'duration':duration})
    summary.update(coordinate_records=n,coordinate_invalid=int((~finite).sum()),duplicate_records=len(result['duplicates']),reversals=int(neg.sum()),positive_intervals=int(pos.sum()),long_gaps=len(result['gaps']),all_missing_records=int(all_missing.sum()),missing_runs=len(result['missing_runs']))
    result['warnings'].append('采样间隔只统计原顺序相邻且两端坐标有效的正间隔。重复为坐标重复的额外记录；逆序为相邻负间隔；长空档不代表设备未开机。')
    if stride!=1:result['warnings'].append('已使用维度步长选择；诊断只反映选区，跳过的记录不可直接认定原数据缺失。')
    if nominal is not None:
        if stride!=1:raise Problem('标称间隔质检需保持坐标维度步长为1，否则未读取记录会被误判缺失')
        if finite.any():
            vals=x[finite];origin=float(vals.min());step=nominal*factor;relative=(vals-origin)/step;last=float(relative.max())
            if not math.isfinite(last) or last>1e12:raise Problem('标称时间格点超过安全范围')
            tol=1e-6;indices=np.rint(relative);on=np.abs(relative-indices)<=tol
            expected=int(math.floor(last+tol))+1
            slots=np.unique(indices[on].astype(np.int64));slots=slots[(slots>=0)&(slots<expected)]
            result['nominal']={'interval':nominal,'unit':display_unit,'origin':labels[int(np.nanargmin(x))],'end':labels[int(np.nanargmax(x))],'expected_slots':expected,'occupied_slots':int(len(slots)),'absent_slots':expected-int(len(slots)),'off_grid_records':int((~on).sum()),'tolerance_fraction':tol}
        else:result['warnings'].append('无有效坐标，无法计算标称间隔格点。')
        result['warnings'].append('标称格点基于显式输入间隔、选区最早有效坐标为锚点；统计未出现的格点，不等同理论应获记录或变量缺测。')
    else:result['warnings'].append('未指定标称间隔，不估算应获记录数；不规则剖面尤其不能据中位数推断应获。')
    return result
