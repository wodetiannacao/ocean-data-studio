from functools import lru_cache
from pathlib import Path
import json,math
import numpy as np
@lru_cache(1)
def arcs():
    j=json.loads((Path(__file__).parent/'maps/land-50m.json').read_text())
    sx,sy=j['transform']['scale'];dx,dy=j['transform']['translate'];out=[]
    for arc in j['arcs']:
        a=np.asarray(arc).cumsum(axis=0)*[sx,sy]+[dx,dy];out.append((a,np.min(a,axis=0),np.max(a,axis=0)))
    return out
def coast(x,y):
    x=x[np.isfinite(x)];y=y[np.isfinite(y)]
    if not x.size or not y.size:return [],[],[]
    xmin,xmax=x.min(),x.max();ymin,ymax=y.min(),y.max();px=max(.12,(xmax-xmin)*.16);py=max(.12,(ymax-ymin)*.16)
    box=[xmin-px,xmax+px,max(-90,ymin-py),min(90,ymax+py)];xx=[];yy=[]
    for offset in (0,360,-360):
        for a,lo,hi in arcs():
            if hi[0]+offset<box[0] or lo[0]+offset>box[1] or hi[1]<box[2] or lo[1]>box[3]:continue
            vx=a[:,0]+offset;vy=a[:,1];inside=(vx>=box[0]-px)&(vx<=box[1]+px)&(vy>=box[2]-py)&(vy<=box[3]+py)
            if len(inside)>2:inside=inside|np.r_[False,inside[:-1]]|np.r_[inside[1:],False]
            for part in np.split(np.flatnonzero(inside),np.flatnonzero(np.diff(np.flatnonzero(inside))!=1)+1):
                if len(part)<2:continue
                xx.extend(vx[part].tolist()+[None]);yy.extend(vy[part].tolist()+[None])
    return xx,yy,box
