"""Single-worker, authenticated API. Files are private per session, never served statically."""
from __future__ import annotations
import asyncio,base64,csv,hashlib,hmac,io,json,math,os,re,secrets,shutil,tempfile,threading,time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit,unquote
from fastapi import FastAPI,Request,Response,HTTPException
from fastapi.responses import JSONResponse,FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.concurrency import run_in_threadpool
import numpy as np,pandas as pd
from .data import opened,Problem,numeric,summarize
from .timeaxis import convert
from .figures import model,png,js
from .selection import resolve_bounds
HERE=Path(__file__).resolve().parent;MAXFILE=32*1024**2;MAXSESSION=96*1024**2;TTL=3600
ALLOWED={'.nc','.nc4','.cdf','.mat','.csv','.txt','.tsv','.xls','.xlsx'}
def _safe_xl(s):
    if isinstance(s,str) and s.lstrip().startswith(('=','+','-','@','\t','\r')):return "'"+s
    return s

def create_app(password=None,root=None):
    password=password or os.getenv('OCEAN_PASSWORD','')
    folder=Path(root or os.getenv('OCEAN_STORE', tempfile.gettempdir()))/'ocean-sessions'
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    sess={};tries={};lock=threading.RLock(); limits=asyncio.Semaphore(3)
    def clean():
        now=time.time()
        with lock:
            for k,(sid,t) in list(sess.items()):
                if now-t>TTL:
                    sess.pop(k,None);shutil.rmtree(folder/sid,ignore_errors=True)
            live={s for s,_ in sess.values()}
            for p in list(folder.iterdir()):
                if re.fullmatch(r'[a-f0-9]{32}',p.name) and p.name not in live and p.stat().st_mtime<now-TTL:shutil.rmtree(p,ignore_errors=True)
    @asynccontextmanager
    async def life(_):
        if len(password)<12:raise RuntimeError('请先设置不少于 12 字符的 OCEAN_PASSWORD；不会无认证启动服务。')
        clean()
        async def loop():
            while True:await asyncio.sleep(60);await run_in_threadpool(clean)
        t=asyncio.create_task(loop());yield;t.cancel()
        try:await t
        except asyncio.CancelledError:pass
    app=FastAPI(title='Ocean Data Studio',docs_url=None,redoc_url=None,openapi_url=None,lifespan=life)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=os.getenv('OCEAN_HOSTS','localhost,127.0.0.1,testserver').split(','))
    @app.middleware('http')
    async def protect(req,call):
        if req.method not in ('GET','HEAD','OPTIONS'):
            org=req.headers.get('origin')
            if org and urlsplit(org).netloc.lower()!=req.headers.get('host','').lower():return JSONResponse({'detail':'不接受跨站请求'},status_code=403)
            if req.headers.get('x-ocean-request')!='1':return JSONResponse({'detail':'请求缺少本地应用标识'},status_code=403)
        resp=await call(req);resp.headers['X-Content-Type-Options']='nosniff';resp.headers['Referrer-Policy']='no-referrer';resp.headers['X-Frame-Options']='DENY'
        if req.url.path.startswith('/api/'):resp.headers['Cache-Control']='no-store'
        return resp
    @app.exception_handler(Problem)
    async def error(_,e):return JSONResponse({'detail':str(e)[:500]},status_code=422)
    def session(r):
        key=r.cookies.get('ocean_session','')
        with lock:
            rec=sess.get(key)
            if not rec or time.time()-rec[1]>TTL:raise HTTPException(401,'请先登录；会话闲置一小时后失效')
            sess[key]=(rec[0],time.time());return folder/rec[0]
    async def body(r,n):
        bb=bytearray()
        async for chunk in r.stream():
            if len(bb)+len(chunk)>n:raise HTTPException(413,'请求超出大小限制')
            bb.extend(chunk)
        return bytes(bb)
    async def obj(r):
        try:o=json.loads(await body(r,65536))
        except (ValueError,UnicodeError):raise Problem('JSON 无效')
        if not isinstance(o,dict):raise Problem('请求格式无效')
        return o
    @app.post('/api/login')
    async def login(r:Request):
        key=r.client.host if r.client else 'local';now=time.time();attempts=[t for t in tries.get(key,[]) if t>now-300];tries[key]=attempts
        if len(attempts)>=10:raise HTTPException(429,'稍后再试')
        p=(await obj(r)).get('password','')
        if not isinstance(p,str) or not hmac.compare_digest(p.encode(),password.encode()) or len(password)<12:
            attempts.append(now);raise HTTPException(401,'访问口令不正确')
        if len(sess)>=64:raise HTTPException(429,'在线会话已满')
        sid=secrets.token_hex(16);(folder/sid).mkdir(mode=0o700);key=secrets.token_urlsafe(32);sess[key]=(sid,now)
        resp=JSONResponse({'ok':True});resp.set_cookie('ocean_session',key,httponly=True,samesite='strict',secure=os.getenv('OCEAN_HTTPS','0')=='1');return resp
    @app.get('/api/status')
    def status(r:Request):session(r);return {'ok':True}
    @app.post('/api/logout')
    def logout(r:Request):
        f=session(r);sess.pop(r.cookies.get('ocean_session'),None);shutil.rmtree(f,ignore_errors=True);resp=JSONResponse({'ok':True});resp.delete_cookie('ocean_session');return resp
    def store(f,name,raw,sheet=None):
        ext=Path(name).suffix.lower()
        if ext not in ALLOWED:raise Problem('文件扩展名不支持')
        with lock:
            if len(list(f.glob('*.name')))>=10 or sum(p.stat().st_size for p in f.iterdir())+len(raw)>MAXSESSION:raise HTTPException(413,'会话限 10 个文件 / 96 MiB，请删除旧数据')
            fid=secrets.token_hex(12); p=f/(fid+ext)
            with p.open('xb') as fp:fp.write(raw)
        try:
            info=inspect(p,sheet);(f/(fid+'.name')).write_text(Path(name.replace('\\','/')).name[:180],encoding='utf8')
        except BaseException:
            p.unlink(missing_ok=True);raise
        return {'id':fid,'name':name,**info}
    def inspect(p,sheet=None):
        try:
            with opened(p,sheet) as (vs,ss):return {'variables':[v.meta() for v in vs.values()],'sheets':ss}
        except Problem:raise
        except Exception as e:raise Problem('无法读取文件（请检查格式、表头或文件是否完整）：'+type(e).__name__) from e
    def resolve(f,fid):
        if not re.fullmatch('[a-f0-9]{24}',fid):raise HTTPException(404)
        if not (f/(fid+'.name')).is_file():raise HTTPException(404,'当前会话没有这个数据集')
        return next((p for p in f.glob(fid+'.*') if p.suffix in ALLOWED),None)
    @app.get('/api/files')
    def files(r:Request):
        f=session(r);return [{'id':p.stem,'name':p.read_text(encoding='utf8')} for p in sorted(f.glob('*.name'))]
    @app.post('/api/upload')
    async def upload(r:Request):
        f=session(r);name=unquote(r.headers.get('x-filename',''))
        async with limits:
            raw=await body(r,MAXFILE);return await run_in_threadpool(store,f,name,raw)
    @app.post('/api/sample/{sample}')
    async def sample(sample:str,r:Request):
        f=session(r); candidates={'section':'section.nc','track':'track.csv','profile':'profile.mat','sheet':'stations.xlsx','quality':'audit.txt'};name=candidates.get(sample)
        if not name:raise HTTPException(404)
        async with limits:return await run_in_threadpool(store,f,name,(HERE/'samples'/name).read_bytes())
    @app.delete('/api/file/{fid}')
    def delete(fid:str,r:Request):
        f=session(r);p=resolve(f,fid);p.unlink();(f/(fid+'.name')).unlink();return {'ok':True}
    @app.get('/api/file/{fid}')
    def read(fid:str,r:Request,sheet:str|None=None):return inspect(resolve(session(r),fid),sheet)
    @app.post('/api/file/{fid}/{op}')
    async def action(fid:str,op:str,r:Request):
        p=resolve(session(r),fid);q=await obj(r)
        def run():
            try:
                with opened(p,q.get('sheet')) as (vs,_):
                    q['ranges']=resolve_bounds(vs,q)
                    if op in ['plot','png']:
                        spec,par=model(vs,q)
                        return spec if op=='plot' else Response(png(par),media_type='image/png')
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
