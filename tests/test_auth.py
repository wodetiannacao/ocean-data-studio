"""Synthetic verification of persistent web auth and independent file sessions."""
import os,secrets,sqlite3,tempfile,time,unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from fastapi.testclient import TestClient
from ocean.auth import AUTH_TTL,COOKIE,token_digest,WebAuth
from ocean.server import create_app
from ocean.storage import StoragePolicy

def pw9():return secrets.token_urlsafe(8)[:9]
def client(app,secure=False):
    t=TestClient(app,base_url='https://testserver' if secure else 'http://testserver')
    t.headers['X-Ocean-Request']='1'
    return t

class PersistentAuth(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.now=[time.time()];self.password=pw9()
        self.policy=StoragePolicy(min_free=0,min_percent=0)
    def app(self,password=None):
        return create_app(password or self.password,self.root,clock=lambda:self.now[0],policy=self.policy)
    def login(self,t,p=None):
        r=t.post('/api/login',json={'password':p or self.password});r.raise_for_status()
        return t.cookies.get(COOKIE),r
    def test_reopen_restart_idle_isolation_and_logout(self):
        app=self.app()
        with client(app) as t:
            self.assertEqual(t.get('/api/status').status_code,401)
            tok,r=self.login(t);hdr=r.headers.get_list('set-cookie')[0].lower()
            self.assertIn('max-age=31536000',hdr);self.assertIn('httponly',hdr);self.assertIn('samesite=strict',hdr)
            self.assertNotIn('secure',hdr)
            fid=t.post('/api/sample/section').json()['id']
            self.assertEqual(t.get('/api/files').json()[0]['id'],fid)
            dbpath=app.state.storage.folder/'.auth'/'tokens.sqlite3'
            with closing(sqlite3.connect(dbpath)) as con:
                digest,expiry,folder=con.execute('select digest,expires,folder_id from tokens').fetchone()
            self.assertEqual(digest,token_digest(tok));self.assertEqual(len(digest),32)
            self.assertAlmostEqual(expiry,self.now[0]+AUTH_TTL)
            self.assertNotIn(tok.encode(),dbpath.read_bytes())
            self.assertNotIn(self.password.encode(),dbpath.read_bytes())
        # A new browser context with the saved cookie and a new application
        # instance reads the same private workspace, without another login.
        app2=self.app()
        with client(app2) as t:
            t.cookies.set(COOKIE,tok,domain='testserver.local',path='/');self.assertEqual(t.get('/api/status').status_code,200)
            self.assertEqual(t.get('/api/files').json()[0]['id'],fid)
            other=client(app2)
            other_token,_=self.login(other);self.assertNotEqual(other_token,tok)
            self.assertEqual(other.get('/api/files').json(),[])
            self.assertEqual(other.get('/api/file/'+fid).status_code,404)
            self.now[0]+=86401;app2.state.storage.clean()
            self.assertEqual(t.get('/api/status').status_code,200)
            self.assertEqual(t.get('/api/files').json(),[])
            self.assertEqual(t.get('/api/file/'+fid).status_code,404)
            self.assertEqual(t.cookies.get(COOKIE),tok)
            new_id=t.post('/api/sample/section').json()['id']
            self.assertNotEqual(fid,new_id);t.post('/api/logout').raise_for_status()
            self.assertEqual(t.get('/api/status').status_code,401)
        with client(self.app()) as t:
            t.cookies.set(COOKIE,tok,domain='testserver.local',path='/');self.assertEqual(t.get('/api/status').status_code,401)
    def test_sliding_expiry_and_cookie_refresh(self):
        with client(self.app()) as t:
            tok,_=self.login(t);born=self.now[0]
            self.now[0]+=AUTH_TTL-1
            r=t.get('/api/status');self.assertEqual(r.status_code,200)
            self.assertIn('Max-Age=31536000',r.headers['set-cookie'])
            with closing(sqlite3.connect(self.root/'ocean-sessions'/'.auth'/'tokens.sqlite3')) as con:
                expiry=con.execute('select expires from tokens where digest=?',(token_digest(tok),)).fetchone()[0]
            self.assertAlmostEqual(expiry,self.now[0]+AUTH_TTL)
            self.now[0]=born+2*AUTH_TTL-2
            self.assertEqual(t.get('/api/status').status_code,200)
            self.now[0]+=AUTH_TTL+1
            self.assertEqual(t.get('/api/status').status_code,401)
    def test_rotation_revokes_old_tokens_even_if_password_restored(self):
        with client(self.app()) as t:old,_=self.login(t)
        new=pw9()
        with client(self.app(new)) as t:
            t.cookies.set(COOKIE,old,domain='testserver.local',path='/');self.assertEqual(t.get('/api/status').status_code,401)
            fresh,_=self.login(t,new);self.assertNotEqual(old,fresh)
        with client(self.app()) as t:
            for stale in (old,fresh):
                t.cookies.set(COOKIE,stale,domain='testserver.local',path='/');self.assertEqual(t.get('/api/status').status_code,401)
            self.login(t)
    def test_https_flags_and_weak_password_rejected(self):
        with patch.dict(os.environ,{'OCEAN_HTTPS':'1'}):
            with client(self.app(),True) as t:
                _,r=self.login(t);self.assertIn('; Secure',r.headers['set-cookie'])
                self.assertEqual(t.get('/api/status').status_code,200)
                r=t.get('/api/status');self.assertIn('; Secure',r.headers['set-cookie'])
        with self.assertRaises(RuntimeError):
            with client(self.app('eight888')):pass
    def test_token_cap_and_expired_cleanup(self):
        folder=self.root/'auth-cap';folder.mkdir()
        with patch('ocean.auth.AUTH_CAP',2):
            auth=WebAuth(folder,self.password,clock=lambda:self.now[0])
            first=auth.issue();second=auth.issue()
            from fastapi import HTTPException
            with self.assertRaises(HTTPException) as e:auth.issue()
            self.assertEqual(e.exception.status_code,429)
            auth.revoke(first);third=auth.issue();self.assertNotEqual(second,third)
            self.now[0]+=AUTH_TTL+1;auth.clean()
            with closing(sqlite3.connect(auth.path)) as con:self.assertEqual(con.execute('select count(*) from tokens').fetchone()[0],0)
            if os.name=='posix':
                self.assertEqual(auth.path.stat().st_mode&0o777,0o600)
                self.assertEqual(auth.folder.stat().st_mode&0o777,0o700)
    def test_failed_password_rate_limit_and_desktop_cookie(self):
        with client(self.app()) as t:
            wrong=pw9()
            while wrong==self.password:wrong=pw9()
            for _ in range(10):self.assertEqual(t.post('/api/login',json={'password':wrong}).status_code,401)
            self.assertEqual(t.post('/api/login',json={'password':self.password}).status_code,429)
        # Use an independent, synthetic desktop app password.
        desktop_pwd=secrets.token_urlsafe(24)
        app=create_app(desktop_pwd,self.root/'desktop-test',desktop=True)
        with client(app) as t:
            r=t.post('/api/login',json={'password':desktop_pwd});r.raise_for_status()
            self.assertIn('ocean_session=',r.headers['set-cookie'])
            self.assertNotIn('Max-Age',r.headers['set-cookie'])
            self.assertIsNone(t.cookies.get(COOKIE))
            self.assertEqual(t.get('/api/status').json()['desktop'],True)
            self.assertFalse((app.state.storage.folder/'.auth').exists())
if __name__=='__main__':unittest.main()
