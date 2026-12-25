"""CI only: restart the disposable Compose service while preserving its test volume."""
import http.cookiejar,json,os,subprocess,time,urllib.error,urllib.request,secrets
base='http://127.0.0.1:8765'
def opener():return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),urllib.request.ProxyHandler({}))
def request(c,path,data=None):
    req=urllib.request.Request(base+path,data=json.dumps(data).encode() if data is not None else None,headers={'X-Ocean-Request':'1','Content-Type':'application/json'})
    with c.open(req,timeout=20) as r:return json.loads(r.read())
def await_service():
    c=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for n in range(80):
        try:
            with c.open(base+'/',timeout=2) as r:
                if r.status==200:return
        except OSError:pass
        time.sleep(.5)
    raise RuntimeError('Compose restart did not become ready')
def denied(c,path,code):
    try:request(c,path)
    except urllib.error.HTTPError as e:assert e.code==code
    else:raise AssertionError('Unexpected authorized request')
pwd=os.environ['OCEAN_PASSWORD'];assert len(pwd)==9
a=opener();request(a,'/api/login',{'password':pwd});fid=request(a,'/api/sample/section',{})['id']
subprocess.run(['docker','compose','restart','ocean'],check=True);await_service()
assert request(a,'/api/status')['ok']
assert [f['id'] for f in request(a,'/api/files')]==[fid]
b=opener();request(b,'/api/login',{'password':pwd});assert request(b,'/api/files')==[];denied(b,'/api/file/'+fid,404)
request(b,'/api/logout',{});denied(b,'/api/status',401)
# Rotate the synthetic administrator password by recreating only this CI service.
env=os.environ.copy();env['OCEAN_PASSWORD']=secrets.token_urlsafe(8)[:9]
subprocess.run(['docker','compose','up','-d','--force-recreate','ocean'],check=True,env=env);await_service()
denied(a,'/api/status',401)
c=opener();request(c,'/api/login',{'password':env['OCEAN_PASSWORD']});assert request(c,'/api/files')==[]
request(c,'/api/logout',{})
print('PASS: nine-character synthetic configuration; Compose persistent-volume restart remembers auth and private files; browser isolation, logout and password rotation verified')
