"""Actual large-file network transfer, session lifetimes, and explicit table parsing."""
import asyncio,http.client,json,os,socket,tempfile,threading,time,unittest,hashlib
from pathlib import Path
from collections import namedtuple
import numpy as np,netCDF4 as nc,openpyxl,uvicorn
from fastapi.testclient import TestClient
from fastapi import HTTPException
from ocean.server import create_app
from ocean.storage import StoragePolicy,Store
from ocean.data import opened
from ocean.tableio import preview_table,read_table

class Tables(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name)
 def test_gbk_preamble_manual_components_and_missing(self):
  p=self.base/'station.txt';p.write_bytes('南海示例监测\n仅供演示\n年;月;日;时;温度;盐度\n2025;4;20;6;24.2;33.8\n2025;2;30;7;25.1;34.2\n2025;4;21;8;-9999;34.0\n'.encode('gb18030'))
  a=preview_table(p);self.assertEqual([a['settings'][k] for k in ('encoding','delimiter','header_line','data_start')],['gb18030','semicolon',3,4])
  o={**a['settings'],'time_mode':'components','time_parts':{'year':'年','month':'月','day':'日','hour':'时'}}
  a=preview_table(p,o);self.assertEqual(a['time_preview']['values'],['2025-04-20T06:00:00',None,'2025-04-21T08:00:00'])
  self.assertEqual(a['time_preview']['invalid'],1)
  with opened(p,settings=o) as (v,_):
   self.assertEqual(v['温度'].take().tolist(),[24.2,25.1,-9999]);self.assertEqual(v['导入时间'].meta()['role'],'time')
   self.assertEqual(v['导入时间'].take().tolist(),a['time_preview']['values'])
 def test_utf16_bom_headerless_and_manual_separator(self):
  p=self.base/'no-head.tsv';p.write_text('1\t2\n3\t4\n',encoding='utf-16')
  a=preview_table(p);self.assertEqual(a['settings']['encoding'],'utf-16');self.assertEqual(a['settings']['header_line'],0)
  with opened(p) as (v,_):self.assertEqual(v['列2'].take().tolist(),[2,4])
  p=self.base/'bom.txt';p.write_text('监测说明\ntime|temp\n2025/04/21 06:00|22.5\n2025/04/22 06:00|23.5\n',encoding='utf-8-sig')
  cfg={'encoding':'utf-8-sig','delimiter':'pipe','header_line':2,'data_start':3,'time_mode':'column','time_column':'time','time_format':'custom','time_pattern':'%Y/%m/%d %H:%M'}
  a=preview_table(p,cfg);self.assertEqual(a['time_preview']['values'][0],'2025-04-21T06:00:00')
  with opened(p,settings=cfg) as (v,_):self.assertEqual(v['temp'].take().tolist(),[22.5,23.5])
 def test_excel_merged_notes_custom_header_sheet_and_serial(self):
  p=self.base/'complex.xlsx';w=openpyxl.Workbook();ws=w.active;ws.title='航次';ws.merge_cells('A1:D1');ws['A1']='某航次（合成）'
  ws.merge_cells('A2:B2');ws['A2']='时间';ws.merge_cells('C2:D2');ws['C2']='水文'
  ws.append(['日期序号','剖面号','温度','盐度']);ws.append(['天','编号','°C','PSU'])
  ws.append([45678,1,21.2,34.1]);ws.append([45679,2,22.2,34.2])
  ws2=w.create_sheet('另一个');ws2.append(['time','temp']);ws2.append(['2025-01-01',19]);w.save(p)
  cfg={'sheet':'航次','header_line':3,'data_start':5,'time_mode':'column','time_column':'日期序号','time_format':'excel1900'}
  a=preview_table(p,cfg);self.assertEqual(a['headers'],['日期序号','剖面号','温度','盐度']);self.assertEqual(a['sheets'],['航次','另一个'])
  self.assertEqual(a['rows'][0][2],21.2);self.assertTrue(a['time_preview']['values'][0].startswith('2025-'))
  with opened(p,settings=cfg) as (v,_):self.assertEqual(v['温度'].take().tolist(),[21.2,22.2])
  with opened(p,sheet='另一个') as (v,_):self.assertEqual(v['temp'].take().tolist(),[19])
 def test_manual_repair_and_row_no_truncation(self):
  p=self.base/'weird.txt';p.write_text('说明，非标准表格\na,b\n1,2,3\n4,5\n',encoding='utf8')
  a=preview_table(p,{'encoding':'utf-8','delimiter':'comma','header_line':2,'data_start':3})
  self.assertIn('列数超过',a['error']);self.assertTrue(a['raw'])

