import io,os,math,sys,tempfile,unittest
from pathlib import Path
from datetime import datetime
import numpy as np
import netCDF4 as nc, h5py,hdf5storage
from scipy.io import savemat
from fastapi.testclient import TestClient
from ocean.server import create_app
from ocean.data import opened, summarize, numeric,Problem
from ocean.timeaxis import convert

class Core(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name)
 def test_linear_percentiles(self):
  a=numeric([*range(39),80,100,np.nan,-9999],[-9999]);d=summarize(a);self.assertEqual((d['valid'],d['total'],d['missing']),(41,43,2));self.assertAlmostEqual(d['mean'],921/41);self.assertEqual([d['bands']['95'][k] for k in ['lo','hi','n']],[1,80,39]);self.assertAlmostEqual(d['bands']['95']['mean'],821/39);self.assertEqual([d['bands']['90'][k] for k in ['lo','hi','n','mean']],[2,38,37,20]);self.assertEqual(summarize(np.array([np.nan]))['mean'],None);self.assertEqual(numeric([-9999])[0],-9999)
 def test_dates(self):
  self.assertEqual(convert([0,1,2],{'format':'cf','calendar':'360_day','units':'days since 2001-02-28'})['labels'][1:],[ '2001-02-29T00:00:00','2001-02-30T00:00:00'])
  self.assertEqual(convert([1,60,61],{'format':'excel1900'})['labels'],['1900-01-01T00:00:00',None,'1900-03-01T00:00:00'])
  self.assertEqual(convert([0],{'format':'excel1904'})['labels'][0],'1904-01-01T00:00:00')
  self.assertEqual(convert([719529],{'format':'matlab'})['labels'][0],'1970-01-01T00:00:00')
  self.assertEqual(convert([0],{'format':'unix_s','zone':'Asia/Shanghai'})['labels'][0],'1970-01-01T08:00:00+08:00')
  self.assertEqual(convert([1000],{'format':'unix_ms'})['labels'][0],'1970-01-01T00:00:01+00:00')
  self.assertIn('未知',convert(['2000-01-01'],{'format':'auto'})['timezone'])
  self.assertEqual(convert(['2001-01-01 10:00:00+08:00'],{'format':'auto','zone':'UTC'})['labels'][0],'2001-01-01T02:00:00+00:00')
  with self.assertRaises(Problem):convert([17],{'format':'auto'})
  with self.assertRaises(Problem):convert(['2000-01-01'],{'format':'iso','zone':'UTC'})
 def test_mat_v5_v73_reference_axes(self):
  a=np.array([[1,2,4],[7,11,15]],dtype='f8'); path=self.base/'classic.mat';savemat(path,{'probe':{'temperature':a}})
  with opened(path) as (vs,_):np.testing.assert_array_equal(vs['probe/temperature'].take(),a)
  path=self.base/'nested73.mat'
  cells=np.empty((1,2),dtype=object);cells[0,0]={'temperature':a};cells[0,1]={'temperature':a+5}
  hdf5storage.savemat(str(path),{'probe':cells},fmt='7.3',matlab_compatible=True,store_python_metadata=False)
  with h5py.File(path) as h:self.assertIn('#refs#',h)
  with opened(path) as (vs,_):
   np.testing.assert_array_equal(vs['probe[0]/temperature'].take(),a);np.testing.assert_array_equal(vs['probe[1]/temperature'].take({'axis0':[1,2],'axis1':[0,3,2]}),[[12,20]])
 def test_xls_xlsx_txt(self):
  import xlwt
  path=self.base/'test.xls';b=xlwt.Workbook();s=b.add_sheet('样例');s.write(0,0,'温度');s.write(1,0,26);b.save(str(path))
  with opened(path) as (vs,ss):self.assertEqual(vs['温度'].take().item(),26);self.assertEqual(ss,['样例'])
  path=self.base/'cn.txt';path.write_bytes('时间 温度\n1 22\n2 24\n'.encode('gb18030'))
  with opened(path) as (vs,_):self.assertEqual(vs['温度'].take().tolist(),[22,24])
 def test_classic_nc_and_scaled_cf(self):
  for name,fmt in [('classic.nc','NETCDF3_CLASSIC'),('packed.nc4','NETCDF4')]:
   p=self.base/name
   with nc.Dataset(p,'w',format=fmt) as f:
    f.createDimension('time',3);v=f.createVariable('temp','i2',('time',),fill_value=-9999);v.scale_factor=.5;v.add_offset=1;v.set_auto_maskandscale(False);v[:]=[2,-9999,10]
   with opened(p) as (vs,_):np.testing.assert_allclose(vs['temp'].take(),[2,np.nan,6],equal_nan=True)

