"""Private one-use desktop Save As tickets; web downloads remain HTTP responses."""
from pathlib import Path
import os,re,secrets,shutil,threading,time
from .data import Problem
from fastapi import HTTPException

class DesktopSaves:
    def __init__(self):
        self.items={};self.lock=threading.RLock()
    def clean(self):
        with self.lock:
            now=time.monotonic()
            for key,(p,name,t) in list(self.items.items()):
                if now-t>600:
                    self.items.pop(key,None);p.unlink(missing_ok=True)
    def stage(self,path,name):
        self.clean()
        with self.lock:
            if len(self.items)>=8:raise Problem('存在过多待保存结果，请先保存或取消')
            key=secrets.token_hex(24);p=Path(path);self.items[key]=(p,name,time.monotonic())
            return {'ticket':key,'name':name,'bytes':p.stat().st_size}
    def take(self,key):
        if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{48}',key):raise Problem('保存凭据无效')
        self.clean()
        with self.lock:
            row=self.items.pop(key,None)
            if not row or not row[0].is_file():raise Problem('保存结果已失效，请重新导出')
            return row[0],row[1]

def copy_new_file(source,dest):
    """Never overwrite a pre-existing file, including the observation input."""
    dest=Path(dest);created=False
    try:
        with open(source,'rb') as inp,open(dest,'xb') as out:
            created=True;shutil.copyfileobj(inp,out,1024**2)
    except FileExistsError:raise Problem('为保护原始文件，不能覆盖已有文件；请选择新文件名')
    except OSError as e:
        if created:dest.unlink(missing_ok=True)
        raise Problem('无法保存到所选位置，请检查权限和磁盘空间') from e

class SaveBridge:
    def __init__(self,tickets,webview,store=None):
        self._tickets=tickets;self._webview=webview;self._window=None;self._store=store
        self._dialog_lock=threading.Lock()
    def choose_files(self,ticket):
        # This bridge accepts only an opaque authenticated-session capability.
        # A webpage cannot provide a path, even if it knows the local filesystem.
        if self._store is None:return {'status':'error','detail':'本机文件选择功能不可用'}
        try:
            key=self._store.consume_native_prepare(ticket)
            with self._dialog_lock:
                enum=getattr(self._webview,'FileDialog',None)
                typ=getattr(enum,'OPEN',None) if enum else None
                if typ is None:typ=self._webview.OPEN_DIALOG
                chosen=self._window.create_file_dialog(typ,allow_multiple=True,file_types=('观测数据 (*.nc;*.nc4;*.cdf;*.mat;*.csv;*.txt;*.tsv;*.xls;*.xlsx)',))
            if not chosen:return {'status':'cancelled','files':[]}
            if isinstance(chosen,(str,Path)):chosen=[chosen]
            files=self._store.stage_native_selection(key,chosen)
            return {'status':'selected','files':files}
        except HTTPException as e:return {'status':'error','detail':e.detail}
        except Exception:return {'status':'error','detail':'本机文件选择窗口未能完成，请重试或使用普通导入'}
    def save_result(self,ticket):
        source=None
        try:
            source,name=self._tickets.take(ticket)
            enum=getattr(self._webview,'FileDialog',None)
            typ=getattr(enum,'SAVE',None) if enum else None
            if typ is None:typ=self._webview.SAVE_DIALOG
            result=self._window.create_file_dialog(typ,save_filename=name)
            if not result:return {'status':'cancelled'}
            dest=result[0] if isinstance(result,(list,tuple)) else result
            copy_new_file(source,dest)
            return {'status':'saved','name':Path(dest).name}
        except Problem as e:return {'status':'error','detail':str(e)}
        except Exception:return {'status':'error','detail':'本机保存窗口未能完成，请重新导出'}
        finally:
            if source is not None:source.unlink(missing_ok=True)
