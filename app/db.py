"""Storage. A file on your laptop (SQLite), or a PostgreSQL database when DATABASE_URL is set, so data survives restarts online.
The rest of the app does not know which one is in use."""
import json, os, pathlib, sqlite3, threading, time
from contextlib import contextmanager

URL = os.environ.get("DATABASE_URL", "")
PG = URL.startswith("postgres")
PATH = os.environ.get("DB_PATH", str(pathlib.Path(__file__).parents[1] / "invosync.db"))
if PG:
    import psycopg
    from psycopg.rows import dict_row

# Each entry runs once, in order. To change the database later, add a new entry at the end. Never edit an old one.
MIGRATIONS = [[
    "CREATE TABLE runs(id SERIAL_ID, created TEXT, filename TEXT, sha TEXT, source TEXT, space TEXT, sample TEXT, status TEXT, pdf BLOB, image BLOB, data TEXT)",
    "CREATE TABLE ledger(id SERIAL_ID, run INTEGER, status TEXT, data TEXT)",
    "CREATE TABLE records(kind TEXT, key TEXT, data TEXT, PRIMARY KEY(kind, key))",
    "CREATE TABLE users(id SERIAL_ID, email TEXT UNIQUE, name TEXT, role TEXT, pw TEXT, active INTEGER)",
    "CREATE TABLE sessions(token TEXT PRIMARY KEY, user_id INTEGER, expires REAL)",
    "CREATE TABLE policies(version SERIAL_ID, at TEXT, by_user TEXT, reason TEXT, data TEXT)",
    "CREATE TABLE settings(key TEXT PRIMARY KEY, data TEXT)",
    "CREATE TABLE fx(id SERIAL_ID, base TEXT, quote TEXT, rate TEXT, effective TEXT, fetched TEXT, source TEXT, UNIQUE(base, quote, effective, source))",
    "CREATE TABLE audit(id SERIAL_ID, at TEXT, event TEXT, actor TEXT, run INTEGER, ref TEXT, before TEXT, after TEXT, reason TEXT)",
    "CREATE TABLE outbox(id SERIAL_ID, key TEXT UNIQUE, run INTEGER, kind TEXT, recipient TEXT, subject TEXT, body TEXT, status TEXT, provider_id TEXT, error TEXT, created TEXT, sent TEXT, by_user TEXT, tries INTEGER DEFAULT 0)",
    "CREATE TABLE inbox(id SERIAL_ID, message_id TEXT, part TEXT, sha TEXT, sender TEXT, subject TEXT, received TEXT, filename TEXT, pdf BLOB, status TEXT, run INTEGER, tries INTEGER DEFAULT 0, error TEXT, at TEXT, UNIQUE(message_id, part))",
    "CREATE TABLE payments(id SERIAL_ID, run INTEGER, amount TEXT, currency TEXT, paid_on TEXT, reference TEXT UNIQUE, discount TEXT, by_user TEXT, created TEXT)",
], [
    "CREATE TABLE requests(id SERIAL_ID, at TEXT, kind TEXT, target TEXT, title TEXT, changes TEXT, body TEXT, seen TEXT, reason TEXT, by_id INTEGER, by_user TEXT, status TEXT, decided_by TEXT, decided_at TEXT, note TEXT)",
]]
TABLES = ["requests", "payments", "inbox", "outbox", "audit", "fx", "settings", "policies", "records", "ledger", "runs"]   # cleared by "Start fresh". Users and sessions stay.

lock = threading.RLock()   # one change at a time
_conn, _used, _depth = None, 0.0, 0

def _open():
    global _conn
    if PG: _conn = psycopg.connect(URL, row_factory=dict_row)
    else:
        _conn = sqlite3.connect(PATH, check_same_thread=False); _conn.row_factory = sqlite3.Row; _conn.execute("PRAGMA foreign_keys=ON")
    return _conn

def _live():
    """Hosted databases close idle connections, so test one that has been quiet and reopen it if needed."""
    global _used
    if _conn is None: _open()
    elif PG and not _depth and time.time() - _used > 20:
        try: _conn.execute("SELECT 1"); _conn.commit()
        except Exception:
            try: _conn.close()
            except Exception: pass
            _open()
    _used = time.time(); return _conn

def _sql(s): return s.replace("?", "%s") if PG else s

def q(sql, *a):
    """Run one statement and return the rows as dictionaries."""
    with lock:
        c = _live()
        try:
            cur = c.execute(_sql(sql), a); rows = [dict(r) for r in cur.fetchall()] if cur.description else []
            if not _depth: c.commit()
            return rows
        except Exception:
            if not _depth: c.rollback()
            raise

@contextmanager
def tx():
    """Everything inside happens together or not at all."""
    global _depth
    with lock:
        c = _live(); _depth += 1
        try:
            yield
            if _depth == 1: c.commit()
        except BaseException:
            if _depth == 1: c.rollback()
            raise
        finally: _depth -= 1

def one(sql, *a): return next(iter(q(sql, *a)), None)
def blob(x): return bytes(x) if x is not None else None
def dump(x): return json.dumps(x, default=str, ensure_ascii=False)

def migrate():
    with tx():
        q("CREATE TABLE IF NOT EXISTS schema_version(n INTEGER)"); n = (one("SELECT max(n) AS n FROM schema_version") or {}).get("n") or 0
        for i, steps in enumerate(MIGRATIONS[n:], n + 1):
            for s in steps: q(s.replace("SERIAL_ID", "SERIAL PRIMARY KEY" if PG else "INTEGER PRIMARY KEY AUTOINCREMENT").replace("BLOB", "BYTEA" if PG else "BLOB"))
            q("INSERT INTO schema_version VALUES(?)", i)

def get_setting(key, default=None):
    r = one("SELECT data FROM settings WHERE key=?", key); return json.loads(r["data"]) if r else default
def put_setting(key, value):
    q("INSERT INTO settings(key, data) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET data=excluded.data", key, dump(value))
