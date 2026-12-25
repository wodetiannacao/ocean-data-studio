"""Combine existing plot models, preserving every panel's scientific display values.

Only axes domains and ranges are shared. This module never reads files, aligns
samples, or interpolates anything; callers run the normal model for each panel.
"""
from __future__ import annotations
import io,math
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
import numpy as np
from .data import Problem,role
from .figures import LOCK,PNG_RC,draw_panel,png_dimensions

MAX_PANELS=6
MAX_POINTS=450_000
MAX_VERTICES=700_000
MAX_TRACES=600
_LENGTH_UNITS={
    **{u:'m' for u in ('m','meter','meters','metre','metres','米')},
    **{u:'km' for u in ('km','kilometer','kilometers','kilometre','kilometres','千米','公里')},
    **{u:'cm' for u in ('cm','centimeter','centimeters','centimetre','centimetres')},
    **{u:'mm' for u in ('mm','millimeter','millimeters','millimetre','millimetres')},
}
_PRESSURE_UNITS={
    **{u:'dbar' for u in ('dbar','decibar','decibars')},
    **{u:'pa' for u in ('pa','pascal','pascals')},
    'hpa':'hpa','kpa':'kpa','mpa':'mpa','bar':'bar','bars':'bar'
}
_CAL_ALIASES={'standard':'gregorian','gregorian':'gregorian','365_day':'noleap','366_day':'all_leap'}
_UTC_NAMES={'UTC','Etc/UTC','GMT','Etc/GMT','Etc/GMT+0','Etc/GMT-0'}

def _index(n):return '' if n==1 else str(n)
def _ref(k,n):return k+_index(n)
def _axis(k,n):return k+'axis'+_index(n)
def _tag(i):return f'({chr(97+i)})'

def _size(n,settings):
    if not isinstance(settings,dict):raise Problem('组合布局参数无效')
    def integer(k,default):
        x=settings.get(k,default)
        if isinstance(x,bool):raise Problem('组合行列数必须为整数')
        try:v=float(x)
        except (TypeError,ValueError,OverflowError):raise Problem('组合行列数必须为整数')
        if not math.isfinite(v) or v!=int(v) or not 1<=v<=6:raise Problem('组合行列数范围为1–6')
        return int(v)
    cols=integer('cols',1 if n<=2 else 2)
    rows=integer('rows',math.ceil(n/cols))
    if rows*cols<n:raise Problem('组合布局的格子不够，请增加行或列')
    if rows*cols>6:raise Problem('组合布局最多6个格子')
    return rows,cols

def _time_key(p):
    a=p.get('time_axis')
    if not a or p.get('baseline') or p['mode'] in ('map','track','vector'):
        raise Problem('共享时间轴要求所有子图 X 为已转换的时间坐标')
    cal=_CAL_ALIASES.get(a['calendar'],a['calendar'])
    if a['calendar_axis']:
        # cftime seconds are expressed against the same calendar epoch, not
        # Gregorian civil time. These axes require the identical calendar.
        return 'calendar',cal,'calendar time'
    # Reject unknown civil time or mixed aware/naive labels. Matching raw
    # numbers/strings alone does not establish time alignment.
    try:d=[datetime.fromisoformat(t) for t in a['labels']]
    except (TypeError,ValueError):raise Problem('共享时间轴含不能确认的日历日期')
    if not d or any(t.tzinfo is None or t.utcoffset() is None for t in d):
        raise Problem('共享时间轴需要明确各子图时区；请先选择源时区或统一目标时区')
    if cal=='gregorian' and any(t.year<1583 for t in d):
        raise Problem('共享时间轴不自动混用早期混合公历和现代公历')
    zone=a['cfg'].get('zone') or a['cfg'].get('source_zone')
    if zone:
        # source_zone may be ignored by a pre-zoned ISO value. Confirm it
        # actually describes the displayed timezone before trusting it.
        tz=ZoneInfo(zone)
        if all(datetime.fromtimestamp(float(s),tz).utcoffset()==t.utcoffset() for s,t in zip(a['seconds'],d)):
            return 'date',cal,('offset',0) if zone in _UTC_NAMES else ('zone',zone)
    offsets={int(t.utcoffset().total_seconds()) for t in d}
    if len(offsets)!=1:raise Problem('共享时间轴要求统一明确时区；请先转换混合偏移的时间')
    return 'date',cal,('offset',next(iter(offsets)))

