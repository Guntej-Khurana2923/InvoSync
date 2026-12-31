"""The company's own limits. Each change makes a new version, and every invoice remembers the version that judged it."""
from . import db
from .money import D
from .terms import parse

DEFAULT = dict(price_pct="2", price_abs="1000", qty_tolerance="0", auto_approve_limit="250000", dup_days=45, dup_amount_pct="1", po_min_score=75, po_min_lead=15, sum_tolerance="2",
    currencies=["INR", "USD", "EUR", "GBP"], fx_basis="latest", fx_max_age_days=5, fx_manual={}, cross_currency="review", default_terms="Net 30", discount_alert_days=5, funding_cost_pct="10", due_alert_days=7, reminder_every_days=7)
# key: (kind, lowest, highest)
LIMITS = dict(price_pct=("n", 0, 50), price_abs=("n", 0, 10**7), qty_tolerance=("n", 0, 1000), auto_approve_limit=("n", 0, 10**9), dup_days=("i", 1, 365), dup_amount_pct=("n", 0, 10), po_min_score=("i", 50, 100), po_min_lead=("i", 0, 50),
    sum_tolerance=("n", 0, 100), fx_max_age_days=("i", 0, 30), discount_alert_days=("i", 0, 60), funding_cost_pct=("n", 0, 100), due_alert_days=("i", 0, 60), reminder_every_days=("i", 1, 60))
KNOWN = ("INR", "USD", "EUR", "GBP")

def validate(new):
    """Returns clean values, or raises ValueError in plain words."""
    out = dict(DEFAULT)
    for k, (kind, lo, hi) in LIMITS.items():
        try: v = D(new.get(k, DEFAULT[k]))
        except Exception: raise ValueError(f"{k}: enter a number.")
        if not v.is_finite() or not lo <= v <= hi: raise ValueError(f"{k}: must be between {lo} and {hi}.")
        if kind == "i" and v != int(v): raise ValueError(f"{k}: must be a whole number.")
        out[k] = int(v) if kind == "i" else f"{v:f}"
    cur = [c for c in KNOWN if c in (new.get("currencies") or [])]
    if not cur: raise ValueError("currencies: accept at least one currency.")
    out["currencies"] = cur
    for k, ok in (("fx_basis", ("latest", "invoice_date", "manual")), ("cross_currency", ("review", "convert"))):
        if new.get(k, DEFAULT[k]) not in ok: raise ValueError(f"{k}: not a valid choice.")
        out[k] = new.get(k, DEFAULT[k])
    out["fx_manual"] = {}
    for c, r in (new.get("fx_manual") or {}).items():
        if c not in KNOWN or r in ("", None): continue
        try: r = D(r)
        except Exception: raise ValueError("fx_manual: enter a number for each rate.")
        if not 0 < r < 100000: raise ValueError("fx_manual: a rate must be above zero.")
        out["fx_manual"][c] = f"{r:f}"
    t = parse(new.get("default_terms", DEFAULT["default_terms"]))
    if not t or t["net"] is None: raise ValueError("default_terms: write something like Net 30.")
    out["default_terms"] = str(new.get("default_terms", DEFAULT["default_terms"])).strip(); return out

def current():
    import json
    r = db.one("SELECT * FROM policies ORDER BY version DESC LIMIT 1"); return dict(json.loads(r["data"]), version=r["version"])

def price_check(po_price, inv_price, q, pct, cap, to_report=1):
    """Is a higher price still acceptable? Both limits must pass: the percentage per unit, and the extra money on the whole line in reporting currency."""
    po_price, inv_price, q = D(po_price), D(inv_price), D(q)
    diff = ((inv_price - po_price) / po_price * 100).quantize(D("0.0001")) if po_price else D(0); extra = ((inv_price - po_price) * q).quantize(D("0.01")); extra_rep = (extra * D(to_report)).quantize(D("0.01"))
    a, b = diff <= D(pct), extra_rep <= D(cap); return dict(pct=diff, extra=extra, extra_rep=extra_rep, pct_ok=a, abs_ok=b, ok=a and b)
