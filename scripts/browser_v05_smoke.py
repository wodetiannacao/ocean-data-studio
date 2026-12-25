"""Real Chromium for new 0.5 workspaces and download links; no external request."""
import os,sys,tempfile,threading,time,socket,shutil,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import uvicorn
from ocean.server import create_app
from playwright.sync_api import sync_playwright
from PIL import Image

def run():
 out=Path('artifacts');out.mkdir(exist_ok=True)
 with tempfile.TemporaryDirectory() as tmp,socket.socket() as sock:
  sock.bind(('127.0.0.1',0));url=f'http://127.0.0.1:{sock.getsockname()[1]}/'
  server=uvicorn.Server(uvicorn.Config(create_app('synthetic_ocean_456',tmp),log_level='error'));t=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);t.start()
  for _ in range(160):
   if server.started:break
   time.sleep(.025)
  try:
   with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=os.getenv('CHROME_BIN') or shutil.which('chromium'),args=['--no-sandbox','--disable-dev-shm-usage'])
    p=browser.new_page(viewport={'width':1600,'height':1000},device_scale_factor=1);errs=[];external=[]
    p.on('pageerror',lambda e:errs.append(str(e)));p.on('request',lambda r:external.append(r.url) if not r.url.startswith((url,'data:','blob:','about:')) else None)
    p.goto(url);link=p.get_by_role('link',name='下载 Windows 客户端',exact=False);assert link.get_attribute('href').endswith('/releases/tag/v0.5.1')
    p.screenshot(path=str(out/'v05-登录客户端下载.png'))
    p.locator('input[type=password]').fill('synthetic_ocean_456');p.get_by_role('button',name='进入工作台').click()
    p.get_by_role('button',name='客户端下载',exact=True).click();d=p.get_by_role('dialog',name='Windows 客户端下载');d.wait_for()
    assert d.get_by_role('link',name='安装版 EXE',exact=False).get_attribute('href').endswith('OceanDataStudio-0.5.1-Windows-x64-Setup.exe')
    assert d.get_by_role('link',name='便携版 ZIP',exact=False).get_attribute('href').endswith('OceanDataStudio-0.5.1-Windows-x64-portable.zip')
    assert d.get_by_role('link',name='SHA256 校验文件').get_attribute('href').endswith('SHA256SUMS.txt')
    d.get_by_role('button',name='×').click()
    p.get_by_role('button',name='打开模拟潜标断面').click()
    p.locator('#plot .heatmaplayer image').first.wait_for(timeout=30000)
    assert p.get_by_label('平滑方法').input_value()=='none'
    p.get_by_title('一键自动平滑',exact=True).click()
    p.wait_for_function("document.querySelector('[aria-label=\"X 平滑尺度\"]')?.value==='1' && document.querySelector('[aria-label=\"Y 平滑尺度\"]')?.value==='10' && !document.querySelector('.canvasfoot .pending')")
    p.screenshot(path=str(out/'v05-一键平滑.png'))
    p.get_by_role('button',name='统计',exact=True).last.click()
    p.wait_for_function("document.querySelector('.statstrip strong')?.textContent.replaceAll(',','')==='2476'")
    p.get_by_role('button',name='绘图',exact=True).last.click();p.get_by_label('平滑方法').select_option('none');p.get_by_role('button',name='更新图形',exact=True).click();p.wait_for_function("!document.querySelector('.canvasfoot .pending')")
    p.get_by_title('加入组合',exact=True).click();d=p.get_by_role('dialog',name='组合绘图');d.wait_for()
    p.wait_for_function("document.querySelector('.combo-paper')?.data?.length>0")
    d.get_by_role('button',name='关闭',exact=True).click()
    p.get_by_label('图题',exact=True).fill('第二个温度剖面')
    p.get_by_label('色带',exact=True).select_option('OceanThermal')
    p.get_by_role('button',name='更新图形',exact=True).click();p.wait_for_function("!document.querySelector('.canvasfoot .pending')")
    p.get_by_title('加入组合',exact=True).click();d.wait_for()
    d.get_by_label('共享时间轴').check();d.get_by_label('共享深度轴').check()
    d.get_by_label('组合行数').select_option('1');d.get_by_label('组合列数').select_option('2')
    d.get_by_role('button',name='预览组合',exact=True).click()
    p.wait_for_function("document.querySelector('.combo-paper')?.layout?.xaxis2?.matches==='x'")
    p.wait_for_timeout(250);p.screenshot(path=str(out/'v05-组合绘图.png'))
    d.get_by_label('PNG DPI').fill('300');d.get_by_label('宽 (英寸)').fill('6');d.get_by_label('高 (英寸)').fill('4')
    with p.expect_download() as dl:d.get_by_role('button',name='导出组合 PNG').click()
    dl.value.save_as(str(out/'v05-composite.png'))
    with Image.open(out/'v05-composite.png') as im:assert im.size==(1800,1200) and abs(im.info['dpi'][0]-300)<.1
    d.get_by_role('button',name='关闭',exact=True).click()
    p.get_by_title('数据质检',exact=True).click();d=p.get_by_role('dialog',name='数据质检');d.wait_for()
    d.get_by_label('标称采样间隔').fill('1')
    d.get_by_role('button',name='开始质检').click();d.get_by_text('2,496',exact=True).first.wait_for();assert d.get_by_text('20',exact=True).count()>=1
    p.screenshot(path=str(out/'v05-数据质检.png'))
    with p.expect_download() as dl:d.get_by_role('button',name='报告 JSON').click()
    dl.value.save_as(str(out/'v05-quality.json'))
    qr=json.loads((out/'v05-quality.json').read_text(encoding='utf-8'));assert qr['summary']['missing']==20 and qr['nominal']['absent_slots']==0 and qr['summary']['duplicate_records']==0
    d.get_by_role('button',name='×').click()
    p.get_by_title('海洋计算',exact=True).click();d=p.get_by_role('dialog',name='海洋计算');d.wait_for()
    d.get_by_label('海洋计算方法').select_option('anomaly');d.get_by_label('基准起点').fill('2025-04-01 00:00:00');d.get_by_label('基准终点').fill('2025-04-01 05:00:00')
    d.get_by_role('button',name='预览计算').click();d.get_by_text('temperature_anomaly',exact=True).first.wait_for()
    p.screenshot(path=str(out/'v05-海洋计算.png'))
    d.get_by_role('button',name='生成派生数据').click();d.wait_for(state='hidden')
    p.wait_for_function("document.querySelector('.breadcrumb strong')?.textContent.includes('derived-anomaly.nc')")
    p.locator('#plot .heatmaplayer image').first.wait_for(timeout=30000)
    p.get_by_role('button',name='统计',exact=True).last.click();p.wait_for_function("document.querySelector('.statstrip strong')?.textContent.replaceAll(',','')==='2476'")
    # Actual narrow screen: login link and all modal widths remain usable.
    mobile=browser.new_page(viewport={'width':390,'height':844});mobile.on('pageerror',lambda e:errs.append(str(e)))
    mobile.goto(url);mobile.locator('input[type=password]').fill('synthetic_ocean_456');mobile.get_by_role('button',name='进入工作台').click()
    mobile.get_by_role('button',name='打开模拟潜标断面').click();mobile.locator('#plot .heatmaplayer image').first.wait_for()
    for title,name in [('组合绘图','组合绘图'),('数据质检','数据质检'),('海洋计算','海洋计算')]:
     mobile.get_by_title(title,exact=True).click();md=mobile.get_by_role('dialog',name=name);md.wait_for();assert mobile.evaluate('document.documentElement.scrollWidth<=window.innerWidth+1'),title
     md.locator('header button').click();md.wait_for(state='hidden')
    assert not errs,errs;assert not external,external
    print('PASS: genuine Chromium: one-click Gaussian physical scales and unchanged statistics, unauthenticated/client downloads hrefs; two independent panels/share axes, actual PNG pixels; quality report 20 missing/zero nominal absent slots; independent baseline anomaly produced new NC, plots and retains raw count; responsive mobile dialogs; no external requests.')
    browser.close()
  finally:server.should_exit=True;t.join(9)
if __name__=='__main__':run()
