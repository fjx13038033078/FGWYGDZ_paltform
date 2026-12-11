"""独立账号、密码哈希和服务端会话；首次管理员仅可在本机创建。"""
import hashlib,hmac,secrets,sqlite3,time,re
from pathlib import Path
from http.cookies import SimpleCookie
DB=Path(__file__).with_name('private')/'accounts.sqlite3'

class ManagedConnection(sqlite3.Connection):
    def __exit__(self,*args):
        try:return super().__exit__(*args)
        finally:self.close()

def connect():
    DB.parent.mkdir(exist_ok=True)
    db=sqlite3.connect(DB,timeout=15,factory=ManagedConnection)
    db.row_factory=sqlite3.Row
    db.executescript('CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY,salt TEXT,hash TEXT,role TEXT,enabled INTEGER DEFAULT 1);CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,name TEXT,expires REAL);CREATE TABLE IF NOT EXISTS attempts(ip TEXT,ts REAL);')
    return db

def hash_password(password,salt):
    return hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),310000).hex()

def initialized():
    with connect() as db:return bool(db.execute('SELECT 1 FROM users LIMIT 1').fetchone())

def create(name,password,role='reviewer',first=False):
    if not re.fullmatch(r'[A-Za-z0-9_.-]{3,40}',name):raise ValueError('账号需为3至40位字母、数字、点、横线或下划线')
    if not isinstance(password,str) or not 12<=len(password)<=128:raise ValueError('密码长度需为12至128位')
    if role not in ('admin','reviewer'):raise ValueError('账号角色无效')
    salt=secrets.token_hex(16);digest=hash_password(password,salt)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if first and db.execute('SELECT 1 FROM users LIMIT 1').fetchone():raise ValueError('管理员已设置，请登录')
        try:db.execute('INSERT INTO users(name,salt,hash,role) VALUES(?,?,?,?)',(name,salt,digest,role))
        except sqlite3.IntegrityError:raise ValueError('账号已存在')

def login(name,password,ip):
    if not isinstance(name,str) or not isinstance(password,str) or len(password)>128:raise ValueError('账号或密码错误')
    now=time.time()
    with connect() as db:
        db.execute('DELETE FROM attempts WHERE ts<?',(now-900,))
        if db.execute('SELECT COUNT(*) FROM attempts WHERE ip=?',(ip,)).fetchone()[0]>=10:raise ValueError('登录尝试过多，请15分钟后重试')
        row=db.execute('SELECT * FROM users WHERE name=? AND enabled=1',(name,)).fetchone()
        valid=hmac.compare_digest(hash_password(password,row['salt'] if row else '00'*16),row['hash'] if row else '0'*64)
        if not row or not valid:
            db.execute('INSERT INTO attempts VALUES(?,?)',(ip,now));db.commit();raise ValueError('账号或密码错误')
        db.execute('DELETE FROM attempts WHERE ip=?',(ip,))
        token=secrets.token_urlsafe(32)
        db.execute('DELETE FROM sessions WHERE expires<?',(now,))
        db.execute('INSERT INTO sessions VALUES(?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),name,now+28800))
        return token

def session(cookie):
    try:c=SimpleCookie();c.load(cookie or '');token=c['grassroots_veto_session'].value
    except Exception:return None
    with connect() as db:
        row=db.execute('SELECT u.name,u.role FROM sessions s JOIN users u ON s.name=u.name WHERE s.token=? AND s.expires>? AND u.enabled=1',(hashlib.sha256(token.encode()).hexdigest(),time.time())).fetchone()
        return dict(row) if row else None

def logout(cookie):
    try:c=SimpleCookie();c.load(cookie or '');token=c['grassroots_veto_session'].value
    except Exception:return
    with connect() as db:db.execute('DELETE FROM sessions WHERE token=?',(hashlib.sha256(token.encode()).hexdigest(),))

def users():
    with connect() as db:return [dict(r) for r in db.execute('SELECT name,role,enabled FROM users ORDER BY name')]
