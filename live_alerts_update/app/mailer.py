"""Outgoing email. Messages are saved first and sent after, so nothing is lost if the app restarts, and nothing goes twice.

Automatic updates go through Gmail with an app password. Free hosting blocks the port Gmail needs, so online a small Google script in the
same Gmail account sends them instead (google_script/send_alerts.gs). A Resend key works too.
Messages a person writes are opened ready-made in Gmail, and that person presses Send.

The people in the demo are invented and their addresses end in .example. A message to one of them goes to the test account that plays that part.
"""
import json, os, re, smtplib, ssl, secrets, threading, time, urllib.error, urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr
from . import db
from .engine import day
from .money import D, money

PACE = float(os.environ.get("EMAIL_PACE", "0.6"))
API = "https://api.resend.com/emails"
now = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
def key(): return os.environ.get("RESEND_API_KEY", "")
def sender(): return os.environ.get("EMAIL_FROM", "InvoSync <onboarding@resend.dev>")
def allowed(): return [a.strip().lower() for a in os.environ.get("EMAIL_ALLOWLIST", "").split(",") if a.strip()]
def demo_inbox(): return os.environ.get("EMAIL_DEMO_INBOX", "").strip()
def account(): return os.environ.get("GMAIL_ADDRESS", "").strip()
def app_password(): return os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
def script(): return os.environ.get("MAIL_SCRIPT_URL", "").strip(), "".join(os.environ.get("MAIL_SCRIPT_KEY", "").split())
def by_script(): return all(script())
def provider(): return "Resend" if key() else "Gmail" if by_script() or account() and app_password() and not os.environ.get("RENDER") else ""
contacts = lambda: {}   # main.py fills this in
PLAYS = dict(manager="MANAGER_GMAIL", admin="ADMIN_GMAIL")
def deliver(kind, to):
    """Where a message really goes, and a word for the subject when several roles share one inbox."""
    parts = [x.strip() for x in (to or "").split(",") if x.strip()]; role = ROLE.get(kind) or {"vendor": "Vendor", "manager": "Manager", "ap": "AP team"}.get(KINDS.get(kind, ("",))[0], "Team")
    if demo_inbox(): return [demo_inbox()], f"[{role}] ", f"DEMO: written to {to}, delivered to this test inbox instead.\n" + "-" * 40 + "\n\n"
    if allowed(): return parts, "", ""
    who = {v: k for k, v in contacts().items()}; out = []; shared = False
    for p in parts:
        if p.lower().endswith(".example"):
            special = os.environ.get("VENDOR_GMAIL" if role == "Vendor" else PLAYS.get(who.get(p), "-"), "").strip(); shared |= not special; p = special or account()
        if p and p not in out: out.append(p)
    return out, f"[{role}] " if shared else "", ""
ROLE = dict(ask_admin="Admin", ask_manager="Manager", digest="Manager", ask_result="AP team", summary="Update")
def link(run): u = os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "http://localhost:8000"; return f"\n\nOpen it in InvoSync: {u}/app#/run/{run}" if u else ""

# kind: (who gets it, is it for someone outside the company)
KINDS = dict(manager_hold=("manager", 0), manager_limit=("manager", 0), manager_approved=("manager", 0), manager_rejected=("manager", 0), ap_approved=("ap", 0), ap_rejected=("ap", 0), vendor_approved=("vendor", 1), vendor_rejected=("vendor", 1), vendor_hold=("vendor", 1), procurement=("procurement", 0), compliance=("compliance", 0), finance_bank=("finance", 0), vendor_correction=("vendor", 1), payment_due=("ap", 0), discount_expiring=("manager", 0))
ASK = dict(manager_hold="Please review it and approve or reject.", manager_limit="No problems were found. It is over the limit for automatic approval, so it needs you to approve it.", procurement="Please tell us whether the extra price or quantity was agreed, and who agreed it.",
    compliance="Please tell us whether the restriction still applies. Nothing will be paid in the meantime.", finance_bank="Please call the vendor on the number we have on file before anything is changed or paid.", ap_approved="It is approved for payment. This does not mean it has been paid.", ap_rejected="It will not be paid.", manager_approved="It is approved for payment. This does not mean it has been paid. Nothing is needed from you.", manager_rejected="It will not be paid. Nothing is needed from you.",
    payment_due="Please plan the payment, or tell us why it should wait.", discount_expiring="Please decide whether to pay early. This is an opportunity, not an instruction.")
