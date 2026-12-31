"""The web app: routes, the queue and the 9-step process. Invoices are decided one at a time, so two can never use the same PO balance."""
import copy, csv, hashlib, io, json, os, pathlib, queue, re, threading, time, traceback, zipfile
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from . import auth, db, engine as E, fx as FX, gst, inbox, invoice_pdf, mailer, policy as P, reader, seed, terms as T
from .db import dump, one, q, tx
from .money import D, r2

ROOT = pathlib.Path(__file__).parents[1]
PAUSE = float(os.environ.get("STAGE_PAUSE", "0.6")); QUICK = min(PAUSE, .15)   # short waits between steps so people can follow
BIG = 8 * 1024 * 1024
STAGES = ["open", "read", "document", "vendor", "duplicates", "po", "compare", "terms", "decide"]
now = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
app = FastAPI(title="InvoSync", docs_url=None, redoc_url=None, openapi_url=None)
analyst, manager, admin = auth.user, auth.need("manager"), auth.need("admin")
def bad(msg, code=400): raise HTTPException(code, msg)

@app.middleware("http")
async def guard(request, call_next):
    r = await call_next(request); r.headers.setdefault("Cache-Control", "no-cache"); r.headers.setdefault("X-Content-Type-Options", "nosniff"); r.headers.setdefault("X-Frame-Options", "SAMEORIGIN"); r.headers.setdefault("Referrer-Policy", "same-origin"); return r
@app.exception_handler(ValueError)
async def plain(_, e): return JSONResponse({"detail": str(e)}, 400)

# ---------- records ----------
def log(event, actor="InvoSync", run=None, ref=None, before=None, after=None, reason=None):
    s = lambda x: x if x is None or isinstance(x, str) else dump(x); q("INSERT INTO audit(at, event, actor, run, ref, before, after, reason) VALUES(?,?,?,?,?,?,?,?)", now(), event, actor, run, ref, s(before), s(after), reason)
def org(): return db.get_setting("org", seed.ORG)
def today():
    try: return datetime.now(ZoneInfo(org()["timezone"])).date()
    except Exception: return date.today()
def records(kind):
    """The starting vendors or POs, plus those added or changed in the app."""
    base, key = (seed.VENDORS, "id") if kind == "vendor" else (seed.POS, "po"); found = {x[key]: copy.deepcopy(x) for x in base}
    found.update({r["key"]: json.loads(r["data"]) for r in q("SELECT * FROM records WHERE kind=? ORDER BY key", kind)}); return list(found.values())
def keep(kind, key, data): q("INSERT INTO records(kind, key, data) VALUES(?,?,?) ON CONFLICT(kind, key) DO UPDATE SET data=excluded.data", kind, key, dump(data))
def ledger(space="main", without=None):
    if space == "lab": return [dict(h, status="booked", run=None, currency="INR") for h in seed.HISTORY]   # the Test Laboratory always starts from the same history
    return [dict(json.loads(r["data"]), status=r["status"], run=r["run"]) for r in q("SELECT * FROM ledger ORDER BY id") if r["run"] != without]
COLS = "id, created, filename, source, space, sample, status, data"
def load(r): return dict(json.loads(r["data"]), id=r["id"], created=r["created"], filename=r["filename"], source=r["source"], space=r["space"], sample=r["sample"], status=r["status"])
def get(id): r = one(f"SELECT {COLS} FROM runs WHERE id=?", id); return load(r) if r else bad("There is no invoice with that number.", 404)
OUTSIDE = ("id", "created", "filename", "source", "space", "sample", "status")
def save(id, d, status): q("UPDATE runs SET data=?, status=? WHERE id=?", dump({k: v for k, v in d.items() if k not in OUTSIDE}), status, id)

def opening():
    """Invoices from before InvoSync, so balances and ageing have something real to work on."""
    vs = {v["id"]: v for v in seed.VENDORS}
    for h in seed.HISTORY:
        v = vs[h["vendor"]]; net = sum((D(l["qty"]) * D(l["price"]) for l in h["lines"]), D(0)); total = r2(net * D("1.18")); a = T.parse(v["terms"]); due = (date.fromisoformat(h["date"]) + timedelta(days=a["net"])).isoformat()
        d = dict(stages=[], outcome="approved", fields=dict(invoice_number=h["number"], invoice_date=h["date"], po_number=h["po"], vendor_name=v["name"], currency="INR", subtotal=net, net=net, tax=total - net, total=total, service_period=h["period"], line_items=[], grounded={}),
            result=dict(decision="approve", code="approved", reason="Booked before InvoSync was set up.", also=[], codes=[], hard=[], risk=0, next=[], message=None, vendor=v["name"], vendor_id=v["id"], po=h["po"]), terms=dict(net=a["net"], label=T.label(a), source="vendor agreement", due=due, discount=None), fx=dict(base="INR", quote="INR", rate="1", total=total, kind="same", source="Same currency", effective=h["date"]))
        id = q("INSERT INTO runs(created, filename, sha, source, space, status, data) VALUES(?,?,?,'opening','main','done',?) RETURNING id", h["date"] + "T09:00:00+00:00", h["number"], "opening-" + h["number"], dump(d))[0]["id"]
        q("INSERT INTO ledger(run, status, data) VALUES(?,'booked',?)", id, dump(dict({k: h[k] for k in ("vendor", "number", "date", "po", "period", "lines")}, currency="INR")))
        if h["paid"]: q("INSERT INTO payments(run, amount, currency, paid_on, reference, discount, by_user, created) VALUES(?,?,?,?,?,'0','Opening balance',?)", id, str(h["paid"]), "INR", (date.fromisoformat(h["date"]) + timedelta(days=25)).isoformat(), "OB-" + h["number"], now())

    for h in seed.OFFERS:
        v = vs[h["vendor"]]; on = (today() - timedelta(days=h["ago"])).isoformat(); net = r2(D(h["qty"]) * D(h["price"])); total = r2(net * D("1.18")); a = T.parse(h["terms"]); due = (date.fromisoformat(on) + timedelta(days=a["net"])).isoformat()
        keep("po", h["po"], dict(po=h["po"], vendor=v["id"], date=(date.fromisoformat(on) - timedelta(days=15)).isoformat(), kind="goods", status="closed", currency="INR", terms=h["terms"], lines=[dict(desc=h["desc"], qty=h["qty"], unit=h["unit"], price=h["price"])]))
        d = dict(stages=[], outcome="approved", fields=dict(invoice_number=h["number"], invoice_date=on, po_number=h["po"], vendor_name=v["name"], currency="INR", subtotal=net, net=net, tax=total - net, total=total, line_items=[], grounded={}),
            result=dict(decision="approve", code="approved", reason="Booked before InvoSync was set up.", also=[], codes=[], hard=[], risk=0, next=[], message=None, vendor=v["name"], vendor_id=v["id"], po=h["po"]),
            terms=dict(net=a["net"], label=T.label(a), source="purchase order", due=due, discount=dict(T.discount(total, total, a["pct"], on, a["days"], due), days=a["days"], basis="total", source="purchase order", status="agreed")), fx=dict(base="INR", quote="INR", rate="1", total=total, kind="same", source="Same currency", effective=on))
        id = q("INSERT INTO runs(created, filename, sha, source, space, status, data) VALUES(?,?,?,'opening','main','done',?) RETURNING id", on + "T09:00:00+00:00", h["number"], "opening-" + h["number"], dump(d))[0]["id"]
        q("INSERT INTO ledger(run, status, data) VALUES(?,'booked',?)", id, dump(dict(vendor=v["id"], number=h["number"], date=on, po=h["po"], period=None, lines=[dict(po_line=0, desc=h["desc"], qty=h["qty"], price=h["price"])], currency="INR")))

def setup():
    with tx():
        auth.seed_users()
        if not one("SELECT version FROM policies LIMIT 1"): q("INSERT INTO policies(at, by_user, reason, data) VALUES(?,?,?,?)", now(), "InvoSync", "Starting policy", dump(P.DEFAULT))
        if not db.get_setting("org"): db.put_setting("org", seed.ORG)
        if not one("SELECT id FROM runs LIMIT 1"): opening()

# ---------- the process ----------
jobs: queue.Queue = queue.Queue()
def fresh_stages(): return [dict(key=k, status="waiting", findings=[]) for k in STAGES]

def start(name, pdf, source="upload", sample=None, space="main", quick=False, by="InvoSync", extra=None):
    if jobs.qsize() >= 60: bad("Sixty invoices are already waiting. Let some finish first.", 429)
    d = dict(stages=fresh_stages(), pause=QUICK if quick else PAUSE, received_by=by, mail=extra)
    with tx():
        id = q("INSERT INTO runs(created, filename, sha, source, space, sample, status, pdf, data) VALUES(?,?,?,?,?,?,'queued',?,?) RETURNING id", now(), name[:200], hashlib.sha256(pdf).hexdigest(), source, space, sample, pdf, dump(d))[0]["id"]
        if space == "main": log("invoice_received", by, id, name, after=source)
    jobs.put(id); return id
def start_mail(name, pdf, info):
    """An invoice from the mailbox is saved in its vendor's folder first, and then read from there."""
    m = dict(sender=info["sender"], subject=info["subject"], received=info["received"])
    try: p, how = inbox.keep(name, pdf, m, records("vendor")); pdf = p.read_bytes(); m.update(saved=f"{inbox.folder().name}/{p.parent.name}/{p.name}", folder=p.parent.name, filed_by=how); log("email_saved", ref=m["sender"][:120], after=m["saved"])
    except OSError as e: m["saved"] = None; print("could not save", name, e)   # a full or read-only disk should not stop the invoice
    return start(name, pdf, "email", quick=True, extra=m)

