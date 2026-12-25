"""Shared scientific rendering model. Preview and PNG use the same display arrays."""
from __future__ import annotations
import io,threading,re
from datetime import datetime,timedelta,timezone
import numpy as np
from .data import Problem,numeric,role,dimension_identity
from .timeaxis import convert
from .display import process_grid,orient_axis,gaps,fine_axis,number,GRID_LIMIT,recommend_axis,axis_scale,expanded_len,subdivision_counts
from .colors import colorstyle,contour_values
LOCK=threading.Lock()

def js(a):
    def val(x):
        if isinstance(x,list):return [val(y) for y in x]
        if x is None:return None
        if isinstance(x,(int,float,np.number)):return float(x) if np.isfinite(x) else None
        return str(x)
    return val(np.asarray(a).tolist())

def time_label_factory(sec,labels,meta,cfg):
    original=dict(zip(map(float,sec),map(str,labels)))
    cal=meta['calendar']
    other=cal not in ('standard','gregorian','proleptic_gregorian')
    if other:
        import cftime
        def format_one(s):
            return original.get(float(s)) or cftime.num2date(float(s),'seconds since 1970-01-01',calendar=cal).isoformat()
    else:
        start=datetime.fromisoformat(str(labels[0]))
        tz=None
        zone=cfg.get('zone') or cfg.get('source_zone')
        if zone:
            from zoneinfo import ZoneInfo
            tz=ZoneInfo(zone)
        def format_one(s):
            if start.tzinfo:
                # Preserve exact converted instants, including fractional seconds,
                # while retaining each original sample's observed timezone offset.
                # This also lets a composed axis map both preview and PNG to UTC.
                d=datetime.fromisoformat(original[float(s)]) if float(s) in original else None
                zone=d.tzinfo if d is not None else tz or start.tzinfo
                dt=datetime.fromtimestamp(float(s),zone)
                return dt.isoformat(timespec='microseconds' if dt.microsecond else 'seconds')
            if float(s) in original:return original[float(s)]
            return (start+timedelta(seconds=float(s)-float(sec[0]))).isoformat(timespec='seconds')
    return format_one,other

def geometry(x,y,z,levels,style,filled):
    """ContourPy is Matplotlib's installed contour engine. Disable corner masking:
    a cell needs all four vertices observed/valid. Return the same paths to both renderers.
    """
    import contourpy
    if min(z.shape)<2:return [],[],[]
    cg=contourpy.contour_generator(x=x,y=y,z=np.ma.masked_invalid(z),corner_mask=False,line_type='Separate',fill_type='OuterOffset')
    lines=[];bands=[];labels=[];cost=0
    for level in levels:
        paths=cg.lines(float(level));lines.append((float(level),paths))
        cost+=sum(len(p) for p in paths)
        if paths:
            # Label a substantial segment, avoiding tiny isolated closed loops.
            sx=max(float(np.ptp(x)),1e-12);sy=max(float(np.ptp(y)),1e-12)
            def arc(p):return np.r_[0.,np.cumsum(np.hypot(np.diff(p[:,0])/sx,np.diff(p[:,1])/sy))]
            best=max(paths,key=lambda p:arc(p)[-1]);d=arc(best)
            if d[-1]>.035:
                i=int(np.searchsorted(d,d[-1]*.52));labels.append((float(best[i,0]),float(best[i,1]),float(level)))
    if filled:
        edges,colors=style.bins()
        for i,c in enumerate(colors):
            # Out-of-range values are color-clipped, never deleted from z.
            low=-np.inf if i==0 else float(edges[i])
            high=np.inf if i==len(colors)-1 else float(edges[i+1])
            polys,offsets=cg.filled(low,high)
            cost+=sum(len(p) for p in polys)
            if cost>350000:raise Problem('填色多边形超过显示上限；请缩小选区或减少色阶')
            if polys:bands.append((c,polys,offsets))
    if cost>350000:raise Problem('等值线几何超过显示上限；请缩小选区')
    return lines,bands,labels

def _dimension_range(v,dim,ranges):
    n=v.shape[v.dims.index(dim)];r=ranges.get(dim,[0,n,1])
    try:
        if not isinstance(r,list) or len(r) not in (2,3):raise ValueError()
        a,b,s=map(int,r if len(r)==3 else [*r,1])
    except (TypeError,ValueError,OverflowError):raise Problem('维度范围需要起点、终点及步长')
    if not 0<=a<=b<=n or s<1:raise Problem(f'{dim} 的索引超界或步长无效')
    return [a,b,s],len(range(a,b,s))

