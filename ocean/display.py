"""Display-only processing. Never mutates a dataset or fills an original missing cell."""
from __future__ import annotations
import re
import numpy as np
from .data import Problem

GRID_LIMIT=150000
WORK_LIMIT=30_000_000
GAP_FACTOR=3.0

def number(v,what,default=0.,lo=None,hi=None):
    if v is None or v=='':v=default
    try:v=float(v)
    except (TypeError,ValueError):raise Problem(what+'必须是数值')
    if not np.isfinite(v) or lo is not None and v<lo or hi is not None and v>hi:
        raise Problem(what+'超出允许范围')
    return v

def values(v,what,maxlen=81):
    if isinstance(v,str):v=[s for s in re.split(r'[,，;；\s]+',v.strip()) if s]
    if not isinstance(v,(list,tuple)):raise Problem(what+'请使用逗号分隔')
    if len(v)>maxlen:raise Problem(what+'最多 '+str(maxlen)+' 项')
    return np.asarray([number(i,what) for i in v],dtype='f8')

def orient_axis(a):
    a=np.asarray(a,dtype='f8')
    if a.ndim!=1 or not len(a) or not np.isfinite(a).all():raise Problem('格点或平滑坐标必须是一维、有限数值')
    d=np.diff(a)
    if len(d) and not (np.all(d>0) or np.all(d<0)):
        raise Problem('坐标必须严格单调；请先处理重复或乱序坐标，不自动重排观测')
    return a

def gaps(a):
    d=np.abs(np.diff(a));cad=float(np.median(d)) if len(d) else 0.
    return (d>GAP_FACTOR*cad) if cad else np.zeros(len(d),bool),cad

def axis_scale(a,unit='',override='auto',time_seconds=False):
    """Return scale coordinate and human unit. Missing raw units are sample indices."""
    unit=str(unit or '').strip().lower().split(' since ')[0]
    factors={
        's':(1/3600,'h'),'sec':(1/3600,'h'),'second':(1/3600,'h'),'seconds':(1/3600,'h'),
        'ms':(1/3600000,'h'),'milliseconds':(1/3600000,'h'),
        'min':(1/60,'h'),'minute':(1/60,'h'),'minutes':(1/60,'h'),
        'h':(1.,'h'),'hr':(1.,'h'),'hour':(1.,'h'),'hours':(1.,'h'),
        'd':(24.,'h'),'day':(24.,'h'),'days':(24.,'h'),
        'm':(1.,'m'),'meter':(1.,'m'),'metre':(1.,'m'),'meters':(1.,'m'),'metres':(1.,'m'),
        'km':(1000.,'m'),'cm':(.01,'m'),'mm':(.001,'m'),
        'dbar':(1.,'dbar'),'decibar':(1.,'dbar'),'decibars':(1.,'dbar'),
        'bar':(10.,'dbar'),'pa':(.0001,'dbar'),'kpa':(.1,'dbar')}
    if override=='samples':return np.arange(len(a),dtype='f8'),'样本'
    if time_seconds:
        if override!='auto':raise Problem('已转换时间的物理尺度为小时；或选择样本点')
        return (a-a[0])/3600,'h'
    tag=unit if override=='auto' else override
    if tag in factors:
        f,u=factors[tag];return (a-a[0])*f,u
    if override!='auto':raise Problem('未知尺度单位')
    return np.arange(len(a),dtype='f8'),'样本'

