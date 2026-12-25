"""Synthetic all-format round trips, native metrology and protected Save As."""
import io,os,tempfile,unittest,hashlib,json
from pathlib import Path
import numpy as np,netCDF4 as nc
from PIL import Image
from scipy.io import savemat,loadmat
import openpyxl
from fastapi.testclient import TestClient
from ocean.data import opened,Problem
from ocean.exchange import convert_file,plan,read_metadata
from ocean.figures import png_dimensions
from ocean.server import create_app
from ocean.downloads import DesktopSaves,SaveBridge,copy_new_file

TARGETS=('nc','mat','txt','csv','xlsx')
class Convert(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name)
 def fixture(self):
  p=self.base/'raw.nc'
  with nc.Dataset(p,'w') as f:
   f.createDimension('time',3);f.createDimension('depth',2);f.createDimension('station',2)
   t=f.createVariable('time','f8',('time',));t.units='days since 2025-02-28';t.calendar='360_day';t[:]=[0,1,2]
   z=f.createVariable('depth','f4',('depth',));z.units='m';z[:]=[10,20]
   v=f.createVariable('temp','i2',('depth','time'),fill_value=-9999);v.units='degC';v.scale_factor=.125;v.add_offset=20.;v.set_auto_maskandscale(False);v[:]=[[3,-9999,5],[6,7,8]]
   v=f.createVariable('identifier','u8',('station',));v[:]=np.array([2**63+17,2**64-3],dtype='u8')
   v=f.createVariable('masked_identifier','u8',('station',),fill_value=np.uint64(42));v[:]=np.array([2**64-3,42],dtype='u8')
   v=f.createVariable('name',str,('station',));v[:]=np.asarray(['南海','=literal string'],dtype=object)
   v=f.createVariable('scalar','f8');v[()]=.125
  return p
 def snapshot(self,p):
  with opened(p) as (vs,_):return {n:(v.dims,v.take().copy(),v.attrs) for n,v in vs.items()}
 def verify(self,p,orig):
  actual=self.snapshot(p);self.assertEqual(list(actual),list(orig))
  for k,(dims,a,attrs) in orig.items():
   dd,b,ba=actual[k];self.assertEqual(dd,dims,k);self.assertEqual(b.shape,a.shape,k)
   if a.dtype.kind in 'f':np.testing.assert_array_equal(b,a)
   else:np.testing.assert_array_equal(b,a)
   for name in ('units','calendar','standard_name'):self.assertEqual(ba.get(name),attrs.get(name),k)
 def test_all_targets_roundtrip_from_every_format(self):
  src=self.fixture();orig=self.snapshot(src);start_hash=hashlib.sha256(src.read_bytes()).hexdigest()
  files={}
  for ext in TARGETS:
   p=self.base/('target.'+ext)
   with opened(src) as (vs,_):convert_file(src,vs,{'target':ext},p)
   self.verify(p,orig);files[ext]=p
   with opened(p) as (v,_):
    m=v['masked_identifier'].take_preserved();self.assertEqual(m.dtype,np.dtype('u8'));self.assertEqual(int(m[0]),2**64-3);np.testing.assert_array_equal(m.mask,[False,True])
  # Every generated target is a valid source for each other target.
  for src_kind,src_file in files.items():
   for ext in TARGETS:
    if ext==src_kind:continue
    p=self.base/(src_kind+'-to-'+ext+'.'+ext)
    with opened(src_file) as (vs,_):convert_file(src_file,vs,{'target':ext},p)
    self.verify(p,orig)
    with opened(p) as (v,_):
     m=v['masked_identifier'].take_preserved();self.assertEqual(m.dtype,np.dtype('u8'));self.assertEqual(int(m[0]),2**64-3);np.testing.assert_array_equal(m.mask,[False,True])
  self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(),start_hash)
  with nc.Dataset(files['nc']) as f:
   self.assertEqual(f.variables['temp'].units,'degC')
   self.assertNotIn('scale_factor',f.variables['temp'].ncattrs())
   self.assertAlmostEqual(f.variables['temp'][0,0],20.375)
   self.assertEqual(f.variables['name'][0],'南海')
   self.assertEqual(f.variables['name'][1],'=literal string')
  mat=loadmat(files['mat']);self.assertEqual(mat['temp'].shape,(2,3));self.assertEqual(mat['identifier'][0,-1],2**64-3);self.assertEqual(mat['name'][0,0][0],'南海')
  wb=openpyxl.load_workbook(files['xlsx'],read_only=True,data_only=True)
  try:
   self.assertIn('_ODS_META',wb.sheetnames)
   m=read_metadata(files['xlsx']);key=next(v['id'] for v in m['variables'] if v['name']=='identifier')
   row=list(wb[key].iter_rows(values_only=True))[2]
   self.assertEqual(row[-2],str(2**64-3))
  finally:wb.close()
 def test_ordinary_mat_text_and_excel_source(self):
  mat=self.base/'native.mat';savemat(mat,{'depth':np.array([1,2,3]),'temp':np.array([[1,np.nan,3],[4,5,6.]])})
  txt=self.base/'native.txt';txt.write_text('time,temp\n2025-04-01,26.1\n2025-04-02,NaN\n',encoding='utf8')
  xls=self.base/'native.xlsx';w=openpyxl.Workbook();sheet=w.active;sheet.append(['time','temp']);from datetime import datetime
  sheet.append([datetime(2025,4,1,8,30),27]);sheet.append([datetime(2025,4,2,8,30),None]);w.save(xls)
  for source in (mat,txt,xls):
   original=self.snapshot(source)
   for target in ('nc','mat','csv','txt','xlsx'):
    dest=self.base/(source.stem+source.suffix[1:]+'-'+target+'.'+target)
    with opened(source) as (v,_):convert_file(source,v,{'target':target},dest)
    self.verify(dest,original)
 def test_ordinary_large_integer_with_missing(self):
  src=self.base/'integer.csv';src.write_text('id,temp\n18446744073709551613,22\n,23\n9223372036854775825,24\n',encoding='utf8')
  for ext in TARGETS:
   p=self.base/('integer-out.'+ext)
   with opened(src) as (v,_):convert_file(src,v,{'target':ext},p)
   with opened(p) as (v,_):
    a=v['id'].take_preserved();self.assertEqual(a.dtype,np.dtype('u8'));self.assertEqual([int(a[0]),int(a[2])],[2**64-3,2**63+17]);np.testing.assert_array_equal(a.mask,[False,True,False])
 def test_partial_selection_unsupported_and_limits(self):
  p=self.base/'mixed.mat';savemat(p,{'complex':np.array([1+2j]),'probe':{'temp':np.array([1,2,3])},'keep':np.array([5,6])})
  with opened(p) as (v,_):
   a=plan(p,v,{'target':'csv'});self.assertTrue(a['requires_ack']);self.assertFalse(a['ready']);self.assertTrue(a['unsupported'])
   with self.assertRaises(Problem):convert_file(p,v,{'target':'csv'},self.base/'bad.csv')
   out=self.base/'selected.csv';convert_file(p,v,{'target':'csv','variables':['keep'],'allow_partial':True},out)
  with opened(out) as (v,_):self.assertEqual(list(v),['keep']);np.testing.assert_array_equal(v['keep'].take(),[5,6])
  p=self.base/'big.nc'
  with nc.Dataset(p,'w') as f:f.createDimension('x',250001);f.createVariable('x','f4',('x',))
  with opened(p) as (v,_):
   self.assertFalse(plan(p,v,{'target':'xlsx'})['ready'])
   with self.assertRaises(Problem):plan(p,v,{'target':'unsupported'})
 def test_corrupt_long_table_refused(self):
  src=self.fixture();p=self.base/'out.csv'
  with opened(src) as (v,_):convert_file(src,v,{'target':'csv','variables':['time']},p)
  text=p.read_text(encoding='utf-8-sig').splitlines();p.write_text('\n'.join(text[:-1])+'\n',encoding='utf-8-sig')
  with self.assertRaises(Problem):
   with opened(p):pass