def _depth_key(p):
    if p.get('baseline') or p['mode'] in ('map','track','vector'):
        raise Problem('地图、轨迹、流矢量的地理坐标不能当作共享深度轴')
    a=p.get('axes',{}).get('y',{});attr=a.get('attrs',{})
    kind=role(a.get('name',''),attr)
    standard=str(attr.get('standard_name','')).lower()
    if standard in ('sea_water_pressure','sea_water_pressure_due_to_sea_water','pressure'):kind='pressure'
    if standard in ('depth','depth_below_geoid','depth_below_sea_surface'):kind='depth'
    unit=str(attr.get('units','')).strip().lower()
    canonical=(_LENGTH_UNITS if kind=='depth' else _PRESSURE_UNITS if kind=='pressure' else {}).get(unit)
    if canonical is None:
        raise Problem('共享深度轴要求所有子图为明确深度/压力坐标且声明有效单位；不能用温度、经纬度或未知单位替代')
    # Do not silently assume pressure (dbar) equals geometric depth (m), or
    # different scaled units have the same numerical coordinates.
    a=np.asarray(p['y']);a=a[np.isfinite(a)]
    if a.size==0:raise Problem('共享深度轴没有有效坐标')
    sign='nonnegative' if np.min(a)>=0 else 'nonpositive' if np.max(a)<=0 else 'mixed'
    # The supplied data may not include positive/up/down metadata. Do not join
    # depth coordinates with opposing sign conventions absent a conversion.
    return kind,canonical,sign,bool(p['rev']),str(attr.get('positive','')).lower()

def _common(keys,which):
    if any(k!=keys[0] for k in keys[1:]):
        raise Problem(f'子图{which}坐标的物理类型、单位、日历、时区或方向不兼容；请统一坐标后再共享')
    return keys[0]

def _bounds(p,k):
    a=np.asarray(p[k],dtype=float);a=a[np.isfinite(a)]
    if a.size==0:raise Problem('共享坐标没有有效值')
    lo,hi=float(a.min()),float(a.max())
    # Cells have half-width edges outside the first/last center. Include
    # those edges so the combined axes do not clip the edge observations.
    if p['z'] is not None and p['render']=='cells' and a.size>1:
        b=np.sort(a);lo-=float(b[1]-b[0])*.5;hi+=float(b[-1]-b[-2])*.5
    return lo,hi

def _union_bounds(panels,k):
    ranges=[_bounds(p,k) for p in panels]
    lo,hi=min(q[0] for q in ranges),max(q[1] for q in ranges)
    if lo==hi:
        pad=1 if k=='x' else max(abs(lo)*.01,.1);lo-=pad;hi+=pad
    return [lo,hi]

def _utc_text(v):
    if v is None:return None
    d=datetime.fromisoformat(v).astimezone(timezone.utc)
    return d.isoformat(timespec='microseconds' if d.microsecond else 'seconds').replace('+00:00','Z')

def _shared_time(pp):
    key=_common([_time_key(p) for p in pp],'时间')
    bounds=_union_bounds(pp,'x')
    # Ticks are from real selected coordinate values, not new observations.
    vals=np.unique(np.concatenate([np.asarray(p['timeplot'][0],dtype=float) for p in pp]))
    ticks=vals[np.unique(np.linspace(0,len(vals)-1,min(7,len(vals)),dtype=int))]
    fmt=pp[0]['time_axis']['formatter']
    labels=[fmt(t).replace('T',' ',1) for t in ticks]
    year=len(set(t[:4] for t in labels))>1
    short=[t[:16] if year else t[5:16] for t in labels]
    if key[0]=='date':
        local=[datetime.fromisoformat(fmt(t)) for t in ticks]
        if len(set(t.utcoffset() for t in local))>1:
            short=[s+' '+t.strftime('%z') for s,t in zip(short,local)]
        # Plotly's date parser treats offset strings as local wall-clock dates.
        # Normalise plot coordinates to UTC while retaining the intended
        # display timezone in the actual tick labels, not in the data.
        shown_bounds=[_utc_text(fmt(t)) for t in bounds]
        shown_ticks=[_utc_text(fmt(t)) for t in ticks]
    else:shown_bounds=bounds;shown_ticks=ticks.tolist()
    return dict(key=key,bounds=bounds,shown_bounds=shown_bounds,vals=ticks.tolist(),shown_vals=shown_ticks,short=short,labels=labels)

