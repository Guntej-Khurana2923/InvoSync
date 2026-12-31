"""Who is signed in and what they may do. Checked on the server for every action, not just by hiding buttons."""
import hashlib, hmac, os, secrets, time
from collections import defaultdict, deque
from fastapi import HTTPException, Request
from . import db

RANK = {"analyst": 1, "manager": 2, "admin": 3}
HOURS = 12
DEMO = [("analyst@demo", "Guntej", "analyst"), ("manager@demo", "Rohan", "manager"), ("admin@demo", "Meera", "admin")]
ONLINE = bool(os.environ.get("RENDER") or os.environ.get("PUBLIC_SITE"))   # Render sets RENDER by itself
SECRET = {"manager": os.environ.get("MANAGER_PASSWORD", ""), "admin": os.environ.get("ADMIN_PASSWORD", "")}
OPEN = {x.strip().lower() for x in os.environ.get("OPEN_ROLES", "").split(",")}   # roles that need no password, even online

def scramble(pw, salt=None):
    salt = salt or secrets.token_hex(16); return salt + "$" + hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()
def matches(pw, saved): return bool(saved) and hmac.compare_digest(scramble(pw, saved.split("$")[0]), saved)
def seed_users():
    for e, n, r in DEMO: db.q("INSERT INTO users(email, name, role, pw, active) VALUES(?,?,?,NULL,1) ON CONFLICT(email) DO UPDATE SET name=excluded.name", e, n, r)

def one_click(role):
    """The analyst can always enter with one click. Managers and administrators can too on a laptop, but online they need a password, unless OPEN_ROLES names them."""
    return role == "analyst" or role in OPEN or not (ONLINE or SECRET.get(role))

def sign_in(email, pw):
    u = db.one("SELECT * FROM users WHERE email=? AND active=1", (email or "").strip().lower()); demo = u and u["email"] in {d[0] for d in DEMO}
    if u and demo and one_click(u["role"]): ok = True
    elif u and demo: ok = bool(SECRET.get(u["role"])) and hmac.compare_digest(SECRET[u["role"]].encode(), (pw or "").encode())
    else: ok = bool(u) and matches(pw or "", u["pw"])
    if not ok: raise HTTPException(401, "That sign-in did not work.")
    t = secrets.token_urlsafe(32); db.q("DELETE FROM sessions WHERE expires<?", time.time()); db.q("INSERT INTO sessions VALUES(?,?,?)", hashlib.sha256(t.encode()).hexdigest(), u["id"], time.time() + HOURS * 3600); return t, u

def user(request: Request):
    t = request.cookies.get("invosync"); u = t and db.one("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>? AND u.active=1", hashlib.sha256(t.encode()).hexdigest(), time.time())
    if not u: raise HTTPException(401, "Please sign in.")
    if request.method not in ("GET", "HEAD") and request.headers.get("x-invosync") != "1": raise HTTPException(403, "This request did not come from the app.")   # stops other websites acting as you
    return u
def need(role):
    def check(request: Request):
        u = user(request)
        if RANK[u["role"]] < RANK[role]: raise HTTPException(403, f"Only {'an administrator' if role == 'admin' else 'a finance manager or administrator'} can do this.")
        return u
    return check

_seen = defaultdict(deque)
def limit(request: Request, what, most, per=60):
    """At most `most` of these a minute from one visitor."""
    who = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip(); k = _seen[what, who]; now = time.time()
    while k and now - k[0] > per: k.popleft()
    if len(k) >= most: raise HTTPException(429, "Too many requests. Wait a minute and try again.")
    k.append(now)