def process(id):
    r = one("SELECT * FROM runs WHERE id=?", id)
    if not r or r["status"] != "queued": return
    d, sha = load(r), r["sha"]; space, again = d["space"], d.pop("recheck", None); pdf = db.blob(r["pdf"]); pol = P.current(); company = org(); day0 = today(); t0 = time.perf_counter()
    d["policy"] = pol; vs, ps = (copy.deepcopy(seed.VENDORS), copy.deepcopy(seed.POS)) if space == "lab" else (records("vendor"), records("po")); box = {}
    c = E.Case(pol, company, vs, ps, ledger(space, id), lambda cur: FX.get(cur, company["currency"], pol, (box.get("f") or {}).get("invoice_date"), day0))
    def note(event, **k):
        if space == "main": log(event, run=id, **k)
    def stage(key, fn):
        s = next(s for s in d["stages"] if s["key"] == key); s["status"] = "running"; save(id, d, "running"); c.stage = key
        if d.get("pause"): time.sleep(d["pause"])
        t = time.perf_counter(); fn(); s["ms"] = round((time.perf_counter() - t) * 1000); s["findings"] = [x for x in c.findings if x["stage"] == key]
        lv = {x["level"] for x in s["findings"]}; s["status"] = next((k for k in ("reject", "hold", "note") if k in lv), "pass"); save(id, d, "running")
    def skip(why, *keys):
        for s in d["stages"]:
            if s["key"] in keys: s["status"], s["why"] = "skipped", why
    def s_open():
        if again: c.add("pass", "opened", "Already opened. Checking again with the latest records and corrections."); box["doc"] = d["doc"]; return
        doc = box["doc"] = reader.open_document(pdf); q("UPDATE runs SET image=? WHERE id=?", doc["images"][0], id); d["image"] = True
        c.add("pass", "opened", f"{doc['pages']} page{'s' * (doc['pages'] > 1)}. " + ("Scanned image with no text, so it needs the AI reader." if doc["scanned"] else "Digital PDF with readable text."))
    def s_read():
        if again:
            f = box["f"] = copy.deepcopy(d["read"]); n = len(d.get("corrections") or [])
            for x in d.get("corrections") or []:
                k = x["field"].split(".")
                if k[0] == "line": f["line_items"][int(k[1])][k[2]] = x["after"]
                else: f[k[0]] = x["after"]; f["grounded"][k[0]] = True
            d["fields"] = f; c.add("note" if n else "pass", "corrected" if n else "read", f"Using the first reading with {n} correction{'s' * (n != 1)} made by a person." if n else "Using the first reading."); return
        t = time.perf_counter(); doc = box["doc"]; f, used, warn = reader.read(pdf, doc); ai = used.startswith("AI"); box["f"] = d["fields"] = f; d["read"] = copy.deepcopy(f); d["reader"] = used; n = sum(1 for k in reader.FIELDS if f.get(k) not in (None, "")); g = f["grounded"]
        d["doc"] = dict(scanned=doc["scanned"], pages=doc["pages"], text="\n".join([l for l in doc["text"].splitlines() if l.strip()][:4]))
        d["report"] = dict(kind="scan" if doc["scanned"] else "digital", method="ai_twice" if f.get("checked") == "second reading" else "ai" if ai else "built_in", model=reader.MODEL if ai else None, ms=round((time.perf_counter() - t) * 1000), second=f.pop("second", None), disagree=[k for k, ok in g.items() if not ok], missing=[k for k in ("vendor_name", "vendor_tax_id", "invoice_number", "invoice_date", "po_number", "currency", "total", "bank_account", "payment_terms") if f.get(k) in (None, "")], found=n, verified=sum(g.values()), of=len(g), warning=warn)
        c.add("pass", "read", f"{used} found {n} details and {len(f['line_items'])} line item{'s' * (len(f['line_items']) != 1)}. {sum(g.values())} of {len(g)} {'matched on a second reading' if f.get('checked') == 'second reading' else 'were found again in the page text'}."); note("extraction_done", after=used)
        if warn: c.add("note", "fallback", warn); note("ai_failed", reason=warn)
    try:
        stage("open", s_open); stage("read", s_read); f, doc = box["f"], box["doc"]; v = po = tm = fx = None; rows = []
        stage("document", lambda: E.check_document(c, f))
        def s_vendor(): box["v"] = E.check_vendor(c, f, doc["text"], doc["scanned"])
        stage("vendor", s_vendor); v = box["v"]
        if v: note("vendor_matched", ref=v["id"], after=v["name"])
        if c.at("reject"): skip("Not needed. The invoice is already rejected.", "duplicates", "po", "compare", "terms")
        elif not v: skip("Needs a known vendor first.", "duplicates", "po", "compare", "terms")
        else:
            stage("duplicates", lambda: E.check_duplicates(c, f, v))
            if any(x["code"] in ("duplicate", "near_duplicate") for x in c.findings): note("duplicate_found", ref=next(x["data"]["other"] for x in c.findings if x["code"] in ("duplicate", "near_duplicate")))
            if c.at("reject"): skip("Not needed. This invoice is already in the system.", "po", "compare", "terms")
            else:
                def s_po(): box["po"] = E.find_po(c, f, v)
                stage("po", s_po); po = box["po"]
                if po:
                    note("po_matched", ref=po["po"])
                    def s_cmp(): d["compare"] = E.compare(c, f, po)
                    stage("compare", s_cmp); rows = d["compare"]
                else: d["compare"] = []; skip("Needs a purchase order first.", "compare")
                def s_terms(): box["t"] = E.check_terms(c, f, v, po)
                stage("terms", s_terms); tm, fx = box["t"]
                if fx and fx["kind"] != "same": note("fx_applied", ref=f"{fx['base']}/{fx['quote']}", after=dict(rate=str(fx["rate"]), date=fx["effective"], source=fx["source"]))
        d["terms"], d["fx"] = tm, fx
        if not fx and f.get("total") and f.get("currency") == company["currency"]: d["fx"] = dict(base=f["currency"], quote=f["currency"], rate="1", total=r2(f["total"]), kind="same", source="Same currency", effective=day0.isoformat())
        def s_dec(): d["result"] = dict(E.decide(c, f, v, po, rows, tm, fx), vendor=v and v["name"], vendor_id=v and v["id"], po=po and po["po"])
        stage("decide", s_dec); x = d["result"]; next(s for s in d["stages"] if s["key"] == "decide")["status"] = {"approve": "pass"}.get(x["decision"], x["decision"])
        d["outcome"] = {"approve": "approved", "hold": "hold", "reject": "rejected"}[x["decision"]]; d["ms"] = round((time.perf_counter() - t0) * 1000); d["decided"] = now()
        with tx():   # a reset may have happened while this ran
            if not one("SELECT 1 AS x FROM runs WHERE id=? AND sha=?", id, sha): return
            if space == "main":
                q("DELETE FROM ledger WHERE run=?", id)
                if x["decision"] != "reject" and v and f.get("invoice_date") and f.get("invoice_number"):
                    lines = [dict(po_line=y["src"], po=y["po"], desc=y["po_description"] or y["description"], qty=y["qty"], price=D(y["rate"]) if f["currency"] == (po and po["currency"]) else D(i["rate"]) / D(f["factor"])) for y, i in zip(rows, f["line_items"])] or [dict(po_line=None, desc=i["description"], qty=i["qty"] or 1, price=D(i["rate"] or i["amount"]) / D(f["factor"])) for i in f["line_items"]]
                    q("INSERT INTO ledger(run, status, data) VALUES(?,?,?)", id, "booked" if x["decision"] == "approve" else "held", dump(dict(vendor=v["id"], number=f["invoice_number"], date=f["invoice_date"], po=po and po["po"], period=f.get("service_period"), currency=f["currency"], lines=lines)))
                log({"approve": "invoice_approved", "hold": "invoice_held", "reject": "invoice_rejected"}[x["decision"]], run=id, ref=f.get("invoice_number"), after=f"policy version {pol['version']}", reason=x["reason"]); q("UPDATE inbox SET status='done' WHERE run=?", id)
            if space == "main" and company.get("auto_notify") and mailer.provider(): d["tell"] = True
            save(id, d, "done")
    except reader.UnreadableFile as e: fail(id, d, str(e))
    except Exception as e: traceback.print_exc(); fail(id, d, f"This step failed unexpectedly ({type(e).__name__}). Nothing was booked. Run it again or handle it by hand.")

def fail(id, d, msg):
    for s in d["stages"]:
        if s["status"] == "running": s["status"] = "reject"; s["findings"] = [dict(level="reject", text=msg, code="error", data={})]
        elif s["status"] == "waiting": s["status"], s["why"] = "skipped", "Stopped before this step."
    with tx():
        d["error"], d["outcome"] = msg, "error"; save(id, d, "error"); q("UPDATE inbox SET status='failed', error=? WHERE run=?", msg, id)
        if d["space"] == "main": log("processing_failed", run=id, reason=msg)

mailer.contacts = lambda: org()["contacts"]
def people(*who): c = org()["contacts"]; return ", ".join(c[k] for k in who if c.get(k))
def send_auto(d, m, by="InvoSync", unique=""):
    try:
        if mailer.queue(d and d["id"], m["kind"], m["to"], m["subject"], m["body"], by, unique): log("email_queued", by, d and d["id"], m["to"], after=m["subject"])
    except ValueError: pass   # an address that can't be used never stops the work
def tell_vendor(d, by="InvoSync"):
    k = next((k for k in mailer.suggest(d) if k in ("vendor_approved", "vendor_rejected")), None)   # never after a suspected fraud
    if k: send_auto(d, mailer.draft(k, d, vendor_of(d), org(), by), by, f"auto:{d['id']}:{k}:{d['decided']}:{(d.get('review') or {}).get('at', '')}")
def announce(d, by="InvoSync"):
    """One decision: tell the manager and the administrator, the AP team if it is final, and the vendor."""
    k = next(k for k in mailer.suggest(d) if k.startswith("manager_")); m = mailer.draft(k, d, None, org(), by)
    if d["outcome"] != "hold": m["to"] = people("manager", "admin", "ap")
    send_auto(d, m, by, f"auto:{d['id']}:{k}:{d['decided']}:{(d.get('review') or {}).get('at', '')}")
def send_updates():
    """Runs when the queue is empty. One invoice gets its own email. A batch gets a single summary, so nobody receives ten."""
    with tx():
        ds = [d for d in map(load, q(f"SELECT {COLS} FROM runs WHERE space='main' AND status='done' AND data LIKE ? ORDER BY id", '%"tell": true%')) if d.get("tell")]
        if not ds: return
        for d in ds: d.pop("tell"); save(d["id"], d, "done")
        if len(ds) == 1: announce(ds[0])
        else:
            g = {o: [d for d in ds if d["outcome"] == o] for o in ("hold", "approved", "rejected")}; names = dict(hold="need your approval", approved="approved", rejected="rejected"); o = org()
            line = lambda i, d: f"{i}. {num_of(d)}, {d['result'].get('vendor') or d['fields'].get('vendor_name') or 'unknown vendor'}, {E.money(d['fields'].get('total'), d['fields']['currency'])}" + ("" if d["outcome"] == "approved" else f"\n   {d['result']['reason']}")
            text = "\n\n".join(f"{names[k].capitalize()} ({len(v)})\n" + "\n".join(line(i, d) for i, d in enumerate(v[:15], 1)) + (f"\nAnd {len(v) - 15} more." if len(v) > 15 else "") for k, v in g.items() if v)
            send_auto(None, dict(kind="summary", to=people("manager", "admin", "ap"), subject=f"{len(ds)} invoices checked: " + ", ".join(f"{len(v)} {names[k]}" for k, v in g.items() if v), body=f"Hello,\n\n{len(ds)} invoices have been checked.\n\n{text}\n\nOpen the ones waiting for you: {mailer.link(0).split(': ')[1].split('/app#')[0]}/app#/requests\n\nThank you,\nInvoSync\nAccounts Payable\n{o['name']}"), unique=f"summary:{ds[0]['id']}:{ds[-1]['id']}:{ds[-1]['decided']}")
        for d in ds:
            if d["source"] != "sample": tell_vendor(d)   # practice invoices don't write to vendors by themselves
def vendor_of(d): return next((v for v in records("vendor") if v["id"] == (d.get("result") or {}).get("vendor_id")), None)

