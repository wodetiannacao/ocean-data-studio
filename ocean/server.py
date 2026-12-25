"""Single-worker authenticated API. Stream uploads into private disk storage."""
from __future__ import annotations
import zipfile
import asyncio,hmac,io,json,os,re,shutil,tempfile,time,csv
from contextlib import asynccontextmanager,contextmanager,ExitStack
from pathlib import Path
from urllib.parse import urlsplit,unquote
from fastapi import FastAPI,Request,Response,HTTPException
from fastapi.responses import JSONResponse,FileResponse
from starlette.background import BackgroundTask
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
import numpy as np,pandas as pd
from .data import opened,Problem,numeric,summarize
from .timeaxis import convert
from .figures import model,png,js
from .selection import resolve_bounds
from .storage import Store,StoragePolicy
from .auth import WebAuth,AUTH_TTL,COOKIE
from .exchange import read_metadata,plan as conversion_plan,convert_file
from .downloads import DesktopSaves
from .tableio import is_table,preview_table
HERE=Path(__file__).resolve().parent
ALLOWED={'.nc','.nc4','.cdf','.mat','.csv','.txt','.tsv','.xls','.xlsx'}
def _safe_xl(s):
    if isinstance(s,str) and s.lstrip().startswith(('=','+','-','@','\t','\r')):return "'"+s
    return s