SUBJECT = dict(manager_hold="on hold", manager_limit="needs your approval", procurement="price or quantity differs from the PO", compliance="from a blocked vendor", finance_bank="bank account does not match", ap_approved="approved for payment", ap_rejected="rejected", manager_approved="approved for payment", manager_rejected="rejected", payment_due="payment due", discount_expiring="early payment discount ends soon")

PRIVATE = {"vendor_blocked", "bank_changed", "gstin_mismatch"}
def suggest(d, role=""):
    """Which messages make sense for this invoice: the manager first, then the vendor, then anyone else who should know."""
    r, out = d.get("result"), []
    if not r: return out
    codes = set(r["codes"]); o = d["outcome"]
    out.append(("manager_limit" if r["code"] == "limit" else "manager_hold") if o == "hold" else "manager_" + o)
    if role == "manager": out = [] if o == "hold" else ["ap_" + o]   # the manager tells the AP team, not himself
    if r.get("vendor_id") and not codes & PRIVATE:   # never warn someone who may be behind a fraud
        out.append("vendor_approved" if o == "approved" else "vendor_rejected" if o == "rejected" else "vendor_correction" if (r.get("message") or {}).get("kind") == "email" else "vendor_hold")
    if o != "approved" and codes & {"price", "over_po", "not_on_po", "cross_currency", "terms_conflict"}: out.append("procurement")
    if "vendor_blocked" in codes: out.append("compliance")
    if "bank_changed" in codes: out.append("finance_bank")
    if o == "approved" and (d.get("terms") or {}).get("discount"): out.append("discount_expiring")
    return out

def draft(kind, d, vendor, org, by="InvoSync"):
    """Fill a template with this invoice's own details."""
    by = by.split(", approved by")[0]   # who approved it is shown inside the company only
    who, outside = KINDS[kind]; f, r, fx, tm = d["fields"], d["result"], d.get("fx"), d.get("terms") or {}; cur = f["currency"]; n = f.get("invoice_number") or "without a number"
    if outside:   # only facts the vendor already knows, and what we need from them
        m = r.get("message") or {}; end = f"\n\nThank you,\n{by}\nAccounts Payable\n{org['name']}"; say = m["body"].split("\n\nThank you,")[0].removeprefix("Hello,\n\n") if m.get("kind") == "email" else ""; amt = money(f.get("total"), cur); subj = m.get("subject")
        if kind == "vendor_approved": subj, say = f"Invoice {n}: approved", f"Your invoice {n} for {amt} is approved for payment{', due on ' + day(tm['due']) if tm.get('due') else ''}. We will pay it to the bank account we have on file.\n\nThis is not a confirmation that the payment has been made."
        elif kind == "vendor_rejected": subj, say = f"Invoice {n}: not accepted", f"We have not accepted invoice {n} for {amt}, so it will not be paid as it stands.\n\n" + (say or "Please contact us if you would like to discuss it.")
        elif kind == "vendor_hold": subj, say = f"Invoice {n}: received", f"We have received your invoice {n} for {amt} and it is being reviewed. You do not need to do anything. We will write again once there is a decision."
        return dict(kind=kind, to=vendor["email"] if vendor else "", subject=subj, body=f"Hello,\n\n{say}{end}", outside=True)
    amount = money(f.get("total"), cur) + (f" ({money(fx['total'], fx['quote'])})" if fx and cur != fx["quote"] else ""); state = {"approved": "Approved", "hold": "On hold", "rejected": "Rejected"}[d["outcome"]]
    rows = [("Invoice", n), ("Vendor", r.get("vendor") or f.get("vendor_name") or "Unknown"), ("PO", r.get("po") or f.get("po_number") or "None"), ("Amount", amount), ("Status", state)] + ([("Due", day(tm["due"]))] if tm.get("due") else []); x = tm.get("discount")
    if kind == "discount_expiring" and x: rows += [("Pay by", day(x["deadline"])), ("Saving", money(x["amount"], cur)), ("Pay", money(x["pay"], cur))]
    v = d.get("review"); rows += [("Decided by", v["by"]), ("Reason", v["note"])] if v else []; c = org["contacts"]
    to = [c.get(who)] + ([c.get("admin")] if who == "manager" else [])   # whatever the manager gets, the administrator gets too
    why = "" if kind in ("manager_approved", "ap_approved", "payment_due", "discount_expiring") else "\n\nWhy:\n" + "\n".join("- " + t for t in [r["reason"], *r["also"]])
    return dict(kind=kind, to=", ".join(x for x in to if x), outside=False, subject=f"Invoice {n}: {SUBJECT[kind]}", body=f"Hello,\n\nInvoice {n} from {rows[1][1]} {'is ' + SUBJECT[kind] if kind in ('manager_hold', 'manager_approved', 'manager_rejected', 'ap_approved', 'ap_rejected') else 'needs your attention'}.\n\n" + "\n".join(f"{a}: {b}" for a, b in rows) + why + f"\n\n{ASK[kind]}{link(d['id'])}\n\nThank you,\n{by}\nAccounts Payable\n{org['name']}")

