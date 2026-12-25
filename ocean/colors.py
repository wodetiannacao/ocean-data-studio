"""One palette, normalization, and set of contour values for both renderers."""
from __future__ import annotations
import re
from dataclasses import dataclass
import numpy as np
from .display import values,number
from .data import Problem

# Original gradient design plus Matplotlib standard scientific palettes.
CUSTOM={
    'Estuary':['#24395b','#295e81','#2f8896','#81b6a6','#d9d4a1','#d7aa76'],
    'OceanThermal':['#19204b','#2e549a','#388ca7','#8bc3a3','#efdd83','#e78245','#a11d40'],
    'OceanHaline':['#292247','#2f4979','#307fa1','#4cadb0','#b7d89b','#f9edba'],
    'OceanBalance':['#273871','#387cb3','#a0cbd5','#f5f4ee','#e8b5a1','#cc6551','#902b3d'],
    'OceanSpeed':['#f4f5dc','#c9deb0','#80bd99','#348c87','#27607b','#263344']}
CMAPS={'Viridis':'viridis','Cividis':'cividis','RdBu':'RdBu','Turbo':'turbo','Blues':'Blues','Magma':'magma','Plasma':'plasma','Twilight':'twilight','Coolwarm':'coolwarm','Greys':'Greys'}
def hex_colors(s):
    if isinstance(s,str):s=[v for v in re.split(r'[,，;；\s]+',s.strip()) if v]
    if not isinstance(s,(list,tuple)) or not 2<=len(s)<=80 or not all(isinstance(v,str) and re.fullmatch(r'#[0-9a-fA-F]{6}',v) for v in s):
        raise Problem('自定义颜色请填写 2–80 个 #RRGGBB 色值（逗号分隔）')
    return list(s)

@dataclass
class ColorStyle:
    lo:float
    hi:float
    colors:list
    boundaries:np.ndarray|None
    label:str
    def plot_scale(self):
        if self.boundaries is None:return [[i/(len(self.colors)-1),c] for i,c in enumerate(self.colors)]
        q=(self.boundaries-self.lo)/(self.hi-self.lo)
        return [[float(q[i+j]),c] for i,c in enumerate(self.colors) for j in (0,1)]
    def mpl(self):
        from matplotlib.colors import LinearSegmentedColormap,ListedColormap,BoundaryNorm,Normalize
        if self.boundaries is not None:
            return ListedColormap(self.colors),BoundaryNorm(self.boundaries,len(self.colors),clip=True)
        return LinearSegmentedColormap.from_list('ocean-display',self.colors,N=1024),Normalize(self.lo,self.hi,clip=True)
    def bar(self):
        a=dict(thickness=12,len=.88,outlinewidth=0,ticks='outside',ticklen=3,title=dict(text=self.label,side='top'),tickfont=dict(size=11))
        if self.boundaries is not None:
            ix=np.unique(np.linspace(0,len(self.boundaries)-1,min(9,len(self.boundaries)),dtype=int));a['tickvals']=self.boundaries[ix].tolist()
        else:a.update(tick0=self.lo,nticks=6)
        return a
    def bins(self):
        if self.boundaries is not None:return self.boundaries,self.colors
        from matplotlib.colors import to_hex
        cmap,_=self.mpl();b=np.linspace(self.lo,self.hi,65)
        return b,[to_hex(cmap((i+.5)/64)) for i in range(64)]

def colorstyle(z,opts,label):
    from matplotlib import colormaps
    from matplotlib.colors import LinearSegmentedColormap,to_hex
    valid=z[np.isfinite(z)]
    if not valid.size:raise Problem('当前选区没有有效填色值')
    kind=opts.get('color_range','auto')
    if kind=='auto':lo,hi=float(valid.min()),float(valid.max())
    elif kind in ('90','95'):
        p=(100-int(kind))/2;lo,hi=map(float,np.percentile(valid,[p,100-p],method='linear'))
    elif kind=='manual':
        lo=number(opts.get('vmin'),'色标下限',None);hi=number(opts.get('vmax'),'色标上限',None)
        if not lo<hi:raise Problem('色标上限必须大于下限')
    elif kind=='symmetric':hi=float(np.abs(valid).max());lo=-hi
    else:raise Problem('未知色标范围')
    if lo==hi:
        delta=max(abs(lo)*1e-6,.000001);lo-=delta;hi+=delta
    key=opts.get('cmap','Estuary')
    if key=='Custom':
        custom=hex_colors(opts.get('custom_colors',''))
        base=LinearSegmentedColormap.from_list('user',custom,N=256)
    elif key in CUSTOM:
        base=LinearSegmentedColormap.from_list(key,CUSTOM[key],N=256);custom=None
    elif key in CMAPS:base=colormaps[CMAPS[key]];custom=None
    else:raise Problem('未知色带')
    discrete=bool(opts.get('discrete',False))
    b=values(opts.get('color_levels',''),'数值色阶') if discrete else np.array([])
    if len(b):
        if len(b)<3 or np.any(np.diff(b)<=0):raise Problem('数值色阶需要至少三个严格递增的边界')
        lo,hi=float(b[0]),float(b[-1])
    elif discrete:
        n=number(opts.get('color_bins'),'色阶数',10,2,80)
        if n!=int(n):raise Problem('色阶数必须为整数')
        b=np.linspace(lo,hi,int(n)+1)
    if discrete:
        if custom:
            if len(custom)!=len(b)-1:
                raise Problem('自定义离散色带需要每个数值区间恰好一种颜色')
            colors=custom
        else:colors=[to_hex(base(v)) for v in np.linspace(0,1,len(b)-1)]
    else:colors=[to_hex(base(v)) for v in np.linspace(0,1,256)]
    if opts.get('reverse_cmap'):colors=colors[::-1]
    return ColorStyle(float(lo),float(hi),colors,b if discrete else None,label)

def contour_values(z,opts,required=False,default_step=4):
    valid=z[np.isfinite(z)]
    if not valid.size:return np.array([])
    if not required and not opts.get('isolines'):return np.array([])
    mode=opts.get('contour_type','interval')
    if mode=='values':
        v=values(opts.get('contour_values',''),'等值线值',80)
        if not len(v) or np.any(np.diff(v)<=0):raise Problem('填写严格递增的等值线值')
        return v
    if mode!='interval':raise Problem('未知等值线设置')
    step=number(opts.get('contour_step'),'等值线间距',default_step,1e-12)
    lo,hi=valid.min(),valid.max()
    if (hi-lo)/step>80:raise Problem('等值线超过80条，请增大间距')
    if lo==hi:return np.array([])
    first=np.ceil(lo/step)*step
    v=np.arange(first,hi+step*1e-9,step)
    # With a narrow-range field the default interval may have no level. Supply
    # one central level for contour-only modes rather than showing an empty image.
    if required and not len(v):v=np.array([(lo+hi)/2])
    return v