def _grid_dims(vx,vy,vz,ranges,strict=False):
    ix,iy,iz=dimension_identity(vx),dimension_identity(vy),dimension_identity(vz)
    if len(ix)==len(iy)==1 and ix[0]!=iy[0] and iz.count(ix[0])==iz.count(iy[0])==1:
        px,py=iz.index(ix[0]),iz.index(iy[0])
        if vz.shape[px]!=vx.shape[0] or vz.shape[py]!=vy.shape[0]:
            raise Problem('格点坐标长度与Z的声明维度不一致')
        if vz.dims[px]!=vx.dims[0] or vz.dims[py]!=vy.dims[0]:
            raise Problem('格点坐标与Z的维度名称不一致')
        for i,d in enumerate(vz.dims):
            if i not in (px,py) and _dimension_range(vz,d,ranges)[1]!=1:
                raise Problem(f'请先限定 Z 的额外维度 {d} 为一个索引')
        return px,py
    # Labelled dimensions are authoritative even when lengths happen to match.
    if strict or any(getattr(v,'labelled_dims',False) for v in (vx,vy,vz)) or not all(all(re.fullmatch(r'axis\d+',d) for d in v.dims) for v in (vx,vy,vz)):
        raise Problem('X、Y 必须为两个独立的一维坐标，并与 Z 的实际维度一致；不能因长度相同而配对')
    return None