def reminders():
    """Due and overdue payments, and discounts about to end. Each is sent once per period."""
    pol = P.current(); o = org(); t = today(); n = 0
    for x in payables(t)["rows"]:
        d = get(x["id"]); jobs_ = []
        if x["days"] >= -pol["due_alert_days"]: jobs_.append(("payment_due", f"due:{x['id']}:{t.toordinal() // pol['reminder_every_days']}"))
        if x["discount"] and x["discount"]["state"] == "expiring": jobs_.append(("discount_expiring", f"disc:{x['id']}:{x['discount']['deadline']}"))
        for k, unique in jobs_:
            m = mailer.draft(k, d, None, o)
            if mailer.queue(x["id"], k, m["to"], m["subject"], m["body"], "InvoSync", unique): n += 1; log("email_queued", run=x["id"], ref=m["to"], after=m["subject"])
    return n

def worker():
    news = True
    while True:
        try: id = jobs.get(timeout=float(os.environ.get("QUIET_SECONDS", "2")) if news else None)
        except queue.Empty:
            news = False
            try: send_updates()
            except Exception: traceback.print_exc()
            continue
        process(id); news = True
def postman():
    while True:
        mailer.wake.wait(30); mailer.wake.clear()
        try: mailer.send_waiting(log)
        except Exception: traceback.print_exc()
syncing = threading.Lock()
def collect(actor="InvoSync", days=None):
    if not inbox.ready(): raise ValueError("No mailbox is connected yet. Add GMAIL_ADDRESS and GMAIL_APP_PASSWORD to the .env file and restart.")
    if not syncing.acquire(blocking=False): raise ValueError("A sync is already running.")
    same = lambda: q("SELECT count(*) AS n FROM inbox WHERE status='duplicate'")[0]["n"]; before = same()
    try: r = inbox.sync(start_mail, db.get_setting("inbox_from"), days, ZoneInfo(org()["timezone"])); r["already"] += same() - before
    except ValueError: raise
    except Exception as e: db.put_setting("inbox_state", dict(at=now(), ok=False, error=inbox.why(e))); log("inbox_failed", actor, reason=inbox.why(e)); raise ValueError(inbox.why(e))
    finally: syncing.release()
    db.put_setting("inbox_state", dict(at=now(), ok=True, **r)); (actor != "InvoSync" or r["messages"]) and log("inbox_synced", actor, after=f"{r['messages']} new messages, {r['invoices']} invoices" + (f", {days[0]} to {days[1]}" if days else "")); return r
def routine():
    o = org()
    last = db.get_setting("inbox_state") or {}; stuck = last.get("ok") is False and (datetime.now(timezone.utc) - datetime.fromisoformat(last["at"])).total_seconds() < 600   # after a refusal, wait ten minutes
    if o.get("auto_inbox") and inbox.ready() and not stuck: collect()
    if o.get("auto_remind") and mailer.provider(): reminders()
def clock():
    """Runs while the app is awake. A free server sleeps, so for round-the-clock work an outside scheduler should call /api/tick."""
    last = 0
    while True:
        time.sleep(float(os.environ.get("CLOCK_SECONDS", "15")))
        try:
            if time.time() - last >= 60 * int(org().get("inbox_minutes", 10)): last = time.time(); routine()
        except Exception as e: print("routine:", e)

db.migrate(); setup()
for _r in q(f"SELECT {COLS} FROM runs WHERE status IN ('queued','running') ORDER BY id"):   # carry on with anything a restart interrupted
    _d = load(_r); _d["stages"] = fresh_stages(); save(_d["id"], _d, "queued"); jobs.put(_d["id"])
for _f in (worker, postman, clock): threading.Thread(target=_f, daemon=True).start()

# ---------- asking for approval ----------
# An analyst can ask for any change. Nothing happens until a manager or administrator agrees. They can make changes directly.
# Settings and rules are different: only an administrator can agree to those. Start fresh needs nobody, because all data here is invented.
ACTIONS = {}
ADMIN_ONLY = ("settings", "policy")
def level(kind): return 3 if kind in ADMIN_ONLY else 2
def ask_first(kind, title, look, diff):
    """Marks an action that an analyst may only request. look: the record it touches. diff: what would change, for the person deciding."""
    def wrap(fn): ACTIONS[kind] = (fn, title, look, diff); return fn
    return wrap
class Undo(Exception): pass
def stamp(x): return hashlib.sha256(dump(x).encode()).hexdigest()
def act(kind, target, b, u):
    fn, title, look, diff = ACTIONS[kind]
    if auth.RANK[u["role"]] >= level(kind): return fn(target, b, u)
    why = reason(b); old = look(target)
    try:
        with tx(): fn(target, b, dict(u)); raise Undo()   # try it and undo it, so mistakes show up now and not after approval
    except Undo: pass
    if kind in ("settings", "policy") and not diff(old, b): bad("Nothing has changed.")
    with tx():
        if q("SELECT 1 AS x FROM requests WHERE kind=? AND target=? AND status='waiting'", kind, str(target or "")) and target: bad("A request like this is already waiting for approval.", 409)
        id = q("INSERT INTO requests(at, kind, target, title, changes, body, seen, reason, by_id, by_user, status) VALUES(?,?,?,?,?,?,?,?,?,?,'waiting') RETURNING id", now(), kind, str(target or ""), title(old, b), dump(diff(old, b)), dump(b), stamp(old), why, u["id"], u["name"])[0]["id"]; log("approval_asked", u["name"], int(target) if kind in RUN_KINDS else None, title(old, b), reason=why)
    changes = [f"{re.sub('^(f|ct)_', '', c['field']).replace('_', ' ').capitalize()}: {hush(c['field'], c['before'])} -> {hush(c['field'], c['after'])}" for c in diff(old, b)]; run = int(target) if kind in RUN_KINDS else None
    tell("ask_admin" if kind in ADMIN_ONLY else "ask_manager", ("admin",) if kind in ADMIN_ONLY else ("manager", "admin"), f"Approval needed: {title(old, b)}", f"{u['name']} is asking you to approve this:\n\n{title(old, b)}\n" + "\n".join(changes) + f"\n\nReason: {why}\n\nNothing changes until you decide. Open Approvals in InvoSync to approve or decline.", run, f"ask:{id}", u["name"])
    return dict(request=id)
hush = lambda k, v: "none" if v in (None, "") else "ends " + str(v)[-4:] if k in ("account", "bank_account") else ", ".join(v) if isinstance(v, list) else v
def tell(kind, who, subject, text, run, unique, by):
    """Sends an email if email is set up. If it isn't, or the address isn't allowed, the work itself carries on."""
    o = org(); to = people(*who)
    if not mailer.provider() or not to: return
    try:
        if mailer.queue(run, kind, to, subject, f"Hello,\n\n{text}{mailer.link(run) if run else ''}\n\nThank you,\n{by}\n{o['name']}", by, unique): log("email_queued", by, run, to, after=subject)
    except ValueError: pass
RUN_KINDS = ("review", "correct", "payment", "schedule")
def show_request(r): return dict({k: r[k] for k in ("id", "at", "kind", "target", "title", "reason", "by_user", "status", "decided_by", "decided_at", "note")}, admin=r["kind"] in ADMIN_ONLY, changes=json.loads(r["changes"]), run=int(r["target"]) if r["kind"] in RUN_KINDS else None)
def asked(): return {int(r["target"]) for r in q("SELECT target FROM requests WHERE status='waiting' AND kind='review'")}
@app.get("/api/requests")
def requests_(u=Depends(analyst)):
    mine = auth.RANK[u["role"]] < 2; rows = q("SELECT * FROM requests ORDER BY id DESC LIMIT 200"); return [dict(show_request(r), mine=r["by_id"] == u["id"]) for r in rows if not mine or r["by_id"] == u["id"]]
@app.post("/api/requests/{id}/decide")
def decide_request(id: int, b: dict, u=Depends(analyst)):
    with tx():
        r = one("SELECT * FROM requests WHERE id=?", id) or bad("There is no such request.", 404); ok = b.get("ok"); note = str(b.get("reason") or "").strip()[:300]
        if r["status"] != "waiting": bad("This request has already been decided.", 409)
        if r["by_id"] == u["id"]:
            if ok or not b.get("cancel"): bad("Someone else has to approve your request.", 403)
            q("UPDATE requests SET status='cancelled', decided_by=?, decided_at=? WHERE id=?", u["name"], now(), id); log("approval_cancelled", u["name"], ref=r["title"]); return dict(ok=True)
        if auth.RANK[u["role"]] < 2: bad("Only a finance manager or an administrator can decide this.", 403)
        if auth.RANK[u["role"]] < level(r["kind"]): bad("Only an administrator can decide this.", 403)
        if not ok and len(note) < 5: bad("Write a short reason, so the analyst knows why.")
        fn, title, look, _ = ACTIONS[r["kind"]]; target = int(r["target"]) if r["kind"] in RUN_KINDS else r["target"] or None
        if ok:
            if stamp(look(target)) != r["seen"]: bad("This record has changed since the request was made. Say no, and ask for a new one.", 409)
            fn(target, json.loads(r["body"]), dict(u, name=f"{r['by_user']}, approved by {u['name']}"))
        q("UPDATE requests SET status=?, decided_by=?, decided_at=?, note=? WHERE id=?", "approved" if ok else "declined", u["name"], now(), note, id); log("approval_given" if ok else "approval_declined", u["name"], int(r["target"]) if r["kind"] in RUN_KINDS else None, r["title"], reason=note or None)
    word = "Approved" if ok else "Declined"
    if not (ok and r["kind"] == "review" and org().get("auto_notify")):   # an approved or rejected invoice has already sent its own update
        tell("ask_result", ("ap",), f"Request {word.lower()}: {r['title']}", f"{u['name']} has {word.lower()} the request from {r['by_user']}:\n\n{r['title']}" + (f"\n\nReason: {note}" if note else ""), int(r["target"]) if r["kind"] in RUN_KINDS else None, f"answer:{id}:{now()}", u["name"])
    return dict(ok=True)
num_of = lambda d: d["fields"].get("invoice_number") or d["filename"]
def look_run(id): d = get(id); return {k: d.get(k) for k in ("fields", "outcome", "decided", "review", "scheduled", "filename", "result")} | dict(paid=str(paid(id)[1]))
def look_vendor(id): return find_vendor(id) if id else None
def look_po(no): return next((p for p in records("po") if p["po"] == no), None) if no else None
def shown(v): return {True: "On", False: "Off"}.get(v, v) if isinstance(v, bool) else ", ".join(f"{k} {x}" for k, x in v.items()) or None if isinstance(v, dict) else v
def org_diff(old, b):
    new = {k: v for k, v in b.items() if k in old and k != "contacts"}; out = [dict(field=k, before=shown(old[k]), after=shown(v)) for k, v in new.items() if str(old[k]) != str(v)]; c = b.get("contacts") or {}
    return out + [dict(field="ct_" + k, before=v, after=c[k]) for k, v in old["contacts"].items() if k in c and c[k] != v]