def recommend_axis(a,unit='',override='auto',time_seconds=False,method='gaussian',level='light',other_size=1):
    """Suggest a physical scale without applying a filter or guessing units.

    Width is sigma for Gaussian, or the full centered window for moving
    average. The scale is based on real selected coordinate spacings, not
    an assumed sampling schedule or a linearly refined display grid.
    """
    result=dict(enabled=False,width=0.,unit=None,spacing=None,reason='',coordinate_valid=False)
    try:
        a=orient_axis(a)
        if len(a)<2:raise Problem('少于两个实际坐标，无法计算间距')
    except Problem as e:
        result['reason']=str(e);return result
    result['coordinate_valid']=True
    if a[0]>a[-1]:a=a[::-1]
    try:q,u=axis_scale(a,unit,override,time_seconds)
    except Problem as e:
        result['reason']=str(e);return result
    result['unit']=u
    if u=='样本' and override!='samples':
        result['reason']='坐标物理单位未知；如需按样本点平滑，请明确选择样本点尺度';return result
    d=np.abs(np.diff(q));good=d[np.isfinite(d)&(d>0)]
    if good.size!=d.size or not good.size:
        result['coordinate_valid']=False
        result['reason']='物理坐标间距无效或精度不足，停止自动建议';return result
    spacing=float(np.median(good))
    mult={('gaussian','light'):1,('gaussian','moderate'):2,('mean','light'):3,('mean','moderate'):5}.get((method,level))
    if mult is None:raise Problem('未知自动平滑方式或程度')
    width=spacing*mult
    if not np.isfinite(width) or width<=0:
        result['reason']='推荐尺度超出数值范围';return result
    result['spacing']=spacing
    if method=='gaussian':
        # The actual filter uses this same bound before applying its mask and
        # gap barriers. Don't recommend a window it would reject.
        radius=3*width
        left=np.searchsorted(q,q-radius,side='left');right=np.searchsorted(q,q+radius,side='right')
        if int(np.sum(right-left))*int(other_size)>WORK_LIMIT:
            result['reason']='建议窗口的计算量超过安全上限，请缩小选区或增大维度步长';return result
    result.update(enabled=True,width=float(width),
                  reason=f'所选坐标相邻间距中位数 × {mult}；'+('高斯σ' if method=='gaussian' else '居中窗口全宽'))
    if u=='样本':result['reason']+='（明确按样本点，不代表物理距离）'
    return result

def smooth_axis(z,coord,breaks,axis,method,width):
    if width<=0:return z.copy()
    # Treat even isolated missing cells as a hard barrier along each axis.
    # Coordinate gaps are split independently of the missing-value mask.
    zz=np.moveaxis(z,axis,-1);sz=zz.shape
    zz=zz.reshape(-1,sz[-1]);out=zz.copy()
    t=np.asarray(coord,dtype='f8')
    if len(t)>1 and t[-1]<t[0]:t=-t
    radius=width*3 if method=='gaussian' else width/2
    left=np.searchsorted(t,t-radius,side='left');right=np.searchsorted(t,t+radius,side='right')
    if method=='gaussian' and np.sum(right-left)*len(zz)>WORK_LIMIT:
        raise Problem('平滑计算范围过大；请缩小窗口或使用维度步长')
    boundaries=np.r_[0,np.flatnonzero(breaks)+1,len(t)]
    for r,row in enumerate(zz):
        for lo,hi in zip(boundaries[:-1],boundaries[1:]):
            good=np.isfinite(row[lo:hi])
            runs=np.flatnonzero(np.diff(np.r_[False,good,False].astype(np.int8)))+lo
            for a,b in runs.reshape(-1,2):
                if b-a<=1:continue
                l=np.maximum(left[a:b],a);h=np.minimum(right[a:b],b)
                if method=='mean':
                    # Average of actual samples, centered on a physical coordinate window.
                    p=np.r_[0.,np.cumsum(row[a:b],dtype='f8')]
                    out[r,a:b]=(p[h-a]-p[l-a])/(h-l)
                else:
                    for i,j,k in zip(range(a,b),l,h):
                        w=np.exp(-.5*((t[j:k]-t[i])/width)**2)
                        out[r,i]=np.dot(w,row[j:k])/w.sum()
    return np.moveaxis(out.reshape(sz),-1,axis)

def fine_axis(a,z,axis,factor,breaks,cad,only_gaps=False):
    """Subdivide original intervals, retain nodes; use finite neighbors only.
    Long gaps always contain explicit masked columns/rows (not inferred data).
    """
    seq=[];pieces=[]
    counts=np.broadcast_to(np.asarray(factor,dtype=int),(len(a)-1,))
    for i in range(len(a)-1):
        seq.append(float(a[i]))
        pieces.append(np.take(z,i,axis=axis))
        gap=bool(breaks[i])
        if gap:
            sign=1 if a[i+1]>a[i] else -1
            xs=[a[i]+sign*cad,a[i+1]-sign*cad]
        elif only_gaps:xs=[]
        else:xs=np.linspace(a[i],a[i+1],counts[i]+1)[1:-1]
        for v in xs:
            seq.append(float(v))
            if gap:pieces.append(np.full_like(pieces[-1],np.nan,dtype='f8'))
            else:
                q=np.take(z,i,axis=axis);r=np.take(z,i+1,axis=axis);w=(v-a[i])/(a[i+1]-a[i])
                pieces.append(np.where(np.isfinite(q)&np.isfinite(r),(1-w)*q+w*r,np.nan))
    seq.append(float(a[-1]));pieces.append(np.take(z,len(a)-1,axis=axis))
    return np.asarray(seq),np.stack(pieces,axis=axis)

