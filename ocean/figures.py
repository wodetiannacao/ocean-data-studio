import io,threading
import numpy as np
from .data import Problem,numeric
from .timeaxis import convert
LOCK=threading.Lock()
CMAPS={'Viridis':'viridis','Cividis':'cividis','RdBu':'RdBu','Turbo':'turbo','Blues':'Blues'}
def js(a):
    def val(x):
        if isinstance(x,list):return [val(y) for y in x]
        if x is None:return None
        if isinstance(x,(int,float,np.number)):return float(x) if np.isfinite(x) else None
        return str(x)
    return val(np.asarray(a).tolist())
def model(vars,c):
    timeta=None
    mode=c.get('mode','line'); ranges=c.get('ranges',{});miss=c.get('missing',[]); opts=c.get('options',{})
    def get(k):
        nonlocal timeta
        n=c.get(k)
        if n not in vars:raise Problem('请选择 '+k.upper()+' 变量')
        v=vars[n];a=v.take(ranges)
        if k=='x' and c.get('time',{}).get('enabled',False):
            timeta=convert(a,c['time'],v.attrs)
            return np.asarray(timeta['labels'],dtype=object).reshape(a.shape)
        return numeric(a,miss)
    def line(a):
        a=np.squeeze(a)
        if a.ndim>1:raise Problem('此图需要一维序列，请在选区中固定其他维度为 1 个索引')
        return a.reshape(-1)
    def limit(n):
        if n>150000:raise Problem('显示上限 15 万点；请使用维度步长减采样，统计不受此显示上限影响')
    if mode not in ('line','scatter','profile','ts','track','map','heat','contour','vector'):raise Problem('未知图型')
    x=line(get('x'));y=line(get('y'));z=None;u=None;v=None
    if mode in ('heat','contour') or (mode=='map' and c.get('z')):
        z=get('z').squeeze();limit(z.size)
        orient=c.get('transpose','auto')
        if orient=='yes':z=z.T
        elif orient=='auto':
            dims=[d for d,l in zip(vars[c['z']].dims,vars[c['z']].take(ranges).shape) if l>1]
            if len(dims)==2 and vars[c['x']].dims==[dims[0]] and vars[c['y']].dims==[dims[1]]:z=z.T
            elif z.shape!=(len(y),len(x)) and z.T.shape==(len(y),len(x)):z=z.T
        if z.shape!=(len(y),len(x)):raise Problem(f'Z 的维度 {z.shape} 与坐标 ({len(y)}, {len(x)}) 不一致')
    else:
        if x.size!=y.size:raise Problem('X 与 Y 的长度不同，请选择对齐的一维变量')
        limit(len(x))
        if mode=='vector':
            u=line(get('u'));v=line(get('v'))
            if not(len(u)==len(v)==len(x)):raise Problem('坐标与 U/V 必须在相同采样位置')
            if len(x)>3000:raise Problem('矢量图最多 3000 个箭头，请增加维度步长')
    timeplot=None; calendar_axis=False
    if timeta:
        sec=np.asarray(timeta['seconds'],dtype='f8')
        calendar_axis=timeta['calendar'] not in ('standard','gregorian','proleptic_gregorian')
        if not np.isfinite(sec).all():raise Problem('X 坐标含无效时间，请用选区剔除无效坐标；未生成虚构时间')
        if z is not None and (np.any(np.diff(sec)<=0) or np.any(~np.isfinite(y))):raise Problem('格点图要求时间严格递增、纵坐标有效')
        orig_x=x.copy();orig_sec=sec.copy()
        # Insert only blank display columns at long gaps, never fabricate observations.
        gaps=np.flatnonzero(np.diff(sec)>3*timeta['median_seconds']) if timeta['median_seconds'] else []
        if len(gaps) and mode in ('line','heat','contour'):
            from datetime import datetime,timedelta
            from bisect import bisect_left
            xlist=[]; slist=[]; pick=[];gapset=set(gaps)
            for i in range(len(x)):
                xlist.append(x[i]);slist.append(sec[i]);pick.append(i)
                if i not in gapset:continue
                for ns in [sec[i]+timeta['median_seconds'],sec[i+1]-timeta['median_seconds']]:
                    label=ns if calendar_axis else (datetime.fromisoformat(str(x[i]))+timedelta(seconds=ns-sec[i])).isoformat(timespec='seconds')
                    xlist.append(label);slist.append(ns);pick.append(-1)
            x=np.asarray(xlist,dtype='O');sec=np.asarray(slist);pick=np.asarray(pick)
            if z is None:y=np.where(pick>=0,y[np.maximum(pick,0)],np.nan)
            else:
                z=z[:,np.maximum(pick,0)].copy();z[:,pick<0]=np.nan
        ii=np.unique(np.linspace(0,len(orig_sec)-1,min(len(orig_sec),6),dtype=int))
        tick=(orig_sec[ii],[str(orig_x[i]).replace('T',' ') for i in ii]);timeplot=(sec,tick)
        if calendar_axis:x=sec
    cm=opts.get('cmap','Viridis');cm=cm if cm in CMAPS else 'Viridis'
    def label(k):
        n=c.get(k,'');unit=vars[n].attrs.get('units','') if n in vars else ''
        return (n+(f' ({unit})' if unit else ''))
    title=str(opts.get('title',''))[:140]; xlabel=str(opts.get('xlabel','') or label('x'))[:100]; ylabel=str(opts.get('ylabel','') or label('y'))[:100]
    rev=bool(opts.get('reverse_y',mode in ('profile','heat','contour'))); dark='#0b7883'; marker={'size':6,'color':dark}
    data=[];ann=[];vec=None
    if z is not None:
        trace=dict(type='contour' if mode=='contour' else 'heatmap',x=js(x),y=js(y),z=js(z),colorscale=cm,connectgaps=False,colorbar=dict(title=dict(text=label('z'))),hoverongaps=False)
        if mode=='contour':trace.update(contours={'coloring':'heatmap','showlabels':True})
        data.append(trace)
    elif mode=='vector':
        scale=float(opts.get('vector_scale',1.0))
        if not np.isfinite(scale) or scale<=0:raise Problem('矢量比例必须大于 0')
        x=x.astype(float); y=y.astype(float);fx=[];fy=[]
        for a,b,p,q in zip(x,y,u,v):
            if not np.isfinite([a,b,p,q]).all():continue
            dx=p*scale;dy=q*scale
            fx.extend([a,a+dx,None,a+.75*dx-.13*dy,a+dx,a+.75*dx+.13*dy,None]);fy.extend([b,b+dy,None,b+.75*dy+.13*dx,b+dy,b+.75*dy-.13*dx,None])
        data.append(dict(type='scatter',mode='lines',x=fx,y=fy,line={'color':dark,'width':1.4},hoverinfo='skip'))
        vec=(u,v,scale)
    else:data.append(dict(type='scatter',mode='markers' if mode in ('scatter','ts','map') else 'lines+markers' if mode=='track' else 'lines',x=js(x),y=js(y),connectgaps=False,line={'color':dark,'width':2},marker=marker))
    axis=dict(showgrid=True,gridcolor='#e1e9eb',zeroline=False,automargin=True)
    layout=dict(title={'text':title,'x':0.06},xaxis={**axis,'title':{'text':xlabel}},yaxis={**axis,'title':{'text':ylabel},'autorange':'reversed' if rev else True},showlegend=False,margin=dict(l=70,r=48,t=48,b=65),paper_bgcolor='white',plot_bgcolor='#fbfdfd',font={'color':'#213c47','family':'Arial, Microsoft YaHei, sans-serif'})
    if calendar_axis:layout['xaxis'].update(type='linear',tickvals=timeplot[1][0].tolist(),ticktext=timeplot[1][1])
    geo=mode in ('map','track','vector')
    baseline=None
    if geo:
        from .maps import coast
        bx,by,box=coast(x,y)
        if box:
            layout['xaxis']['range']=box[:2];layout['yaxis']['range']=box[2:];layout['xaxis']['autorange']=False;layout['yaxis']['autorange']=False
            layout['yaxis'].update(scaleanchor='x',scaleratio=1/max(.05,float(np.cos(np.deg2rad((box[2]+box[3])/2)))))
            if bx:data.append(dict(type='scatter',mode='lines',x=bx,y=by,line={'color':'#717f78','width':1.1},hoverinfo='skip',name='海岸线'))
            baseline=(bx,by,box)
    return dict(data=data,layout=layout), (x,y,z,vec,mode,title,xlabel,ylabel,rev,cm,baseline,timeplot)
