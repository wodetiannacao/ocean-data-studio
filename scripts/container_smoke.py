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
status=json.loads(request('/api/status'));assert status['ttl_hours']==24 and status['max_file']==0 and status['max_session']==0 and status['max_files']==0
fid=json.loads(request('/api/sample/section',{}))['id']
cfg={'x':'time','y':'depth','z':'temperature','mode':'heat','time':{'enabled':True},'options':{'render_style':'both','cmap':'OceanThermal','color_range':'manual','vmin':12,'vmax':28,'isolines':True,'smooth':'gaussian','smooth_x':2,'smooth_y':10,'refine_mode':'step','step_x':.5,'step_y':3}}
data=json.loads(request(f'/api/file/{fid}/plot',cfg))
assert data['display']['shape']==[101,191] and data['display']['raw_missing']==20
pic=request(f'/api/file/{fid}/png',cfg)
assert pic[:8]==bytes.fromhex('89504e470d0a1a0a')
import struct
assert struct.unpack('>II',pic[16:24])==(6000,3360)
q={'target':'csv','variables':['time','temperature']}
assert json.loads(request(f'/api/file/{fid}/convert-preview',q))['ready']
converted=request(f'/api/file/{fid}/convert-export',q)
assert b'OceanDataStudioExchange/1' in converted[:100]
req=urllib.request.Request(base+'/api/upload',data=converted,headers={'X-Ocean-Request':'1','X-Filename':'converted.csv'},method='POST')
with opener.open(req,timeout=30) as r:reopen=json.loads(r.read())
assert not reopen.get('import_required') and any(v['name']=='temperature' and v['shape']==[26,96] for v in reopen['variables'])
assert json.loads(request('/api/file/'+reopen['id']+'/stats',{'var':'temperature'}))['valid']==2476
print('PASS: actual 600 DPI PNG 6000x3360 and structured CSV conversion/reimport with preserved dimensions and raw statistics')
stats=json.loads(request(f'/api/file/{fid}/stats',{'var':'temperature'}))
assert stats['valid']==2476 and stats['missing']==20
auto=json.loads(request(f'/api/file/{fid}/auto-smooth',{**cfg,'method':'gaussian','level':'light'}));assert auto['smooth_x']==1 and auto['smooth_y']==10
qc=json.loads(request(f'/api/file/{fid}/quality/preview',{'var':'temperature','coordinate':'time','coordinate_kind':'time','interval_unit':'h','nominal_interval':1}))
assert qc['summary']['missing']==20 and qc['nominal']['absent_slots']==0
calc={'method':'anomaly','var':'temperature','time_var':'time','baseline_start':'2025-04-01 00:00:00','baseline_end':'2025-04-01 05:00:00','min_samples':3}
deriv=json.loads(request(f'/api/file/{fid}/calculate/save',calc));assert deriv['summary']['details']['baseline_records']==6
comp={'panels':[{'id':fid,'config':cfg},{'id':deriv['id'],'config':{**cfg,'z':'temperature_anomaly'}}],'layout':{'rows':2,'cols':1,'share_time':True,'share_depth':True}}
assert json.loads(request('/api/composite/preview',comp))['layout']['xaxis2']['matches']=='x'
png=request('/api/composite/png',{**comp,'export':{'dpi':300,'width':6,'height':4}});assert struct.unpack('>II',png[16:24])==(1800,1200)
print('PASS: QC nominal slots versus missing values, independent baseline anomaly new NC, actual shared-axis composite PNG')
if os.getenv('OCEAN_TEST_LARGE')=='1':
    import tempfile,netCDF4 as nc,numpy as np
    from pathlib import Path
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/'check-large.nc'
        with nc.Dataset(p,'w') as f:
            f.createDimension('record',9_500_000);v=f.createVariable('temperature','f4',('record',))
            for i in range(0,9_500_000,500000):v[i:i+500000]=np.arange(i,i+500000,dtype='f4')
        size=p.stat().st_size;assert size>32*1024**2
        with p.open('rb') as fp:
            req=urllib.request.Request(base+'/api/upload',data=fp,headers={'X-Ocean-Request':'1','X-Filename':'check-large.nc','Content-Length':str(size)},method='POST')
            with opener.open(req,timeout=45) as r:info=json.loads(r.read())
        dest=Path(os.environ['OCEAN_STORE'])/'ocean-sessions'
        assert dest.parent==Path('/data')
        assert next(dest.rglob(info['id']+'.nc')).stat().st_size==size
        assert json.loads(request('/api/file/'+info['id']+'/stats',{'var':'temperature','ranges':{'record':[0,10]}}))['mean']==4.5
        print(f'PASS: {size} byte NC streamed to protected Docker disk volume /data; exact selected mean 4.5')
        # Populated synthetic grid uploaded through the live Docker service.
        gp=Path(d)/'synthetic-bed.nc';lon=np.linspace(-179.7,179.7,720);lat=np.linspace(89.7,-89.7,360)
        with nc.Dataset(gp,'w') as f:
            for key,arr,unit in [('lon',lon,'degrees_east'),('lat',lat,'degrees_north')]:
                f.createDimension(key,len(arr));v=f.createVariable(key,'f8',(key,));v.units=unit;v[:]=arr
            z=f.createVariable('z','f4',('lat','lon'),zlib=True,chunksizes=(60,120));z.units='m';z.long_name='synthetic elevation';z[:]=lat[:,None]+lon[None,:]
        with gp.open('rb') as fp:
            req=urllib.request.Request(base+'/api/upload',data=fp,headers={'X-Ocean-Request':'1','X-Filename':'synthetic-bed.nc','Content-Length':str(gp.stat().st_size)},method='POST')
            with opener.open(req,timeout=45) as r:gi=json.loads(r.read())
        assert gi['source']=='upload' and 'inspect_ms' in gi['timings'] and any(x['name']=='z' and x['role']=='elevation' and x['grid_candidates'] for x in gi['variables'])
        gid=gi['id'];cfg={'mode':'map','x':'lon','y':'lat','z':'z','options':{'reverse_y':False,'isolines':False}}
        gs=json.loads(request(f'/api/file/{gid}/plot',cfg))['display']['sampling']
        assert gs['regional_points']==259200 and gs['read_points']<=150000 and gs['decimated']
        region={**cfg,'coordinates':[{'variable':'lon','min':109,'max':119},{'variable':'lat','min':16,'max':22}]}
        r=json.loads(request(f'/api/file/{gid}/plot',region))['display']['sampling'];assert not r['decimated']
        assert json.loads(request(f'/api/file/{gid}/stats',{**region,'var':'z'}))['total']==r['regional_points']
        print('PASS: actual Docker geographic-grid metadata, bounded lazy global plot and original regional stats')
request('/api/logout',{})
print('PASS: Compose built container, private loopback authentication, NC enhanced plotting/PNG and raw statistics')
