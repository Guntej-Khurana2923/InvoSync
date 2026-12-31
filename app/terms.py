"""Payment terms, due dates and early payment discounts."""
import re
from datetime import date, timedelta
from .money import D, r2

def parse(text):
    """'2/10 Net 30' becomes net 30 days with 2% off if paid in 10. Returns None if nothing is recognised."""
    t = str(text or "").lower().replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)\s*%?\s*/\s*(\d+)\s*[.;]?\s*(?:net|n)\s*/?\s*(\d+)", t)
    if m: return dict(net=int(m[3]), pct=D(m[1]), days=int(m[2]))
    out = dict(net=None, pct=None, days=None)
    m = re.search(r"(\d+(?:\.\d+)?)\s*%[^\d%]{0,40}?(\d+)\s*(?:days|tage|jours|d[ií]as|dagen)", t)
    if m: out.update(pct=D(m[1]), days=int(m[2])); t = t.replace(m[0], " ")
    m = re.search(r"\bnet\w*\s*(\d+)", t) or re.search(r"(\d+)\s*(?:days|tage|jours|d[ií]as|dagen)", t)
    if m: out["net"] = int(m[1])
    elif re.search(r"on receipt|immediate|sofort|r[ée]ception|al contado", t): out["net"] = 0
    return out if out["net"] is not None or out["pct"] is not None else None

def label(t):
    if not t: return ""
    base = "Due on receipt" if t["net"] == 0 else f"Net {t['net']}"
    return f"{D(t['pct']).normalize():f}/{t['days']} {base}" if t.get("pct") else base

def agreed(po, vendor, default):
    """Which terms count: the purchase order first, then the vendor agreement, then the company default. Never just what the invoice says."""
    for text, source in ((po and po.get("terms"), "purchase order"), (vendor and vendor.get("terms"), "vendor agreement"), (default, "company default")):
        t = parse(text)
        if t and t["net"] is not None: return t, source
    return dict(net=30, pct=None, days=None), "company default"

def discount(payable, eligible, pct, invoice_date, days, due):
    """What an early payment saves, and what giving it up costs as a yearly rate."""
    payable, eligible = r2(payable), r2(eligible); off = r2(eligible * D(pct) / 100); pay = payable - off
    deadline = date.fromisoformat(invoice_date) + timedelta(days=days); early = (date.fromisoformat(due) - deadline).days
    yearly = off / pay * 365 / early * 100 if early > 0 and pay > 0 else None
    return dict(pct=D(pct), eligible=eligible, amount=off, pay=pay, deadline=deadline.isoformat(), days_early=early, yearly=yearly.quantize(D("0.01")) if yearly is not None else None)

BUCKETS = ["not_due", "today", "d1_30", "d31_60", "d61_90", "d90"]
def bucket(due, today):
    n = (today - date.fromisoformat(due)).days
    return n, "not_due" if n < 0 else "today" if n == 0 else "d1_30" if n <= 30 else "d31_60" if n <= 60 else "d61_90" if n <= 90 else "d90"