class Storage(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name)
 def test_dynamic_reservation_and_optional_quotas(self):
  D=namedtuple('Disk','total used free');d=lambda _:D(1000,500,500)
  st=Store(self.base,StoragePolicy(min_free=100,min_percent=0),disk_usage=d);s=st.new();a=st.begin(s.folder,'.nc',300)
  with self.assertRaises(HTTPException) as e:st.begin(s.folder,'.nc',110)
  self.assertEqual(e.exception.status_code,507);st.abort(a)
  b=st.begin(s.folder,'.nc',110);st.abort(b)
  st=Store(self.base/'other',StoragePolicy(max_file=120,max_files=1,max_session=110,min_free=0,min_percent=0),disk_usage=d)
  s=st.new();a=st.begin(s.folder,'.nc',70)
  with self.assertRaises(HTTPException):st.begin(s.folder,'.nc',50)
  st.abort(a)
  with self.assertRaises(HTTPException):st.begin(s.folder,'.nc',121)
  t=st.begin(s.folder,'.nc',None)
  with self.assertRaises(HTTPException):st.before_write(t,111)
  st.abort(t)
 def test_default_24h_active_lease_and_isolation_desktop(self):
  now=[time.time()];st=Store(self.base,StoragePolicy(min_free=0,min_percent=0),clock=lambda:now[0]);a=st.new();b=st.new()
  f=a.folder/'fixture.txt';f.write_text('only synthetic');self.assertEqual(st.policy.ttl,86400)
  with st.lease(a.key):
   now[0]+=86401;st.clean();self.assertTrue(f.exists());self.assertFalse(b.folder.exists())
  now[0]+=86399;st.clean();self.assertTrue(f.exists())
  now[0]+=2;st.clean();self.assertFalse(a.folder.exists())
  with self.assertRaises(HTTPException): 
   with st.lease(a.key):pass
  ds=Store(self.base/'local',StoragePolicy.from_env(desktop=True),clock=lambda:now[0]);s=ds.new();self.assertEqual(ds.policy.ttl,0)
  now[0]+=86400*30;ds.clean();self.assertTrue(s.folder.exists())
  with ds.lease(s.key) as active:ds.logout(active);self.assertTrue(s.folder.exists())
  self.assertFalse(s.folder.exists())
 def test_desktop_shutdown_cleans_private_copies(self):
  app=create_app('synthetic_test_12345',self.base/'desktop',desktop=True)
  with TestClient(app) as client:
   client.headers['X-Ocean-Request']='1';client.post('/api/login',json={'password':'synthetic_test_12345'}).raise_for_status()
   client.post('/api/sample/section').raise_for_status()
   self.assertTrue(list(app.state.storage.folder.rglob('*.nc')))
  self.assertFalse(list(app.state.storage.folder.rglob('*.nc')))
 def test_actual_http_large_nc_12_files_and_disconnect(self):
  data=self.base/'large.nc';n=9_500_000
  with nc.Dataset(data,'w') as f:
   f.createDimension('record',n);v=f.createVariable('temperature','f4',('record',))
   for i in range(0,n,500000):v[i:min(n,i+500000)]=np.arange(i,min(n,i+500000),dtype='f4')
  size=data.stat().st_size;self.assertGreater(size,32*1024**2)
  with data.open('rb') as fp:original=hashlib.file_digest(fp,'sha256').hexdigest()
  passwd='synthetic_test_12345'
  now=[time.time()]
  app=create_app(passwd,self.base/'server',policy=StoragePolicy(min_free=0,min_percent=0,idle_timeout=2,total_timeout=120),clock=lambda:now[0])
  with socket.socket() as sock:
   sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sv=uvicorn.Server(uvicorn.Config(app,log_level='error'))
   thr=threading.Thread(target=sv.run,kwargs={'sockets':[sock]},daemon=True);thr.start()
   for _ in range(200):
    if sv.started:break
    time.sleep(.025)
   def req(method,path,body=None,headers=None,cookie=''):
    h={'X-Ocean-Request':'1','Cookie':cookie,**(headers or {})}
    c=http.client.HTTPConnection('127.0.0.1',port,timeout=30,blocksize=1024**2)
    try:
     c.request(method,path,body=body,headers=h);r=c.getresponse();raw=r.read();return r.status,json.loads(raw) if raw else {},r.getheader('Set-Cookie')
    finally:c.close()
   try:
    code,a,cookie=req('POST','/api/login',json.dumps({'password':passwd}),{'Content-Type':'application/json'});self.assertEqual(code,200);cookie=cookie.split(';')[0]
    ids=[]
    for i in range(3):
     with data.open('rb') as src:
      code,a,_=req('POST','/api/upload',src,{'Content-Length':str(size),'X-Filename':f'large{i}.nc'},cookie)
     self.assertEqual(code,200,a);ids.append(a['id']);self.assertEqual(a['bytes'],size)
    for i in range(9):
     code,a,_=req('POST','/api/upload',b'time,temp\n0,20\n1,22\n',{'X-Filename':f'small{i}.csv'},cookie);self.assertEqual(code,200,a)
    code,a,_=req('GET','/api/files',cookie=cookie);self.assertEqual(len(a),12);self.assertGreater(sum(i['bytes'] for i in a),96*1024**2)
    code,a,_=req('POST',f'/api/file/{ids[0]}/stats',json.dumps({'var':'temperature','ranges':{'record':[0,10]}}),{'Content-Type':'application/json'},cookie)
    self.assertEqual(code,200,a);self.assertEqual(a['mean'],4.5)
    code,a,_=req('POST',f'/api/file/{ids[0]}/stats',json.dumps({'var':'temperature'}),{'Content-Type':'application/json'},cookie);self.assertEqual(code,422)
    with data.open('rb') as fp:self.assertEqual(hashlib.file_digest(fp,'sha256').hexdigest(),original)
    with next(app.state.storage.folder.rglob(ids[0]+'.nc')).open('rb') as fp:self.assertEqual(hashlib.file_digest(fp,'sha256').hexdigest(),original)
    # Actual socket abort during upload, not a mock of the storage backend.
    x=socket.create_connection(('127.0.0.1',port));header=f'POST /api/upload HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nCookie: {cookie}\r\nX-Ocean-Request: 1\r\nX-Filename: interrupted.nc\r\nContent-Length: 8388608\r\n\r\n'
    x.sendall(header.encode()+b'z'*(1024**2))
    for _ in range(150):
     if any(app.state.storage.folder.rglob('*.part')):break
     time.sleep(.01)
    self.assertTrue(any(app.state.storage.folder.rglob('*.part')))
    # Advance the session clock beyond 24h while upload holds its lease.
    now[0]+=86401;app.state.storage.clean();self.assertTrue(any(app.state.storage.folder.rglob('*.part')))
    x.close()
    for _ in range(300):
     if not any(app.state.storage.folder.rglob('*.part')):break
     time.sleep(.01)
    self.assertFalse(any(app.state.storage.folder.rglob('*.part')));self.assertFalse(app.state.storage.tickets)
    code,a,_=req('GET','/api/files',cookie=cookie);self.assertEqual(code,200);self.assertEqual(len(a),12)
    # Idle upload timeout is enforced even without a disconnect.
    x=socket.create_connection(('127.0.0.1',port),timeout=10);x.sendall(header.encode()+b'z'*(128*1024))
    received=x.recv(4096);x.close()
    self.assertIn(b'408',received)
    for _ in range(150):
     if not any(app.state.storage.folder.rglob('*.part')):break
     time.sleep(.01)
    self.assertFalse(any(app.state.storage.folder.rglob('*.part')))
    # Separate authenticated session cannot access previous data.
    code,a,c2=req('POST','/api/login',json.dumps({'password':passwd}));self.assertEqual(code,200);c2=c2.split(';')[0]
    self.assertEqual(req('GET','/api/file/'+ids[0],cookie=c2)[0],404)
    self.assertEqual(req('GET','/api/files',cookie=c2)[1],[])
    req('POST','/api/logout',b'{}',cookie=cookie);self.assertEqual(req('GET','/api/files',cookie=cookie)[0],401)
   finally:sv.should_exit=True;thr.join(8)
if __name__=='__main__':unittest.main()
