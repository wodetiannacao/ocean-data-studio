"""Actual Chromium: independent grid detection, regional lazy plot, file-drop queue.
Synthetic inputs only. DOM drag events are real browser events, not physical Windows mouse tests.
"""
import os,sys,tempfile,threading,time,socket,shutil,base64,json,hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import uvicorn
from ocean.server import create_app,HERE
from playwright.sync_api import sync_playwright
from PIL import Image
from make_grid_sample import generate

def run():
 out=Path('artifacts');out.mkdir(exist_ok=True)
 with tempfile.TemporaryDirectory() as tmp,socket.socket() as sock:
  temp=Path(tmp)
  bed=temp/'synthetic_ET0PO60s_like_bed.nc'
  info=generate(bed,nx=7200,ny=3600)
  print('SYNTHETIC browser grid',info['shape'],info['bytes'],flush=True)
  prior=hashlib.sha256(bed.read_bytes()).hexdigest()
  sock.bind(('127.0.0.1',0));url=f'http://127.0.0.1:{sock.getsockname()[1]}/'
  server=uvicorn.Server(uvicorn.Config(create_app('synthetic_ocean_456',temp/'session'),log_level='error'));t=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);t.start()
  for _ in range(160):
   if server.started:break
   time.sleep(.025)
  try:
   with sync_playwright() as pw:
    b=pw.chromium.launch(executable_path=os.getenv('CHROME_BIN') or shutil.which('chromium'),args=['--no-sandbox','--disable-dev-shm-usage'])
    p=b.new_page(viewport={'width':1600,'height':1000},device_scale_factor=1);errs=[];external=[]
    p.on('pageerror',lambda e:errs.append(str(e)));p.on('request',lambda req:external.append(req.url) if not req.url.startswith((url,'blob:','data:','about:')) else None)
    p.goto(url);assert p.get_by_role('link',name='下载 Windows 客户端',exact=False).get_attribute('href').endswith('/releases/tag/v0.5.1')
    p.locator('input[type=password]').fill('synthetic_ocean_456');p.get_by_role('button',name='进入工作台').click()
    p.get_by_role('button',name='客户端下载',exact=True).click();d=p.get_by_role('dialog',name='Windows 客户端下载');d.wait_for();assert d.get_by_role('link',name='安装版 EXE',exact=False).get_attribute('href').endswith('OceanDataStudio-0.5.1-Windows-x64-Setup.exe');d.get_by_role('button',name='×').click()
    # Actual file upload, not API metadata stub. Capture user's initial auto-map.
    start=time.monotonic();p.locator('input[type=file]').set_input_files(str(bed))
    p.wait_for_function("document.querySelector('.breadcrumb strong')?.textContent.includes('synthetic_ET0PO')",timeout=90000)
    meta_seconds=time.monotonic()-start
    p.locator('#plot .heatmaplayer image').first.wait_for(timeout=90000)
    drawn_seconds=time.monotonic()-start
    assert p.get_by_label('X 变量',exact=True).input_value()=='lon'
    assert p.get_by_label('Y 变量',exact=True).input_value()=='lat'
    assert p.get_by_label('Z 变量',exact=True).input_value()=='z'
    assert p.locator('.treehead').filter(has_text='参考与元数据').count()==1
    p.get_by_text('预览降采样 · 原值不变',exact=True).wait_for()
    p.screenshot(path=str(out/'v051-全球格点自动预览.png'))
    print('PASS: actual browser metadata %.3fs, chart %.3fs, original input %s bytes'%(meta_seconds,drawn_seconds,info['bytes']),flush=True)
    # Smaller actual source region must use full grid (the source resolution is 0.05°).
    for label,v in [('经度西界','109'),('经度东界','117'),('纬度南界','4'),('纬度北界','17')]:p.get_by_label(label).fill(v)
    p.get_by_role('button',name='更新图形',exact=True).click()
    p.wait_for_function("document.querySelector('.grid-resolution')?.textContent==='原始选区格点' && !document.querySelector('.canvasfoot .pending')")
    p.screenshot(path=str(out/'v051-区域缺测保留.png'))
    p.get_by_role('button',name='统计',exact=True).last.click()
    p.wait_for_function("document.querySelector('.statstrip strong')?.textContent && Number(document.querySelector('.statstrip strong').textContent.replaceAll(',',''))>10000")
    # Independent analytic count from selected coordinate limits; NaNs not fabricated.
    import netCDF4 as nc,numpy as np
    with nc.Dataset(bed) as f:
     xi=np.flatnonzero((f['lon'][:]>=109)&(f['lon'][:]<=117));yi=np.flatnonzero((f['lat'][:]>=4)&(f['lat'][:]<=17));a=f['z'][yi,xi];expected=int(np.ma.count(a));missing=a.size-expected
    got=p.locator('.statstrip strong').all_text_contents()
    assert int(got[0].replace(',',''))==expected and int(got[1].replace(',',''))==missing,(got,expected,missing)
    p.get_by_role('button',name='绘图',exact=True).last.click()
    p.get_by_role('button',name='导出',exact=True).click()
    with p.expect_download(timeout=90000) as dl:p.get_by_role('button',name='高分辨率 PNG').click()
    dl.value.save_as(str(out/'v051-region.png'))
    with Image.open(out/'v051-region.png') as im:assert im.size==(6000,3360) and abs(im.info['dpi'][0]-600)<.1
    # Alternate regional bounds outside the artificial missing patch; show clean map.
    p.get_by_role('button',name='参数',exact=True).click()
    for label,v in [('经度西界','108'),('经度东界','118'),('纬度南界','16'),('纬度北界','22')]:p.get_by_label(label).fill(v)
    p.get_by_role('button',name='更新图形',exact=True).click();p.wait_for_function("!document.querySelector('.canvasfoot .pending')")
    p.screenshot(path=str(out/'v051-南海区域原始格点.png'))
    # A 3D geographic field defaults explicitly to its first extra-dimensional slice.
    multi=temp/'synthetic-multitime-grid.nc'
    with nc.Dataset(multi,'w') as f:
     for n,v,unit in [('lon',np.arange(10)+109,'degrees_east'),('lat',np.arange(8)+12,'degrees_north'),('time',np.arange(3),'hours since 2025-04-01 00:00:00 +00:00')]:
      f.createDimension(n,len(v));a=f.createVariable(n,'f8',(n,));a[:]=v;a.units=unit
     z=f.createVariable('temperature','f4',('time','lat','lon'));z.units='degC';z[:]=np.arange(3)[:,None,None]*100+20+np.arange(10)[None,None,:]+np.zeros((3,8,1))
    payloads=[];p.on('request',lambda r:payloads.append(r.post_data_json) if r.url.endswith('/plot') else None)
    p.locator('input[type=file]').set_input_files(str(multi));p.wait_for_function("document.querySelector('.breadcrumb strong')?.textContent==='synthetic-multitime-grid.nc'")
    p.get_by_text('额外维度切片：time [0,1)',exact=False).wait_for();p.locator('#plot .heatmaplayer image').first.wait_for()
    assert payloads[-1]['ranges']['time']==[0,1,1]
    # File drop over the central plot with the data panel hidden: two real browser Files.
    p.get_by_title('显示或隐藏数据面板').click();assert not p.locator('.leftpanel').is_visible()
    encoded=base64.b64encode((HERE/'samples'/'section.nc').read_bytes()).decode()
    p.evaluate("""payload=>{const dt=new DataTransfer();const bytes=Uint8Array.from(atob(payload),c=>c.charCodeAt(0));for(const name of ['dropped-a.nc','dropped-b.nc'])dt.items.add(new File([bytes],name,{type:'application/x-netcdf'}));window.syntheticDrop=dt;document.querySelector('#plot').dispatchEvent(new DragEvent('dragenter',{bubbles:true,cancelable:true,dataTransfer:dt}));document.querySelector('#plot').dispatchEvent(new DragEvent('dragover',{bubbles:true,cancelable:true,dataTransfer:dt}));}""",encoded)
    p.get_by_text('释放以导入文件',exact=True).wait_for();p.screenshot(path=str(out/'v051-全工作区拖拽.png'))
    p.evaluate("""()=>document.querySelector('#plot').dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:window.syntheticDrop}))""")
    p.wait_for_function("document.querySelector('.breadcrumb strong')?.textContent==='dropped-b.nc'",timeout=30000)
    p.get_by_title('显示或隐藏数据面板').click();p.locator('.dataset').filter(has_text='dropped-a.nc').wait_for();p.locator('.dataset').filter(has_text='dropped-b.nc').wait_for()
    p.locator('.import-queue-link').click();d=p.get_by_role('dialog',name='导入记录');d.wait_for();assert d.get_by_text('2 成功 · 0 失败 · 2 文件',exact=True).is_visible()
    p.screenshot(path=str(out/'v051-批量导入记录.png'));d.get_by_role('button',name='完成',exact=True).click()
    assert p.url==url
    # Browser session queued cancel: throttle only upload, no synthetic mocked backend.
    cdp=p.context.new_cdp_session(p);cdp.send('Network.enable');cdp.send('Network.emulateNetworkConditions',{'offline':False,'latency':20,'downloadThroughput':10_000_000,'uploadThroughput':32_768})
    p.evaluate("""()=>{const dt=new DataTransfer();const big=new Uint8Array(8*1024*1024);dt.items.add(new File([big],'cancelled-first.nc'));dt.items.add(new File([big],'cancelled-second.nc'));document.querySelector('#plot').dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:dt}));}""")
    p.get_by_role('button',name='取消当前传输与剩余队列',exact=True).click(timeout=20000)
    p.locator('.upload-mask').wait_for(state='hidden',timeout=30000)
    cdp.send('Network.emulateNetworkConditions',{'offline':False,'latency':0,'downloadThroughput':-1,'uploadThroughput':-1})
    p.locator('.import-queue-link').click();d=p.get_by_role('dialog',name='导入记录');d.wait_for();assert d.get_by_text('0 成功 · 0 失败 · 2 文件',exact=True).is_visible();assert d.get_by_text('已取消',exact=False).count()>=2
    d.get_by_role('button',name='完成',exact=True).click()
    assert not p.locator('.dataset').filter(has_text='cancelled-').count()
    assert hashlib.sha256(bed.read_bytes()).hexdigest()==prior
    assert not errs,errs;assert not external,external
    print('PASS: real regional stats/PNG, center-of-workspace two-file DOM drop with hidden sidebar, live throttled upload cancellation, source hash unchanged, no external requests.',flush=True)
    b.close()
  finally:server.should_exit=True;t.join(10)
if __name__=='__main__':run()
