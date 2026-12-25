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
                from PIL import Image
                with Image.open(out/'v3-original-section.png') as png:
                    assert png.size==(6000,3360) and abs(png.info['dpi'][0]-600)<.1
                p.get_by_role('button',name='导出',exact=True).click()
                assert p.get_by_label('PNG DPI').input_value()=='600'
                p.screenshot(path=str(out/'v04-PNG导出.png'))
                p.get_by_label('PNG DPI').fill('300')
                p.get_by_label('图幅宽度').fill('4')
                p.get_by_label('图幅高度').fill('3')
                with p.expect_download() as d:p.get_by_role('button',name='高分辨率 PNG').click()
                d.value.save_as(str(out/'v04-custom.png'))
                with Image.open(out/'v04-custom.png') as png:
                    assert png.size==(1200,900) and abs(png.info['dpi'][0]-300)<.1
                p.get_by_label('PNG DPI').fill('600')
                p.get_by_label('图幅宽度').fill('10')
                p.get_by_label('图幅高度').fill('5.6')
                p.get_by_title('格式转换').click()
                dialog=p.get_by_role('dialog',name='数据格式转换');dialog.wait_for()
                dialog.get_by_role('button',name='清空',exact=True).click()
                for n in ('time','depth','temperature'):dialog.locator('input[type=checkbox][value='+n+']').check()
                dialog.get_by_label('目标格式').select_option('xlsx')
                dialog.get_by_role('button',name='预览转换').click()
                dialog.locator('.import-summary strong').first.wait_for()
                p.wait_for_function("document.querySelector('.conversion-dialog .import-summary>div:last-child strong')?.textContent==='XLSX'")
                p.screenshot(path=str(out/'v04-格式转换预览.png'))
                with p.expect_download() as d:dialog.get_by_role('button',name='转换并保存').click()
                converted=out/'v04-browser-converted.xlsx';d.value.save_as(str(converted));dialog.wait_for(state='hidden')
                from ocean.data import opened
                with opened(converted) as (vv,_):
                    assert set(vv)=={'time','depth','temperature'} and vv['temperature'].shape==(26,96) and 'since' in vv['time'].attrs['units']
                p.locator('input[type=file]').set_input_files(str(converted))
                p.wait_for_function("document.querySelector('.breadcrumb strong')?.textContent.includes('v04-browser-converted.xlsx')")
                assert not p.get_by_role('dialog',name='表格导入预览').is_visible()
                p.get_by_role('button',name='统计',exact=True).last.click()
                p.wait_for_function("document.querySelector('.statstrip strong')?.textContent.replaceAll(',','')==='2476'")
                p.locator('.samplegroup button.sample').filter(has_text='潜标时间–深度').click()
                p.get_by_role('button',name='绘图',exact=True).last.click()
                p.locator('#plot .heatmaplayer image').first.wait_for()
                p.get_by_role('button',name='参数',exact=True).click()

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
                # Actual user-facing import wizard: non-UTF8 TXT with title and units.
                rows=['南海模拟观测数据','演示说明｜非现场资料','年;月;日;时;温度;盐度','Y;M;D;h;°C;PSU']
                rows += [f'2025;4;{20+i//4};{(i%4)*6};{24+i*.13:.2f};{33.5+i*.04:.2f}' for i in range(12)]
                # GB18030 payload via the real browser File/XHR input, not a mock API.
                p.locator('input[type=file]').set_input_files({'name':'模拟潜标观测.txt','mimeType':'text/plain','buffer':('\n'.join(rows)+'\n').encode('gb18030')})
                wizard=p.get_by_role('dialog',name='表格导入预览')
                wizard.wait_for()
                # Automatic delimiter/encoding and manually skipping the units row.
                assert wizard.get_by_label('字符编码').input_value()=='gb18030'
                assert wizard.get_by_label('分隔符').input_value()=='semicolon'
                wizard.get_by_label('表头所在行').fill('3')
                wizard.get_by_label('数据起始行').fill('5')
                wizard.get_by_role('button',name='刷新预览').click()
                wizard.locator('.import-table tbody tr').first.wait_for()
                p.wait_for_function("document.querySelector('.import-summary>div:nth-child(3) strong').textContent==='5'")
                wizard.get_by_label('时间来源').select_option('components')
                for label,col in [('年','年'),('月','月'),('日','日'),('时','时')]:
                    wizard.get_by_label('时间'+label+'列').select_option(col)
                wizard.get_by_role('button',name='刷新预览').click()
                wizard.get_by_text('派生时间',exact=True).wait_for()
                p.locator('.toast').wait_for(state='hidden',timeout=6000)
                p.locator('.import-config').evaluate('(e)=>e.scrollTop=0');p.screenshot(path=str(out/'v03-TXT导入预览.png'))
                wizard.get_by_role('button',name='原始行').click()
                wizard.get_by_text('南海模拟观测数据',exact=True).wait_for()
                p.screenshot(path=str(out/'v03-TXT原始行.png'))
                wizard.get_by_role('button',name='应用并打开数据').click()
                wizard.wait_for(state='hidden')
                p.wait_for_function("document.querySelector('.breadcrumb strong').textContent.includes('模拟潜标观测.txt')")
                p.get_by_role('button',name='统计',exact=True).last.click()
                p.wait_for_function("document.querySelector('.statstrip strong')?.textContent==='12'")
                # Excel merged-title/preamble and explicit serial-time settings.
                from openpyxl import Workbook
                wb=Workbook();ws=wb.active;ws.title='模拟观测';ws.merge_cells('A1:D1');ws['A1']='航次演示（合成数据）'
                ws.merge_cells('A2:B2');ws['A2']='时间与位置';ws.merge_cells('C2:D2');ws['C2']='观测要素'
                ws.append(['日期序号','深度','温度','盐度']);ws.append(['天','m','°C','PSU'])
                for i in range(10):ws.append([45767+i/4,15+i*2,22.5+i*.15,33.9+i*.02])
                other=wb.create_sheet('备用观测');other.append(['time','temp']);other.append(['2025-04-20',21.3])
                xl=Path(tmp)/'complex.xlsx';wb.save(xl)
                p.locator('input[type=file]').set_input_files({'name':'模拟航次观测.xlsx','mimeType':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet','buffer':xl.read_bytes()})
                wizard.wait_for();wizard.get_by_label('表头所在行').fill('3');wizard.get_by_label('数据起始行').fill('5')
                wizard.get_by_role('button',name='刷新预览').click()
                p.wait_for_function("document.querySelector('.import-summary>div:nth-child(3) strong').textContent==='5'")
                wizard.get_by_label('时间来源').select_option('column')
                wizard.get_by_label('原始时间列').select_option('日期序号')
                wizard.get_by_label('导入时间格式').select_option('excel1900')
                wizard.get_by_role('button',name='刷新预览').click()
                wizard.get_by_text('派生时间',exact=True).wait_for()
                p.locator('.toast').wait_for(state='hidden',timeout=6000);p.locator('.import-config').evaluate('(e)=>e.scrollTop=0');p.screenshot(path=str(out/'v03-Excel导入预览.png'))
                wizard.get_by_role('button',name='应用并打开数据').click();wizard.wait_for(state='hidden')
                p.get_by_role('button',name='统计',exact=True).last.click()
                p.wait_for_function("document.querySelector('.statstrip strong')?.textContent==='10'")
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
                mob.locator('input[type=file]').set_input_files({'name':'mobile.csv','mimeType':'text/csv','buffer':b'time,temp\n2025-04-01,23\n2025-04-02,24\n'})
                mobile_wizard=mob.get_by_role('dialog',name='表格导入预览');mobile_wizard.wait_for()
                assert mob.evaluate('document.documentElement.scrollWidth<=window.innerWidth+1')
                mobile_wizard.get_by_role('button',name='取消',exact=True).click();mobile_wizard.wait_for(state='hidden')

                mob.get_by_title('格式转换').click()
                cd=mob.get_by_role('dialog',name='数据格式转换');cd.wait_for();assert mob.evaluate('document.documentElement.scrollWidth<=window.innerWidth+1');cd.get_by_role('button',name='取消',exact=True).click();cd.wait_for(state='hidden')
                assert not errors,errors;assert not external,external
                print('PASS: real Chromium 600 DPI and configurable actual PNG pixels, Excel conversion/reimport preserving dimensions and statistics, desktop and 390px mobile: login, section + isolines, configurable field render, independent smoothing, X/Y maximum physical intervals and refinement, applied settings PNG, unchanged original stats, left panel toggle, slice controls, actual stats, variable preview, time conversion, audited missing/filter, Excel, logout. Enclosed missing-hole white pixel checked; real GB18030 TXT and XLSX import wizard, headers, time components and serial dates checked. No external requests. Canvas:',fig_dims,'Metrics:',metrics)
                b.close()
        finally:sv.should_exit=True;thread.join(9)
if __name__=='__main__':run()