def policy_diff(old, b): new = P.validate(b.get("values") or {}); return [dict(field="f_" + k, before=shown(old.get(k)), after=shown(v)) for k, v in new.items() if old.get(k) != v]
def changed(old, new, keys): return [dict(field=k, before=(old or {}).get(k), after=new.get(k)) for k in keys if k in new and str((old or {}).get(k) or "") != str(new.get(k) or "")]

# ---------- payments ----------
def paid(id): p = q("SELECT * FROM payments WHERE run=? ORDER BY id", id); return p, sum((D(x["amount"]) for x in p), D(0)), sum((D(x["discount"]) for x in p), D(0))
def pay_state(d, blocked=()):
    if d.get("outcome") == "rejected" or d.get("outcome") == "error": return "not_eligible"
    if d.get("outcome") != "approved" or (d["result"].get("vendor_id") in blocked): return "blocked"
    _, a, x = paid(d["id"]); left = D(d["fields"]["total"]) - a - x; return "paid" if left <= 0 else "partial" if a else "scheduled" if d.get("scheduled") else "unpaid"
def offer(d, t, pol, state):
    """Where an early payment discount stands today."""
    x = (d.get("terms") or {}).get("discount")
    if not x: return None
    days = (date.fromisoformat(x["deadline"]) - t).days; _, a, got = paid(d["id"])
    s = "captured" if got else "review" if x["status"] == "review" or d["outcome"] == "hold" else "not_eligible" if state in ("not_eligible", "blocked") or a else "expired" if days < 0 else "expiring" if days <= pol["discount_alert_days"] else "available"
    y = x.get("yearly"); worth = y is not None and D(y) > D(pol["funding_cost_pct"]); rate = D((d.get("fx") or {}).get("rate") or 0)
    return dict(x, state=s, days_left=days, funding=pol["funding_cost_pct"], worth=worth, amount_rep=r2(D(x["amount"]) * rate), got=got)

def payables(t):
    pol = P.current(); blocked = {v["id"] for v in records("vendor") if v["status"] != "approved"}; rows, held, offers = [], [], []
    for r in q(f"SELECT {COLS} FROM runs WHERE space='main' AND status='done' ORDER BY id"):
        d = load(r); f, tm, fx = d["fields"], d.get("terms") or {}, d.get("fx"); st = pay_state(d, blocked); base = dict(id=d["id"], number=f.get("invoice_number"), vendor=d["result"].get("vendor") or f.get("vendor_name"), currency=f.get("currency"), total=D(f.get("total")), due=tm.get("due"), terms=tm.get("label"), state=st, outcome=d["outcome"], code=d["result"]["code"], scheduled=d.get("scheduled")); o = offer(d, t, pol, st)
        if o: offers.append(dict(base, discount=o))
        if not tm.get("due"): continue
        days, b = T.bucket(tm["due"], t); base.update(days=days, bucket=b, discount=o)
        if d["outcome"] == "hold": held.append(dict(base, rep=D(fx["total"]) if fx else None))
        elif d["outcome"] == "approved" and st != "paid":
            _, a, x = paid(d["id"]); left = D(f["total"]) - a - x; rows.append(dict(base, paid=a, left=left, rep=r2(left * D(fx["rate"]))))
    s = lambda it: sum((x["rep"] for x in it), D(0)); by = {}
    for x in rows: by[x["vendor"]] = by.get(x["vendor"], D(0)) + x["rep"]
    live = [x for x in offers if x["discount"]["state"] in ("available", "expiring")]
    return dict(as_of=t.isoformat(), currency=org()["currency"], rows=sorted(rows, key=lambda x: x["due"]), held=sorted(held, key=lambda x: x["due"]), offers=sorted(offers, key=lambda x: x["discount"]["deadline"]), buckets=[dict(key=b, total=s([x for x in rows if x["bucket"] == b]), n=sum(x["bucket"] == b for x in rows)) for b in T.BUCKETS],
        totals=dict(outstanding=s(rows), due7=s([x for x in rows if -7 <= x["days"] <= 0]), due30=s([x for x in rows if -30 <= x["days"] <= 0]), overdue=s([x for x in rows if x["days"] > 0]), held=sum((x["rep"] or D(0) for x in held), D(0)), possible=sum((x["discount"]["amount_rep"] for x in live), D(0)), captured=r2(sum((x["discount"]["amount_rep"] for x in offers if x["discount"]["state"] == "captured"), D(0)))), vendors=sorted(([k, v] for k, v in by.items()), key=lambda x: -x[1]))

# ---------- lists ----------
def brief(d, blocked):
    f, r, fx, tm = d.get("fields") or {}, d.get("result") or {}, d.get("fx") or {}, d.get("terms") or {}
    return dict(id=d["id"], status=d["status"], outcome=d.get("outcome"), step=next((s["key"] for s in d["stages"] if s["status"] == "running"), None), filename=d["filename"], source=d["source"], sample=d["sample"], created=d["created"], number=f.get("invoice_number"), vendor=r.get("vendor") or f.get("vendor_name"), date=f.get("invoice_date"), po=r.get("po") or f.get("po_number"), currency=f.get("currency"), total=f.get("total"), rep=fx.get("total"),
        code=r.get("code"), codes=r.get("codes") or [], reason=d.get("error") or r.get("reason"), method=(d.get("report") or {}).get("method"), due=tm.get("due"), pay=pay_state(d, blocked) if d["status"] == "done" else None, risk=r.get("risk", 0), assigned=d.get("assigned"), decided=d.get("decided"), ms=d.get("ms"), hard=bool(r.get("hard")), next=(r.get("next") or [None])[0], reviewed=bool(d.get("review")), discount_by=((tm.get("discount") or {}).get("deadline")))
def runs(space="main"):
    blocked = {v["id"] for v in records("vendor") if v["status"] != "approved"}; return [brief(load(r), blocked) for r in q(f"SELECT {COLS} FROM runs WHERE space=? ORDER BY id DESC LIMIT 500", space)]
def urgency(x, t, lim):
    """How soon someone should look: what is wrong (up to 50), the amount (20), the due date (15), a discount about to end (10), time waiting (5)."""
    due = (date.fromisoformat(x["due"]) - t).days if x["due"] else 99; wait = (t - date.fromisoformat(x["created"][:10])).days; dl = (date.fromisoformat(x["discount_by"]) - t).days if x["discount_by"] else 99
    return x["risk"] * 10 + min(20, int(D(x["rep"] or 0) / max(lim, D(1)) * 20)) + (15 if due <= 0 else 8 if due <= 7 else 0) + (10 if 0 <= dl <= 5 else 0) + min(5, max(0, wait))
def me(u): return dict(name=u["name"], email=u["email"], role=u["role"])

@app.get("/api/session")
def session(request: Request):
    try: u = me(auth.user(request))
    except HTTPException: u = None
    return dict(user=u, language=org()["language"], demo=[dict(email=e, name=n, role=r, open=auth.one_click(r), ready=auth.one_click(r) or bool(auth.SECRET.get(r))) for e, n, r in auth.DEMO])
@app.post("/api/login")
async def login(request: Request):
    auth.limit(request, "login", 12); b = await request.json(); t, u = auth.sign_in(b.get("email"), b.get("password")); r = JSONResponse(dict(user=me(u))); r.set_cookie("invosync", t, max_age=auth.HOURS * 3600, httponly=True, samesite="lax", secure=auth.ONLINE); return r
@app.post("/api/logout")
def logout(request: Request):
    q("DELETE FROM sessions WHERE token=?", hashlib.sha256((request.cookies.get("invosync") or "").encode()).hexdigest()); r = JSONResponse(dict(ok=True)); r.delete_cookie("invosync"); return r

@app.get("/api/state")
def state(u=Depends(analyst)):
    o = org(); rs = runs(); lim = D(P.current()["auto_approve_limit"]); t = today()
    for x in rs: x["urgency"] = urgency(x, t, lim) if x["outcome"] == "hold" else 0
    return dict(user=me(u), org=o, today=t.isoformat(), runs=rs, policy=P.current()["version"], asks=sum(auth.RANK[u["role"]] >= level(r["kind"]) for r in q("SELECT kind FROM requests WHERE status='waiting'")) + sum(x["outcome"] == "hold" and x["id"] not in asked() for x in rs) if auth.RANK[u["role"]] > 1 else 0, busy=sum(x["status"] in ("queued", "running") for x in rs), connect=dict(ai=reader.ai_enabled(), model=reader.MODEL, email=mailer.provider(), inbox=inbox.ready(), database="PostgreSQL" if db.PG else "SQLite file", lasting=db.PG or not auth.ONLINE))

@app.get("/api/overview")
def overview(start: str = "", end: str = "", u=Depends(analyst)):
    rs = [x for x in runs() if x["source"] != "opening" and (not start or x["created"][:10] >= start) and (not end or x["created"][:10] <= end)]; done = [x for x in rs if x["status"] == "done"]; s = lambda f: r2(sum((D(x["rep"]) for x in done if f(x)), D(0))); p = payables(today()); kinds = {}; extra = D(0)
    for x in done:
        if x["outcome"] != "approved" or x["reviewed"]:
            if x["code"] not in ("approved",): kinds[x["code"]] = kinds.get(x["code"], 0) + 1
        if {"over_po", "price"} & set(x["codes"]):
            d = get(x["id"]); k = D((d.get("fx") or {}).get("rate") or 0)
            for st in d["stages"]:
                for y in st["findings"]:
                    if y["code"] == "over_po": extra += D(y["data"]["value"]) * k
                    if y["code"] == "price": extra += D(y["data"]["over"]) * k
    pays = {k: dict(n=0, amount=D(0)) for k in ("unpaid", "partial", "paid", "overdue")}; owed = {x["id"]: x for x in p["rows"]}
    for x in runs():
        k = {"scheduled": "unpaid"}.get(x["pay"], x["pay"])
        if k in pays: pays[k]["n"] += 1; pays[k]["amount"] += D(x["rep"]) if k == "paid" else owed[x["id"]]["rep"] if x["id"] in owed else D(0)
    pays["overdue"] = dict(n=sum(x["days"] > 0 for x in p["rows"]), amount=p["totals"]["overdue"])
    return dict(pays=pays, offers=[x for x in p["offers"] if x["discount"]["state"] in ("available", "expiring")][:8], owed=p["rows"][:6], currency=org()["currency"], total=len(done), approved=sum(x["outcome"] == "approved" for x in done), hold=sum(x["outcome"] == "hold" for x in done), rejected=sum(x["outcome"] == "rejected" for x in done), failed=sum(x["status"] == "error" for x in rs), approved_value=s(lambda x: x["outcome"] == "approved"), waiting_value=s(lambda x: x["outcome"] == "hold"), duplicate_value=s(lambda x: {"duplicate", "near_duplicate"} & set(x["codes"])), excess=r2(extra),
        avg_ms=round(sum(x["ms"] or 0 for x in done) / len(done)) if done else None, ai=sum(str(x["method"]).startswith("ai") for x in done), email=sum(x["source"] == "email" for x in done), kinds=sorted(kinds.items(), key=lambda x: -x[1]), payables=p["totals"], buckets=p["buckets"], overdue_n=sum(x["days"] > 0 for x in p["rows"]), upcoming=[x for x in p["rows"] if x["days"] <= 0][:5], activity=q("SELECT * FROM audit ORDER BY id DESC LIMIT 8"))