def expanded_len(n,f,b):
    f=np.broadcast_to(np.asarray(f,dtype=int),(n-1,))
    return n+int(np.sum(np.where(b,2,f-1)))

def subdivision_counts(coord,breaks,target):
    if target==0:return np.ones(len(coord)-1,dtype=int)
    # Keep every original node, adding the fewest equal intervals needed to
    # meet the requested maximum distance. Long gaps excluded before division.
    ratio=np.zeros(len(coord)-1,dtype=float)
    with np.errstate(over='ignore',divide='ignore'):
        ratio[~breaks]=np.abs(np.diff(coord))[~breaks]/target
    if np.any(~np.isfinite(ratio)) or np.any(ratio>GRID_LIMIT):
        raise Problem('目标间距过小，超过图形网格上限')
    return np.maximum(1,np.ceil(ratio-1e-11).astype(int))

def process_grid(x,y,z,opts,xunit='',yunit='',time_seconds=False,raw_points=False):
    x=orient_axis(x);y=orient_axis(y);z=np.asarray(z,dtype='f8').copy()
    if z.shape!=(len(y),len(x)):raise Problem('网格与坐标长度不一致')
    if min(z.shape)<2:raise Problem('二维图至少需要两个 X 和 Y 位置')
    if x[-1]<x[0]:x=x[::-1];z=z[:,::-1]
    if y[-1]<y[0]:y=y[::-1];z=z[::-1]
    raw=z.copy();bx,cx=gaps(x);by,cy=gaps(y)
    xq,xu=axis_scale(x,xunit,opts.get('x_scale','auto'),time_seconds)
    yq,yu=axis_scale(y,yunit,opts.get('y_scale','auto'))
    method=opts.get('smooth','none')
    if method not in ('none','gaussian','mean'):raise Problem('未知平滑方式')
    wx=number(opts.get('smooth_x'),'X 平滑尺度',0,0)
    wy=number(opts.get('smooth_y'),'Y 平滑尺度',0,0)
    refine_mode=opts.get('refine_mode','factor')
    if refine_mode not in ('factor','step'):raise Problem('未知线性加密方式')
    info={'smoothing':'none','x_width':0,'y_width':0,'x_unit':xu,'y_unit':yu,'factor':1,'factor_y':1,'refined':False,'refine_mode':refine_mode,'step_x':0,'step_y':0,'raw_shape':list(raw.shape),'raw_valid':int(np.isfinite(raw).sum()),'raw_missing':int((~np.isfinite(raw)).sum()),'gaps_x':int(bx.sum()),'gaps_y':int(by.sum())}
    if raw_points:return x,y,raw,info
    if refine_mode=='factor':
        f=number(opts.get('interpolate'),'X 插值倍数',1,1,8)
        fy=number(opts.get('interpolate_y'),'Y 插值倍数',0,0,8)
        if f!=int(f) or fy!=int(fy):raise Problem('插值倍数必须为整数')
        f=int(f);fy=int(fy) or f
        fx_counts=np.full(len(x)-1,f,dtype=int);fy_counts=np.full(len(y)-1,fy,dtype=int)
        info.update(factor=f,factor_y=fy)
    else:
        dx=number(opts.get('step_x'),'X 目标间距',0,0)
        dy=number(opts.get('step_y'),'Y 目标间距',0,0)
        fx_counts=subdivision_counts(xq,bx,dx);fy_counts=subdivision_counts(yq,by,dy)
        info.update(step_x=dx,step_y=dy)
    info['refined']=bool(np.any(fx_counts[~bx]>1) or np.any(fy_counts[~by]>1))
    if method!='none' and (wx or wy):
        # Fixed x -> y separable filtering; each pass respects original per-line runs.
        if wx:z=smooth_axis(z,xq,bx,1,method,wx)
        if wy:z=smooth_axis(z,yq,by,0,method,wy)
        z[~np.isfinite(raw)]=np.nan
        info.update(smoothing=method,x_width=wx,y_width=wy)
    if expanded_len(len(x),fx_counts,bx)*expanded_len(len(y),fy_counts,by)>GRID_LIMIT:
        raise Problem('插值或空档显示超过15万网格点；请减小倍数或增加维度步长')
    x,z=fine_axis(x,z,1,fx_counts,bx,cx)
    y,z=fine_axis(y,z,0,fy_counts,by,cy)
    info.update(shape=list(z.shape),display_valid=int(np.isfinite(z).sum()))
    return x,y,z,info