class ApiAndSave(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name)
 def test_png_actual_resolution_and_limits(self):
  self.assertEqual(png_dimensions(),(600,6000,3360))
  app=create_app('synthetic_ocean_demo',self.base/'server')
  with TestClient(app) as t:
   t.headers['X-Ocean-Request']='1';t.post('/api/login',json={'password':'synthetic_ocean_demo'}).raise_for_status()
   fid=t.post('/api/sample/section').json()['id'];cfg={'mode':'heat','x':'time','y':'depth','z':'temperature','time':{'enabled':True}}
   for setting,expected,dpi in [(None,(6000,3360),600),({'dpi':300,'width':4,'height':3},(1200,900),300)]:
    r=t.post(f'/api/file/{fid}/png',json={**cfg,'export':setting});r.raise_for_status()
    with Image.open(io.BytesIO(r.content)) as pic:self.assertEqual(pic.size,expected);self.assertAlmostEqual(pic.info['dpi'][0],dpi,delta=.1)
   r=t.post(f'/api/file/{fid}/png',json={**cfg,'export':{'dpi':1200,'width':30,'height':30}});self.assertEqual(r.status_code,422)
   q={'target':'mat','variables':['time','temperature']};t.post(f'/api/file/{fid}/convert-preview',json=q).raise_for_status()
   r=t.post(f'/api/file/{fid}/convert-export',json=q);r.raise_for_status();p=self.base/'download.mat';p.write_bytes(r.content)
   with opened(p) as (v,_):self.assertEqual(v['temperature'].shape,(26,96));self.assertIn('since',v['time'].attrs['units'])
   q=t.post('/api/upload',content=p.read_bytes(),headers={'X-Filename':'reopen.mat'}).json();self.assertIn('temperature',[v['name'] for v in q['variables']])
 def test_desktop_one_use_stage_and_safe_save(self):
  from types import SimpleNamespace
  app=create_app('synthetic_ocean_demo',self.base/'desktop',desktop=True)
  with TestClient(app) as t:
   t.headers['X-Ocean-Request']='1';t.post('/api/login',json={'password':'synthetic_ocean_demo'}).raise_for_status()
   fid=t.post('/api/sample/section').json()['id'];cfg={'mode':'heat','x':'time','y':'depth','z':'temperature','save_mode':'desktop','export':{'dpi':600,'width':4,'height':3}}
   stage=t.post(f'/api/file/{fid}/png',json=cfg).json();dest=self.base/'saved.png'
   bridge=SaveBridge(app.state.desktop_saves,SimpleNamespace(SAVE_DIALOG=10))
   # Exercise the same native bridge callback; platform dialog is replaced only
   # by the test fixture's user-selected destination (not a real GUI test).
   bridge._window=SimpleNamespace(create_file_dialog=lambda *a,**k:[str(dest)])
   self.assertEqual(bridge.save_result(stage['ticket'])['status'],'saved')
   with Image.open(dest) as pic:self.assertEqual(pic.size,(2400,1800))
   self.assertEqual(bridge.save_result(stage['ticket'])['status'],'error')
   info=t.post(f'/api/file/{fid}/convert-export',json={'target':'nc','variables':['time'],'save_mode':'desktop'}).json()
   new=self.base/'saved.nc';bridge._window.create_file_dialog=lambda *a,**k:[str(new)]
   self.assertEqual(bridge.save_result(info['ticket'])['status'],'saved')
   with opened(new) as (v,_):self.assertEqual(list(v),['time'])
   before=dest.read_bytes()
   with self.assertRaises(Problem):copy_new_file(new,dest)
   self.assertEqual(dest.read_bytes(),before)
if __name__=='__main__':unittest.main()