def check_recipient(to):
    parts = [x.strip() for x in (to or "").split(",")]
    if any(not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", x) for x in parts): raise ValueError("Enter an email address.")
    no = next((x for x in parts if x.lower() not in allowed()), None)
    if allowed() and not demo_inbox() and no: raise ValueError(f"{no} is not on the allowed list, so this demo cannot email it. An administrator can add it to EMAIL_ALLOWLIST.")
    return ", ".join(parts)

wake = threading.Event()
def queue(run, kind, to, subject, body, by, unique):
    """Save a message to be sent. Returns False if the same one was already queued."""
    if not provider(): raise ValueError("Email is not set up yet. Add GMAIL_ADDRESS and GMAIL_APP_PASSWORD to the .env file and restart.")
    to = check_recipient(to); r = db.q("INSERT INTO outbox(key, run, kind, recipient, subject, body, status, created, by_user) VALUES(?,?,?,?,?,?,'queued',?,?) ON CONFLICT(key) DO NOTHING RETURNING id", unique, run, kind, to, subject.strip()[:200], body.strip()[:8000], now(), by); wake.set(); return r[0]["id"] if r else False

def call(url, body=None, extra=None):
    req = urllib.request.Request(url, json.dumps(body).encode() if body else None, {"Authorization": "Bearer " + key(), "Content-Type": "application/json", "User-Agent": "InvoSync/1.0", **(extra or {})})
    with urllib.request.urlopen(req, timeout=20) as r: return json.loads(r.read())

def envelope(m):
    to, tag, note = deliver(m["kind"], m["recipient"])
    if not to: raise ValueError("There is nowhere to deliver this. Add GMAIL_ADDRESS to the .env file.")
    return dict(to=to, subject=tag + m["subject"], text=note + m["body"])
def gmail_send(e):
    m = EmailMessage(); m["From"] = formataddr(("InvoSync", account())); m["To"] = ", ".join(e["to"]); m["Subject"] = " ".join(e["subject"].split()); m["Auto-Submitted"] = "auto-generated"; m.set_content(e["text"])
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=25, context=ssl.create_default_context()) as s: s.login(account(), app_password()); s.send_message(m)
    return {}
