"""Real persistent Chromium profile, same-origin service restart, file separation."""
import os,secrets,socket,tempfile,threading,time,shutil
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright
from ocean.server import create_app
from ocean.storage import StoragePolicy

def run():
    password=secrets.token_urlsafe(8)[:9];clock=[time.time()]
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)/'store';profile=Path(tmp)/'browser'
        s=socket.socket();s.bind(('127.0.0.1',0));port=s.getsockname()[1];s.close()
        url=f'http://127.0.0.1:{port}/'
        policy=StoragePolicy(min_free=0,min_percent=0)
        def start():
            app=create_app(password,root,policy=policy,clock=lambda:clock[0])
            sock=socket.socket();sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);sock.bind(('127.0.0.1',port))
            sv=uvicorn.Server(uvicorn.Config(app,log_level='error',access_log=False))
            thr=threading.Thread(target=sv.run,kwargs={'sockets':[sock]},daemon=True);thr.start()
            for _ in range(250):
                if sv.started:break
                time.sleep(.025)
            assert sv.started
            def stop():
                sv.should_exit=True;thr.join(10);sock.close();assert not thr.is_alive()
            return app,stop
        app,stop=start()
        with sync_playwright() as pw:
            def browser():
                return pw.chromium.launch_persistent_context(str(profile),executable_path=os.getenv('CHROME_BIN') or shutil.which('chromium'),args=['--no-sandbox','--disable-dev-shm-usage'],viewport={'width':1440,'height':900})
            def page(ctx):return ctx.pages[0] if ctx.pages else ctx.new_page()
            def wait_ready(p):p.get_by_role('button',name='导入数据').wait_for(timeout=20000)
            ctx=None
            try:
                ctx=browser();p=page(ctx);p.goto(url)
                p.locator('input[type=password]').fill(password);p.get_by_role('button',name='进入工作台').click();wait_ready(p)
                p.get_by_role('button',name='打开模拟潜标断面').click()
                p.locator('#plot .heatmaplayer image').first.wait_for()
                first=p.evaluate("async()=>{let r=await fetch('/api/files');return (await r.json())[0].id}")
                c=next(c for c in ctx.cookies() if c['name']=='ocean_auth')
                assert c['httpOnly'] and c['sameSite']=='Strict' and c['expires']>time.time()+360*86400
                ctx.close();ctx=None
                ctx=browser();p=page(ctx);p.goto(url);wait_ready(p)
                assert p.evaluate("async id=>{let r=await fetch('/api/files');return (await r.json()).some(f=>f.id===id)}",first)
                ctx.close();ctx=None;stop();app,stop=start()
                ctx=browser();p=page(ctx);p.goto(url);wait_ready(p)
                assert p.evaluate("async id=>{let r=await fetch('/api/files');return (await r.json()).some(f=>f.id===id)}",first)
                clock[0]+=86401;app.state.storage.clean();p.reload();wait_ready(p)
                assert p.evaluate("async()=>{let r=await fetch('/api/files');return (await r.json()).length===0}")
                assert p.evaluate("async id=>(await fetch('/api/file/'+id)).status",first)==404
                p.get_by_role('button',name='打开模拟潜标断面').click();p.locator('#plot .heatmaplayer image').first.wait_for()
                # Separate profile: same shared password must not share files.
                fid=p.evaluate("async()=>{let r=await fetch('/api/files');return (await r.json())[0].id}")
                other=pw.chromium.launch(executable_path=os.getenv('CHROME_BIN') or shutil.which('chromium'),args=['--no-sandbox','--disable-dev-shm-usage'])
                try:
                    q=other.new_page();q.goto(url);q.locator('input[type=password]').fill(password)
                    q.get_by_role('button',name='进入工作台').click();wait_ready(q)
                    assert q.evaluate("async id=>(await fetch('/api/file/'+id)).status",fid)==404
                finally:other.close()
                p.get_by_role('button',name='文件',exact=True).click();p.get_by_role('button',name='退出并清空').click()
                p.locator('input[type=password]').wait_for()
                ctx.close();ctx=None;ctx=browser();p=page(ctx);p.goto(url);p.locator('input[type=password]').wait_for()
                print('PASS: persistent Chromium profile close/reopen, actual service restart, 24h empty file workspace, separate browser isolation and logout')
            finally:
                if ctx:ctx.close()
                stop()
if __name__=='__main__':run()
