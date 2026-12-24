"""Deterministic entirely synthetic fixtures, no field observations."""
from pathlib import Path
import numpy as np, pandas as pd, netCDF4 as nc
from scipy.io import savemat
def make(out):
 out=Path(out);out.mkdir(parents=True,exist_ok=True)
 t=np.arange(0,96,1.); z=np.arange(0,251,10.);h=65+23*np.sin(t/15);T=12+16/(1+np.exp((z[:,None]-h)/20))+.22*np.sin(t/4);T[7:11,39:44]=np.nan
 with nc.Dataset(out/'section.nc','w') as f:
  f.title='SYNTHETIC • Mooring transect'
  for key,values,units in [('time',t,'hours since 2025-04-01 00:00:00 +00:00'),('depth',z,'m')]:
   f.createDimension(key,len(values));v=f.createVariable(key,'f8',(key,));v[:]=values;v.units=units
  v=f.createVariable('temperature','f4',('depth','time'),fill_value=-9999.);v.units='degC';v.standard_name='sea_water_temperature';v[:]=np.ma.masked_invalid(T)
 p=out/'profile.mat';savemat(p,{'depth':z,'temperature':T[:,0],'salinity':34.1+.7*(1-np.exp(-z/80))})
 df=pd.DataFrame({'time':pd.date_range('2025-04-01',periods=60,freq='3h').astype(str),'lon':111+np.arange(60)*.024,'lat':18+.3*np.sin(np.arange(60)/13),'u':.2*np.cos(np.arange(60)/7),'v':.28*np.sin(np.arange(60)/10),'temperature':25+np.cos(np.arange(60)/10)})
 df.to_csv(out/'track.csv',index=False)
 with pd.ExcelWriter(out/'stations.xlsx',engine='openpyxl') as w:
  df.iloc[:18].to_excel(w,index=False,sheet_name='近岸');df.iloc[18:].to_excel(w,index=False,sheet_name='外海')
 (out/'audit.txt').write_text('index\tvalue\n'+'\n'.join(f'{i}\t{v}' for i,v in enumerate([*range(39),80,100,'NaN',-9999])),encoding='utf8')
if __name__=='__main__':make(Path(__file__).resolve().parents[1]/'ocean/samples')
