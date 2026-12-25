"""Session lease and bounded streaming storage; no public files or fixed default quota."""
from __future__ import annotations
from dataclasses import dataclass
from contextlib import contextmanager
from pathlib import Path
import os,re,secrets,shutil,threading,time
from fastapi import HTTPException

def envint(name,default,minimum=0,maximum=None):
    try:v=int(os.getenv(name,str(default)))
    except (TypeError,ValueError):raise RuntimeError(name+' 必须为整数')
    if v<minimum or maximum is not None and v>maximum:raise RuntimeError(name+' 超出范围')
    return v

@dataclass(frozen=True)
class StoragePolicy:
    max_file:int=0
    max_session:int=0
    max_files:int=0
    min_free:int=1024**3
    min_percent:int=10
    ttl:int=86400
    idle_timeout:int=90
    total_timeout:int=14400
    desktop:bool=False
    @classmethod
    def from_env(cls,desktop=False):
        return cls(envint('OCEAN_MAX_FILE_BYTES',0),envint('OCEAN_MAX_SESSION_BYTES',0),envint('OCEAN_MAX_FILES',0),
                   envint('OCEAN_MIN_FREE_BYTES',1024**3),envint('OCEAN_MIN_FREE_PERCENT',10,0,99),
                   0 if desktop else envint('OCEAN_SESSION_TTL_HOURS',24,1,720)*3600,
                   envint('OCEAN_UPLOAD_IDLE_SECONDS',90,1),envint('OCEAN_UPLOAD_MAX_SECONDS',14400,1),desktop)

@dataclass
class Session:
    key:str
    folder:Path
    last:float
    active:int=0
    closing:bool=False

@dataclass
class Ticket:
    folder:Path
    fid:str
    suffix:str
    expected:int|None
    reserved:int=0
    written:int=0
    @property
    def part(self):return self.folder/(self.fid+'.part')
    @property
    def final(self):return self.folder/(self.fid+self.suffix)

