"""Generate a fully populated, chunked synthetic global raster; never real ETOPO data."""
import argparse,time
from pathlib import Path
import numpy as np
import netCDF4 as nc

def generate(path,nx=21600,ny=10800):
    path=Path(path);rng=np.random.default_rng(202651)
    xx=np.linspace(-180+180/nx,180-180/nx,nx,dtype='f8')
    yy=np.linspace(90-90/ny,-90+90/ny,ny,dtype='f8')
    start=time.monotonic()
    with nc.Dataset(path,'w',format='NETCDF4') as f:
        f.title='Synthetic global raster for software performance tests (not ETOPO)'
        f.createDimension('lon',nx);f.createDimension('lat',ny)
        lon=f.createVariable('lon','f8',('lon',));lon.standard_name='longitude';lon.units='degrees_east';lon.axis='X';lon[:]=xx
        lat=f.createVariable('lat','f8',('lat',));lat.standard_name='latitude';lat.units='degrees_north';lat.axis='Y';lat[:]=yy
        crs=f.createVariable('crs','i4');crs.grid_mapping_name='latitude_longitude';crs.assignValue(0)
        z=f.createVariable('z','i2',('lat','lon'),zlib=True,complevel=1,shuffle=True,
                           chunksizes=(min(ny,120),min(nx,360)),fill_value=-32768)
        z.units='m';z.long_name='synthetic grid elevation';z.grid_mapping='crs'
        a=np.cos(np.deg2rad(xx*3))*2400
        for i in range(0,ny,120):
            y=yy[i:i+120,None]
            b=np.sin(np.deg2rad(y*4))*1200 + np.sin(np.deg2rad(xx[None,:]*9+y*8))*700
            raw=np.rint(a[None,:]+b).astype('i2')
            raw+=rng.integers(-96,97,raw.shape,dtype='i2')
            # Deterministic explicit missing patch; not inpainted.
            raw[(y>5)&(y<15)&(xx[None,:]>110)&(xx[None,:]<115)]=-32768
            z[i:i+120,:]=raw
    return {'path':str(path),'shape':[ny,nx],'bytes':path.stat().st_size,'generator_seconds':round(time.monotonic()-start,3)}
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('path');p.add_argument('--nx',type=int,default=21600);p.add_argument('--ny',type=int,default=10800)
    a=p.parse_args()
    if not 2<=a.nx<=21600 or not 2<=a.ny<=10800:raise SystemExit('size outside synthetic generator range')
    print(generate(a.path,a.nx,a.ny))
