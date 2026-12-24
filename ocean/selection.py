"""Coordinate bounds intersect index/stride selections. No interpolation or filling."""
import numpy as np
from .data import Problem,numeric
from .timeaxis import convert
def resolve_bounds(vs,q):
    ranges=dict(q.get('ranges',{}))
    for row in q.get('coordinates',[]):
        var=vs.get(row.get('variable',''))
        if var is None or len(var.shape)!=1:raise Problem('坐标过滤需选择一维变量')
        dim=var.dims[0];n=var.shape[0];start,stop,step=(ranges.get(dim,[0,n,1])+[1])[:3]
        a=var.take(ranges);kind=row.get('kind','number')
        lo=row.get('min');hi=row.get('max')
        if kind=='time':
            t=convert(a,q.get('time',{}),var.attrs);x=np.asarray([np.nan if val is None else val for val in t['seconds']],dtype=float)
            def bound(s):
                if t['format']=='cf' and t['calendar'] not in ('standard','gregorian','proleptic_gregorian'):
                    import cftime,re
                    m=re.fullmatch(r'(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d):(\d\d)(?::(\d\d))?)?',str(s))
                    if not m:raise Problem('日历范围格式 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS')
                    y,mo,d,h,mi,ss=[int(v or 0) for v in m.groups()]
                    return cftime.date2num(cftime.datetime(y,mo,d,h,mi,ss,calendar=t['calendar']),'seconds since 1970-01-01',calendar=t['calendar'])
                tz=q.get('time',{}).get('zone') or q.get('time',{}).get('source_zone') or ('UTC' if t['format'].startswith('unix') else '')
                return convert([s],{'format':'iso','source_zone':tz})['seconds'][0]
        else:x=numeric(a);bound=float
        mask=np.isfinite(x)
        if lo not in ('',None):
            b=bound(lo)
            if b is None:raise Problem('坐标下界无效')
            mask&=(x>=b)
        if hi not in ('',None):
            b=bound(hi)
            if b is None:raise Problem('坐标上界无效')
            mask&=(x<=b)
        i=np.flatnonzero(mask)
        if not i.size:raise Problem('选定坐标范围没有样本')
        if np.any(np.diff(i)!=1):raise Problem('该坐标区间对应多个不连续片段，请分段选择（不会把中间空档当样本）')
        ranges[dim]=[start+step*int(i[0]),min(stop,start+step*(int(i[-1])+1)),step]
    return ranges
