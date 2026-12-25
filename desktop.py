"""Private loopback service + Windows WebView2. No online bootstrapper."""
import ctypes,os,secrets,socket,sys,tempfile,threading,time
from pathlib import Path
def webview2_installed():
    import winreg
    for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
        for flag in (winreg.KEY_WOW64_32KEY,winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive,r'Software\Microsoft\EdgeUpdate\Clients',0,winreg.KEY_READ|flag) as clients:
                    for i in range(winreg.QueryInfoKey(clients)[0]):
                        try:
                            with winreg.OpenKey(clients,winreg.EnumKey(clients,i)) as sub:
                                name=winreg.QueryValueEx(sub,'name')[0];ver=winreg.QueryValueEx(sub,'pv')[0]
                                if 'webview2' in name.lower() and ver and ver!='0.0.0.0':return True
                        except OSError:continue
            except OSError:continue
    return False
def launch():
    if sys.platform!='win32':raise RuntimeError('桌面包面向 Windows x64；其他系统可使用网页服务。')
    if not webview2_installed():raise RuntimeError('未检测到 Microsoft Edge WebView2 Runtime。请用已下载的官方 x64 Evergreen 独立安装程序安装后重试；本软件不会联网代装。')
    import webview,uvicorn
    from ocean.server import create_app
    webview.settings['ALLOW_DOWNLOADS']=True
    pwd=secrets.token_urlsafe(24)
    with tempfile.TemporaryDirectory(prefix='OceanStudio-') as wd,socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        app=create_app(pwd,wd,desktop=True)
        from ocean.downloads import SaveBridge
        bridge=SaveBridge(app.state.desktop_saves,webview,app.state.storage)
        srv=uvicorn.Server(uvicorn.Config(app,log_config=None,access_log=False));t=threading.Thread(target=srv.run,kwargs={'sockets':[sock]},daemon=True);t.start()
        for _ in range(250):
            if srv.started:break
            if not t.is_alive():break
            time.sleep(.04)
        if not srv.started:raise RuntimeError('本机回环服务未启动，请检查安全软件设置。')
        try:
            bridge._window=webview.create_window('海洋数据工坊 · Ocean Data Studio',f'http://127.0.0.1:{port}/#access={pwd}',width=1240,height=820,min_size=(720,520),js_api=bridge)
            webview.start(gui='edgechromium',private_mode=True)
        finally:srv.should_exit=True;t.join(8)
