"""Synthetic tests for private native-reference import. No OS-user data."""
import hashlib,json,os,secrets,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from fastapi.testclient import TestClient
from ocean.server import create_app
from ocean.storage import StoragePolicy
from ocean.downloads import SaveBridge

class NativeImport(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.original=self.root/'source';self.original.mkdir()
        self.password='synthetic_native_import_test'
        self.app=create_app(self.password,self.root/'private',desktop=True,policy=StoragePolicy(desktop=True,ttl=0,min_free=0,min_percent=0))
        self.c=TestClient(self.app);self.c.__enter__();self.addCleanup(self.c.__exit__,None,None,None)
        self.login(self.c)
        self.bridge=SaveBridge(self.app.state.desktop_saves,SimpleNamespace(OPEN_DIALOG=10),self.app.state.storage)
    def login(self,c):
        c.headers['X-Ocean-Request']='1';c.post('/api/login',json={'password':self.password}).raise_for_status()
    def stage(self,*paths,c=None):
        c=c or self.c;prepared=c.post('/api/native-import/prepare',json={});prepared.raise_for_status();ticket=prepared.json()['ticket']
        self.bridge._window=SimpleNamespace(create_file_dialog=lambda *a,**k:[str(p) for p in paths])
        selected=self.bridge.choose_files(ticket)
        self.assertEqual(selected['status'],'selected',selected)
        self.assertEqual(self.bridge.choose_files(ticket)['status'],'error')
        self.assertNotIn(str(self.original),json.dumps(selected,ensure_ascii=False))
        return selected['files']
    def claim(self,item,c=None):
        c=c or self.c;r=c.post('/api/native-import/claim',json={'ticket':item['ticket']});r.raise_for_status();v=r.json()
        self.assertEqual(v['source'],'native');self.assertEqual(v['timings']['transfer_ms'],0)
        self.assertGreaterEqual(v['timings']['inspect_ms'],0);self.assertNotIn(str(self.original),json.dumps(v,ensure_ascii=False))
        return v
    def test_large_nc_reference_lazy_selected_stats_and_no_copy(self):
        import netCDF4 as nc
        f=self.original/'large.nc'
        with nc.Dataset(f,'w') as d:
            d.createDimension('record',9_500_000);v=d.createVariable('temperature','f4',('record',))
            for i in range(0,9_500_000,500000):v[i:i+500000]=np.arange(i,i+500000,dtype='f4')
        with f.open('rb') as fp:before=hashlib.file_digest(fp,'sha256').hexdigest()
        self.assertGreater(f.stat().st_size,32*1024**2)
        item=self.stage(f)[0];info=self.claim(item);fid=info['id']
        self.assertEqual(info['variables'][0]['shape'],[9_500_000]);self.assertEqual(info['bytes'],f.stat().st_size)
        self.assertFalse(list(self.app.state.storage.folder.rglob(fid+'.nc')),'original must not be copied')
        meta=self.c.get('/api/file/'+fid);meta.raise_for_status();self.assertTrue(meta.json()['cached_metadata'])
        r=self.c.post('/api/file/'+fid+'/stats',json={'var':'temperature','ranges':{'record':[0,10]}});r.raise_for_status();self.assertEqual(r.json()['mean'],4.5)
        self.assertEqual(self.c.post('/api/native-import/claim',json={'ticket':item['ticket']}).status_code,403)
        self.c.delete('/api/file/'+fid).raise_for_status()
        with f.open('rb') as fp:self.assertEqual(hashlib.file_digest(fp,'sha256').hexdigest(),before)
    def test_mat_table_multi_and_private_settings(self):
        import h5py
        from scipy.io import savemat
        a=self.original/'classic.mat';savemat(a,{'temperature':np.array([1.,2.,3.])})
        b=self.original/'v73.mat'
        with h5py.File(b,'w') as f:
            d=f.create_dataset('temp',data=np.array([[1.,2.,3.],[4.,5.,6.]]));d.attrs['MATLAB_class']=np.bytes_('double')
        t=self.original/'table.csv';t.write_text('time,temp\n0,20\n1,22\n',encoding='utf8')
        side=t.with_suffix('.json');side.write_text('original adjacent user file',encoding='utf8')
        hashes={p:p.read_bytes() for p in (a,b,t,side)}
        aa,bb,tt=[self.claim(x) for x in self.stage(a,b,t)]
        for row in (aa,bb,tt):self.assertFalse(list(self.app.state.storage.folder.rglob(row['id']+Path(row['name']).suffix)))
        self.assertTrue(tt['deferred']);self.assertTrue(tt['import_required']);self.assertEqual(tt['variables'],[])
        opts=tt['table_import']['settings'];r=self.c.post('/api/file/'+tt['id']+'/import-settings',json=opts);r.raise_for_status()
        self.assertFalse(r.json()['import_required']);self.assertTrue(r.json()['variables'])
        stats=self.c.post('/api/file/'+tt['id']+'/stats',json={'var':'temp'});stats.raise_for_status();self.assertEqual(stats.json()['mean'],21)
        self.c.post('/api/logout').raise_for_status()
        self.assertFalse(any(self.app.state.storage.folder.rglob('*.name')))
        self.assertEqual({p:p.read_bytes() for p in hashes},hashes)
    def test_binding_malicious_params_and_source_change(self):
        p=self.original/'file.txt';p.write_text('a,b\n1,2\n',encoding='utf8')
        other=TestClient(self.app);self.addCleanup(other.close);self.login(other)
        item=self.stage(p)[0]
        self.assertEqual(other.post('/api/native-import/claim',json={'ticket':item['ticket']}).status_code,403)
        self.assertEqual(self.c.post('/api/native-import/prepare',json={'path':str(p)}).status_code,422)
        self.assertEqual(self.c.post('/api/native-import/claim',json={'ticket':item['ticket'],'path':str(p)}).status_code,422)
        self.assertEqual(self.bridge.choose_files(str(p))['status'],'error')
        v=self.claim(item);fid=v['id']
        self.assertEqual(other.get('/api/file/'+fid).status_code,404)
        old=p.stat();p.write_text('a,b\n1,9\n',encoding='utf8');os.utime(p,ns=(old.st_atime_ns,old.st_mtime_ns+1_000_000_000))
        r=self.c.get('/api/file/'+fid);self.assertEqual(r.status_code,409);self.assertNotIn(str(p),r.text)
        self.assertTrue(self.c.get('/api/files').json()[0]['changed'])
        r=self.c.post('/api/file/'+fid+'/stats',json={'var':'b'});self.assertEqual(r.status_code,409)
        self.c.delete('/api/file/'+fid).raise_for_status();self.assertEqual(p.read_text(encoding='utf8'),'a,b\n1,9\n')
    def test_expired_and_cancelled_and_web_rejection(self):
        p=self.original/'file.csv';p.write_text('x,y\n1,2\n',encoding='utf8')
        q=self.c.post('/api/native-import/prepare',json={}).json()['ticket']
        self.bridge._window=SimpleNamespace(create_file_dialog=lambda *a,**k:None)
        self.assertEqual(self.bridge.choose_files(q)['status'],'cancelled')
        self.assertEqual(self.bridge.choose_files(q)['status'],'error')
        item=self.stage(p)[0];self.c.post('/api/logout').raise_for_status();self.login(self.c)
        self.assertEqual(self.c.post('/api/native-import/claim',json={'ticket':item['ticket']}).status_code,403)
        app=create_app(self.password,self.root/'web',policy=StoragePolicy(min_free=0,min_percent=0))
        with TestClient(app) as web:
            self.login(web)
            self.assertEqual(web.post('/api/native-import/prepare',json={}).status_code,404)
            self.assertEqual(web.post('/api/native-import/claim',json={'ticket':item['ticket']}).status_code,404)
            r=web.post('/api/upload',content=p.read_bytes(),headers={'X-Filename':'web.csv'});r.raise_for_status()
            info=r.json();self.assertEqual(info['source'],'upload');self.assertTrue(info['deferred'])
            self.assertGreaterEqual(info['timings']['transfer_ms'],0)
            self.assertTrue(list(app.state.storage.folder.rglob(info['id']+'.csv')))
            r=web.post('/api/file/'+info['id']+'/import-settings',json=info['table_import']['settings']);r.raise_for_status()
    def test_no_native_absolute_path_in_errors(self):
        from unittest.mock import patch
        from ocean.data import Problem
        f=self.original/'sensitive_location.csv';f.write_text('a,b\n1,2\n',encoding='utf8')
        item=self.stage(f)[0]
        with patch('ocean.server.preview_table',side_effect=Problem('parse error '+str(f))):
            r=self.c.post('/api/native-import/claim',json={'ticket':item['ticket']});r.raise_for_status();v=r.json()
            self.assertNotIn(str(self.original),r.text);self.assertNotIn(str(f),r.text)
        fid=v['id']
        with patch('ocean.server.opened',side_effect=OSError('unable to open '+str(f))):
            for url,q in [(f'/api/file/{fid}/stats',{'var':'a'}),(f'/api/file/{fid}/convert-preview',{'target':'nc'}),(f'/api/file/{fid}/quality/preview',{'var':'a'}),(f'/api/file/{fid}/calculate/preview',{'var':'a'}),('/api/composite/preview',{'panels':[{'id':fid,'config':{}}]})]:
                r=self.c.post(url,json=q);self.assertEqual(r.status_code,422,r.text);self.assertNotIn(str(self.original),r.text)
        self.c.delete('/api/file/'+fid).raise_for_status();self.assertTrue(f.exists())
    def test_ticket_expiration_and_change_before_claim(self):
        from ocean.storage import Store
        from fastapi import HTTPException
        now=[100.0];store=Store(self.root/'expiry'/'store',StoragePolicy(desktop=True,ttl=0,min_free=0,min_percent=0),clock=lambda:now[0]);s=store.new()
        p=self.original/'expiry.csv';p.write_text('x,y\n1,2\n',encoding='utf8')
        prepare=store.prepare_native(s);now[0]+=121
        with self.assertRaises(HTTPException):store.consume_native_prepare(prepare)
        key=store.consume_native_prepare(store.prepare_native(s));ticket=store.stage_native_selection(key,[str(p)])[0]['ticket'];now[0]+=601
        with self.assertRaises(HTTPException):store.claim_native_reference(s,ticket)
        key=store.consume_native_prepare(store.prepare_native(s));ticket=store.stage_native_selection(key,[str(p)])[0]['ticket']
        p.write_text('x,y\n1,22\n',encoding='utf8')
        with self.assertRaises(HTTPException) as e:store.claim_native_reference(s,ticket)
        self.assertEqual(e.exception.status_code,409);self.assertTrue(p.exists())
    def test_no_copy_does_not_consume_disk_but_quota_is_preserved(self):
        p=self.original/'file.csv';p.write_text('x,y\n1,2\n',encoding='utf8')
        fake_disk=lambda _:SimpleNamespace(total=1000,free=0,used=1000)
        app=create_app(self.password,self.root/'tight',policy=StoragePolicy(desktop=True,ttl=0,min_free=100,max_files=1,max_session=1000,max_file=1000),disk_usage=fake_disk)
        with TestClient(app) as c:
            self.login(c);bridge=SaveBridge(app.state.desktop_saves,SimpleNamespace(OPEN_DIALOG=10),app.state.storage)
            bridge._window=SimpleNamespace(create_file_dialog=lambda *a,**k:[str(p)])
            def item():return bridge.choose_files(c.post('/api/native-import/prepare',json={}).json()['ticket'])['files'][0]
            c.post('/api/native-import/claim',json={'ticket':item()['ticket']}).raise_for_status()
            self.assertEqual(c.post('/api/native-import/claim',json={'ticket':item()['ticket']}).status_code,413)
            self.assertEqual(c.post('/api/upload',content=p.read_bytes(),headers={'X-Filename':'other.csv'}).status_code,413)
        self.assertTrue(p.exists())

if __name__=='__main__':unittest.main()
