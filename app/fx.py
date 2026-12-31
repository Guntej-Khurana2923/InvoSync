"""Exchange rates from Frankfurter, which republishes the European Central Bank's daily reference rates. Free, no key.
These are reference rates set once each working day. They are not live market rates."""
import json, urllib.request
from datetime import date, datetime, timezone
from . import db
from .money import D

BASE = "https://api.frankfurter.dev/v1"
SOURCE = "Frankfurter (ECB daily reference rate)"
WAIT = 12

def fetch(base, quote, on=None):
    """Ask the provider. `on` is a past date; on weekends and holidays it answers with the last working day."""
    req = urllib.request.Request(f"{BASE}/{on or 'latest'}?base={base}&symbols={quote}", headers={"User-Agent": "InvoSync/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=WAIT) as r: d = json.loads(r.read(), parse_float=str, parse_int=str)
    rate = D(d["rates"][quote]); date.fromisoformat(d["date"])
    if rate <= 0: raise ValueError("bad rate")
    return rate, d["date"]

def get(base, quote, policy, invoice_date=None, today=None):
    """The rate to use under the current policy, or (None, reason). Every rate used is stored."""
    today = today or date.today()
    if base == quote: return dict(base=base, quote=quote, rate=D(1), source="Same currency", effective=today.isoformat(), fetched=None, kind="same"), None
    if policy["fx_basis"] == "manual":
        m = policy["fx_manual"].get(base)
        if not m: return None, f"no authorised rate has been entered for {base}"
        return dict(base=base, quote=quote, rate=D(m), source="Entered by an administrator", effective=today.isoformat(), fetched=None, kind="manual"), None
    on = invoice_date if policy["fx_basis"] == "invoice_date" and invoice_date and invoice_date < today.isoformat() else None
    target = date.fromisoformat(on) if on else today; why = "the exchange rate service did not answer"
    known = lambda: db.one("SELECT * FROM fx WHERE base=? AND quote=? AND source=? AND effective<=? ORDER BY effective DESC LIMIT 1", base, quote, SOURCE, target.isoformat())
    row = known(); hour = datetime.now(timezone.utc).isoformat(timespec="seconds")[:13]
    if not (row and (row["effective"] == target.isoformat() or (not on and row["fetched"][:13] == hour))):   # nothing recent saved, so ask
        try:
            rate, eff = fetch(base, quote, on)
            db.q("INSERT INTO fx(base, quote, rate, effective, fetched, source) VALUES(?,?,?,?,?,?) ON CONFLICT(base, quote, effective, source) DO UPDATE SET fetched=excluded.fetched, rate=excluded.rate", base, quote, str(rate), eff, datetime.now(timezone.utc).isoformat(timespec="seconds"), SOURCE)
        except Exception as e: why = f"the exchange rate service did not answer ({type(e).__name__})"
        row = known()
    if not row: return None, why
    age = (target - date.fromisoformat(row["effective"])).days
    if age > int(policy["fx_max_age_days"]): return None, f"the newest rate is {age} days old and the limit is {policy['fx_max_age_days']}, and {why}" 
    return dict(base=base, quote=quote, rate=D(row["rate"]), source=row["source"], effective=row["effective"], fetched=row["fetched"], kind="reference"), None
