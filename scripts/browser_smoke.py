"""Run inside the isolated development environment with Playwright + Chromium."""
import json,os,sys,tempfile,threading,time,socket,shutil
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import uvicorn
from ocean.server import create_app
from playwright.sync_api import sync_playwright
def run():
    out=Path('artifacts');out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];url=f'http://127.0.0.1:{port}/'
        sv=uvicorn.Server(uvicorn.Config(create_app('ocean_demo_12345',tmp),log_level='error'))
        thread=threading.Thread(target=sv.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
        for _ in range(150):
            if sv.started:break
            time.sleep(.025)
        try:
            with sync_playwright() as pw:
                b=pw.chromium.launch(executable_path=os.getenv('CHROME_BIN') or shutil.which('chromium'),args=['--no-sandbox','--disable-dev-shm-usage'])
                p=b.new_page(viewport={'width':1366,'height':870},device_scale_factor=1)
                errors=[]; external=[];p.on('pageerror',lambda e:errors.append(str(e)))
                p.on('request',lambda r:external.append(r.url) if not r.url.startswith((url,'blob:','data:','about:')) else None)
                p.goto(url);p.locator('input[type=password]').fill('ocean_demo_12345');p.get_by_role('button',name='进入工作台').click()
                p.get_by_role('button',name='打开模拟潜标断面').click();p.locator('#plot .heatmaplayer image').first.wait_for(timeout=30000);p.screenshot(path=str(out/'workspace.png'))
                with p.expect_download() as download:p.get_by_role('button',name='导出 PNG').click()
                download.value.save_as(str(out/'sample-section.png'))
                p.get_by_role('button',name='分位与缺测校验').click();p.wait_for_function("document.querySelector('section h1').textContent.includes('audit.txt')")
                p.get_by_role('button',name='统计',exact=True).click();p.get_by_text('选区与缺测设置',exact=False).first.click();p.get_by_placeholder('例如 -9999；不默认剔除极值').fill('-9999')
                p.get_by_role('button',name='计算选区统计').click();p.locator('.metrics b').first.wait_for()
                metrics=p.locator('.metrics b').all_text_contents();assert metrics[:3]==['43','41','2'],metrics
                p.screenshot(path=str(out/'statistics.png'))
                with p.expect_download() as d:p.get_by_role('button',name='选区 Excel').click()
                d.value.save_as(str(out/'selection.xlsx'));p.get_by_role('button',name='退出并清空').click();p.locator('input[type=password]').wait_for()
                assert not errors,errors;assert not external,external
                print('PASS: real Chromium login, NC heatmap, PNG download, TXT + missing rule, percentiles, Excel download, logout; no external requests; no page errors.',metrics)
                b.close()
        finally:sv.should_exit=True;thread.join(9)
if __name__=='__main__':run()