def png(args):
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    x,y,z,vec,mode,title,xl,yl,rev,cm,baseline,timeplot=args
    from matplotlib import font_manager
    with LOCK, matplotlib.rc_context({'axes.unicode_minus':False,'font.family':['sans-serif'],'font.sans-serif':['Microsoft YaHei','Noto Sans CJK SC','Noto Sans CJK JP','SimHei','DejaVu Sans']}):
        fig=Figure(figsize=(10,5.6),dpi=180,layout='constrained');FigureCanvasAgg(fig);ax=fig.subplots()
        if timeplot:
            x,ticks=timeplot;ax.set_xticks(ticks[0],[s.replace(' ','\n',1) for s in ticks[1]])
        elif x.dtype.kind in 'OUS':
            labels=list(x); x=np.arange(len(x)); ix=np.unique(np.linspace(0,max(0,len(x)-1),min(7,len(x)),dtype=int));ax.set_xticks(ix,[str(labels[i]).replace('T','\n') for i in ix])
        if z is not None:
            if min(z.shape)<2:raise Problem('二维图至少需要两个 X 和 Y 位置')
            a=ax.contourf(x,y,z,levels=24,cmap=CMAPS[cm],corner_mask=False) if mode=='contour' else ax.pcolormesh(x,y,z,shading='auto',cmap=CMAPS[cm]);fig.colorbar(a,ax=ax)
        elif vec:
            u,v,scale=vec;ax.quiver(x,y,u,v,angles='xy',scale_units='xy',scale=1/scale,color='#0b7883')
        elif mode in ('ts','scatter','map'):ax.scatter(x,y,s=10,color='#0b7883')
        else:ax.plot(x,y,lw=1.5,color='#0b7883',marker='.' if mode=='track' else None)
        if baseline:
            bx,by,box=baseline
            if bx:ax.plot(bx,by,color='#717f78',lw=.7)
            ax.set_xlim(*box[:2]);ax.set_ylim(*box[2:]);ax.set_aspect(1/max(.05,float(np.cos(np.deg2rad((box[2]+box[3])/2)))))
        ax.set(title=title,xlabel=xl,ylabel=yl)
        if rev:ax.invert_yaxis()
        ax.spines[['right','top']].set_visible(False)
        if z is None:ax.grid(alpha=.17)
        buf=io.BytesIO();fig.savefig(buf,format='png');return buf.getvalue()