class Api(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.tmp=tempfile.TemporaryDirectory();cls.app=create_app('test_password12',cls.tmp.name);cls.t=TestClient(cls.app);cls.t.__enter__();cls.t.headers['x-ocean-request']='1';cls.t.post('/api/login',json={'password':'test_password12'}).raise_for_status()
 @classmethod
 def tearDownClass(cls):cls.t.__exit__(None,None,None);cls.tmp.cleanup()
 def sample(self,k):r=self.t.post('/api/sample/'+k);r.raise_for_status();return r.json()['id']
 def post(self,id,op,**q):return self.t.post('/api/file/'+id+'/'+op,json=q)
 def test_sample_plot_png_and_export(self):
  i=self.sample('section');cfg={'mode':'heat','x':'time','y':'depth','z':'temperature','ranges':{'depth':[4,15,2],'time':[5,12,1]},'time':{'enabled':True,'format':'auto'}}
  p=self.post(i,'plot',**cfg);p.raise_for_status();z=p.json()['data'][0]['z'];self.assertEqual((len(z),len(z[0])),(6,7));self.assertTrue(p.json()['data'][0]['x'][0].startswith('2025-04-01T05:00:00'))
  p=self.post(i,'png',**cfg);self.assertEqual(p.content[:8],b'\x89PNG\r\n\x1a\n');self.assertGreater(len(p.content),10000)
  p=self.post(i,'xlsx',var='temperature',ranges={'time':[0,3],'depth':[0,2]});import openpyxl; wb=openpyxl.load_workbook(io.BytesIO(p.content));self.assertEqual(wb.active.max_row,7)
  i=self.sample('quality');p=self.post(i,'stats',var='value',missing=[-9999]).json();self.assertEqual(p['valid'],41);self.assertAlmostEqual(p['mean'],921/41);self.assertIn('index:record',self.post(i,'csv',var='value').text)
 def test_modes(self):
  s=self.sample('profile');t=self.sample('track');grid=self.sample('section')
  for mode,id,p in [('ts',s,dict(x='salinity',y='temperature')),('profile',s,dict(x='temperature',y='depth')),('map',t,dict(x='lon',y='lat')),('track',t,dict(x='lon',y='lat')),('vector',t,dict(x='lon',y='lat',u='u',v='v')),('scatter',t,dict(x='u',y='v')),('line',t,dict(x='time',y='temperature',time={'format':'auto','enabled':True})),('contour',grid,dict(x='time',y='depth',z='temperature'))]:
   with self.subTest(mode=mode):
    r=self.post(id,'plot',mode=mode,**p);self.assertEqual(r.status_code,200,r.text[:300]);self.assertTrue(r.json()['data'][0]['x'])
 def test_sheet_import_and_isolation(self):
  st=self.sample('sheet');r=self.t.get('/api/file/'+st,params={'sheet':'外海'}).json();self.assertEqual(r['variables'][0]['shape'],[42])
  other=TestClient(self.app);other.headers['X-Ocean-Request']='1';other.post('/api/login',json={'password':'test_password12'}).raise_for_status()
  self.assertEqual(other.get('/api/file/'+st).status_code,404);self.assertEqual(other.get('/api/files').json(),[])
  other.post('/api/logout');self.assertEqual(other.get('/api/files').status_code,401)
 def test_upload_integrity(self):
  from hashlib import sha256
  raw=b'time,temp\n0,23\n1,24\n2,-9999\n';p=self.t.post('/api/upload',headers={'X-Filename':'sample.csv'},content=raw);p.raise_for_status();fid=p.json()['id']
  self.assertEqual(self.post(fid,'stats',var='temp',missing=[-9999]).json()['valid'],2)
  self.assertEqual(self.post(fid,'stats',var='temp').json()['min'],-9999)
  path=next(Path(self.tmp.name).rglob(fid+'.csv'));self.assertEqual(sha256(path.read_bytes()).digest(),sha256(raw).digest())
  self.assertEqual(self.t.delete('/api/file/'+fid).status_code,200);self.assertFalse(path.exists())
if __name__=='__main__':unittest.main()
