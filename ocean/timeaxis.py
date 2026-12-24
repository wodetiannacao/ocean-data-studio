from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
import re
import numpy as np,pandas as pd
from .data import Problem
def convert(a,cfg,attrs=None):
    attrs=attrs or {}; fmt=cfg.get('format','auto'); cal=cfg.get('calendar') or attrs.get('calendar','standard');units=cfg.get('units') or attrs.get('units','');src=cfg.get('source_zone') or '';dst=cfg.get('zone') or ''; values=np.asarray(a).ravel()
    if fmt=='auto':
        if ' since ' in units.lower():fmt='cf'
        elif np.asarray(a).dtype.kind in 'Mm':fmt='iso'
        else:
            sample=next((str(v) for v in values if not pd.isna(v)), '')
            if re.match(r'^\d{4}[-/]\d\d?[-/]\d\d?',sample):fmt='iso'
            else:raise Problem('未声明的数字时间不能可靠判定。请选择 Unix 秒/毫秒、MATLAB 或 Excel 基准。')
    validfmt={'iso','cf','unix_s','unix_ms','matlab','excel1900','excel1904'}
    if fmt not in validfmt:raise Problem('未知时间格式')
    try: stz=ZoneInfo(src) if src else None; dtz=ZoneInfo(dst) if dst else None
    except KeyError:raise Problem('未知时区，请使用 UTC 或 Asia/Shanghai 等 IANA 名称')
    if len(values)>100000:raise Problem('日期转换每次最多 10 万个，请切片')
    labels=[]; ticks=[];unknown=False;has_tz=False;bad=0
    for v in values:
        try:
            if pd.isna(v):raise ValueError()
            if fmt=='cf':
                import cftime
                c=cftime.num2date(float(v),units,calendar=cal)
                if cal not in ('standard','gregorian','proleptic_gregorian') or (cal!='proleptic_gregorian' and c.year<1583) or not 1<=c.year<=9999:
                    if src or dst:raise Problem('非公历时间保留原日历，不作民用时区换算')
                    labels.append(c.isoformat());ticks.append(float(cftime.date2num(c,'seconds since 1970-01-01',calendar=cal)));continue
                d=datetime(c.year,c.month,c.day,c.hour,c.minute,c.second,c.microsecond)
                # CF numeric offsets are removed by cftime; do not apply them twice.
                if re.search(r'(Z|[+-]\d{1,2}(:?\d{2})?)\s*$',units.split('since')[-1].strip(),re.I) and re.search(r'\d:\d',units):d=d.replace(tzinfo=timezone.utc)
            elif fmt=='iso':d=pd.Timestamp(v).to_pydatetime()
            elif fmt.startswith('unix_'):d=datetime.fromtimestamp(float(v)/(1000 if fmt=='unix_ms' else 1),timezone.utc)
            elif fmt=='matlab':d=datetime.fromordinal(int(float(v)))+timedelta(days=float(v)%1-366)
            elif fmt=='excel1904':d=datetime(1904,1,1)+timedelta(days=float(v))
            else:
                f=float(v)
                if 60<=f<61:raise ValueError('Excel fictitious leap day')
                d=datetime(1899,12,31)+timedelta(days=f-(1 if f>=61 else 0))
            if d.tzinfo is None and stz is not None:d=pd.Timestamp(d).tz_localize(stz,ambiguous='raise',nonexistent='raise').to_pydatetime()
            if dtz is not None:
                if d.tzinfo is None:raise Problem('原时区未声明；指定源时区后再转换')
                d=d.astimezone(dtz)
            unknown|=d.tzinfo is None;has_tz|=d.tzinfo is not None
            ticks.append((d-datetime(1970,1,1)).total_seconds() if d.tzinfo is None else d.timestamp());labels.append(d.isoformat(timespec='seconds'))
        except Problem:raise
        except (ValueError,TypeError,OverflowError,OSError):bad+=1;labels.append(None);ticks.append(None)
    spans=[j-i for i,j in zip(ticks,ticks[1:]) if i is not None and j is not None]
    pos=[x for x in spans if x>0]; cadence=float(np.median(pos)) if pos else None
    return {'labels':labels,'seconds':ticks,'calendar':cal if fmt=='cf' else 'gregorian','format':fmt,'timezone':dst or ('未知 / 未换算' if unknown else src or ('保留时间偏移' if has_tz else '日历时间')),'invalid':bad,'median_seconds':cadence,'largest_gap_seconds':max(pos,default=None),'gaps_over_3x_median':sum(x>3*cadence for x in pos) if cadence else 0,'reversals':sum(x<0 for x in spans)}