def script_send(e, id=""):
    """Asks the Google script in our own Gmail account to send it. The id stops a repeat from being sent twice."""
    url, k = script()
    if not re.match(r"https://script\.google\.com/.+/exec$", url): raise ValueError("MAIL_SCRIPT_URL should start with https://script.google.com/ and end with /exec.")
    req = urllib.request.Request(url, json.dumps(dict(key=k, to=e["to"], subject=" ".join(e["subject"].split()), text=e["text"], id=id)).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r: a = json.loads(r.read())
    except (json.JSONDecodeError, UnicodeDecodeError): raise ValueError("The Google script did not answer properly. Deploy it again with access set to Anyone.")
    except urllib.error.HTTPError as x:
        if x.code in (401, 403, 404): raise ValueError(f"Google did not allow the call, code {x.code}. Check MAIL_SCRIPT_URL, and that access is set to Anyone.")
        raise
    if not a.get("ok"): raise ValueError(str(a.get("error") or "The Google script could not send it.")[:200])
    return {}
def transmit(e, extra=None):
    if key(): return call(API, dict(e, **{"from": sender()}), extra)
    return script_send(e, (extra or {}).get("Idempotency-Key", "")) if by_script() else gmail_send(e)
def opened(run, kind, to, subject, body, by, via):
    """Notes that a message was opened in someone's own mail. We can't see whether they pressed Send, so it is never called sent."""
    return db.q("INSERT INTO outbox(key, run, kind, recipient, subject, body, status, created, by_user) VALUES(?,?,?,?,?,?,?,?,?) RETURNING id", "open:" + secrets.token_hex(8), run, kind, to, subject[:200], body[:8000], "opened_" + via, now(), by)[0]["id"]

def send_waiting(log=lambda *a, **k: None):
    for i, m in enumerate(db.q("SELECT * FROM outbox WHERE status='queued' ORDER BY id")):
        if not provider(): return
        if not db.one("SELECT 1 AS x FROM outbox WHERE id=? AND created=? AND status='queued'", m["id"], m["created"]): continue   # cleared by Start fresh in the meantime
        if i: time.sleep(PACE)   # stay under Resend's limit per second
        try:
            check_recipient(m["recipient"]); a = transmit(envelope(m), {"Idempotency-Key": f"invosync-{m['id']}-{m['created']}"})   # Resend ignores a repeat with the same key
            db.q("UPDATE outbox SET status='sent', provider_id=?, sent=?, error=NULL, tries=tries+1 WHERE id=?", a.get("id"), now(), m["id"]); log("email_sent", run=m["run"], ref=m["recipient"], after=m["subject"])
        except Exception as e:
            why = str(e) if isinstance(e, ValueError) else f"no answer from the email service ({type(e).__name__})"; again = not isinstance(e, ValueError)
            if isinstance(e, urllib.error.HTTPError):
                try: why = json.loads(e.read()).get("message", "")[:200] or f"code {e.code}"
                except Exception: why = f"code {e.code}"
                again = e.code == 429 or e.code >= 500
            if isinstance(e, smtplib.SMTPAuthenticationError): why, again = "Gmail refused the sign-in. Check GMAIL_ADDRESS and GMAIL_APP_PASSWORD.", False
            elif isinstance(e, smtplib.SMTPRecipientsRefused): why, again = "Gmail did not accept the address.", False
            last = not again or m["tries"] >= 2; db.q("UPDATE outbox SET status=?, error=?, tries=tries+1 WHERE id=?", "failed" if last else "queued", why, m["id"])
            if last: log("email_failed", run=m["run"], ref=m["recipient"], reason=why)

def refresh(m):
    """Ask Resend what happened to a sent message: delivered, bounced and so on."""
    s = call(f"{API}/{m['provider_id']}").get("last_event")
    if s and s != "sent": db.q("UPDATE outbox SET status=? WHERE id=?", s, m["id"])
    return s