def _shared_depth(pp):
    key=_common([_depth_key(p) for p in pp],'深度/压力')
    bounds=_union_bounds(pp,'y')
    return dict(key=key,bounds=bounds,shown_bounds=bounds[::-1] if key[3] else bounds)

def _resource(pp,specs):
    points=sum(p['z'].size if p['z'] is not None else np.size(p['x']) for p in pp)
    def count_geometry(p):
        return (sum(len(q) for _,paths in p['lines'] for q in paths)+sum(len(q) for _,paths,_ in p['bands'] for q in paths)
                +(len(p['baseline'][0]) if p['baseline'] else 0)+(7*len(p['x']) if p['vec'] else 0))
    verts=sum(count_geometry(p) for p in pp)
    traces=sum(len(s['data']) for s in specs)
    if points>MAX_POINTS:raise Problem('组合图总显示点超过45万；请减少子图或缩小选区')
    if verts>MAX_VERTICES:raise Problem('组合图总等值线/填色/矢量及海岸线顶点超过70万；请减少色阶、等值线或选区')
    if traces>MAX_TRACES:raise Problem('组合图总图层超过600；请减少子图或色阶数量')
    return {'points':int(points),'vertices':int(verts),'traces':traces}

def _domains(rows,cols,pp):
    # Leave gutters for labels/ticks and a reserved colourbar column for
    # every colour-bearing panel. Equal plotted widths in each column.
    colorcols={i%cols for i,p in enumerate(pp) if p['style'] is not None}
    hgap=.085 if cols>=2 else 0
    full=(1-(cols-1)*hgap)/cols
    reserve=min(.085,full*.28) if colorcols else 0
    vgap=(.14 if rows==2 else .115 if rows==3 else .09) if rows>=2 else 0
    rowheight=(1-vgap*(rows-1))/rows
    if rowheight<.08: # six rows: preserve usable vertical extent
        vgap=.10;rowheight=(1-vgap*(rows-1))/rows
    out=[]
    for i,p in enumerate(pp):
        row,col=divmod(i,cols)
        l=col*(full+hgap);r=l+full-(reserve if col in colorcols else 0)
        top=1-row*(rowheight+vgap);bottom=top-rowheight
        out.append(([float(l),float(r)],[float(max(bottom,0)),float(top)]))
    return out

def _colorbar(bar,xd,yd):
    return {**bar,'x':xd[1]+.014,'xanchor':'left','y':sum(yd)/2,'yanchor':'middle',
            'len':(yd[1]-yd[0])*.78,'lenmode':'fraction','thickness':11,
            'tickformat':'.4g','tickfont':{'size':9},'title':{**bar.get('title',{}),'font':{'size':10}}}

def _trace(src,n,xd,yd,shared_time):
    # Copy only the small shells; original arrays and geometry are immutable.
    t={**src,'xaxis':_ref('x',n),'yaxis':_ref('y',n),'showlegend':False}
    if shared_time and shared_time['key'][0]=='date':
        t['x']=[_utc_text(v) for v in t['x']]
        if t.get('hovertemplate'):t['hovertemplate']=t['hovertemplate'].replace('%{x}','%{x} UTC')
        elif t.get('hoverinfo')!='skip':t['hovertemplate']='%{x|%Y-%m-%d %H:%M:%S} UTC<br>%{y}<extra></extra>'
    if 'colorbar' in t:t['colorbar']=_colorbar(t['colorbar'],xd,yd)
    if isinstance(t.get('marker'),dict) and 'colorbar' in t['marker']:
        t['marker']={**t['marker'],'colorbar':_colorbar(t['marker']['colorbar'],xd,yd)}
    return t

def _layout_axis(src,k,n,domain,match):
    a={**src,'domain':domain,'anchor':_ref('y' if k=='x' else 'x',n),'automargin':True}
    a['tickfont']={**a.get('tickfont',{}),'size':10}
    a['title']={**a.get('title',{}),'font':{'size':11}}
    if 'scaleanchor' in a:a['scaleanchor']=_ref(a['scaleanchor'][0],n)
    if match and n>1:a['matches']=k
    return a