def selftest(out):
    """Exercise frozen dependencies, static assets, real loopback HTTP and PNG export."""
    import urllib.request,urllib.error,http.cookiejar,json,traceback
    import uvicorn
    from ocean.server import create_app,HERE
    try:
        for asset in ['static/vendor/vue.min.js','static/vendor/plotly.min.js','maps/land-50m.json','samples/section.nc']:
            if not (HERE/asset).is_file():raise RuntimeError('Missing packaged '+asset)
        with tempfile.TemporaryDirectory() as wd,tempfile.TemporaryDirectory(prefix='OceanStudio-SyntheticSource-') as input_wd,socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];pwd=secrets.token_urlsafe(24)
            app=create_app(pwd,wd,desktop=True)
            server=uvicorn.Server(uvicorn.Config(app,access_log=False,log_config=None))
            thr=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thr.start()
            try:
                for _ in range(300):
                    if server.started:break
                    time.sleep(.04)
                browser=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),urllib.request.ProxyHandler({}))
                def request(p,data=None):
                    r=urllib.request.Request(f'http://127.0.0.1:{port}/'+p,data=json.dumps(data).encode() if data is not None else None, headers={'X-Ocean-Request':'1','Content-Type':'application/json'})
                    with browser.open(r,timeout=20) as res:return res.read()
                assert b'Ocean Data Studio' in request('');request('api/login',{'password':pwd});status=json.loads(request('api/status'));assert status['desktop'] and status['ttl_hours'] is None and status['max_file']==0;fid=json.loads(request('api/sample/section',{}))['id']
                cfg={'x':'time','y':'depth','z':'temperature','mode':'heat','time':{'enabled':True},'options':{'render_style':'both','cmap':'OceanThermal','color_range':'manual','vmin':12,'vmax':28,'contour_type':'values','contour_values':'14,18,22,26','smooth':'gaussian','smooth_x':2,'smooth_y':10,'refine_mode':'step','step_x':.5,'step_y':3}}
                plot=json.loads(request(f'api/file/{fid}/plot',cfg));meta=plot['display']
                assert meta['shape']==[101,191] and meta['raw_missing']==20
                assert meta['contours']==[14,18,22,26] and meta['color_min']==12 and meta['color_max']==28
                assert meta['step_x']==.5 and meta['step_y']==3 and meta['x_unit']=='h' and meta['y_unit']=='m'
                pic=request(f'api/file/{fid}/png',cfg);assert pic[:8]==bytes.fromhex('89504e470d0a1a0a')
                import struct
                assert struct.unpack('>II',pic[16:24])==(6000,3360)
                from types import SimpleNamespace
                from ocean.downloads import SaveBridge
                from ocean.data import opened
                stage=json.loads(request(f'api/file/{fid}/png',{**cfg,'save_mode':'desktop','export':{'dpi':600,'width':4,'height':3}}));dest=Path(wd)/'synthetic-saved.png'
                bridge=SaveBridge(app.state.desktop_saves,SimpleNamespace(SAVE_DIALOG=10));bridge._window=SimpleNamespace(create_file_dialog=lambda *a,**k:[str(dest)])
                assert bridge.save_result(stage['ticket'])['status']=='saved' and struct.unpack('>II',dest.read_bytes()[16:24])==(2400,1800)
                conv={'target':'mat','variables':['time','temperature'],'save_mode':'desktop'}
                preview=json.loads(request(f'api/file/{fid}/convert-preview',conv));assert preview['ready']
                stage=json.loads(request(f'api/file/{fid}/convert-export',conv));dest=Path(wd)/'synthetic-converted.mat'
                assert bridge.save_result(stage['ticket'])['status']=='saved'
                with opened(dest) as (vs,_):assert vs['temperature'].shape==(26,96) and 'since' in vs['time'].attrs['units']
                stats=json.loads(request(f'api/file/{fid}/stats',{'var':'temperature'}));assert stats['valid']==2476 and stats['missing']==20
                # Exercise the genuine native-bridge ticket protocol and the
                # packaged loopback server; only the OS dialog return is a
                # synthetic test double, never claim a real GUI click.
                native_bridge=SaveBridge(app.state.desktop_saves,SimpleNamespace(OPEN_DIALOG=10),app.state.storage)
                original=HERE/'samples/section.nc';original_stat=original.stat()
                native_bridge._window=SimpleNamespace(create_file_dialog=lambda *a,**k:[str(original)])
                prepared=json.loads(request('api/native-import/prepare',{}))
                chosen=native_bridge.choose_files(prepared['ticket']);assert chosen['status']=='selected'
                native=json.loads(request('api/native-import/claim',{'ticket':chosen['files'][0]['ticket']}))
                assert native['source']=='native' and native['timings']['transfer_ms']==0
                assert not list(app.state.storage.folder.rglob(native['id']+'.nc'))
                nstats=json.loads(request(f"api/file/{native['id']}/stats",{'var':'temperature'}))
                assert nstats['valid']==2476 and original.stat().st_mtime_ns==original_stat.st_mtime_ns

                sid=json.loads(request('api/sample/sheet',{}))['id']
                setup={'sheet':'外海','header_line':1,'data_start':2,'time_mode':'column','time_column':'time','time_format':'auto'}
                preview=json.loads(request(f'api/file/{sid}/import-preview',setup));assert not preview['error'] and preview['time_preview']['invalid']==0
                lookup=json.loads(request(f'api/file/{sid}/import-settings',setup));assert any(v['name']=='导入时间' for v in lookup['variables'])
                auto=json.loads(request(f'api/file/{fid}/auto-smooth',{**cfg,'method':'gaussian','level':'light'}));assert auto['smooth_x']==1 and auto['smooth_y']==10
                qc=json.loads(request(f'api/file/{fid}/quality/preview',{'var':'temperature','coordinate':'time','coordinate_kind':'time','interval_unit':'h','nominal_interval':1}))
                assert qc['summary']['missing']==20 and qc['nominal']['absent_slots']==0
                calculation={'method':'anomaly','var':'temperature','time_var':'time','baseline_start':'2025-04-01 00:00:00','baseline_end':'2025-04-01 05:00:00','min_samples':3}
                derivative=json.loads(request(f'api/file/{fid}/calculate/save',calculation))
                did=derivative['id'];assert derivative['summary']['details']['baseline_records']==6
                x={**cfg,'z':'temperature_anomaly'}
                combo={'panels':[{'id':fid,'config':cfg},{'id':did,'config':x}],'layout':{'rows':2,'cols':1,'share_time':True,'share_depth':True}}
                composite=json.loads(request('api/composite/preview',combo));assert composite['layout']['xaxis2']['matches']=='x'
                image=request('api/composite/png',{**combo,'export':{'dpi':300,'width':6,'height':4}});assert struct.unpack('>II',image[16:24])==(1800,1200)
                # Actual frozen package regional map through a trusted local file reference.
                import netCDF4 as nc,numpy as np
                gp=Path(input_wd)/'synthetic-global-grid.nc'
                lon=np.linspace(-179.7,179.7,600);lat=np.linspace(89.7,-89.7,400)
                with nc.Dataset(gp,'w') as ff:
                    for key,arr,unit in [('lon',lon,'degrees_east'),('lat',lat,'degrees_north')]:
                        ff.createDimension(key,len(arr));vv=ff.createVariable(key,'f8',(key,));vv.units=unit;vv[:]=arr
                    vv=ff.createVariable('z','f4',('lat','lon'),zlib=True,chunksizes=(80,120));vv.units='m';vv.long_name='synthetic elevation';vv[:]=lat[:,None]+lon[None,:]
                native_bridge._window=SimpleNamespace(create_file_dialog=lambda *a,**k:[str(gp)])
                prepared=json.loads(request('api/native-import/prepare',{}))
                chosen=native_bridge.choose_files(prepared['ticket']);assert chosen['status']=='selected',chosen
                grid=json.loads(request('api/native-import/claim',{'ticket':chosen['files'][0]['ticket']}))
                gid=grid['id'];assert grid['source']=='native' and any(v['name']=='z' and v['role']=='elevation' and v['grid_candidates'] for v in grid['variables'])
                geo={'mode':'map','x':'lon','y':'lat','z':'z','options':{'reverse_y':False,'isolines':False}}
                gplot=json.loads(request(f'api/file/{gid}/plot',geo))['display']['sampling']
                assert gplot['regional_points']==240000 and gplot['decimated'] and gplot['read_points']<=150000
                rq={**geo,'coordinates':[{'variable':'lon','min':109,'max':119},{'variable':'lat','min':16,'max':22}]}
                rplot=json.loads(request(f'api/file/{gid}/plot',rq))['display']['sampling'];assert not rplot['decimated']
                rr=json.loads(request(f'api/file/{gid}/stats',{**rq,'var':'z'}));assert rr['total']==rplot['regional_points']
                pnggrid=request(f'api/file/{gid}/png',{**rq,'export':{'dpi':300,'width':6,'height':4}});assert struct.unpack('>II',pnggrid[16:24])==(1800,1200)
                request('api/logout',{})
            finally:server.should_exit=True;thr.join(8)
        from ocean import __version__
        out.write_text('PASS: v'+__version__+' runtime, storage, frontend, NC, enhanced contour/color/smoothing/independent physical refinement, 600 DPI PNG, native save and open callbacks (synthetic system dialog return), no-copy local reference, actual lazy geographic grid and raw regional statistics, conversion roundtrip, auto smoothing + quality + independent anomaly + shared-axis composite PNG, unmodified raw statistics and Excel import preview/derived-time settings',encoding='utf8')
    except Exception:
        out.write_text(traceback.format_exc(),encoding='utf8');raise
if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--self-test':
        selftest(Path(sys.argv[2]));sys.exit(0)
    try:launch()
    except Exception as e:
        if sys.platform=='win32':ctypes.windll.user32.MessageBoxW(None,str(e),'海洋数据工坊',16)
        else:raise
