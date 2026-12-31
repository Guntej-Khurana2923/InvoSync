"""Shared set-up. Outside services are replaced with stand-ins here, so these tests are quick and free. scripts/check_live.py uses the real ones."""
import tempfile, json, os, pathlib, sys, time
ROOT = pathlib.Path(__file__).parents[1]; sys.path.insert(0, str(ROOT))
os.environ.update(STAGE_PAUSE="0", IGNORE_ENV_FILE="1", GEMINI_API_KEY="test", GEMINI_RETRY_PAUSE="0", RESEND_API_KEY="test", EMAIL_ALLOWLIST="administrator@nilgiri.example,ok@test.example,finance.manager@nilgiri.example,compliance@nilgiri.example", TICK_TOKEN="tick")
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", ""); os.environ["DB_PATH"] = ":memory:"   # set TEST_DATABASE_URL to run everything on PostgreSQL
os.environ["CLOCK_SECONDS"] = "99999"; os.environ["MAIL_FOLDER"] = tempfile.mkdtemp()
os.environ["QUIET_SECONDS"] = "0.3"
for k in ("VENDOR_GMAIL", "MANAGER_GMAIL", "ADMIN_GMAIL", "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "IMAP_HOST", "IMAP_USER", "IMAP_PASSWORD", "MANAGER_PASSWORD", "ADMIN_PASSWORD", "OPEN_ROLES", "MAIL_SCRIPT_URL", "MAIL_SCRIPT_KEY", "RENDER"): os.environ.pop(k, None)
import pytest
from fastapi.testclient import TestClient
from app import auth, fx, mailer, main, reader, seed
from app.money import D

RATES = {"INR": D(1), "USD": D("90"), "EUR": D("105"), "GBP": D("120")}
def fake_rate(base, quote, on=None): return RATES[base] / RATES[quote], on or main.today().isoformat()
ITEMS = {"03": ["Ball bearing 6204-2RS", "Lithium grease EP2 18 kg pail"], "04": ["Container haulage Chennai Port to Bengaluru, 20 ft"], "07": ["Foam corner guard set"], "12": ["Drucksensor PS-40, 0 bis 10 bar", "Kalibrierzertifikat"], "14": ["Powder coating RAL 9016 white"]}
FILES = {(ROOT / "samples" / f"{k}.pdf").read_bytes(): k for k in main.TRUTH}
REAL_AI, REAL_FETCH = reader.read_with_ai, fx.fetch

def answer(sid, **change):
    f = json.loads(json.dumps(main.TRUTH[sid]["fields"])); n = sid[:2]
    for i, l in enumerate(f["line_items"]): l.update(description=ITEMS[n][i], unit="")
    return {**dict(vendor_name=None, tax=None, subtotal=None, payment_terms="30 Tage netto" if n == "12" else None, tax_types=["IGST"] if n in ("03", "07", "14") else [], tax_included=n == "04", tax_rate=18 if n == "04" else None), **f, **change}
def fake_ai(pdf, pictures=None): return answer(FILES[pdf])

class App:
    """A signed-in visitor."""
    def __init__(s, role="admin"): s.c = TestClient(main.app, headers={"x-invosync": "1"}); assert s.c.post("/api/login", json={"email": f"{role}@demo"}).status_code == 200
    def get(s, p, code=200): r = s.c.get("/api/" + p); assert r.status_code == code, r.text; return r.json() if "json" in r.headers["content-type"] else r
    def send(s, m, p, b=None, code=200): r = s.c.request(m, "/api/" + p, json=b if b is not None else {}); assert r.status_code == code, r.text; return r.json() if "json" in r.headers["content-type"] else r
    def post(s, p, b=None, code=200): return s.send("POST", p, b, code)
    def put(s, p, b=None, code=200): return s.send("PUT", p, b, code)
    def wait(s, id):
        for _ in range(600):
            d = s.get(f"runs/{id}")
            if d["status"] in ("done", "error"): return d
            time.sleep(.02)
        raise AssertionError("timed out")
    def sample(s, n, lab=False): return s.wait(s.post(f"samples/{next(x['id'] for x in seed.SAMPLES if x['id'].startswith(n))}?lab={int(lab)}")["id"])
    def upload(s, pdf, name="x.pdf"): r = s.c.post("/api/upload?quick=1", files={"file": (name, pdf)}); assert r.status_code == 200, r.text; return s.wait(r.json()["id"])
    def make(s, po, lines=None, **k):
        p = next(x for x in s.get("pos") if x["po"] == po); ls = [dict(desc=l["desc"], unit=l["unit"], qty=l["qty"], price=l["price"]) for l in p["lines"]]
        for l, c in zip(ls, lines or []): l.update(c)
        return s.post(f"pos/{po}/invoice", dict(lines=ls, **k)).content
    def policy(s, **v): cur = s.get("policy")["current"]; return s.put("policy", dict(values={**cur, **v}, reason="changed in a test"))

@pytest.fixture(autouse=True)
def clean(monkeypatch):
    auth._seen.clear(); monkeypatch.setattr(auth, "limit", lambda *a, **k: None); monkeypatch.setattr(fx, "fetch", fake_rate); monkeypatch.setattr(reader, "read_with_ai", fake_ai); monkeypatch.setattr(mailer, "call", lambda *a, **k: {"id": "x"}); monkeypatch.setattr(mailer, "PACE", 0); monkeypatch.setattr(main.seed, "OFFERS", []); monkeypatch.delenv("EMAIL_DEMO_INBOX", raising=False); App().post("reset"); main.db.q("DELETE FROM settings WHERE key='inbox_from'"); App().put("org", dict(auto_notify=False))
@pytest.fixture
def app(): return App()
@pytest.fixture
def mail(monkeypatch):
    sent = []
    def call(url, body=None, extra=None): sent.append(dict(body or {}, key=(extra or {}).get("Idempotency-Key"))); return {"id": f"m{len(sent)}"} if body else {"last_event": "delivered"}
    monkeypatch.setattr(mailer, "call", call); return sent
def codes(d): return {f["code"] for s in d["stages"] for f in s["findings"]}
