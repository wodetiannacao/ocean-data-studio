"""Private web authentication, separate from the expiring file workspace."""
from __future__ import annotations
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import hashlib,hmac,os,re,secrets,sqlite3,time
from fastapi import HTTPException

AUTH_TTL=365*24*3600
AUTH_CAP=1024
COOKIE='ocean_auth'
TOKEN_RE=re.compile(r'[A-Za-z0-9_-]{43}')
KDF_ROUNDS=600_000

@dataclass(frozen=True)
class AuthRecord:
    digest:bytes
    folder_id:str|None
    @property
    def key(self):return 'web:'+self.digest.hex()

def token_digest(token):
    if not isinstance(token,str) or not TOKEN_RE.fullmatch(token):return None
    return hashlib.sha256(token.encode('ascii')).digest()

class WebAuth:
    def __init__(self,folder,password,clock=time.time):
        self.clock=clock
        self.folder=Path(folder)/'.auth'
        self.folder.mkdir(mode=0o700,exist_ok=True)
        if self.folder.is_symlink() or not self.folder.is_dir():raise RuntimeError('Invalid private authentication directory')
        self.path=self.folder/'tokens.sqlite3'
        if self.path.is_symlink():raise RuntimeError('Invalid private authentication database')
        if not self.path.exists():
            try:os.close(os.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600))
            except FileExistsError:pass
        if os.name=='posix':
            os.chmod(self.folder,0o700);os.chmod(self.path,0o600)
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS generation (id INTEGER PRIMARY KEY CHECK(id=1), salt BLOB NOT NULL, verifier BLOB NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS tokens (digest BLOB PRIMARY KEY, expires REAL NOT NULL, folder_id TEXT UNIQUE)')
            row=db.execute('SELECT salt,verifier FROM generation WHERE id=1').fetchone()
            salt=row[0] if row else secrets.token_bytes(32)
            verifier=self.verifier(password,salt)
            if not row or not hmac.compare_digest(row[1],verifier):
                # Rotate the generation permanently. Restoring a previous
                # administrator password must not resurrect revoked tokens.
                if row:salt=secrets.token_bytes(32);verifier=self.verifier(password,salt)
                db.execute('DELETE FROM tokens')
                db.execute('INSERT OR REPLACE INTO generation VALUES (1,?,?)',(salt,verifier))
            db.execute('DELETE FROM tokens WHERE expires<=?',(self.clock(),))
    @staticmethod
    def verifier(password,salt):
        # A salted, deliberately expensive one-way verifier detects password
        # changes at startup. Neither plaintext password nor raw token is stored.
        return hashlib.pbkdf2_hmac('sha256',password.encode('utf8'),salt,KDF_ROUNDS)
    @contextmanager
    def db(self):
        conn=sqlite3.connect(self.path,timeout=10)
        try:
            with conn:yield conn
        finally:conn.close()
    def clean(self):
        with self.db() as db:db.execute('DELETE FROM tokens WHERE expires<=?',(self.clock(),))
    def issue(self):
        raw=secrets.token_urlsafe(32);digest=token_digest(raw);now=self.clock()
        with self.db() as db:
            db.execute('DELETE FROM tokens WHERE expires<=?',(now,))
            if db.execute('SELECT COUNT(*) FROM tokens').fetchone()[0]>=AUTH_CAP:raise HTTPException(429,'记住登录的设备数量已达到安全上限，请先退出旧设备或联系管理员')
            db.execute('INSERT INTO tokens (digest,expires) VALUES (?,?)',(digest,now+AUTH_TTL))
        return raw
    def authorize(self,raw):
        digest=token_digest(raw)
        if digest is None:return None
        now=self.clock()
        with self.db() as db:
            row=db.execute('SELECT expires,folder_id FROM tokens WHERE digest=?',(digest,)).fetchone()
            if not row:return None
            if row[0]<=now:
                db.execute('DELETE FROM tokens WHERE digest=?',(digest,));return None
            db.execute('UPDATE tokens SET expires=? WHERE digest=?',(now+AUTH_TTL,digest))
            return AuthRecord(digest,row[1])
    def bind(self,record,folder_id):
        if not re.fullmatch('[a-f0-9]{32}',folder_id):raise RuntimeError('Invalid file workspace identifier')
        with self.db() as db:
            db.execute('UPDATE tokens SET folder_id=? WHERE digest=?',(folder_id,record.digest))
    def revoke(self,raw):
        digest=token_digest(raw)
        if digest is None:return None
        with self.db() as db:
            row=db.execute('SELECT folder_id FROM tokens WHERE digest=?',(digest,)).fetchone()
            db.execute('DELETE FROM tokens WHERE digest=?',(digest,))
        return AuthRecord(digest,row[0]) if row else None
