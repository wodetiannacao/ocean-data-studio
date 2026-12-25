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
                p=b.new_page(viewport={'width':1600,'height':1000},device_scale_factor=1)
                errors=[];external=[];p.on('pageerror',lambda e:errors.append(str(e)))
                p.on('request',lambda r:external.append(r.url) if not r.url.startswith((url,'blob:','data:','about:')) else None)
                p.goto(url);p.locator('input[type=password]').fill('ocean_demo_12345');p.get_by_role('button',name='进入工作台').click()
                p.get_by_role('button',name='打开模拟潜标断面').click()
                p.locator('#plot .heatmaplayer image').first.wait_for(timeout=30000);p.locator('#plot .scatterlayer path.js-line').first.wait_for()
                p.wait_for_timeout(350);p.screenshot(path=str(out/'v3-01-观测画布.png'))
                fig_dims=p.locator('#plot').bounding_box();assert fig_dims['width']>850 and fig_dims['height']>450,fig_dims
                with p.expect_download() as download:p.get_by_role('button',name='导出 PNG',exact=True).click()
                download.value.save_as(str(out/'v3-original-section.png'))
                # Real UI test of enhanced drawing options. Original statistical sample
                # count remains exactly the same after smoothing and refinement.
                p.get_by_label('填色方式',exact=True).select_option('both')
                p.get_by_label('色带',exact=True).select_option('OceanThermal')
                p.get_by_label('色标范围',exact=True).select_option('manual')
                p.get_by_label('色标下限',exact=True).fill('12')
                p.get_by_label('色标上限',exact=True).fill('28')
                p.get_by_label('平滑方法',exact=True).select_option('gaussian')
                p.get_by_label('X 平滑尺度',exact=True).fill('2')
                p.get_by_label('Y 平滑尺度',exact=True).fill('10')
                p.get_by_label('线性加密',exact=True).select_option('3')
                p.locator('summary',has_text='等值线').click()
                p.get_by_label('等值线设置方式',exact=True).select_option('values')
                p.get_by_label('等值线值',exact=True).fill('14, 18, 22, 26')
                p.get_by_role('button',name='更新图形',exact=True).click()
                p.wait_for_function("document.querySelector('#plot').data.some(t=>t.fill==='toself')")
                p.wait_for_function("document.querySelector('.processing-note')?.textContent.includes('线性加密 ×3')")
                p.locator('.toast').wait_for(state='hidden',timeout=6000)
                p.wait_for_timeout(350)
                # Make screenshot of main effect, color controls and inspector.
                p.locator('.insbody').evaluate('(e)=>e.scrollTop=350')
                p.screenshot(path=str(out/'v3-02-自定义色标与连续填色.png'))
                # Show smoothing controls in the same real interface.
                p.locator('.insbody').evaluate('(e)=>e.scrollTop=e.scrollHeight')
                p.screenshot(path=str(out/'v3-03-独立平滑与线性加密.png'))
                # Export must use applied parameters, not newly edited un-applied controls.
                payloads=[]
                p.on('request',lambda r:payloads.append(r.post_data_json) if r.url.endswith('/png') else None)
                p.get_by_label('色标上限',exact=True).fill('35')
                with p.expect_download() as d:p.get_by_role('button',name='导出 PNG',exact=True).click()
                d.value.save_as(str(out/'v3-enhanced-section.png'))
                assert payloads[-1]['options']['vmax']==28 and payloads[-1]['options']['interpolate']==3,payloads
                p.get_by_label('色标上限',exact=True).fill('28')
                p.get_by_role('button',name='统计',exact=True).last.click()
                p.wait_for_function("document.querySelector('.statstrip strong')?.textContent.replaceAll(',','')==='2476'")
                assert p.locator('.statstrip strong').all_text_contents()[1]=='20'
                p.get_by_role('button',name='绘图',exact=True).last.click()
                p.wait_for_function("document.querySelector('#plot').data.some(t=>t.fill==='toself')")
                # Independent physical spacing, not just a common multiplier.
                p.get_by_label('加密方式',exact=True).select_option('step')
                p.get_by_label('X 加密目标间距',exact=True).fill('0.5')
                p.get_by_label('Y 加密目标间距',exact=True).fill('3')
                p.get_by_role('button',name='更新图形',exact=True).click()
                p.wait_for_function("document.querySelector('.processing-note')?.textContent.includes('X ≤ 0.5 h / Y ≤ 3 m')")
                p.locator('.toast').wait_for(state='hidden',timeout=6000)
                p.locator('.insbody').evaluate('(e)=>e.scrollTop=e.scrollHeight')
                p.screenshot(path=str(out/'v3-05-独立时间深度间距.png'))
                # Revert step mode before continuing baseline smoke checks.
                p.get_by_label('加密方式',exact=True).select_option('factor')
                p.get_by_role('button',name='更新图形',exact=True).click()
                p.wait_for_function("document.querySelector('.processing-note')?.textContent.includes('线性加密 ×3')")
                p.get_by_title('显示或隐藏数据面板').click();assert not p.locator('.leftpanel').is_visible()
                p.get_by_title('显示或隐藏数据面板').click();assert p.locator('.leftpanel').is_visible()
                p.get_by_role('button',name='选区',exact=True).click();p.locator('.ranges input').first.wait_for()
                p.get_by_role('button',name='参数',exact=True).click()
                p.get_by_role('button',name='统计',exact=True).last.click()
                p.locator('.statstrip strong').first.wait_for();p.locator('.toast').wait_for(state='hidden',timeout=6000);p.screenshot(path=str(out/'v3-04-原始统计.png'))
                p.get_by_role('button',name='数据表',exact=True).last.click();p.locator('.values span').first.wait_for()
                p.get_by_role('button',name='时间',exact=True).last.click();p.locator('pre').first.wait_for()
                p.get_by_role('button',name='分位与缺测校验').click();p.wait_for_function("document.querySelector('.breadcrumb strong').textContent.includes('audit.txt')")
                p.get_by_role('button',name='统计',exact=True).last.click();p.get_by_placeholder('例如 -9999；不默认剔除极值').fill('-9999')
                p.get_by_role('button',name='计算选区统计').last.click();p.wait_for_function("document.querySelector('.statstrip strong').textContent==='41'")
                metrics=p.locator('.statstrip strong').all_text_contents();assert metrics[:2]==['41','2'],metrics
                p.get_by_role('button',name='导出',exact=True).click()
                with p.expect_download() as d:p.get_by_role('button',name='选区 Excel').click()
                d.value.save_as(str(out/'v3-selection.xlsx'))
                # An entirely enclosed missing patch must remain paper-white even
                # when it is wholly inside one filled color band.
                import numpy as np, netCDF4 as nc
                from PIL import Image
                from io import BytesIO
                hole=Path(tmp)/'hole.nc'
                with nc.Dataset(hole,'w') as f:
                    for k in ('x','y'):
                        f.createDimension(k,7);v=f.createVariable(k,'f8',(k,));v[:]=np.arange(7)
                    v=f.createVariable('value','f8',('y','x'),fill_value=-9999)
                    a=np.full((7,7),3.0);a[3,3]=np.nan;v[:]=np.ma.masked_invalid(a)
                # Use the same live, authenticated application API.
                h=p.evaluate("""async raw=>{const r=await fetch('/api/upload',{method:'POST',headers:{'X-Ocean-Request':'1','X-Filename':'hole.nc'},body:new Uint8Array(raw)});return await r.json()}""",list(hole.read_bytes()))
                cfg={'mode':'heat','x':'x','y':'y','z':'value','options':{'render_style':'filled','cmap':'Custom','custom_colors':'#225577,#77aacc','discrete':True,'color_levels':'0,4,8','grid':False}}
                result=p.evaluate("""async ([id,c])=>{let r=await fetch('/api/file/'+id+'/plot',{method:'POST',headers:{'X-Ocean-Request':'1','Content-Type':'application/json'},body:JSON.stringify(c)});return await r.json()}""",[h['id'],cfg])
                p.evaluate("""async fig=>{const el=document.createElement('div');el.id='hole-plot';el.style.cssText='position:fixed;top:0;left:0;width:700px;height:620px;background:white;z-index:999';document.body.appendChild(el);await Plotly.newPlot('hole-plot',fig.data,{...fig.layout,margin:{l:65,r:70,t:25,b:50}},{displayModeBar:false});}""",result)
                box=p.evaluate("""()=>{const e=document.querySelector('#hole-plot'),f=e._fullLayout,b=e.getBoundingClientRect();return [b.x+f.xaxis._offset+f.xaxis.l2p(3),b.y+f.yaxis._offset+f.yaxis.l2p(3)]}""")
                im=Image.open(BytesIO(p.screenshot())).convert('RGB');rgb=im.getpixel((round(box[0]),round(box[1])))
                assert min(rgb)>245,('hole was filled in browser',rgb)
                p.evaluate("Plotly.purge('hole-plot');document.querySelector('#hole-plot').remove()")
                p.get_by_role('button',name='文件',exact=True).click();p.get_by_role('button',name='退出并清空').click();p.locator('input[type=password]').wait_for()
                # With narrow initial viewport, both panels start collapsed; they remain usable via toolbar.
                mob=b.new_page(viewport={'width':390,'height':844},device_scale_factor=1);mob.on('pageerror',lambda e:errors.append(str(e)))
                mob.goto(url);mob.locator('input[type=password]').fill('ocean_demo_12345');mob.get_by_role('button',name='进入工作台').click();mob.get_by_role('button',name='打开模拟潜标断面').click();mob.locator('#plot .heatmaplayer image').first.wait_for()
                mob.get_by_title('显示或隐藏属性面板').click();assert mob.locator('.rightpanel').is_visible();mob.get_by_title('收起属性面板').click()
                assert mob.evaluate('document.documentElement.scrollWidth<=window.innerWidth+1')
                assert not errors,errors;assert not external,external
                print('PASS: real Chromium desktop and 390px mobile: login, section + isolines, configurable field render, independent smoothing, X/Y maximum physical intervals and refinement, applied settings PNG, unchanged original stats, left panel toggle, slice controls, actual stats, variable preview, time conversion, audited missing/filter, Excel, logout. Enclosed missing-hole white pixel checked. No external requests. Canvas:',fig_dims,'Metrics:',metrics)
                b.close()
        finally:sv.should_exit=True;thread.join(9)
if __name__=='__main__':run()