# ---------- invoices ----------
@app.post("/api/upload")
async def upload(request: Request, file: UploadFile = File(...), quick: bool = False, new_only: bool = False, u=Depends(analyst)):
    auth.limit(request, "upload", 40); pdf = await file.read(BIG + 1)
    if len(pdf) > BIG: bad("This file is larger than 8 MB.", 413)
    if not pdf.startswith(b"%PDF"): bad("Only PDF files can be processed.")
    if new_only and one("SELECT 1 AS x FROM runs WHERE sha=? AND space='main' AND source<>'sample'", hashlib.sha256(pdf).hexdigest()): return dict(seen=True)   # a folder can be uploaded again and only new files are read
    return dict(id=start(pathlib.PurePath(file.filename or "invoice.pdf").name, pdf, quick=quick, by=u["name"]))
def sample_file(sid): return ROOT / "samples" / f"{sid}.pdf" if sid in {s["id"] for s in seed.SAMPLES} else bad("There is no test invoice with that name.", 404)
@app.post("/api/samples/{sid}")
def sample(sid: str, request: Request, lab: bool = False, quick: bool = False, u=Depends(analyst)): 
    auth.limit(request, "upload", 40)
    if not lab:   # running a practice invoice again replaces its earlier result, so it can be repeated
        with tx():
            for r in q("SELECT id FROM runs WHERE sample=? AND space='main'", sid):
                for t in ("ledger", "payments", "outbox"): q(f"DELETE FROM {t} WHERE run=?", r["id"])
                q("UPDATE requests SET status='cancelled' WHERE target=? AND status='waiting' AND kind IN ('review','correct','payment','schedule')", str(r["id"])); q("DELETE FROM runs WHERE id=?", r["id"])
    return dict(id=start(sid + ".pdf", sample_file(sid).read_bytes(), "sample", sid, "lab" if lab else "main", quick, u["name"]))
@app.get("/api/runs/{id}")
def run(id: int, u=Depends(analyst)):
    d = get(id); d.pop("read", None); v = vendor_of(d) if d["space"] == "main" else next((v for v in seed.VENDORS if v["id"] == (d.get("result") or {}).get("vendor_id")), None); blocked = {v["id"]} if v and v["status"] != "approved" else set(); t = today()
    if d["status"] == "done":
        p, a, x = paid(id); st = pay_state(d, blocked) if d["space"] == "main" else None; o = offer(d, t, P.current(), st)
        d.update(vendor=v, purchase_order=next((p_ for p_ in records("po") if p_["po"] == d["result"].get("po")), None), pay=dict(state=st, payments=p, paid=a, discount=x, left=D(d["fields"].get("total")) - a - x) if d["space"] == "main" else None, offer=o, mail_kinds=mailer.suggest(d, u["role"]) if d["space"] == "main" else [])
    d["asks"] = [dict(show_request(r), mine=r["by_id"] == u["id"]) for r in q("SELECT * FROM requests WHERE target=? AND status='waiting' AND kind IN ('review','correct','payment','schedule')", str(id))]; d["audit"] = q("SELECT * FROM audit WHERE run=? ORDER BY id", id); d["emails"] = q("SELECT id, kind, recipient, subject, body, status, error, created, sent, by_user FROM outbox WHERE run=? ORDER BY id DESC", id); return json.loads(dump(d))
@app.get("/api/runs/{id}/{what}")
def file(id: int, what: str, u=Depends(analyst)):
    if what not in ("pdf", "image"): bad("Not found.", 404)
    r = one(f"SELECT {what} AS x FROM runs WHERE id=?", id); x = r and db.blob(r["x"]); return Response(x, media_type="application/pdf" if what == "pdf" else "image/png", headers={"Content-Disposition": "inline", "Cache-Control": "private, max-age=3600"}) if x else bad("There is no file for this invoice.", 404)
def reason(b): r = str(b.get("reason") or "").strip(); return r[:500] if len(r) >= 5 else bad("Write a short reason. It is kept in the audit trail.")
def held(id):
    d = get(id)
    if d["space"] != "main" or d["status"] != "done" or d["outcome"] != "hold": bad("This invoice is not waiting for review.", 409)
    return d

@app.post("/api/runs/{id}/review")
def api_review(id: int, b: dict, u=Depends(analyst)): return act("review", id, b, u)
@ask_first("review", lambda d, b: f"{'Approve' if b.get('action') == 'approve' else 'Reject'} invoice {num_of(d)}", look_run, lambda d, b: [dict(field="status", before="On hold", after="Approved" if b.get("action") == "approve" else "Rejected")])
def review(id, b, u):
    with tx():
        d = held(id); why = reason(b); r = d["result"]; act = b.get("action")
        if act not in ("approve", "reject"): bad("Choose approve or reject.")
        if act == "approve":
            v = vendor_of(d)
            if v and v["status"] != "approved": bad("This vendor is blocked, so the invoice cannot be approved. An administrator has to unblock the vendor first.", 409)
            if r["hard"]: bad(f"This cannot be approved because {r['blocked']}. Fix that first and check again, or reject it.", 409)
            ps = E.lookup(records("po"), r["po"]); po = E.join(ps) if ps else None; others = ledger(without=id); used = {}
            for y in d.get("compare") or []:
                if y["po_line"] is None: continue
                used[y["po_line"]] = used.get(y["po_line"], D(0)) + D(y["qty"])
            for i, n in used.items():
                if n > D(po["lines"][i]["qty"]) - E.billed(po, i, others) + D(P.current()["qty_tolerance"]): bad(f"Another invoice has used {E.source(po, i)[0]} since this one was checked, and there is not enough left. Check it again.", 409)
            q("UPDATE ledger SET status='booked' WHERE run=?", id)
        else: q("DELETE FROM ledger WHERE run=?", id)
        d["review"] = dict(action=act, note=why, at=now(), by=u["name"]); d["outcome"] = "approved" if act == "approve" else "rejected"; save(id, d, "done"); log("override_approved" if act == "approve" else "override_rejected", u["name"], id, d["fields"].get("invoice_number"), "On hold", d["outcome"].capitalize(), why)
        if org().get("auto_notify") and mailer.provider(): announce(d, u["name"]); tell_vendor(d, u["name"])
    return run(id, u)

FIX = {"invoice_number": "text", "invoice_date": "date", "po_number": "text", "currency": "text", "subtotal": "num", "tax": "num", "total": "num", "bank_account": "text", "ifsc": "text", "payment_terms": "text", "due_date": "date", "vendor_tax_id": "text"}
@app.post("/api/runs/{id}/correct")
def api_correct(id: int, b: dict, u=Depends(analyst)): return act("correct", id, b, u) if b.get("changes") else correct(id, b, u)   # checking again changes nothing, so anyone may
@ask_first("correct", lambda d, b: f"Correct invoice {num_of(d)}", look_run, lambda d, b: [dict(field=k, before=d["fields"]["line_items"][int(k.split(".")[1])].get(k.split(".")[2]) if k.startswith("line.") else d["fields"].get(k), after=v) for k, v in b["changes"].items()])
def correct(id, b, u):
    """Fix what was misread, or just check again after a record changed. The first reading is always kept."""
    with tx():
        d = held(id); ch = b.get("changes") or {}; why = reason(b); new = []
        for k, val in ch.items():
            val = str(val if val is not None else "").strip(); p = k.split("."); line = len(p) == 3 and p[0] == "line" and p[1].isdigit() and int(p[1]) < len(d["fields"]["line_items"]) and p[2] in ("qty", "rate", "amount"); kind = "num" if line else FIX.get(k)
            if not kind: bad(f"{k} cannot be corrected here.")
            before = d["fields"]["line_items"][int(p[1])][p[2]] if line else d["fields"].get(k)
            if kind == "num":
                try: val = float(D(val.replace(",", ""))) if val else None
                except Exception: bad(f"{k.replace('_', ' ')}: enter a number.")
            elif kind == "date" and val:
                try: val = date.fromisoformat(val).isoformat()
                except ValueError: bad(f"{k.replace('_', ' ')}: use the date picker, or write it as 2026-12-31.")
            elif k == "po_number" and val: val = reader.po_key(val)
            val = val if val != "" else None
            if val != before: new.append(dict(field=k, before=before, after=val, by=u["name"], at=now(), reason=why))
        d["corrections"] = (d.get("corrections") or []) + new; d["earlier"] = (d.get("earlier") or []) + [dict(at=d["decided"], code=d["result"]["code"], reason=d["result"]["reason"], policy=d["policy"]["version"])]
        for x in new: log("field_corrected", u["name"], id, x["field"], x["before"] if x["before"] is None else str(x["before"]), str(x["after"]), why)
        if not new: log("checked_again", u["name"], id, reason=why)
        d.update(recheck=True, stages=fresh_stages(), pause=QUICK); d.pop("result", None); d.pop("outcome", None); q("DELETE FROM ledger WHERE run=?", id); save(id, d, "queued")
    jobs.put(id); return dict(ok=True, changed=len(new))
@app.post("/api/runs/{id}/assign")
def assign(id: int, b: dict, u=Depends(analyst)):
    with tx(): d = held(id); who = str(b.get("to") or "")[:80] or None; log("assigned", u["name"], id, before=d.get("assigned"), after=who); d["assigned"] = who; save(id, d, "done")
    return dict(ok=True)

@app.post("/api/runs/{id}/payments")
def api_pay(id: int, b: dict, u=Depends(analyst)): return act("payment", id, b, u)
@ask_first("payment", lambda d, b: f"Record a payment on invoice {num_of(d)}", look_run, lambda d, b: [dict(field=k, before=None, after=b.get(k)) for k in ("amount", "paid_on", "reference") if b.get(k)])
def pay(id, b, u):
    """Record a payment made elsewhere. InvoSync never moves money."""
    with tx():
        d = get(id); st = pay_state(d, {v["id"] for v in records("vendor") if v["status"] != "approved"}) if d["space"] == "main" and d["status"] == "done" else "not_eligible"
        if st in ("not_eligible", "blocked"): bad("Only approved invoices from vendors that are not blocked can be paid.", 409)
        if st == "paid": bad("This invoice is already fully paid.", 409)
        try: amt = r2(D(str(b.get("amount")).replace(",", ""))); on = date.fromisoformat(b.get("paid_on") or "")
        except Exception: bad("Enter an amount and a date.")
        ref = str(b.get("reference") or "").strip()
        if len(ref) < 3: bad("Enter the bank reference for this payment.")
        if on > today(): bad("The payment date is in the future. Schedule it instead.")
        if d["fields"].get("invoice_date") and on.isoformat() < d["fields"]["invoice_date"]: bad("The payment date is before the invoice date.")
        if one("SELECT 1 AS x FROM payments WHERE reference=?", ref): bad(f"A payment with reference {ref} is already recorded.", 409)
        _, a, x = paid(id); left = D(d["fields"]["total"]) - a - x; off = D(0)
        if b.get("take_discount"):
            o = (d.get("terms") or {}).get("discount")
            if not o or o["status"] != "agreed": bad("No agreed discount is available on this invoice.", 409)
            if on.isoformat() > o["deadline"]: bad(f"The discount ended on {E.day(o['deadline'])}.", 409)
            off = r2(o["amount"])
            if a or amt != left - off: bad(f"To take the discount, pay exactly {E.money(left - off, d['fields']['currency'])} in one payment.")
        if amt <= 0 or amt + off > left: bad(f"The amount must be above zero and no more than the {E.money(left, d['fields']['currency'])} still owed.")
        q("INSERT INTO payments(run, amount, currency, paid_on, reference, discount, by_user, created) VALUES(?,?,?,?,?,?,?,?)", id, str(amt), d["fields"]["currency"], on.isoformat(), ref, str(off), u["name"], now()); log("payment_recorded", u["name"], id, ref, str(left), str(left - amt - off))
        if off: log("discount_captured", u["name"], id, ref, after=str(off))
    return run(id, u)
