"""User-entry API integration, synthetic sources only."""
import io,json,tempfile,unittest,hashlib
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from PIL import Image
from fastapi.testclient import TestClient
from ocean.server import create_app,HERE
from ocean.data import opened
from ocean.downloads import SaveBridge

class V05Api(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
 def test_private_quality_derived_and_composite(self):
  app=create_app('synthetic_qa_123',self.root)
  with TestClient(app) as c:
   c.headers['X-Ocean-Request']='1';c.post('/api/login',json={'password':'synthetic_qa_123'}).raise_for_status()
   f=c.post('/api/sample/section').json();fid=f['id'];p=next(self.root.rglob(fid+'.nc'));before=hashlib.sha256(p.read_bytes()).digest()
   q={'var':'temperature','coordinate':'time','coordinate_kind':'time','interval_unit':'h','nominal_interval':1,'lower':0,'upper':40}
   res=c.post(f'/api/file/{fid}/quality/preview',json=q);res.raise_for_status();a=res.json()
   self.assertEqual(a['summary']['total'],2496);self.assertEqual(a['summary']['missing'],20);self.assertEqual(a['nominal']['expected_slots'],96);self.assertEqual(a['nominal']['absent_slots'],0)
   for ext in ('json','csv'):
    r=c.post(f'/api/file/{fid}/quality/{ext}',json=q);r.raise_for_status();self.assertIn(b'missing',r.content)
   cfg={'method':'anomaly','var':'temperature','time_var':'time','baseline_start':'2025-04-01 00:00:00','baseline_end':'2025-04-01 05:00:00','min_samples':3,'ranges':{'time':[12,96,2]},'time':{'format':'auto'}}
   r=c.post(f'/api/file/{fid}/calculate/preview',json=cfg);r.raise_for_status();self.assertEqual(r.json()['summary']['details']['baseline_records'],6)
   r=c.post(f'/api/file/{fid}/calculate/save',json=cfg);r.raise_for_status();derived=r.json()['id'];path=next(self.root.rglob(derived+'.nc'));self.assertIn('derived-anomaly',r.json()['name'])
   with opened(p) as (src,_):
    t=src['temperature'].take();expected=t[:,12:96:2]-t[:,:6].mean(axis=1)[:,None]
   with opened(path) as (v,_):
    np.testing.assert_allclose(v['temperature_anomaly'].take(),expected,atol=2e-6,equal_nan=True)
    np.testing.assert_array_equal(v['baseline_count'].take(),np.full(26,6))
    self.assertEqual(v['depth'].attrs['units'],'m')
   r=c.post(f'/api/file/{derived}/stats',json={'var':'temperature_anomaly'});r.raise_for_status();self.assertEqual(r.json()['total'],1092)
   heat={'mode':'heat','x':'time','y':'depth','z':'temperature','options':{'reverse_y':True,'cmap':'OceanThermal'},'time':{'enabled':True}}
   c2={**heat,'z':'temperature_anomaly','options':{**heat['options'],'title':'Anomaly','cmap':'OceanBalance'}}
   # Use different source files, share only compatible physical axes.
   combo={'panels':[{'id':fid,'config':heat},{'id':derived,'config':c2}],'layout':{'rows':2,'cols':1,'share_time':True,'share_depth':True}}
   r=c.post('/api/composite/preview',json=combo);r.raise_for_status();self.assertEqual(r.json()['layout']['xaxis2']['matches'],'x')
   r=c.post('/api/composite/png',json={**combo,'export':{'dpi':300,'width':6,'height':4}});r.raise_for_status()
   with Image.open(io.BytesIO(r.content)) as pic:self.assertEqual(pic.size,(1800,1200));self.assertAlmostEqual(pic.info['dpi'][0],300,delta=.1)
   self.assertEqual(hashlib.sha256(p.read_bytes()).digest(),before)
   # Same password is not authorization to another private workspace.
   with TestClient(app) as other:
    other.headers['X-Ocean-Request']='1';other.post('/api/login',json={'password':'synthetic_qa_123'}).raise_for_status()
    self.assertEqual(other.post('/api/composite/preview',json=combo).status_code,404)
    self.assertEqual(other.post(f'/api/file/{derived}/quality/preview',json=q).status_code,404)
 def test_desktop_compose_and_quality_native_save(self):
  app=create_app('synthetic_qa_123',self.root,desktop=True)
  with TestClient(app) as c:
   c.headers['X-Ocean-Request']='1';c.post('/api/login',json={'password':'synthetic_qa_123'}).raise_for_status()
   fid=c.post('/api/sample/section').json()['id']
   cfg={'mode':'heat','x':'time','y':'depth','z':'temperature','time':{'enabled':True}}
   q={'panels':[{'id':fid,'config':cfg}],'layout':{},'save_mode':'desktop','export':{'dpi':600,'width':4,'height':3}}
   bridge=SaveBridge(app.state.desktop_saves,SimpleNamespace(SAVE_DIALOG=10));dest=self.root/'composite.png';bridge._window=SimpleNamespace(create_file_dialog=lambda *a,**k:[str(dest)])
   r=c.post('/api/composite/png',json=q);r.raise_for_status();self.assertEqual(bridge.save_result(r.json()['ticket'])['status'],'saved')
   with Image.open(dest) as pic:self.assertEqual(pic.size,(2400,1800))
   dest=self.root/'quality.json';r=c.post(f'/api/file/{fid}/quality/json',json={'var':'temperature','save_mode':'desktop'});r.raise_for_status();self.assertEqual(bridge.save_result(r.json()['ticket'])['status'],'saved');self.assertEqual(json.loads(dest.read_text(encoding='utf-8'))['summary']['missing'],20)

if __name__=='__main__':unittest.main()