def composite_model(panels,settings):
    """Return combined Plotly spec and an export plan using the same models.

    panels = [(spec, par), ...] from figures.model. The caller is responsible
    for opening only authorized data files and applying each panel's config.
    """
    if not isinstance(panels,(tuple,list)) or not 1<=len(panels)<=MAX_PANELS:
        raise Problem('组合图需要1–6个子图')
    if not isinstance(settings,dict):raise Problem('组合布局参数无效')
    for flag in ('share_time','share_depth'):
        if flag in settings and not isinstance(settings[flag],bool):raise Problem('共享轴参数必须为布尔值')
    rows,cols=_size(len(panels),settings)
    specs,pp=zip(*panels)
    resource=_resource(pp,specs)
    shared_time=_shared_time(pp) if settings.get('share_time') else None
    shared_depth=_shared_depth(pp) if settings.get('share_depth') else None
    domains=_domains(rows,cols,pp)
    data=[];ann=[]
    layout=dict(annotations=ann,showlegend=False,autosize=True,margin=dict(l=75,r=90,t=45,b=65),
                paper_bgcolor='white',plot_bgcolor='white',font=dict(color='#355365',family='Arial, Microsoft YaHei, sans-serif',size=11))
    for i,(s,p,(xd,yd)) in enumerate(zip(specs,pp,domains)):
        n=i+1
        data.extend(_trace(t,n,xd,yd,shared_time) for t in s['data'])
        xa=_layout_axis(s['layout']['xaxis'],'x',n,xd,shared_time)
        ya=_layout_axis(s['layout']['yaxis'],'y',n,yd,shared_depth)
        if shared_time:
            xa.update(range=shared_time['shown_bounds'],autorange=False,tickvals=shared_time['shown_vals'],
                      ticktext=[s.replace(' ','<br>',1) for s in shared_time['short']])
        if shared_depth:ya.update(range=shared_depth['shown_bounds'],autorange=False)
        layout[_axis('x',n)]=xa;layout[_axis('y',n)]=ya
        for a in s['layout'].get('annotations',[]):
            ann.append({**a,'x':_utc_text(a['x']) if shared_time and shared_time['key'][0]=='date' else a['x'],'xref':_ref('x',n),'yref':_ref('y',n)})
        ann.append(dict(x=xd[0],y=yd[1],xref='paper',yref='paper',xanchor='left',yanchor='bottom',
                        text=_tag(i)+' '+p['title'],showarrow=False,font=dict(size=12,color='#253e4b'),yshift=8))
    display={'panels':[{'label':_tag(i),'mode':p['mode'],'title':p['title'],**s.get('display',{})} for i,(s,p) in enumerate(zip(specs,pp))],
             'rows':rows,'cols':cols,'share_time':bool(shared_time),'share_depth':bool(shared_depth),'resource':resource,
             'time_bounds_seconds':None if not shared_time else shared_time['bounds'],
             'depth_bounds':None if not shared_depth else shared_depth['shown_bounds'],
             'notice':'共享轴仅统一显示范围；各子图独立使用所选观测及原绘图参数，不重新配对或插值。'+('时间悬停显示 UTC，刻度保持所选时区。' if shared_time and shared_time['key'][0]=='date' else '')}
    prepared=dict(panels=tuple(pp),rows=rows,cols=cols,shared_time=shared_time,shared_depth=shared_depth)
    return dict(data=data,layout=layout,display=display),prepared

def composite_png(prepared,export=None):
    """Generate a true-resolution PNG (default 600 dpi, 12x8 inches)."""
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    if export is not None and not isinstance(export,dict):raise Problem('PNG导出参数无效')
    export={'dpi':600,'width':12,'height':8,**(export or {})}
    dpi,px,py=png_dimensions(export)
    pp=prepared['panels'];rows=prepared['rows'];cols=prepared['cols']
    st=prepared['shared_time'];sd=prepared['shared_depth']
    with LOCK,matplotlib.rc_context(PNG_RC):
        fig=Figure(figsize=(px/dpi+1e-12,py/dpi+1e-12),dpi=dpi,layout='constrained')
        FigureCanvasAgg(fig)
        axes=np.asarray(fig.subplots(rows,cols,squeeze=False)).ravel()
        for i,(p,ax) in enumerate(zip(pp,axes)):
            draw_panel(fig,ax,p,tag=_tag(i))
            if st:
                ax.set_xticks(st['vals'],[s.replace(' ','\n',1) for s in st['short']])
                ax.set_xlim(st['bounds'])
            if sd:ax.set_ylim(sd['shown_bounds'])
        for ax in axes[len(pp):]:ax.set_visible(False)
        b=io.BytesIO();fig.savefig(b,format='png',dpi=dpi);return b.getvalue()
