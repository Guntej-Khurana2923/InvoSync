"""Collects invoice PDFs from one dedicated mailbox over IMAP. It only reads: nothing in the mailbox is changed.
Use a test mailbox with an app password, never a personal one. The sender's address is never taken as proof of who the vendor is."""
import email, email.policy, hashlib, imaplib, os, pathlib, re
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr, parsedate_to_datetime
from . import db

BIG = 8 * 1024 * 1024
GMAIL = dict(HOST=lambda: "imap.gmail.com", USER=lambda: os.environ["GMAIL_ADDRESS"], PASSWORD=lambda: os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", ""))
def cfg(k, d=""):
    """GMAIL_ADDRESS and GMAIL_APP_PASSWORD are enough for Gmail. The IMAP_ settings are for any other mailbox, and come first."""
    v = os.environ.get("IMAP_" + k); return v if v else GMAIL[k]() if k in GMAIL and os.environ.get("GMAIL_ADDRESS") and not os.environ.get("IMAP_HOST") else d
def ready(): return bool(cfg("HOST") and cfg("USER") and cfg("PASSWORD"))
now = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")

def why(e):
    t = str(e)
    if isinstance(e, imaplib.IMAP4.error): return "The mailbox refused the sign-in. Check the user name and app password." if "auth" in t.lower() or "login" in t.lower() or "credential" in t.lower() else "The mailbox gave an error: " + t[:120]
    return f"The mail server could not be reached ({type(e).__name__})."

def connect():
    m = imaplib.IMAP4_SSL(cfg("HOST"), int(cfg("PORT", "993")), timeout=25); m.login(cfg("USER"), cfg("PASSWORD")); return m

HOME = pathlib.Path(__file__).parents[1]
def folder(): return pathlib.Path(os.environ.get("MAIL_FOLDER") or HOME / "invoices_from_email")
ENDINGS = {"pvt", "ltd", "private", "limited", "llp", "llc", "inc", "corp", "gmbh", "ag", "kg", "bv", "nv", "sarl", "sas", "sa", "sl", "srl", "co", "plc"}
def words(x): return re.findall(r"[^\W_]+", (x or "").lower())
def which_vendor(sender, subject, vendors):
    """Which folder a message belongs in: by the address on the vendor record, or else by a vendor's name in the subject.
    It is only for filing. A sender or a subject is easy to fake, so the invoice itself is still checked against the vendor record."""
    a = parseaddr(sender or "")[1].lower()
    for v in vendors:
        if a and a == (v.get("email") or "").lower(): return v["name"], "address"
    s = f" {' '.join(words(subject))} "; hit = []
    for v in vendors:
        for n in (v["name"], v.get("trading_name")):
            w = " ".join(x for x in words(n) if x not in ENDINGS)
            if len(w) > 4 and f" {w} " in s: hit.append((len(w), v["name"]))
    return (max(hit)[1], "subject") if hit else ("Unknown sender", None)

def safe(x, n): return re.sub(r"\s+", " ", re.sub(r"[^\w .()-]", "_", x)).strip(" .")[:n].strip(" .") or "file"
def keep(name, pdf, info, vendors):
    """Save the PDF in its vendor's folder. The same PDF again is written over its first copy, so there is only ever one.
    A different PDF that happens to have the same name gets a number, because replacing it would lose an invoice."""
    who, how = which_vendor(info["sender"], info["subject"], vendors); d = folder() / safe(who, 60); d.mkdir(parents=True, exist_ok=True)
    for old in d.glob("*.pdf"):
        if old.stat().st_size == len(pdf) and old.read_bytes() == pdf: old.write_bytes(pdf); return old, how
    stem = f"{info['received'][:10]} {safe(re.sub(r'(?i)[.]pdf$', '', name), 80)}"; i = 1
    while True:
        p = d / f"{stem}{f' ({i})' if i > 1 else ''}.pdf"
        if not p.exists(): p.write_bytes(pdf); break
        i += 1
    return p, how

def clear_folder():
    """Used by Start fresh. Removes only the PDFs this app saved, and vendor folders left empty. Anything else in there stays."""
    n = 0
    for d in (folder().iterdir() if folder().is_dir() else []):
        if not d.is_dir(): continue
        for p in d.glob("*.pdf"):
            if re.match(r"\d{4}-\d\d-\d\d ", p.name):
                try: p.unlink(); n += 1
                except OSError: pass   # open in another program
        try: d.rmdir()
        except OSError: pass
    return n

def record(mid, part, **k):
    """One row per attachment. The database refuses a second row for the same one, so it can never be processed twice."""
    r = db.q("INSERT INTO inbox(message_id, part, sha, sender, subject, received, filename, pdf, status, error, at) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(message_id, part) DO NOTHING RETURNING id", mid, part, k.get("sha"), k["sender"][:200], k["subject"][:300], k["received"], (k.get("filename") or "")[:200], k.get("pdf"), k["status"], k.get("error"), now()); return r[0]["id"] if r else None

def take(raw, start):
    """Read one message and pass each new PDF to the normal invoice process."""
    msg = email.message_from_bytes(raw, policy=email.policy.default); mid = str(msg.get("Message-ID") or "").strip() or "no-id-" + hashlib.sha256(raw).hexdigest()[:24]
    try: got = parsedate_to_datetime(str(msg["Date"])).astimezone(timezone.utc).isoformat(timespec="seconds")
    except Exception: got = now()
    info = dict(sender=str(msg.get("From") or ""), subject=str(msg.get("Subject") or ""), received=got); n = 0; any_file = False
    for i, p in enumerate(msg.iter_attachments(), 1):
        any_file = True; name = p.get_filename() or f"attachment-{i}"; data = p.get_payload(decode=True) or b""; sha = hashlib.sha256(data).hexdigest(); base = dict(info, filename=name, sha=sha)
        if not data.startswith(b"%PDF"):
            if name.lower().endswith(".pdf"): record(mid, str(i), **base, status="failed", error="The file is damaged or is not really a PDF.")
            elif p.get_content_disposition() == "attachment": record(mid, str(i), **base, status="skipped", error="Not a PDF.")
            continue
        if len(data) > BIG: record(mid, str(i), **base, status="skipped", error="Larger than 8 MB."); continue
        if db.one("SELECT 1 AS x FROM inbox WHERE sha=? AND status IN ('processing','done')", sha): record(mid, str(i), **base, status="duplicate", error="The same file has already been collected."); continue
        with db.tx():
            id = record(mid, str(i), **base, pdf=data, status="processing")
            if id: db.q("UPDATE inbox SET run=?, tries=1 WHERE id=?", start(name, data, info), id); n += 1
    if not any_file: record(mid, "0", **info, status="skipped", error="No attachment.")
    return n

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
def imap_day(d): return f"{d.day:02d}-{MONTHS[d.month - 1]}-{d.year}"   # always English, whatever language the computer uses
def sync(start, since=None, days=None, zone=timezone.utc):
    """Fetch what has not been taken before. `days` is a first and last date, both included, in the company's own time zone.
    Without dates it looks at the last 14 days, or since the demo was last reset."""
    m = connect(); n = seen = already = 0; MOST = 200
    try:
        ok, x = m.select(cfg("FOLDER", "INBOX"), readonly=True)
        if ok != "OK": raise OSError("folder not found")
        # the mail server works in its own time zone, so ask for a day more on each side and check the exact date below
        ask = ("SINCE", imap_day(days[0] - timedelta(days=1)), "BEFORE", imap_day(days[1] + timedelta(days=2))) if days else ("SINCE", imap_day(datetime.now(timezone.utc) - timedelta(days=14)))
        _, d = m.uid("search", None, *ask); ids = (d[0] or b"").split()
        for u in ids[-MOST:]:
            _, h = m.uid("fetch", u, "(RFC822.SIZE BODY.PEEK[HEADER.FIELDS (MESSAGE-ID DATE)])"); head = next((y for y in h if isinstance(y, tuple)), None)
            if not head: continue
            top = email.message_from_bytes(head[1], policy=email.policy.default); mid = str(top.get("Message-ID") or "").strip()
            try:
                at = parsedate_to_datetime(str(top["Date"]))
                if days and not days[0] <= at.astimezone(zone).date() <= days[1]: continue
                if not days and since and at.astimezone(timezone.utc).isoformat(timespec="seconds") < since: continue
            except Exception: pass
            if mid and db.one("SELECT 1 AS x FROM inbox WHERE message_id=?", mid): already += db.one("SELECT count(*) AS n FROM inbox WHERE message_id=? AND status IN ('done','processing','duplicate')", mid)["n"]; continue
            size = int(head[0].split(b"RFC822.SIZE ")[1].split()[0].rstrip(b")")) if b"RFC822.SIZE " in head[0] else 0
            if size > 4 * BIG: continue
            _, b = m.uid("fetch", u, "(BODY.PEEK[])"); raw = next((y[1] for y in b if isinstance(y, tuple)), None)
            if raw: seen += 1; n += take(raw, start)
    finally:
        try: m.logout()
        except Exception: pass
    return dict(messages=seen, invoices=n, already=already, more=max(0, len(ids) - MOST))