def create_app(password=None,root=None,*,desktop=False,policy=None,clock=time.time,disk_usage=shutil.disk_usage):
    password=password or os.getenv('OCEAN_PASSWORD','')
    folder=Path(root or os.getenv('OCEAN_STORE',tempfile.gettempdir()))/'ocean-sessions'
    policy=policy or StoragePolicy.from_env(desktop)
    store=Store(folder,policy,clock,disk_usage)
    saves=DesktopSaves() if policy.desktop else None
    tries={};limits=asyncio.Semaphore(3);auth=None
    minimum=12 if policy.desktop else 9
    secure=os.getenv('OCEAN_HTTPS','0')=='1'
    def cookie(resp,token):
        resp.set_cookie(COOKIE,token,max_age=AUTH_TTL,httponly=True,samesite='strict',secure=secure,path='/')
    def clear_cookie(resp,name):resp.delete_cookie(name,path='/',secure=secure,httponly=True,samesite='strict')
    def sweep():
        with store.lock:
            store.clean()
            if auth:auth.clean()
            if saves:saves.clean()
    @asynccontextmanager
    async def life(_):
        nonlocal auth
        if len(password)<minimum:raise RuntimeError(f'请先设置不少于 {minimum} 字符的 OCEAN_PASSWORD；不会无认证启动服务。')
        if not policy.desktop:auth=WebAuth(store.folder,password,clock)
        sweep()
        async def loop():
            while True:await asyncio.sleep(60);await run_in_threadpool(sweep)
        t=asyncio.create_task(loop())
        try:yield
        finally:
            t.cancel()
            try:await t
            except asyncio.CancelledError:pass
            store.shutdown_desktop()
    app=FastAPI(title='Ocean Data Studio',docs_url=None,redoc_url=None,openapi_url=None,lifespan=life)
    app.state.storage=store
    app.state.desktop_saves=saves
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=os.getenv('OCEAN_HOSTS','localhost,127.0.0.1,testserver').split(','))
    @app.middleware('http')
    async def protect(req,call):
        if req.method not in ('GET','HEAD','OPTIONS'):
            org=req.headers.get('origin')
            if org and urlsplit(org).netloc.lower()!=req.headers.get('host','').lower():return JSONResponse({'detail':'不接受跨站请求'},status_code=403)
            if req.headers.get('x-ocean-request')!='1':return JSONResponse({'detail':'请求缺少本地应用标识'},status_code=403)
        resp=await call(req);resp.headers['X-Content-Type-Options']='nosniff';resp.headers['Referrer-Policy']='no-referrer';resp.headers['X-Frame-Options']='DENY'
        if req.url.path.startswith('/api/'):
            resp.headers['Cache-Control']='no-store'
            token=getattr(req.state,'renew_auth',None)
            if token and not getattr(req.state,'logout_auth',False):cookie(resp,token)
        return resp
    @app.exception_handler(Problem)
    async def error(_,e):return JSONResponse({'detail':str(e)[:500]},status_code=422)
    @contextmanager
    def lease(r):
        if policy.desktop:
            with store.lease(r.cookies.get('ocean_session','')) as s:yield s
            return
        raw=r.cookies.get(COOKIE,'')
        with ExitStack() as stack:
            with store.lock:
                record=auth.authorize(raw)
                if not record:raise HTTPException(401,'请先登录；记住登录已失效')
                r.state.renew_auth=raw
                s=store.web_workspace(record.key,record.folder_id)
                s=stack.enter_context(store.lease(s.key))
                if s.folder.name!=record.folder_id:auth.bind(record,s.folder.name)
            yield s
    async def obj(r):
        bb=bytearray()
        async for chunk in r.stream():
            if len(bb)+len(chunk)>65536:raise HTTPException(413,'请求参数超出大小限制')
            bb.extend(chunk)
        try:o=json.loads(bb)
        except (ValueError,UnicodeError):raise Problem('JSON 无效')
        if not isinstance(o,dict):raise Problem('请求格式无效')
        return o
    @app.post('/api/login')
    async def login(r:Request):
        key=r.client.host if r.client else 'local';p=(await obj(r)).get('password','');now=time.time()
        with store.lock:
            # Rate-limit failed attempts, including concurrent guesses.
            for ip,v in list(tries.items()):
                if not v or v[-1]<now-300:tries.pop(ip,None)
            if key not in tries and len(tries)>=4096:raise HTTPException(429,'登录请求过多，请稍后再试')
            attempts=[t for t in tries.get(key,[]) if t>now-300];tries[key]=attempts
            if len(attempts)>=10:raise HTTPException(429,'稍后再试')
            if not isinstance(p,str) or not hmac.compare_digest(p.encode(),password.encode()) or len(password)<minimum:
                attempts.append(now)
                raise HTTPException(401,'访问口令不正确')
            tries.pop(key,None)
            resp=JSONResponse({'ok':True,**store.settings()})
            if policy.desktop:
                s=store.new();resp.set_cookie('ocean_session',s.key,httponly=True,samesite='strict',secure=secure)
            else:
                old=auth.revoke(r.cookies.get(COOKIE,''))
                if old:store.revoke_web_workspace(old.key,old.folder_id)
                cookie(resp,auth.issue())
                clear_cookie(resp,'ocean_session')
        return resp
    @app.get('/api/status')
    def status(r:Request):
        with lease(r):return {'ok':True,**store.settings()}
    @app.post('/api/logout')
    def logout(r:Request):
        resp=JSONResponse({'ok':True})
        if policy.desktop:
            with lease(r) as s:store.logout(s)
            clear_cookie(resp,'ocean_session')
        else:
            r.state.logout_auth=True
            with store.lock:
                record=auth.revoke(r.cookies.get(COOKIE,''))
                if record:store.revoke_web_workspace(record.key,record.folder_id)
            clear_cookie(resp,COOKIE);clear_cookie(resp,'ocean_session')
        return resp
    def safe_name(name):
        name=Path(str(name).replace('\\','/')).name
        if not name or '\x00' in name or len(name)>255:raise Problem('无效文件名')
        ext=Path(name).suffix.lower()
        if ext not in ALLOWED:raise Problem('文件扩展名不支持')
        return name,ext
    def resolve(f,fid):
        if not re.fullmatch('[a-f0-9]{24}',fid):raise HTTPException(404)
        if not (f/(fid+'.name')).is_file():raise HTTPException(404,'当前会话没有这个数据集')
        p=next((p for p in f.glob(fid+'.*') if p.suffix in ALLOWED and p.is_file() and not p.is_symlink()),None)
        if p is None:raise HTTPException(404,'当前会话文件已不可用')
        return p
    def read_settings(p):
        side=p.with_suffix('.json')
        if not side.exists():return {}
        return json.loads(side.read_text(encoding='utf8'))
    def atomic_write(path,content):
        tmp=path.with_name(path.name+'.part')
        try:
            with os.fdopen(os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w',encoding='utf8') as f:f.write(content)
            os.replace(tmp,path)
        finally:tmp.unlink(missing_ok=True)
    def inspect(p,sheet=None,options=None):
        try:
            with opened(p,sheet,options) as (vs,ss):return {'variables':[v.meta() for v in vs.values()],'sheets':ss}
        except Problem:raise
        except Exception as e:raise Problem('无法读取文件（请检查格式、表头或文件是否完整）：'+type(e).__name__) from e
    def table_info(p,opts):
        try:return preview_table(p,opts)
        except (Problem,ValueError,TypeError,OSError) as e:
            message=str(e)[:400] if isinstance(e,Problem) else '读取预览失败，请检查格式或参数（'+type(e).__name__+'）'
            return {'kind':'excel' if p.suffix in ('.xls','.xlsx') else 'text','settings':opts,'sheets':[],'headers':[],'rows':[],'raw':[],'warnings':[],'error':message,'time_preview':None}
    def inspect_uploaded(p,options=None):
        opts=options or {}
        if not is_table(p):return inspect(p)
        try:exchange=read_metadata(p)
        except Problem:raise
        except (ValueError,TypeError,OSError,zipfile.BadZipFile):exchange=None
        if exchange is not None:return inspect(p)
        tab=table_info(p,opts)
        try:
            if tab['error']:raise Problem(tab['error'])
            info=inspect(p,options=tab['settings'])
            return {**info,'table_import':tab,'import_required':False}
        except Problem as e:
            # The file remains private and selectable for manual encoding/header repair.
            tab['error']=str(e)[:400]
            return {'variables':[],'sheets':tab.get('sheets',[]),'table_import':tab,'import_required':True}
    def finalize(ticket,name):
        store.received(ticket)
        if ticket.part.stat().st_size!=ticket.written:raise OSError('Incomplete disk write')
        os.replace(ticket.part,ticket.final)
        info=inspect_uploaded(ticket.final)
        with store.lock:
            if info.get('table_import') and not info.get('import_required'):
                atomic_write(ticket.final.with_suffix('.json'),json.dumps(info['table_import']['settings'],ensure_ascii=False))
            atomic_write(ticket.folder/(ticket.fid+'.name'),name)
            store.finish(ticket)
        return {'id':ticket.fid,'name':name,'bytes':ticket.written,**info}
    async def save_stream(s,name,suffix,expected,stream,check_disconnect=None):
        ticket=store.begin(s.folder,suffix,expected)
        success=False
        try:
            start=time.monotonic()
            with os.fdopen(os.open(ticket.part,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as fp:
                it=stream.__aiter__()
                while True:
                    remain=policy.total_timeout-(time.monotonic()-start)
                    if remain<=0:raise HTTPException(408,'上传超过允许时间；未保留残片')
                    try:chunk=await asyncio.wait_for(anext(it),timeout=min(policy.idle_timeout,remain))
                    except StopAsyncIteration:break
                    except asyncio.TimeoutError:raise HTTPException(408,'上传等待超时；未保留残片')
                    for i in range(0,len(chunk),1024**2):
                        piece=chunk[i:i+1024**2];store.before_write(ticket,len(piece))
                        written=await run_in_threadpool(fp.write,piece)
                        if written!=len(piece):raise OSError('Incomplete disk write')
                        store.recorded(ticket,len(piece))
                await run_in_threadpool(fp.flush)
            if check_disconnect and await check_disconnect():raise HTTPException(400,'上传中断，已清理临时文件')
            ret=await run_in_threadpool(finalize,ticket,name)
            if check_disconnect and await check_disconnect():raise HTTPException(400,'上传中断，已清理临时文件')
            success=True;return ret
        except ClientDisconnect:raise HTTPException(400,'上传中断，已清理临时文件')
        except OSError as e:raise HTTPException(507,'写入存储失败；已清理临时文件') from e
        finally:
            if not success:store.abort(ticket)
    @app.get('/api/files')
    def files(r:Request):
        with lease(r) as s:
            return [{'id':p.stem,'name':p.read_text(encoding='utf8'),'bytes':resolve(s.folder,p.stem).stat().st_size} for p in sorted(s.folder.glob('*.name'))]
    @app.post('/api/upload')
    async def upload(r:Request):
        with lease(r) as s:
            name,ext=safe_name(unquote(r.headers.get('x-filename','')))
            try:expected=int(r.headers['content-length']) if 'content-length' in r.headers else None
            except ValueError:raise HTTPException(400,'无效文件长度')
            async with limits:return await save_stream(s,name,ext,expected,r.stream(),r.is_disconnected)
    @app.post('/api/sample/{sample}')
    async def sample(sample:str,r:Request):
        with lease(r) as s:
            candidates={'section':'section.nc','track':'track.csv','profile':'profile.mat','sheet':'stations.xlsx','quality':'audit.txt'}
            name=candidates.get(sample)
            if not name:raise HTTPException(404)
            p=HERE/'samples'/name
            async def stream():
                with open(p,'rb') as f:
                    while True:
                        a=await run_in_threadpool(f.read,1024**2)
                        if not a:break
                        yield a
            async with limits:return await save_stream(s,name,p.suffix,p.stat().st_size,stream())
    @app.delete('/api/file/{fid}')
    def delete(fid:str,r:Request):
        with lease(r) as s,store.lock:
            if s.active>1:raise HTTPException(409,'当前会话仍有任务正在处理，稍后再移除此文件')
            p=resolve(s.folder,fid);p.unlink();(s.folder/(fid+'.name')).unlink();p.with_suffix('.json').unlink(missing_ok=True);return {'ok':True}
    @app.get('/api/file/{fid}')
    async def read(fid:str,r:Request,sheet:str|None=None):
        with lease(r) as s:
            p=resolve(s.folder,fid);opts=read_settings(p)
            if sheet:opts={**opts,'sheet':sheet}
            async with limits:return await run_in_threadpool(inspect_uploaded,p,opts)
    @app.post('/api/file/{fid}/import-preview')
    async def import_preview(fid:str,r:Request):
        with lease(r) as s:
            p=resolve(s.folder,fid)
            if not is_table(p) or read_metadata(p) is not None:raise Problem('此功能适用于普通 TXT、CSV、TSV、Excel 表格')
            opts=await obj(r)
            async with limits:return await run_in_threadpool(table_info,p,opts)
    @app.post('/api/file/{fid}/import-settings')
    async def import_settings(fid:str,r:Request):
        with lease(r) as s:
            p=resolve(s.folder,fid)
            if not is_table(p) or read_metadata(p) is not None:raise Problem('此功能适用于普通表格文件')
            opts=await obj(r)
            def run():
                info=inspect_uploaded(p,opts)
                if info.get('import_required'):raise Problem(info['table_import']['error'])
                with store.lock:
                    # Unique file per session. Refuse concurrent configuration changes.
                    if s.active>1:raise HTTPException(409,'请等待当前会话任务完成再应用导入设置')
                    atomic_write(p.with_suffix('.json'),json.dumps(info['table_import']['settings'],ensure_ascii=False))
                return info
            async with limits:return await run_in_threadpool(run)
    def result_path(s,suffix):return s.folder/('.result-'+os.urandom(12).hex()+'.'+suffix)
    def result_name(s,fid,suffix,tag):
        original=(s.folder/(fid+'.name')).read_text(encoding='utf8')
        return Path(original).stem+'-'+tag+'.'+suffix
    def deliver(path,name,q):
        try:
            if q.get('save_mode')=='desktop':
                if not saves:raise Problem('网页端请使用浏览器下载')
                return saves.stage(path,name)
            return FileResponse(path,filename=name,background=BackgroundTask(path.unlink,missing_ok=True))
        except BaseException:path.unlink(missing_ok=True);raise
    @app.post('/api/file/{fid}/convert-preview')
    async def convert_preview(fid:str,r:Request):
        with lease(r) as s:
            p=resolve(s.folder,fid);q=await obj(r)
            def run():
                with opened(p,q.get('sheet'),read_settings(p)) as (vs,_):return conversion_plan(p,vs,q)
            try:
                async with limits:return await run_in_threadpool(run)
            except (ValueError,TypeError,OSError,KeyError) as e:raise Problem('无法生成转换预览：'+str(e)[:180])
    @app.post('/api/file/{fid}/convert-export')
    async def convert_export(fid:str,r:Request):
        with lease(r) as s:
            p=resolve(s.folder,fid);q=await obj(r)
            def run():
                target=q.get('target')
                if target not in ('nc','mat','csv','txt','xlsx'):raise Problem('目标格式不支持')
                path=result_path(s,target)
                try:
                    with opened(p,q.get('sheet'),read_settings(p)) as (vs,_):
                        pp=conversion_plan(p,vs,q)
                        if not pp['ready']:raise Problem('；'.join(pp['errors']) or '请先确认预览中的结构保留提示')
                        with store.lock:store._disk(min(128*1024**2,max(4*1024**2,pp['estimated_bytes']*3)))
                        convert_file(p,vs,q,path)
                    return deliver(path,result_name(s,fid,target,'converted'),q)
                except BaseException:path.unlink(missing_ok=True);raise
            try:
                async with limits:return await run_in_threadpool(run)
            except (ValueError,TypeError,OSError,KeyError,OverflowError) as e:raise Problem('格式转换失败：'+str(e)[:180])
    def generated_response(s, fid, suffix, tag, binary, q):
        if q.get('save_mode')=='desktop':
            if not saves:raise Problem('网页端请使用浏览器下载')
            path=result_path(s,suffix)
            try:
                with store.lock:store._disk(len(binary))
                with open(path,'xb') as fp:fp.write(binary)
                return deliver(path,result_name(s,fid,suffix,tag),q)
            except BaseException:path.unlink(missing_ok=True);raise
        media={'png':'image/png','csv':'text/csv','json':'application/json'}.get(suffix,'application/octet-stream')
        return Response(binary,media_type=media)
    @app.post('/api/composite/{op}')
    async def composite(op:str,r:Request):
        from .composite import composite_model,composite_png
        with lease(r) as s:
            q=await obj(r)
            def run():
                panels=q.get('panels')
                if not isinstance(panels,list) or not 1<=len(panels)<=6:raise Problem('请选择1至6个子图')
                plots=[];first=None
                for item in panels:
                    if not isinstance(item,dict) or not isinstance(item.get('config'),dict):raise Problem('子图参数无效')
                    fid=item.get('id')
                    if not isinstance(fid,str):raise Problem('子图数据集无效')
                    p=resolve(s.folder,fid);first=first or fid
                    c=dict(item['config'])
                    with opened(p,c.get('sheet'),read_settings(p)) as (vs,_):
                        c['ranges']=resolve_bounds(vs,c);plots.append(model(vs,c))
                settings=q.get('layout',{})
                spec,prepared=composite_model(plots,settings)
                if op=='preview':return spec
                if op=='png':return generated_response(s,first,'png','composite',composite_png(prepared,q.get('export')),q)
                raise HTTPException(404)
            try:
                async with limits:return await run_in_threadpool(run)
            except (ValueError,TypeError,KeyError,IndexError,OverflowError,OSError) as e:raise Problem('组合绘图：'+str(e)[:220]) from e
    def quality_csv(result):
        # A long report preserves independent summary fields, event rows and
        # metadata without inventing a cross-product of different record axes.
        buf=io.StringIO(newline='');w=csv.writer(buf);w.writerow(['section','record','field','value'])
        def descend(section,obj,path='',row=''):
            if isinstance(obj,dict):
                for k,v in obj.items():descend(section,v,f'{path}.{k}' if path else str(k),row)
            elif isinstance(obj,list):
                for i,v in enumerate(obj):descend(section,v,path,i+1 if row=='' else f'{row}.{i+1}')
            else:w.writerow([_safe_xl(section),row,_safe_xl(path),_safe_xl(obj)])
        for k,v in result.items():descend(k,v)
        return buf.getvalue().encode('utf-8-sig')
    @app.post('/api/file/{fid}/quality/{op}')
    async def quality_route(fid:str,op:str,r:Request):
        from .quality import check
        with lease(r) as s:
            p=resolve(s.folder,fid);q=await obj(r)
            def run():
                with opened(p,q.get('sheet'),read_settings(p)) as (vs,_):
                    q['ranges']=resolve_bounds(vs,q)
                    result=check(vs,q)
                if op=='preview':return result
                if op=='csv':return generated_response(s,fid,'csv','quality',quality_csv(result),q)
                if op=='json':return generated_response(s,fid,'json','quality',json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2).encode('utf8'),q)
                raise HTTPException(404)
            try:
                async with limits:return await run_in_threadpool(run)
            except (ValueError,TypeError,KeyError,IndexError,OverflowError,OSError) as e:raise Problem('数据质检：'+str(e)[:220]) from e
    @app.post('/api/file/{fid}/calculate/{op}')
    async def calculate_route(fid:str,op:str,r:Request):
        from .calculations import calculate
        from .exchange import build_arrays,write_nc,MAX_NATIVE_VALUES,MAX_BYTES
        with lease(r) as s:
            p=resolve(s.folder,fid);q=await obj(r)
            def run():
                with opened(p,q.get('sheet'),read_settings(p)) as (vs,_):
                    # Calculation coordinate mapping is distinct from the
                    # display-coordinate selection filters.
                    q['ranges']=resolve_bounds(vs,{**q,'coordinates':q.get('filters',[])})
                    result,summary=calculate(vs,q)
                    preview=[v.meta() for v in result.values()]
                    size=sum(int(np.prod(v.shape,dtype=object)) for v in result.values())
                    if size>MAX_NATIVE_VALUES:raise Problem('派生结果超过100万值上限，请缩小选区')
                    if op=='preview':return {'variables':preview,'summary':summary,'total_values':size}
                    if op!='save':raise HTTPException(404)
                    meta,arrays=build_arrays(result,{'_source_format':'nc'},{'variables':[{'name':v.name} for v in result.values()],'warnings':['独立派生变量；原始文件未修改']})
                    meta['calculation']={'method':q.get('method'),'summary':summary}
                path=result_path(s,'nc');ticket=None
                try:
                    with store.lock:store._disk(min(MAX_BYTES,max(4*1024**2,size*20)))
                    write_nc(path,meta,arrays)
                    count=path.stat().st_size
                    if count>128*1024**2:raise Problem('派生文件超过128 MiB安全范围')
                    name=result_name(s,fid,'nc','derived-'+q['method'])
                    ticket=store.begin(s.folder,'.nc',count);store.before_write(ticket,count)
                    os.replace(path,ticket.part);store.recorded(ticket,count)
                    info=finalize(ticket,name)
                    return {**info,'summary':summary}
                except BaseException:
                    if ticket:store.abort(ticket)
                    raise
                finally:path.unlink(missing_ok=True)
            try:
                async with limits:return await run_in_threadpool(run)
            except (ValueError,TypeError,KeyError,IndexError,OverflowError,OSError) as e:raise Problem('海洋计算：'+str(e)[:220]) from e
    @app.post('/api/file/{fid}/auto-smooth')
    async def auto_smooth(fid:str,r:Request):
        from .figures import recommend_smoothing
        with lease(r) as s:
            p=resolve(s.folder,fid);q=await obj(r)
            def run():
                with opened(p,q.get('sheet'),read_settings(p)) as (vs,_):
                    q['ranges']=resolve_bounds(vs,q)
                    return recommend_smoothing(vs,q,q.get('level','light'),q.get('method','gaussian'))
            try:
                async with limits:return await run_in_threadpool(run)
            except (ValueError,TypeError,KeyError,IndexError,OverflowError,OSError) as e:raise Problem('自动平滑：'+str(e)[:220]) from e
    @app.post('/api/file/{fid}/{op}')
    async def action(fid:str,op:str,r:Request):
        with lease(r) as s:
            p=resolve(s.folder,fid);q=await obj(r)
            def run():
                try:
                    with opened(p,q.get('sheet'),read_settings(p)) as (vs,_):
                        q['ranges']=resolve_bounds(vs,q)
                        if op in ['plot','png']:
                            spec,par=model(vs,q)
                            if op=='plot':return spec
                            image=png(par,q.get('export'))
                            if q.get('save_mode')=='desktop':
                                if not saves:raise Problem('网页端请使用浏览器下载')
                                path=result_path(s,'png')
                                try:
                                    with store.lock:store._disk(len(image))
                                    with open(path,'xb') as fp:fp.write(image)
                                    return deliver(path,result_name(s,fid,'png',q.get('mode','plot')),q)
                                except BaseException:path.unlink(missing_ok=True);raise
                            return Response(image,media_type='image/png')
                        n=q.get('var');v=vs.get(n)
                        if not v:raise Problem('请选择目标变量')
                        ranges=q.get('ranges',{});a=v.take(ranges)
                        if op=='stats':return summarize(numeric(a,q.get('missing',[])),q.get('quantiles',[10,90]))
                        if op=='preview':return {'shape':a.shape,'values':js(a.ravel()[:48])}
                        if op=='time':return convert(a,q.get('time',{}),v.attrs)
                        if op in ('csv','xlsx'):
                            if a.size>250000:raise Problem('导出上限 25 万记录，请缩小选区')
                            axis=[np.arange(d)[slice(*ranges.get(k,[0,d,1]))] for k,d in zip(v.dims,v.shape)]
                            ix=np.indices(a.shape).reshape((len(a.shape),a.size)) if a.ndim else []
                            df=pd.DataFrame({f'index:{d}':ax[i] for d,ax,i in zip(v.dims,axis,ix)})
                            vals=a.ravel()
                            if q.get('time',{}).get('enabled'):vals=convert(a,q['time'],v.attrs)['labels']
                            elif q.get('missing'):vals=numeric(a,q['missing']).ravel()
                            df['value']=[_safe_xl(s) for s in vals]
                            if op=='csv':return Response(df.to_csv(index=False).encode('utf-8-sig'),media_type='text/csv')
                            buf=io.BytesIO();df.to_excel(buf,index=False,engine='openpyxl');return Response(buf.getvalue(),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
                        raise HTTPException(404)
                except (Problem,HTTPException):raise
                except (ValueError,TypeError,IndexError,KeyError,OverflowError,OSError) as e:raise Problem('数据或参数无法处理：'+str(e)[:220]) from e
            async with limits:return await run_in_threadpool(run)
    app.mount('/',StaticFiles(directory=HERE/'static',html=True),name='studio');return app
