"""Verify the authenticated loopback Docker Compose service, never a public host."""
import http.cookiejar,json,os,time,urllib.error,urllib.request
base='http://127.0.0.1:8765'
opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),urllib.request.ProxyHandler({}))
def request(path,data=None):
    req=urllib.request.Request(base+path,data=json.dumps(data).encode() if data is not None else None,headers={'X-Ocean-Request':'1','Content-Type':'application/json'})
    with opener.open(req,timeout=20) as r:return r.read()
for i in range(80):
    try:
        assert b'Ocean Data Studio' in request('/')
        break
    except OSError:
        if i==79:raise
        time.sleep(.5)
try:request('/api/status')
except urllib.error.HTTPError as e:assert e.code==401
else:raise AssertionError('Service lacks required authentication')
request('/api/login',{'password':os.environ['OCEAN_PASSWORD']})
fid=json.loads(request('/api/sample/section',{}))['id']
cfg={'x':'time','y':'depth','z':'temperature','mode':'heat','time':{'enabled':True},'options':{'render_style':'both','cmap':'OceanThermal','color_range':'manual','vmin':12,'vmax':28,'isolines':True,'smooth':'gaussian','smooth_x':2,'smooth_y':10,'refine_mode':'step','step_x':.5,'step_y':3}}
data=json.loads(request(f'/api/file/{fid}/plot',cfg))
assert data['display']['shape']==[101,191] and data['display']['raw_missing']==20
pic=request(f'/api/file/{fid}/png',cfg)
assert pic[:8]==bytes.fromhex('89504e470d0a1a0a')
stats=json.loads(request(f'/api/file/{fid}/stats',{'var':'temperature'}))
assert stats['valid']==2476 and stats['missing']==20
request('/api/logout',{})
print('PASS: Compose built container, private loopback authentication, NC enhanced plotting/PNG and raw statistics')