class Store:
    def __init__(self,folder,policy,clock=time.time,disk_usage=shutil.disk_usage):
        self.folder=Path(folder);self.folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.policy=policy;self.clock=clock;self.disk_usage=disk_usage;self.lock=threading.RLock()
        self.sessions={};self.tickets={}
    def new(self,key=None):
        with self.lock:
            if len(self.sessions)>=64:raise HTTPException(429,'在线会话已满')
            folder=self.folder/secrets.token_hex(16);folder.mkdir(mode=0o700)
            key=key or secrets.token_urlsafe(32);s=Session(key,folder,self.clock());self.sessions[key]=s
            return s
    def web_workspace(self,key,folder_id):
        """Resume only the directory explicitly bound to this auth token.
        Its file idle lifetime is independent of the authentication lifetime.
        """
        with self.lock:
            s=self.sessions.get(key)
            if s and s.closing and s.active:raise HTTPException(401,'文件会话正在关闭')
            if s and not s.closing and not self.expired(s):return s
            if s:self._remove(s)
            if len(self.sessions)>=64:
                self.clean()
                if len(self.sessions)>=64:raise HTTPException(429,'在线文件会话已满')
            if folder_id and re.fullmatch('[a-f0-9]{32}',folder_id):
                folder=self.folder/folder_id
                if folder.is_dir() and not folder.is_symlink() and not any(q.folder==folder for q in self.sessions.values()):
                    last=folder.stat().st_mtime
                    if not self.policy.ttl or self.clock()-last<=self.policy.ttl:
                        s=Session(key,folder,last);self.sessions[key]=s;return s
                    shutil.rmtree(folder,ignore_errors=True)
            return self.new(key)
    def revoke_web_workspace(self,key,folder_id):
        with self.lock:
            s=self.sessions.get(key)
            if s:
                s.closing=True
                if not s.active:self._remove(s)
            elif folder_id and re.fullmatch('[a-f0-9]{32}',folder_id):
                folder=self.folder/folder_id
                if folder.is_dir() and not folder.is_symlink() and not any(q.folder==folder for q in self.sessions.values()):
                    shutil.rmtree(folder,ignore_errors=True)
    def touch(self,s):
        s.last=self.clock()
        try:os.utime(s.folder,(s.last,s.last))
        except OSError:pass
    def expired(self,s):
        return bool(self.policy.ttl and self.clock()-s.last>self.policy.ttl and not s.active)
    def _remove(self,s):
        self.sessions.pop(s.key,None)
        shutil.rmtree(s.folder,ignore_errors=True)
    @contextmanager
    def lease(self,key):
        with self.lock:
            s=self.sessions.get(key)
            if not s or s.closing or self.expired(s):
                if s and not s.active:self._remove(s)
                raise HTTPException(401,'请先登录；会话已失效')
            s.active+=1;self.touch(s)
        try:yield s
        finally:
            with self.lock:
                s.active-=1;self.touch(s)
                if s.closing and s.active==0:self._remove(s)
    def logout(self,s):
        with self.lock:
            s.closing=True
    def clean(self):
        with self.lock:
            for s in list(self.sessions.values()):
                if not s.active and (s.closing or self.expired(s)):self._remove(s)
            live={s.folder.name for s in self.sessions.values()}
            active_parts={t.part for t in self.tickets.values()}
            for s in self.sessions.values():
                for p in s.folder.glob('*.part'):
                    try:
                        if p not in active_parts and not p.is_symlink() and self.clock()-p.stat().st_mtime>60:p.unlink()
                    except OSError:pass
            for p in list(self.folder.iterdir()):
                if p.is_symlink() or not p.is_dir():continue
                if re.fullmatch(r'[a-f0-9]{32}',p.name) and p.name not in live:
                    # A web token may resume its own bound directory until the
                    # ordinary idle interval; abandoned dirs age out as usual.
                    if self.policy.ttl and self.clock()-p.stat().st_mtime>self.policy.ttl:
                        shutil.rmtree(p,ignore_errors=True)
    def shutdown_desktop(self):
        with self.lock:
            if self.policy.desktop:
                for s in list(self.sessions.values()):
                    s.closing=True
                    if not s.active:self._remove(s)
    def _committed(self,folder):
        names=list(folder.glob('*.name'))
        data=sum(p.stat().st_size for p in folder.iterdir() if p.is_file() and p.suffix in ('.nc','.nc4','.cdf','.mat','.txt','.csv','.tsv','.xls','.xlsx') and (folder/(p.stem+'.name')).is_file())
        count=len(names)
        return count,data
    def _quota(self,folder,extra=0,add_count=0):
        p=self.policy
        if not (p.max_files or p.max_session):return
        count,used=self._committed(folder)
        pending=[t for t in self.tickets.values() if t.folder==folder]
        if p.max_files and count+len(pending)+add_count>p.max_files:raise HTTPException(413,'超过管理员配置的会话文件数量上限')
        if p.max_session and used+sum(t.written+t.reserved for t in pending)+extra>p.max_session:raise HTTPException(413,'超过管理员配置的会话容量上限')
    def _disk(self,extra=0):
        disk=self.disk_usage(self.folder);p=self.policy
        reserve=max(p.min_free,disk.total*p.min_percent//100)
        if disk.free-sum(t.reserved for t in self.tickets.values())-extra<reserve:
            raise HTTPException(507,'存储空间不足（已保留安全磁盘余量）；请清理空间或调整管理员配置')
    def begin(self,folder,suffix,expected):
        with self.lock:
            if expected is not None and expected<0:raise HTTPException(400,'无效文件长度')
            if self.policy.max_file and expected is not None and expected>self.policy.max_file:raise HTTPException(413,'超过管理员配置的单文件大小上限')
            self._quota(folder,expected or 0,1);self._disk(expected or 0)
            t=Ticket(folder,secrets.token_hex(12),suffix,expected,expected or 0)
            self.tickets[t.fid]=t
            return t
    def before_write(self,t,n):
        with self.lock:
            if t.expected is not None and t.written+n>t.expected:raise HTTPException(400,'实际文件长度与声明不一致')
            if self.policy.max_file and t.written+n>self.policy.max_file:raise HTTPException(413,'超过管理员配置的单文件大小上限')
            extra=max(0,n-t.reserved)
            self._quota(t.folder,extra);self._disk(extra)
            t.reserved+=extra
    def recorded(self,t,n):
        with self.lock:t.written+=n;t.reserved-=n
    def received(self,t):
        if t.expected is not None and t.expected!=t.written:raise HTTPException(400,'文件传输不完整')
        if not t.written:raise HTTPException(400,'文件为空')
    def finish(self,t):
        with self.lock:self.tickets.pop(t.fid,None)
    def abort(self,t):
        with self.lock:
            for p in (t.part,t.final,t.folder/(t.fid+'.name'),t.folder/(t.fid+'.json'),t.folder/(t.fid+'.json.part'),t.folder/(t.fid+'.name.part')):
                try:p.unlink(missing_ok=True)
                except OSError:pass  # Retry temporary-file cleanup on the next sweep.
            self.tickets.pop(t.fid,None)
    def settings(self):
        p=self.policy
        return {'desktop':p.desktop,'ttl_hours':p.ttl/3600 if p.ttl else None,'max_file':p.max_file,'max_session':p.max_session,'max_files':p.max_files}