@app.post("/api/runs/{id}/schedule")
def api_schedule(id: int, b: dict, u=Depends(analyst)): return act("schedule", id, b, u)
@ask_first("schedule", lambda d, b: f"Schedule payment of invoice {num_of(d)}", look_run, lambda d, b: [dict(field="date", before=d.get("scheduled"), after=b.get("on"))])
def schedule(id, b, u):
    with tx():
        d = get(id); on = b.get("on") or None
        if d.get("outcome") != "approved" or pay_state(d, {v["id"] for v in records("vendor") if v["status"] != "approved"}) in ("paid", "blocked"): bad("Only approved, unpaid invoices can be scheduled.", 409)
        if on and date.fromisoformat(on) < today(): bad("Choose today or a later date.")
        log("payment_scheduled", u["name"], id, before=d.get("scheduled"), after=on); d["scheduled"] = on; save(id, d, "done")
    return run(id, u)
@app.get("/api/payables")
def api_payables(as_of: str = "", u=Depends(analyst)):
    p = payables(date.fromisoformat(as_of) if as_of else today()); return json.loads(dump(p))

@app.get("/api/export.csv")
def export(u=Depends(analyst)):
    safe = lambda x: "'" + str(x) if str(x or "")[:1] in "=+-@\t" else x   # stops a spreadsheet running text as a formula
    s = io.StringIO(); w = csv.writer(s); cur = org()["currency"]; w.writerow(["Id", "Received", "Source", "Invoice", "Vendor", "Invoice date", "PO", "Currency", "Total", f"Total in {cur}", "Decision", "Reason", "Due", "Payment", "File"])
    for x in runs(): w.writerow([safe(y) for y in (x["id"], x["created"], x["source"], x["number"], x["vendor"], x["date"], x["po"], x["currency"], x["total"], x["rep"], x["outcome"] or x["status"], x["reason"], x["due"], x["pay"], x["filename"])])
    return Response("\ufeff" + s.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="invosync-register.csv"'})

# ---------- vendors ----------
BLOCKS = ["Suspected fraud", "Unverified bank details", "Expired compliance documents", "Contractual dispute", "Quality or delivery issue", "Internal compliance restriction", "Other"]
@app.get("/api/vendors")
def vendors(u=Depends(analyst)):
    ps = records("po"); return dict(vendors=[dict(v, pos=sum(p["vendor"] == v["id"] for p in ps), history=q("SELECT * FROM audit WHERE ref=? AND event IN ('vendor_blocked','vendor_unblocked','vendor_changed','vendor_added') ORDER BY id DESC", v["id"])) for v in records("vendor")], blocks=BLOCKS)
def clean_vendor(b, old=None):
    g = lambda k, n=120: str(b.get(k) or "").strip()[:n]; v = dict(old or {}, name=g("name"), trading_name=g("trading_name"), city=g("city"), address=g("address", 200), country=g("country", 2).upper() or "IN", tax_id=g("tax_id", 20).upper(), account=re.sub(r"\s", "", g("account", 40)).upper(), ifsc=g("ifsc", 14).upper(), phone=g("phone", 30), email=g("email"), terms=g("terms", 40) or P.current()["default_terms"], discount_basis="net" if b.get("discount_basis") == "net" else "total", currencies=[c for c in P.KNOWN if c in (b.get("currencies") or [])])
    if len(v["name"]) < 3: bad("Enter the vendor's legal name.")
    if v["country"] == "IN" and not gst.is_valid(v["tax_id"]): bad("That GSTIN is not valid. Check it for a typing mistake.")
    if len(v["tax_id"]) < 5: bad("Enter the tax registration number.")
    if not re.fullmatch(r"[A-Z0-9]{6,34}", v["account"]): bad("Enter the bank account number or IBAN.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v["email"]): bad("Enter a contact email address.")
    if not v["currencies"]: bad("Choose at least one currency.")
    t = T.parse(v["terms"])
    if not t or t["net"] is None: bad("Payment terms: write something like Net 30 or 2/10 Net 30.")
    if any(E.norm(x["tax_id"]) == E.norm(v["tax_id"]) and x["id"] != v.get("id") for x in records("vendor")): bad("Another vendor already has this tax number.")
    return v
hide = lambda v: dict({k: v.get(k) for k in ("name", "tax_id", "email", "terms", "currencies", "country")}, bank="ends " + v["account"][-4:])
@app.post("/api/vendors")
def api_add_vendor(b: dict, u=Depends(analyst)): return act("vendor_new", None, b, u)
@ask_first("vendor_new", lambda o, b: f"Add vendor {b.get('name')}", look_vendor, lambda o, b: changed(None, b, ("name", "trading_name", "country", "tax_id", "email", "phone", "city", "account", "ifsc", "terms", "discount_basis", "currencies")))
def add_vendor(_, b, u):
    with tx():
        v = clean_vendor(b); v.update(id=f"V-{max(int(x['id'][2:]) for x in records('vendor')) + 1:02d}", status="approved", block_category=None, block_reason=None, blocked_by=None, blocked_at=None, review_on=None); keep("vendor", v["id"], v); log("vendor_added", u["name"], ref=v["id"], after=hide(v)); return v
def find_vendor(id): return next((v for v in records("vendor") if v["id"] == id), None) or bad("There is no such vendor.", 404)
@app.put("/api/vendors/{id}")
def api_edit_vendor(id: str, b: dict, u=Depends(analyst)): return act("vendor_edit", id, b, u)
@ask_first("vendor_edit", lambda o, b: f"Change vendor {o['name']}", look_vendor, lambda o, b: changed(o, b, ("name", "trading_name", "country", "tax_id", "email", "phone", "city", "account", "ifsc", "terms", "discount_basis", "currencies")))
def edit_vendor(id, b, u):
    with tx(): old = find_vendor(id); v = clean_vendor(b, old); keep("vendor", id, v); log("vendor_changed", u["name"], ref=id, before=hide(old), after=hide(v), reason=reason(b)); return v
@app.post("/api/vendors/{id}/block")
def block(id: str, b: dict, u=Depends(admin)):
    with tx():
        v = find_vendor(id); why = reason(b); cat = b.get("category")
        if v["status"] != "approved": bad("This vendor is already blocked.", 409)
        if cat not in BLOCKS: bad("Choose a reason category.")
        v.update(status="blocked", block_category=cat, block_reason=why, blocked_by=u["name"], blocked_at=now(), review_on=b.get("review_on") or None); keep("vendor", id, v); log("vendor_blocked", u["name"], ref=id, before="Approved", after=cat, reason=why); return v
@app.post("/api/vendors/{id}/unblock")
def unblock(id: str, b: dict, u=Depends(admin)):
    with tx():
        v = find_vendor(id); why = reason(b); cat = v["block_category"]
        if v["status"] == "approved": bad("This vendor is not blocked.", 409)
        v.update(status="approved", block_category=None, block_reason=None, blocked_by=None, blocked_at=None, review_on=None); keep("vendor", id, v); log("vendor_unblocked", u["name"], ref=id, before=cat, after="Approved", reason=why); return v

# ---------- purchase orders ----------
@app.get("/api/pos")
def pos(u=Depends(analyst)):
    lg = ledger(); vs = {v["id"]: v for v in records("vendor")}; return json.loads(dump([dict(p, vendor_id=p["vendor"], vendor=vs[p["vendor"]]["name"], lines=[dict(l, billed=E.billed(p, i, lg)) for i, l in enumerate(p["lines"])]) for p in sorted(records("po"), key=lambda p: p["po"], reverse=True)]))
def clean_lines(ls):
    out = []
    for l in ls or []:
        try: n, p = D(l.get("qty")), D(l.get("price"))
        except Exception: bad("Enter a number for each quantity and price.")
        if len(str(l.get("desc") or "").strip()) < 3 or not (0 < n < 10**9 and 0 < p < 10**10): bad("Each line needs a description, a quantity and a price above zero.")
        out.append(dict(desc=str(l["desc"]).strip()[:120], qty=float(n), unit=str(l.get("unit") or "nos").strip()[:10], price=float(p)))
    return out or bad("Add at least one line.")
@app.post("/api/pos")
def api_add_po(b: dict, u=Depends(analyst)): return act("po_new", None, b, u)
@ask_first("po_new", lambda o, b: f"Add a PO for {find_vendor(b.get('vendor'))['name']}", look_po, lambda o, b: [dict(field=l.get("desc"), before=None, after=f"{l.get('qty')} at {l.get('price')} {b.get('currency')}") for l in b.get("lines") or []])
def add_po(_, b, u):
    with tx():
        v = find_vendor(b.get("vendor")); no = reader.po_key(str(b.get("po") or "").strip() or f"PO-{max([int(m[1]) for p in records('po') if (m := re.fullmatch(r'PO-(\d+)', p['po']))] + [4999]) + 1}"); t = str(b.get("terms") or "").strip() or None
        if any(p["po"] == no for p in records("po")): bad(f"{no} already exists.")
        if t and not T.parse(t): bad("Payment terms: write something like Net 30 or 2/10 Net 30.")
        if b.get("currency") not in P.KNOWN: bad("Choose a currency.")
        p = dict(po=no, vendor=v["id"], date=b.get("date") or today().isoformat(), kind="goods", status="open", currency=b["currency"], terms=t, lines=clean_lines(b.get("lines"))); keep("po", no, p); log("po_added", u["name"], ref=no, after=p["lines"]); return p
@app.put("/api/pos/{no}")
def api_edit_po(no: str, b: dict, u=Depends(analyst)): return act("po_edit", no, b, u)
@ask_first("po_edit", lambda o, b: f"Change {o['po']}", look_po, lambda o, b: changed(o, b, ("status",)) + [dict(field=l["desc"], before=l["qty"], after=n) for l, n in zip(o["lines"], b.get("qty") or []) if D(l["qty"]) != D(n)])
def edit_po(no, b, u):
    """Change quantities, or close and reopen. Prices stay as agreed."""
    with tx():
        p = next((p for p in records("po") if p["po"] == no), None) or bad("There is no such PO.", 404); why = reason(b); lg = ledger(); before = dict(status=p["status"], qty=[l["qty"] for l in p["lines"]])
        if b.get("status") in ("open", "closed", "cancelled"): p["status"] = b["status"]
        for l, (i, n) in zip(p["lines"], enumerate(b.get("qty") or [])):
            if D(n) < E.billed(p, i, lg) or D(n) <= 0: bad("A quantity cannot go below what has already been billed.")
            l["qty"] = float(D(n))
        keep("po", no, p); log("po_changed", u["name"], ref=no, before=before, after=dict(status=p["status"], qty=[l["qty"] for l in p["lines"]]), reason=why); return p
@app.post("/api/pos/{no}/invoice")
def make_invoice(no: str, b: dict, u=Depends(analyst)):
    """Draws a test invoice PDF for a PO, so changes can be tried without a real one."""
    p = next((p for p in records("po") if p["po"] == no), None) or bad("There is no such PO.", 404); v = find_vendor(p["vendor"]); items = [(l["desc"], D(l["qty"]), l["unit"], D(l["price"])) for l in clean_lines(b.get("lines"))]; out = io.BytesIO(); on = date.fromisoformat(b.get("date") or today().isoformat())
    invoice_pdf.for_po(out, v, org(), str(b.get("number") or f"{v['id'][2:]}-{int(time.time()) % 100000}")[:30], on, no if b.get("quote_po", True) else None, items, p["currency"], p.get("terms") or v["terms"]); return Response(out.getvalue(), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="test-{no}.pdf"'})

# ---------- policies, settings and people ----------
@app.get("/api/policy")
def policies(u=Depends(analyst)): return dict(current=P.current(), limits=P.LIMITS, history=[dict(r, data=json.loads(r["data"])) for r in q("SELECT * FROM policies ORDER BY version DESC LIMIT 30")])
@app.put("/api/policy")
def api_policy(b: dict, u=Depends(analyst)): return act("policy", "rules", b, u)
@ask_first("policy", lambda o, b: "Change the approval rules", lambda _: P.current(), policy_diff)
def set_policy(_, b, u):
    with tx():
        new = P.validate(b.get("values") or {}); why = reason(b); old = {k: v for k, v in P.current().items() if k != "version"}; diff = {k: (old.get(k), v) for k, v in new.items() if old.get(k) != v}
        if not diff: bad("Nothing has changed.")
        n = q("INSERT INTO policies(at, by_user, reason, data) VALUES(?,?,?,?) RETURNING version", now(), u["name"], why, dump(new))[0]["version"]; log("policy_changed", u["name"], ref=f"version {n}", before={k: a for k, (a, _) in diff.items()}, after={k: z for k, (_, z) in diff.items()}, reason=why); return P.current()
@app.post("/api/simulate")
def simulate(b: dict, u=Depends(analyst)):
    """Try the price and quantity limits without creating anything."""
    try: a, z, p, n, pct, cap = (D(b.get(k)) for k in ("po_qty", "inv_qty", "po_price", "inv_price", "pct", "cap"))
    except Exception: bad("Enter a number in every box.")
    if min(a, z, p, n) <= 0 or min(pct, cap) < 0: bad("Quantities and prices must be above zero.")
    cur, rep = b.get("currency", "INR"), org()["currency"]; rec, why = FX.get(cur, rep, P.current(), None, today())
    if not rec: bad(f"No exchange rate: {why}.")
    r = P.price_check(p, n, z, pct, cap, rec["rate"]); tol = D(P.current()["qty_tolerance"]); q_ok = z <= a + tol; return json.loads(dump(dict(r, qty_diff=z - a, qty_ok=q_ok, passed=r["ok"] and q_ok, po_line=r2(a * p), inv_line=r2(z * n), rate=rec, currency=cur, reporting=rep, pct_limit=pct, abs_limit=cap)))
@app.put("/api/org")
def api_org(b: dict, u=Depends(analyst)): return act("settings", "company", b, u)
@ask_first("settings", lambda o, b: "Change the settings", lambda _: org(), org_diff)
def set_org(_, b, u):
    with tx():
        o = org(); n = copy.deepcopy(o)
        for k in ("name", "address", "tax_id", "timezone", "date_format", "number_locale"):
            if b.get(k): n[k] = str(b[k]).strip()[:200]
        for k, ok in (("country", ("IN", "DE", "FR", "ES", "NL", "GB", "US")), ("currency", P.KNOWN), ("language", ("en", "de", "fr", "es", "nl"))):
            if k in b: n[k] = b[k] if b[k] in ok else bad(f"{k}: not a valid choice.")
        try: ZoneInfo(n["timezone"])
        except Exception: bad("That time zone is not known. Example: Asia/Kolkata.")
        for k in n["contacts"]:
            if k in (b.get("contacts") or {}): n["contacts"][k] = str(b["contacts"][k]).strip()[:120]
        for k in ("auto_notify", "auto_remind", "auto_inbox"):
            if k in b: n[k] = bool(b[k])
        if "inbox_minutes" in b: n["inbox_minutes"] = max(1, min(1440, int(D(b["inbox_minutes"]))))
        if n["currency"] != o["currency"] and one("SELECT 1 AS x FROM runs WHERE space='main' AND source<>'opening' LIMIT 1"): bad("The reporting currency cannot change once invoices are booked, because old values would no longer match. Use Start fresh first.", 409)
        if n["currency"] != o["currency"]:   # opening balances have to be restated in the new currency
            for r in q(f"SELECT {COLS} FROM runs WHERE source='opening'"):
                d = load(r); rec, why = FX.get("INR", n["currency"], P.current(), None, today())
                if not rec: bad(f"The opening balances cannot be converted: {why}.")
                d["fx"] = dict(rec, total=r2(D(d["fields"]["total"]) * rec["rate"])); save(d["id"], d, "done")
        db.put_setting("org", n); ch = {k for k in n if n[k] != o.get(k)}; log("settings_changed", u["name"], before={k: o.get(k) for k in ch}, after={k: n[k] for k in ch}, reason=str(b.get("reason") or "")[:500] or None); return n
@app.get("/api/users")
def users(u=Depends(admin)): return q("SELECT id, email, name, role, active FROM users ORDER BY id")
@app.post("/api/users")
def add_user(b: dict, u=Depends(admin)):
    e = str(b.get("email") or "").strip().lower(); pw = str(b.get("password") or "")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", e) or len(pw) < 10 or b.get("role") not in auth.RANK or not str(b.get("name") or "").strip(): bad("Enter a name, an email, a role and a password of at least 10 characters.")
    if one("SELECT 1 AS x FROM users WHERE email=?", e): bad("That email already has an account.")
    q("INSERT INTO users(email, name, role, pw, active) VALUES(?,?,?,?,1)", e, str(b["name"]).strip()[:80], b["role"], auth.scramble(pw)); log("user_added", u["name"], ref=e, after=b["role"]); return dict(ok=True)
@app.put("/api/users/{id}")
def edit_user(id: int, b: dict, u=Depends(admin)):
    x = one("SELECT * FROM users WHERE id=?", id) or bad("There is no such person.", 404)
    if x["id"] == u["id"]: bad("You cannot change your own access.")
    role = b.get("role", x["role"]); on = int(bool(b.get("active", x["active"])))
    if role not in auth.RANK: bad("Choose a role.")
    q("UPDATE users SET role=?, active=? WHERE id=?", role, on, id); q("DELETE FROM sessions WHERE user_id=?", id); log("user_changed", u["name"], ref=x["email"], before=f"{x['role']}, {'on' if x['active'] else 'off'}", after=f"{role}, {'on' if on else 'off'}"); return dict(ok=True)
@app.get("/api/audit")
def audit(event: str = "", find: str = "", u=Depends(analyst)):
    rows = q("SELECT * FROM audit WHERE (?='' OR event=?) ORDER BY id DESC LIMIT 1000", event, event); f = find.lower(); return dict(rows=[r for r in rows if not f or f in dump(r).lower()][:300], events=[r["event"] for r in q("SELECT DISTINCT event FROM audit ORDER BY event")])
@app.post("/api/reset")
def reset(b: dict = None, u=Depends(analyst)):
    """Start fresh: everything made since the first start goes, including saved PDFs and people who were added."""
    everything = (b or {}).get("everything")
    if everything and any(x["status"] in ("queued", "running") for x in runs()): bad("Invoices are still being checked. Wait for them to finish.", 409)
    with tx():
        for t in db.TABLES: q(f"DELETE FROM {t}")
        if everything:   # the person pressing the button keeps their own account
            demo = [e for e, *_ in auth.DEMO]; gone = [x["id"] for x in q("SELECT id, email FROM users") if x["email"] not in demo and x["id"] != u["id"]]
            for x in gone: q("DELETE FROM sessions WHERE user_id=?", x); q("DELETE FROM users WHERE id=?", x)
            q("UPDATE users SET active=1")
        setup(); db.put_setting("inbox_from", now()); log("demo_reset", u["name"])   # emails from before the reset stay out of the new demo
    return dict(ok=True, files=inbox.clear_folder() if everything else 0)

# ---------- email ----------
@app.get("/api/messages")
def messages(u=Depends(analyst)): return dict(rows=q("SELECT * FROM outbox ORDER BY id DESC LIMIT 300"), ready=bool(mailer.provider()), allowed=mailer.allowed() if auth.RANK[u["role"]] > 1 else len(mailer.allowed()), sender=mailer.sender(), auto=org()["auto_notify"])
@app.get("/api/runs/{id}/draft/{kind}")
def drafts(id: int, kind: str, u=Depends(analyst)):
    d = get(id)
    if kind not in mailer.suggest(d, u["role"]): bad("That message does not fit this invoice.", 409)
    return addressed(mailer.draft(kind, d, vendor_of(d), org(), u["name"]))
def addressed(m): to, tag, note = mailer.deliver(m["kind"], m["to"]); return dict(m, open_to=", ".join(to), tag=tag, note=note, account="" if auth.ONLINE else mailer.account())   # what Gmail is opened with
@app.post("/api/runs/{id}/send")
def send(id: int, b: dict, request: Request, u=Depends(analyst)):
    auth.limit(request, "mail", 20); d = get(id); k = b.get("kind")
    if k not in mailer.suggest(d, u["role"]): bad("That message does not fit this invoice.", 409)
    to, sub, body = (str(b.get(x) or "").strip() for x in ("to", "subject", "body"))
    if auth.RANK[u["role"]] < 2 and to != mailer.draft(k, d, vendor_of(d), org())["to"]: bad("Only a manager can change who receives a message. The address comes from the vendor record or the company settings.", 403)
    if len(sub) < 3 or len(body) < 10: bad("The message needs a subject and some text.")
    if b.get("via"): return note_opened(id, k, to, sub, body, u, b["via"])
    n = mailer.queue(id, k, to, sub, body, u["name"], "manual:" + hashlib.sha256(f"{id}{k}{to}{sub}{body}".encode()).hexdigest())
    if not n: bad("This exact message has already been sent.", 409)
    log("email_queued", u["name"], id, to, after=sub); return dict(id=n)
def note_opened(run, kind, to, sub, body, u, via):
    if via not in ("gmail", "outlook"): bad("Choose Gmail or Outlook.")
    n = mailer.opened(run, kind, to, sub, body, u["name"], via); log("email_opened", u["name"], run, to, after=f"{sub} ({via.capitalize()})"); return dict(id=n)
@app.get("/api/holds/draft")
def digest(u=Depends(analyst)):
    """One email to the manager listing everything on hold."""
    o = org(); rs = sorted((x for x in runs() if x["outcome"] == "hold"), key=lambda x: -urgency(x, today(), D(P.current()["auto_approve_limit"])))
    if not rs: bad("Nothing is on hold.")
    total = sum((D(x["rep"] or 0) for x in rs), D(0)); text = "\n\n".join(f"{i}. {x['number'] or x['filename']}, {x['vendor'] or 'unknown vendor'}, {E.money(x['total'], x['currency'])}\n   {x['reason']}" for i, x in enumerate(rs[:12], 1)) + (f"\n\nAnd {len(rs) - 12} more." if len(rs) > 12 else ""); s = "s" * (len(rs) != 1); sub = f"{len(rs)} invoice{s} on hold, {E.money(total, o['currency'])}"
    return addressed(dict(kind="digest", to=people("manager", "admin"), subject=sub, body=f"Hello,\n\n{len(rs)} invoice{s} need a decision, most urgent first.\n\n{text}\n\nThank you,\n{u['name']}\nAccounts Payable\n{o['name']}", outside=False))
@app.post("/api/holds/send")
def send_digest(b: dict, request: Request, u=Depends(analyst)):
    auth.limit(request, "mail", 20); m = digest(u); sub, body = (str(b.get(x) or m[x]).strip() for x in ("subject", "body"))
    if b.get("via"): return note_opened(None, "digest", m["to"], sub, body, u, b["via"])
    n = mailer.queue(None, "digest", m["to"], sub, body, u["name"], "digest:" + today().isoformat() + hashlib.sha256((sub + body).encode()).hexdigest())
    if not n: bad("This exact list has already been sent today.", 409)
    log("email_queued", u["name"], ref=m["to"], after=sub); return dict(id=n)
def mask(x): return x[:2] + "…@" + x.split("@")[-1] if "@" in x else ""
@app.post("/api/messages/{id}/refresh")
def refresh(id: int, u=Depends(analyst)):
    m = one("SELECT * FROM outbox WHERE id=?", id) or bad("No such message.", 404)
    if m["status"] == "failed": q("UPDATE outbox SET status='queued', tries=0 WHERE id=?", id); mailer.wake.set(); return dict(status="queued")
    if not m["provider_id"]: return dict(status=m["status"])
    try: return dict(status=mailer.refresh(m))
    except Exception: bad("The email service did not answer. Your key may only allow sending. You can see delivery on resend.com.", 502)
@app.get("/api/inbox")
def inbox_page(u=Depends(analyst)):
    rows = q("SELECT i.id, i.sender, i.subject, i.received, i.filename, i.status, i.run, i.tries, i.error, r.data FROM inbox i LEFT JOIN runs r ON r.id=i.run ORDER BY i.id DESC LIMIT 200")
    for x in rows: d = json.loads(x.pop("data") or "{}"); x["outcome"] = d.get("outcome"); x["code"] = (d.get("result") or {}).get("code"); x["saved"] = (d.get("mail") or {}).get("saved")
    w = inbox.cfg("USER"); o = org(); return dict(ready=inbox.ready(), mailbox=(w[:2] + "…@" + w.split("@")[-1]) if "@" in w else "", state=db.get_setting("inbox_state"), rows=rows, auto=o["auto_inbox"], minutes=o["inbox_minutes"], online=auth.ONLINE)
@app.post("/api/inbox/sync")
def sync(b: dict, request: Request, u=Depends(analyst)):
    auth.limit(request, "sync", 6); days = None
    if b.get("from") or b.get("to"):
        try: days = [date.fromisoformat(str(b.get(k) or "")) for k in ("from", "to")]
        except ValueError: bad("Choose both dates.")
        if days[0] > days[1]: bad("The first date is after the last one.")
        if (days[1] - days[0]).days > 366: bad("Choose a year or less.")
    return collect(u["name"], days)
@app.post("/api/inbox/{id}/retry")
def retry(id: int, u=Depends(manager)):
    x = one("SELECT * FROM inbox WHERE id=?", id)
    if not x or x["status"] != "failed" or not x["pdf"]: bad("Only a failed PDF can be tried again.", 409)
    with tx(): n = start_mail(x["filename"], db.blob(x["pdf"]), x); q("UPDATE inbox SET status='processing', error=NULL, run=?, tries=tries+1 WHERE id=?", n, id)
    return dict(id=n)
@app.post("/api/tick")
def tick(request: Request):
    """For an outside scheduler, so email collection and reminders keep running even when nobody has the app open."""
    t = os.environ.get("TICK_TOKEN", "")
    if not t or not auth.hmac.compare_digest(t.encode(), request.headers.get("x-tick-token", "").encode()): bad("Not allowed.", 403)
    routine(); return dict(ok=True)
@app.post("/api/check/{what}")
def check(what: str, request: Request, u=Depends(admin)):
    """Tests each outside service for real, and says what happened."""
    auth.limit(request, "check", 10); t = time.time()
    try:
        if what == "ai":
            if not reader.ai_enabled(): bad("No GEMINI_API_KEY is set.")
            reader.ask(f"https://generativelanguage.googleapis.com/v1beta/models/{reader.MODEL}:generateContent", {"contents": [{"parts": [{"text": "Reply with OK"}]}], "generationConfig": {"thinkingConfig": {"thinkingLevel": "low"}}}); m = f"{reader.MODEL} answered"
        elif what == "fx": rate, eff = FX.fetch("USD", org()["currency"] if org()["currency"] != "USD" else "INR"); m = f"1 USD = {rate}, set on {E.day(eff)}"
        elif what == "inbox":
            if not inbox.ready(): bad("No mailbox is set up.")
            inbox.connect().logout(); m = "The mailbox accepted the sign-in"
        elif what == "email":
            if not mailer.provider(): bad("Email is not set up. On a laptop, add GMAIL_ADDRESS and GMAIL_APP_PASSWORD. Online, add MAIL_SCRIPT_URL and MAIL_SCRIPT_KEY.")
            to = mailer.demo_inbox() or next(iter(mailer.allowed()), None) or mailer.account()
            try: mailer.transmit(dict(to=[to], subject="InvoSync test message", text="If you can read this, email is working.")); m = f"A test message was accepted for {mask(to)}. Check that inbox, and the spam folder"
            except mailer.smtplib.SMTPAuthenticationError: bad("Gmail refused the sign-in. Check GMAIL_ADDRESS and GMAIL_APP_PASSWORD.", 502)
            except mailer.urllib.error.HTTPError as e:
                try: why = json.loads(e.read()).get("message")
                except Exception: why = None
                bad(why or f"The email service answered with code {e.code}.", 502)
            except ValueError as e: bad(str(e), 502)
        else: bad("Not found.", 404)
    except HTTPException: raise
    except Exception as e: bad(inbox.why(e) if what == "inbox" else reader.why(e) if what == "ai" else f"No answer ({type(e).__name__}).", 502)
    return dict(message=f"{m}. {time.time() - t:.1f} s")

# ---------- test laboratory ----------
TRUTH = json.loads((ROOT / "samples" / "truth.json").read_text(encoding="utf-8")) if (ROOT / "samples" / "truth.json").exists() else {}
def grade(d, t):
    """Compare what was read with what is really printed on the page."""
    f = d.get("fields") or {}; wrong = []; n = 0; flat = lambda x: E.norm(x)
    def same(a, b): return a in (None, "") if b is None else a not in (None, "") and (abs(float(a) - b) < .01 if isinstance(b, (int, float)) else flat(a) == flat(b))
    for k, w in t["fields"].items():
        if k == "line_items":
            for i, l in enumerate(w):
                for a, b in l.items(): n += 1; got = f["line_items"][i].get(a) if i < len(f.get("line_items") or []) else None; wrong += [] if same(got, b) else [dict(field=f"line {i + 1} {a}", read=got, printed=b)]
        else: n += 1; wrong += [] if same(f.get(k), w) else [dict(field=k, read=f.get(k), printed=w)]
    return dict(right=n - len(wrong), of=n, wrong=wrong)
@app.get("/api/lab")
def lab(u=Depends(analyst)):
    last = {}
    for r in q(f"SELECT {COLS} FROM runs WHERE space='lab' ORDER BY id"): last[r["sample"]] = r
    out = []
    for s in seed.SHOWN:
        d = load(last[s["id"]]) if s["id"] in last else None; t = TRUTH.get(s["id"]); m = (d.get("report") or {}).get("method") if d else None
        out.append(dict(s, truth=t and t["fields"], run=d and dict(id=d["id"], status=d["status"], step=next((x["key"] for x in d["stages"] if x["status"] == "running"), None), decision={"approved": "approve", "hold": "hold", "rejected": "reject"}.get(d.get("outcome")), code=(d.get("result") or {}).get("code"), reason=d.get("error") or (d.get("result") or {}).get("reason"), method=m, ms=d.get("ms"), policy=(d.get("policy") or {}).get("version"), grade=grade(d, t) if t and d["status"] == "done" else None)))
    return dict(samples=json.loads(dump(out)), busy=any(x["run"] and x["run"]["status"] in ("queued", "running") for x in out), ai=reader.ai_enabled())
@app.get("/api/lab/{sid}.pdf")
def lab_pdf(sid: str, u=Depends(analyst)): return FileResponse(sample_file(sid), media_type="application/pdf", content_disposition_type="inline", filename=sid + ".pdf")
@app.get("/api/lab.zip")
def lab_zip(u=Depends(analyst)):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        top = "invosync-test-invoices/"; word = dict(approve="Approved", hold="On hold", reject="Rejected"); text = "The same 10 invoices as on the Process invoices page.\nThe two in the upload folder are extra ones to upload yourself. Upload one of them twice to see an exact duplicate rejected.\n\n"
        for i, s in enumerate(seed.SHOWN, 1): n = f"{i:02d}-{s['id'][3:]}.pdf"; z.write(sample_file(s["id"]), top + n); text += f"{n}: {word[s['decision']]}. {s['title']}\n"
        for sid, n in (("16-email-demo", "safety-gear.pdf"), ("12-german-euros", "german-invoice.pdf")): z.write(sample_file(sid), top + "upload/" + n); text += f"upload/{n}: Approved\n"
        z.writestr(top + "what-to-expect.txt", text)
    return Response(b.getvalue(), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="invosync-test-invoices.zip"'})

@app.api_route("/healthz", methods=["GET", "HEAD"])
def health(): one("SELECT 1 AS x"); return dict(ok=True)
@app.api_route("/", methods=["GET", "HEAD"])
def landing(): return FileResponse(ROOT / "static" / "landing.html")
@app.get("/app")
def home(): return FileResponse(ROOT / "static" / "index.html")
app.mount("/static", StaticFiles(directory=ROOT / "static"))