def _map_sampling(vs,c,ranges):
    vx,vy,vz=[vs.get(c.get(k)) for k in ('x','y','z')]
    if any(v is None for v in (vx,vy,vz)):raise Problem('请选择经度、纬度和二维Z变量')
    selected_roles=c.get('coordinate_roles',{})
    if not isinstance(selected_roles,dict):raise Problem('经纬度手动角色参数无效')
    for k,v,expected in [('x',vx,'lon'),('y',vy,'lat')]:
        detected=role(v.name,v.attrs,v.shape);declared=role('',v.attrs,v.shape)
        unit=str(v.attrs.get('units','')).strip().lower()
        standard=str(v.attrs.get('standard_name','')).strip().lower()
        if standard in ('projection_x_coordinate','projection_y_coordinate','grid_latitude','grid_longitude'):
            raise Problem('投影或旋转网格坐标不能直接当作地理经纬度')
        # An explicit physical unit/CF declaration outranks a guessed name
        # or a manual role, but an unknown name/unknown unit can be manually
        # identified given a true independent geographic coordinate range.
        degree_units={'','unknown','none','n/a','未声明','未知','degrees','degree','deg','°','degrees_east','degree_east','degrees_e','degree_e','degreese','degreee','degrees_north','degree_north','degrees_n','degree_n','degreesn','degreen'}
        known_nongeo=unit.replace(' ','_') not in degree_units
        if known_nongeo or declared and declared!=expected:
            raise Problem('所选经纬度坐标声明了不兼容的物理单位或CF角色')
        if detected!=expected and selected_roles.get(k)!=expected:
            raise Problem('地图格点需要已识别的经度与纬度坐标，或明确设置 X 为经度、Y 为纬度')
    if c.get('time',{}).get('enabled',False):raise Problem('经度坐标不能进行时间转换')
    px,py=_grid_dims(vx,vy,vz,ranges,strict=True)
    xd,yd=vx.dims[0],vy.dims[0]
    xr,nx=_dimension_range(vx,xd,ranges);yr,ny=_dimension_range(vy,yd,ranges)
    if nx<2 or ny<2:raise Problem('格点地图至少需要两个经度及纬度位置')
    # Coordinates are cheap one-dimensional reads. Validate the entire chosen
    # region before display subsampling, so a stride cannot hide a bad axis.
    x=orient_axis(numeric(vx.take(ranges),c.get('missing',[])))
    y=orient_axis(numeric(vy.take(ranges),c.get('missing',[])))
    if y.min() < -90.000001 or y.max()>90.000001 or x.max()-x.min()>360.000001:
        raise Problem('经纬度范围超出地理坐标定义')
    opts=c.get('options',{});budget=GRID_LIMIT
    if opts.get('render_style')!='points' and opts.get('refine_mode','factor')=='factor':
        fx=number(opts.get('interpolate'),'X 插值倍数',1,1,8)
        fy=number(opts.get('interpolate_y'),'Y 插值倍数',0,0,8) or fx
        if fx!=int(fx) or fy!=int(fy):raise Problem('插值倍数必须为整数')
        budget=max(4,int(GRID_LIMIT//(fx*fy)))
    sx=sy=1
    if nx*ny>budget:
        f=int(np.ceil(np.sqrt(nx*ny/budget)))
        sx=min(nx-1,f);sy=min(ny-1,f)
        while int(np.ceil(nx/sx))*int(np.ceil(ny/sy))>budget:
            ax,ay=int(np.ceil(nx/sx)),int(np.ceil(ny/sy))
            if (ax>=ay and sx<nx-1) or sy>=ny-1:sx+=1
            else:sy+=1
    selected=dict(ranges);selected[xd]=xr;selected[yd]=yr
    actual=dict(selected);actual[xd]=[xr[0],xr[1],xr[2]*sx];actual[yd]=[yr[0],yr[1],yr[2]*sy]
    xs=x[::sx];ys=y[::sy]
    info=dict(source_shape=[int(vy.shape[0]),int(vx.shape[0])],source_variable_shape=list(vz.shape),
              regional_shape=[ny,nx],display_shape=[len(ys),len(xs)],
              requested_ranges=selected,read_ranges=actual,auto_stride={'x':sx,'y':sy},
              decimated=sx>1 or sy>1,purpose='display_only',
              regional_points=nx*ny,read_points=len(xs)*len(ys),grid_inferred=bool(getattr(vz,'grid_inferred',False)))
    return actual,xs,ys,info,[float(x.min()),float(x.max()),float(y.min()),float(y.max())],px,py

def model(vars,c):
    timeta=None
    mode=c.get('mode','line');ranges=c.get('ranges',{});miss=c.get('missing',[]);opts=c.get('options',{})
    sampling=None;map_box=None;grid_order=None;map_coords=None
    if mode=='map' and c.get('z'):
        ranges,mx,my,sampling,map_box,px,py=_map_sampling(vars,c,ranges);map_coords={'x':mx,'y':my};grid_order=(px,py)
    def get(k):
        nonlocal timeta
        if map_coords is not None and k in map_coords:return map_coords[k]
        n=c.get(k)
        if n not in vars:raise Problem('请选择 '+k.upper()+' 变量')
        v=vars[n];a=v.take(ranges)
        if k=='x' and c.get('time',{}).get('enabled',False):
            # Mask explicitly declared missing times before parsing them.
            if miss and np.asarray(a).dtype.kind in 'iuf':a=numeric(a,miss)
            timeta=convert(a,c['time'],v.attrs)
            return np.asarray(timeta['seconds'],dtype='f8').reshape(a.shape)
        return numeric(a,miss)
    def line(a):
        a=np.squeeze(a)
        if a.ndim>1:raise Problem('此图需要一维序列，请在选区中固定其他维度为 1 个索引')
        return a.reshape(-1)
    def limit(n):
        if n>GRID_LIMIT:raise Problem('显示上限 15 万点；请使用维度步长减采样，统计不受此显示上限影响')
    if mode not in ('line','scatter','profile','ts','track','map','heat','contour','vector'):raise Problem('未知图型')
    x=line(get('x'));y=line(get('y'));z=None;u=None;v=None;vec=None
    if mode in ('heat','contour') or (mode=='map' and c.get('z')):
        if grid_order is None:grid_order=_grid_dims(vars[c['x']],vars[c['y']],vars[c['z']],ranges)
        # Read the field only once, after selection and any display-only stride.
        z=get('z').squeeze();limit(z.size)
        orient=c.get('transpose','auto')
        if grid_order is not None:
            px,py=grid_order;needed=px<py
            if orient in ('yes','no') and (orient=='yes')!=needed:
                raise Problem('手动转置与声明的X/Y格点维度冲突，请使用自动转置')
            if needed:z=z.T
        elif orient=='yes':z=z.T
        elif orient=='auto' and z.shape!=(len(y),len(x)) and z.T.shape==(len(y),len(x)):z=z.T
        if z.shape!=(len(y),len(x)):raise Problem(f'Z 的维度 {z.shape} 与坐标 ({len(y)}, {len(x)}) 不一致')
    else:
        if x.size!=y.size:raise Problem('X 与 Y 的长度不同：独立经纬度格点应选择“地图”和二维Z变量，轨迹需同一采样维度')
        if dimension_identity(vars[c['x']])!=dimension_identity(vars[c['y']]) and (getattr(vars[c['x']],'labelled_dims',False) or getattr(vars[c['y']],'labelled_dims',False)):
            raise Problem('X 与 Y 不在同一声明采样维度；不能因长度相同而当作轨迹或配对观测')
        limit(len(x))
        if mode=='vector':
            u=line(get('u'));v=line(get('v'))
            if not(len(u)==len(v)==len(x)) or any(dimension_identity(vars[c[k]])!=dimension_identity(vars[c['x']]) for k in ('u','v')):raise Problem('坐标与 U/V 必须在相同采样位置及维度')
            if len(x)>3000:raise Problem('矢量图最多 3000 个箭头，请增加维度步长')
    def units(k):
        n=c.get(k,'');return vars[n].attrs.get('units','') if n in vars else ''
    def label(k):
        n=c.get(k,'');unit=units(k)
        pretty={'time':'时间','depth':'深度','temperature':'温度','temp':'温度','salinity':'盐度','lon':'经度','lat':'纬度','u':'东向分量','v':'北向分量'}
        if unit=='degC':unit='°C'
        if k=='x' and timeta:
            tz=timeta['timezone'];first=next((i for i in timeta['labels'] if i),'')
            if first.endswith('+00:00') and not c.get('time',{}).get('zone'):tz='UTC'
            return '时间'+(f' ({tz})' if tz in ('UTC','Asia/Shanghai') or '/' in tz and tz!='未知 / 未换算' else '')
        return (pretty.get(n,n)+(f' ({unit})' if unit else ''))
    timeplot=None;calendar_axis=False;format_time=None;original_x=x.copy()
    if timeta:
        if not np.isfinite(x).all():raise Problem('X 坐标含无效时间，请用选区剔除无效坐标；未生成虚构时间')
        format_time,calendar_axis=time_label_factory(x,timeta['labels'],timeta,c.get('time',{}))
        if mode=='line':
            # Existing time-series behavior: break long gaps only for monotonic time.
            orient_axis(x)
            bb,cad=gaps(x)
            if bb.any():x,y=fine_axis(x,y,0,1,bb,cad,only_gaps=True)
    def X(v):
        if v is None:return None
        return format_time(v) if timeta and not calendar_axis else float(v)
    def Xs(a):return [X(i) if i is not None and np.isfinite(i) else None for i in a]
    title=str(opts.get('title',''))[:140];xlabel=str(opts.get('xlabel','') or label('x'))[:100];ylabel=str(opts.get('ylabel','') or label('y'))[:100]
    rev=bool(opts.get('reverse_y',mode in ('profile','heat','contour')));dark='#0b7883'
    data=[];ann=[];style=None;lines=[];bands=[];labels=[];display={};render='none';levels=np.array([])
    showgrid=bool(opts.get('grid',True))
    linewidth=number(opts.get('contour_width'),'等值线宽',1,.25,5)
    linecolor=opts.get('contour_color','#284655')
    if not isinstance(linecolor,str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',linecolor):raise Problem('等值线颜色必须为 #RRGGBB')
    showlabels=bool(opts.get('contour_labels',True))
    if z is not None:
        render=opts.get('render_style','auto')
        if render=='auto':render='contour' if mode=='contour' else 'cells'
        if render not in ('cells','filled','contour','both','points'):raise Problem('未知填色方式')
        raw=z
        x,y,z,display=process_grid(x,y,z,opts,units('x'),units('y'),bool(timeta),raw_points=render=='points')
        style=colorstyle(raw,opts,label('z'))
        if render in ('filled','both') and style.boundaries is None:
            style.boundaries,style.colors=style.bins()
        # A requested contour-only or filled-with-lines mode always uses levels.
        if render not in ('points','filled'):levels=contour_values(z,opts,required=render in ('contour','both'))
        lines,bands,labels=geometry(x,y,z,levels,style,render in ('filled','both')) if render!='points' else ([],[],[])
        processed=display['smoothing']!='none' or display['refined']
        hover='%{x}<br>%{y}<br>%{z:.4g}'+(' · 显示值' if processed else ' · 观测值')+'<extra></extra>'
        scale=style.plot_scale()
        cb=dict(colorscale=scale,colorbar=style.bar(),zmin=style.lo,zmax=style.hi)
        if render=='cells':
            data.append(dict(type='heatmap',x=Xs(x),y=js(y),z=js(z),**cb,connectgaps=False,hoverongaps=False,hovertemplate=hover,zsmooth=False))
        elif render=='points':
            iy,ix=np.where(np.isfinite(z))
            data.append(dict(type='scattergl',mode='markers',x=Xs(x[ix]),y=js(y[iy]),marker=dict(color=js(z[iy,ix]),colorscale=scale,cmin=style.lo,cmax=style.hi,colorbar=style.bar(),showscale=True,size=5),hovertemplate='%{x}<br>%{y}<br>%{marker.color:.4g}<extra>原始观测</extra>'))
        else:
            # Filled polygons are generated with the exact same missing-cell
            # mask, levels, colors and coordinates used for the PNG.
            for col,polys,offsets in bands:
                xx=[];yy=[]
                for p,off in zip(polys,offsets):
                    for a,b in zip(off[:-1],off[1:]):
                        ring=p[a:b];xx.extend(Xs(ring[:,0]));yy.extend(js(ring[:,1]));xx.append(None);yy.append(None)
                data.append(dict(type='scatter',mode='lines',x=xx,y=yy,fill='toself',fillcolor=col,line=dict(color=col,width=.8,simplify=False),hoverinfo='skip',showlegend=False))
            # Dummy marker exposes the real colorbar without adding observed values.
            data.append(dict(type='scatter',mode='markers',x=[X(x[0]),X(x[-1])],y=[float(y[0]),float(y[-1])],marker=dict(color=[style.lo,style.hi],colorscale=scale,cmin=style.lo,cmax=style.hi,colorbar=style.bar(),showscale=True,size=1,opacity=0),hoverinfo='skip',showlegend=False))
        for lev,paths in lines:
            xx=[];yy=[]
            for p in paths:xx.extend(Xs(p[:,0]));yy.extend(js(p[:,1]));xx.append(None);yy.append(None)
            if xx:data.append(dict(type='scatter',mode='lines',x=xx,y=yy,line=dict(color=linecolor,width=linewidth,simplify=False),hoverinfo='skip',name=f'{lev:g}',showlegend=False))
        if showlabels:
            for a,b,lev in labels:ann.append(dict(x=X(a),y=b,text=f'{lev:g}',showarrow=False,font=dict(size=10,color=linecolor),bgcolor='rgba(255,255,255,.70)',borderpad=1))
        display.update(render=render,color_min=style.lo,color_max=style.hi,color_unit=style.label,colors=style.colors,color_levels=style.boundaries.tolist() if style.boundaries is not None else [],contours=levels.tolist(),contour_count=sum(bool(p) for _,p in lines),shape=list(z.shape))
    elif mode=='vector':
        scale=number(opts.get('vector_scale'),'矢量比例',1,1e-12);fx=[];fy=[]
        for a,b,p,q in zip(x,y,u,v):
            if not np.isfinite([a,b,p,q]).all():continue
            dx=p*scale;dy=q*scale
            fx.extend([a,a+dx,None,a+.75*dx-.13*dy,a+dx,a+.75*dx+.13*dy,None]);fy.extend([b,b+dy,None,b+.75*dy+.13*dx,b+dy,b+.75*dy-.13*dx,None])
        data.append(dict(type='scatter',mode='lines',x=fx,y=fy,line={'color':dark,'width':1.4},hoverinfo='skip'))
        vec=(u,v,scale)
    else:data.append(dict(type='scatter',mode='markers' if mode in ('scatter','ts','map') else 'lines+markers' if mode=='track' else 'lines',x=Xs(x),y=js(y),connectgaps=False,line={'color':dark,'width':2},marker={'size':6,'color':dark}))
    axis=dict(showgrid=showgrid,gridcolor='#e4ebee',zeroline=False,automargin=True,ticks='outside',ticklen=4,tickcolor='#8599a6',showline=True,linecolor='#9aaeb9',linewidth=1,tickfont=dict(size=11,color='#526b7a'))
    layout=dict(title={'text':title,'x':.06},xaxis={**axis,'title':{'text':xlabel}},yaxis={**axis,'title':{'text':ylabel},'autorange':'reversed' if rev else True},annotations=ann,showlegend=False,margin=dict(l=63,r=28,t=18,b=57),paper_bgcolor='white',plot_bgcolor='#fff',font={'color':'#355365','family':'Arial, Microsoft YaHei, sans-serif','size':12})
    if timeta:
        # Use original sample date labels on both renderers; CF non-Gregorian
        # coordinates stay numeric (no imaginary Gregorian dates).
        ii=np.unique(np.linspace(0,len(original_x)-1,min(len(original_x),6),dtype=int));ts=original_x[ii]
        ticks=[format_time(s).replace('T',' ') for s in ts]
        timeplot=(ts,ticks)
        if calendar_axis:layout['xaxis'].update(type='linear',tickvals=ts.tolist(),ticktext=ticks)
        else:layout['xaxis'].update(type='date',tickvals=Xs(ts),ticktext=[s[5:16].replace(' ','<br>') for s in ticks],hoverformat='%Y-%m-%d %H:%M:%S')
    if z is not None and render in ('filled','both','contour'):
        layout['xaxis'].update(range=[X(x[0]),X(x[-1])],autorange=False)
        layout['yaxis'].update(range=[float(y[-1]),float(y[0])] if rev else [float(y[0]),float(y[-1])],autorange=False)
    geo=mode in ('map','track','vector');baseline=None
    if geo:
        from .maps import coast
        bx,by,box=coast(x,y,bounds=map_box)
        if box:
            layout['xaxis']['range']=box[:2];layout['yaxis']['range']=box[2:];layout['xaxis']['autorange']=False;layout['yaxis']['autorange']=False
            # Preserve the geographic bounds. Plotly's default scaleanchor
            # can enlarge axis ranges to satisfy aspect ratio; limit the
            # drawn domain instead so the selected region remains exact.
            layout['xaxis']['constrain']='domain'
            layout['yaxis'].update(scaleanchor='x',constrain='domain',scaleratio=1/max(.05,float(np.cos(np.deg2rad((box[2]+box[3])/2)))))
            if bx:data.append(dict(type='scatter',mode='lines',x=bx,y=by,line={'color':'#717f78','width':1.1},hoverinfo='skip',name='海岸线'))
            baseline=(bx,by,box)
    notice=[]
    if sampling is not None:
        display['sampling']=sampling
        if sampling['decimated']:notice.append(f"地图显示抽样 X×{sampling['auto_stride']['x']} / Y×{sampling['auto_stride']['y']}（{sampling['read_points']:,}/{sampling['regional_points']:,} 格；原始统计与数据不变）")
    if display.get('smoothing','none')!='none':
        name='高斯平滑' if display['smoothing']=='gaussian' else '滑动平均'
        notice.append(f"{name} X {display['x_width']:g} {display['x_unit']} / Y {display['y_width']:g} {display['y_unit']}")
    if display.get('refined'):
        if display['refine_mode']=='step':
            specs=[]
            if display['step_x']:specs.append(f"X ≤ {display['step_x']:g} {display['x_unit']}")
            if display['step_y']:specs.append(f"Y ≤ {display['step_y']:g} {display['y_unit']}")
            notice.append("线性加密 "+' / '.join(specs))
        elif display['factor']==display['factor_y']:notice.append(f"线性加密 ×{display['factor']}")
        else:notice.append(f"线性加密 X ×{display['factor']} / Y ×{display['factor_y']}")
    if render=='points':notice.append('原始有效观测点')
    display['notice']=' · '.join(notice)
    axes={k:{'name':vars[c[k]].name,'attrs':dict(vars[c[k]].attrs)} for k in ('x','y')}
    # Composition uses identity of actual physical coordinates, never renamed plot labels.
    time_axis=None if not timeta else dict(calendar=timeta['calendar'],timezone=timeta['timezone'],labels=timeta['labels'],seconds=timeta['seconds'],cfg=dict(c.get('time',{})),formatter=format_time,calendar_axis=calendar_axis)
    return dict(data=data,layout=layout,display=display),dict(axes=axes,time_axis=time_axis,x=x,y=y,z=z,vec=vec,mode=mode,title=title,xlabel=xlabel,ylabel=ylabel,rev=rev,baseline=baseline,timeplot=timeplot,style=style,render=render,lines=lines,bands=bands,labels=labels if showlabels else [],linewidth=linewidth,linecolor=linecolor,grid=showgrid,notice=display['notice'])

def recommend_smoothing(vs,cfg,level='light',method='gaussian'):
    """Read the exact selected source grid, return a proposal, never apply it."""
    if level not in ('light','moderate') or method not in ('gaussian','mean'):
        raise Problem('请选择轻度/中度，以及高斯或滑动平均')
    mode=cfg.get('mode','line');opts=cfg.get('options',{});ranges=cfg.get('ranges',{});missing=cfg.get('missing',[])
    if mode not in ('heat','contour') and not(mode=='map' and cfg.get('z')):
        raise Problem('自动平滑建议适用于二维格点填色/等值线/有格点的地图；不适用于剖面、轨迹或流矢量')
    if opts.get('render_style')=='points':
        raise Problem('原始观测散点模式保持原始值，不提供显示平滑建议；请改为格点填色或等值线')
    def take(k):
        name=cfg.get(k)
        if name not in vs:raise Problem('请选择 '+k.upper()+' 变量')
        return vs[name],vs[name].take(ranges)
    vx,rawx=take('x');vy,rawy=take('y');vz,rawz=take('z');time_enabled=bool(cfg.get('time',{}).get('enabled',False))
    errors={}
    if time_enabled:
        try:
            if missing and np.asarray(rawx).dtype.kind in 'iuf':rawx=numeric(rawx,missing)
            tx=convert(rawx,cfg['time'],vx.attrs)
            x=np.asarray(tx['seconds'],dtype='f8').reshape(np.asarray(rawx).shape)
        except Problem as e:
            errors['x']=str(e);x=np.full(np.asarray(rawx).shape,np.nan)
    else:x=numeric(rawx,missing)
    y=numeric(rawy,missing)
    def line(a,k):
        a=np.squeeze(a)
        if a.ndim>1:errors[k]='平滑坐标必须为一维，请固定其他维度';return np.array([],dtype=float)
        return a.reshape(-1)
    x=line(x,'x');y=line(y,'y')
    z=np.squeeze(rawz)
    # Match the plot's exact orientation and dimensional checks. No smoothing,
    # contouring, resampling, colour processing or statistical mutation occurs.
    transpose=cfg.get('transpose','auto')
    if transpose=='yes':z=z.T
    elif transpose=='auto':
        dims=[d for d,l in zip(vz.dims,np.asarray(rawz).shape) if l>1]
        if len(dims)==2 and vx.dims==[dims[0]] and vy.dims==[dims[1]]:z=z.T
        elif z.shape!=(len(y),len(x)) and z.T.shape==(len(y),len(x)):z=z.T
    global_reason=''
    if z.shape!=(len(y),len(x)) or min(len(x),len(y))<2:
        global_reason=f'当前选区网格与X/Y长度不匹配或不足两个位置（Z {z.shape}，Y {len(y)}，X {len(x)}），请调整选区'
    elif z.size>GRID_LIMIT:global_reason='当前选区超过15万显示点，请缩小选区或使用维度步长'
    axes={}
    for k,a,v,other in [('x',x,vx,len(y)),('y',y,vy,len(x))]:
        axes[k]=recommend_axis(a,v.attrs.get('units',''),opts.get(k+'_scale','auto'),time_enabled and k=='x',method,level,other)
        if k in errors:axes[k].update(enabled=False,width=0.,reason=errors[k],coordinate_valid=False)
    if not all(a['coordinate_valid'] for a in axes.values()) and not global_reason:
        global_reason='一条或多条坐标轴含无效、重复或乱序位置；请先修正选区'
    # Validate the existing grid refinement so applying a proposal does not
    # unexpectedly overrun the actual plotting budget. The refinement itself
    # is neither changed nor added by this recommendation.
    if not global_reason:
        try:
            xx=np.sort(x);yy=np.sort(y);bx,_=gaps(xx);by,_=gaps(yy)
            xq,_=axis_scale(xx,vx.attrs.get('units',''),opts.get('x_scale','auto'),time_enabled)
            yq,_=axis_scale(yy,vy.attrs.get('units',''),opts.get('y_scale','auto'))
            refine=opts.get('refine_mode','factor')
            if refine=='factor':
                fx=number(opts.get('interpolate'),'X 插值倍数',1,1,8)
                fy=number(opts.get('interpolate_y'),'Y 插值倍数',0,0,8)
                if fx!=int(fx) or fy!=int(fy):raise Problem('插值倍数必须为整数')
                fx=int(fx);fy=int(fy) or fx
            elif refine=='step':
                fx=subdivision_counts(xq,bx,number(opts.get('step_x'),'X 目标间距',0,0))
                fy=subdivision_counts(yq,by,number(opts.get('step_y'),'Y 目标间距',0,0))
            else:raise Problem('未知线性加密方式')
            if expanded_len(len(xx),fx,bx)*expanded_len(len(yy),fy,by)>GRID_LIMIT:
                raise Problem('当前线性加密或空档显示将超过15万网格点，请先减小倍数或缩小选区')
        except Problem as e:global_reason=str(e)
    applicable=not global_reason and any(a['enabled'] for a in axes.values())
    # A fatal grid defect makes applying any recommended width impossible.
    # Retain diagnostic median values but explicitly disable the widths.
    if global_reason:
        for a in axes.values():
            if a['enabled']:a.update(enabled=False,width=0.,reason=global_reason)
    return dict(method=method,level=level,axes=axes,smooth_x=axes['x']['width'],smooth_y=axes['y']['width'],
                applicable=bool(applicable),reason=global_reason or ('两条轴均没有可用的建议，请检查坐标及单位' if not applicable else ''),
                notice='建议基于所选原始坐标的相邻间距中位数，尚未应用平滑；不跨原始缺测或长空档，不改变统计和原数据。')

def png_dimensions(settings=None):
    cfg=settings or {}
    if not isinstance(cfg,dict):raise Problem('PNG导出参数无效')
    try:
        dpi=float(cfg.get('dpi',600));width=float(cfg.get('width',10));height=float(cfg.get('height',5.6))
    except (ValueError,TypeError):raise Problem('DPI与图幅必须为数字')
    if not np.isfinite([dpi,width,height]).all() or dpi!=int(dpi) or not 72<=dpi<=1200 or not 2<=width<=30 or not 2<=height<=30:
        raise Problem('DPI范围72–1200（整数），图幅范围2–30英寸')
    dpi=int(dpi);px=round(width*dpi);py=round(height*dpi)
    if px*py>36_000_000 or max(px,py)>16000:raise Problem('PNG实际像素超过3600万或单边16000像素，请减小图幅或DPI')
    return dpi,px,py

PNG_RC={'axes.unicode_minus':False,'font.family':['sans-serif'],'font.sans-serif':['Microsoft YaHei','Noto Sans CJK SC','Noto Sans CJK JP','SimHei','DejaVu Sans']}

def draw_panel(fig,ax,p,tag=None):
    """Draw the actual scientific model into one Axes; no second data processing."""
    from matplotlib.cm import ScalarMappable
    from matplotlib.path import Path
    from matplotlib.patches import PathPatch
    x,y,z=p['x'],p['y'],p['z'];mode=p['mode'];vec=p['vec'];style=p['style'];render=p['render']
    if p['timeplot']:
        ticks=p['timeplot'];ax.set_xticks(ticks[0],[s[5:16].replace(' ','\n',1) for s in ticks[1]])
    if z is not None:
        cmap,norm=style.mpl()
        if render=='cells':ax.pcolormesh(x,y,z,shading='auto',cmap=cmap,norm=norm)
        elif render=='points':
            iy,ix=np.where(np.isfinite(z));ax.scatter(x[ix],y[iy],c=z[iy,ix],cmap=cmap,norm=norm,s=6)
        else:
            for col,polys,offsets in p['bands']:
                for poly,off in zip(polys,offsets):
                    codes=np.full(len(poly),Path.LINETO,dtype=np.uint8);codes[off[:-1]]=Path.MOVETO;codes[off[1:]-1]=Path.CLOSEPOLY
                    ax.add_patch(PathPatch(Path(poly,codes),facecolor=col,edgecolor='none',antialiased=False))
            ax.set_xlim(float(x[0]),float(x[-1]));ax.set_ylim(float(y[0]),float(y[-1]))
        for lev,paths in p['lines']:
            for pp in paths:ax.plot(pp[:,0],pp[:,1],color=p['linecolor'],linewidth=p['linewidth']*.75)
        for a,b,lev in p['labels']:ax.text(a,b,f'{lev:g}',fontsize=7,color=p['linecolor'],ha='center',va='center',bbox=dict(facecolor='white',alpha=.7,edgecolor='none',pad=.6))
        sm=ScalarMappable(norm=norm,cmap=cmap);sm.set_array([])
        bar=fig.colorbar(sm,ax=ax,spacing='proportional')
        bar.set_label(style.label)
        if style.boundaries is not None:bar.set_ticks(style.bar()['tickvals'])
    elif vec:
        u,v,scale=vec;ax.quiver(x,y,u,v,angles='xy',scale_units='xy',scale=1/scale,color='#0b7883')
    elif mode in ('ts','scatter','map'):ax.scatter(x,y,s=10,color='#0b7883')
    else:ax.plot(x,y,lw=1.5,color='#0b7883',marker='.' if mode=='track' else None)
    if p['baseline']:
        bx,by,box=p['baseline']
        if bx:ax.plot(bx,by,color='#717f78',lw=.7)
        ax.set_xlim(*box[:2]);ax.set_ylim(*box[2:]);ax.set_aspect(1/max(.05,float(np.cos(np.deg2rad((box[2]+box[3])/2)))))
    ax.set(xlabel=p['xlabel'],ylabel=p['ylabel'])
    if tag is None:ax.set_title(p['title'])
    else:ax.set_title(f'{tag} '+p['title'],loc='left',fontsize=11,fontweight='semibold')
    if p['rev']:ax.invert_yaxis()
    ax.spines[['right','top']].set_visible(False)
    if p['grid']:ax.set_axisbelow(True);ax.grid(alpha=.18)
    if p['notice']:
        if tag is None:ax.text(.0,-.14,p['notice']+'（仅绘图显示）',transform=ax.transAxes,fontsize=7,color='#647784',ha='left')
        else:
            # Constrained layout allocates this space below ticks instead of
            # allowing the processing annotation to overlap date tick labels.
            ax.set_xlabel(p['xlabel']+'\n'+p['notice']+'（仅绘图显示）',fontsize=8)

def png(p,settings=None):
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    with LOCK,matplotlib.rc_context(PNG_RC):
        dpi,px,py=png_dimensions(settings)
        fig=Figure(figsize=(px/dpi+1e-12,py/dpi+1e-12),dpi=dpi,layout='constrained');FigureCanvasAgg(fig);ax=fig.subplots()
        draw_panel(fig,ax,p)
        buf=io.BytesIO();fig.savefig(buf,format='png',dpi=dpi);return buf.getvalue()
