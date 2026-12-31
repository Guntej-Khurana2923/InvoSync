"""The checks and the decision. Plain rules, no AI: the same details against the same records always get the same answer, with a reason."""
import re
from datetime import date, timedelta
from rapidfuzz import fuzz
from . import tax, terms
from .gst import is_valid
from .money import D, money, qty as q_, r2
from .policy import price_check

norm = lambda s: re.sub(r"[^A-Z0-9]", "", str(s or "").upper())
day = lambda s: date.fromisoformat(s).strftime("%d %b %Y").lstrip("0")
LABEL = dict(vendor_name="vendor name", vendor_tax_id="vendor tax number", invoice_number="invoice number", invoice_date="invoice date", total="total amount", po_number="PO number", payment_terms="payment terms", due_date="due date")

class Case:
    """One invoice being judged. Collects findings: pass, note, hold or reject."""
    def __init__(s, policy, org, vendors, pos, ledger, rate): s.findings, s.stage, s.policy, s.org, s.vendors, s.pos, s.ledger, s._rate, s._fx = [], None, policy, org, vendors, pos, ledger, rate, {}
    def add(s, level, code, text, **data): s.findings.append(dict(stage=s.stage, level=level, code=code, text=re.sub(r"(?<!\.)\.\.(?!\.)", ".", text), data=data))
    def at(s, level): return [f for f in s.findings if f["level"] == level]
    def fx(s, cur):
        """Exchange rate from this currency to the reporting currency, asked for once. Returns (record, problem)."""
        if cur not in s._fx: s._fx[cur] = s._rate(cur)
        return s._fx[cur]
    def rate(s, cur): r = s.fx(cur)[0]; return D(r["rate"]) if r else None

# ---------- 3. is the invoice complete and does it add up ----------
def check_document(c, f):
    missing = [LABEL[k] for k in ("invoice_number", "invoice_date", "total") if not f.get(k)]; seen = f.get("currency"); f["currency"] = f.get("currency") or c.org["currency"]; cur = f["currency"] = {"RS": "INR", "₹": "INR", "RUPEES": "INR", "$": "USD", "US$": "USD", "€": "EUR", "£": "GBP"}.get(str(f.get("currency") or "INR").upper().strip(". "), str(f.get("currency") or "INR").upper())
    m = lambda x: money(x, cur)
    if missing:
        c.add("hold", "missing", "No " + " or ".join(missing) + " could be found. It cannot be booked without " + ("it" if len(missing) == 1 else "them") + ", so a person should check the PDF.", missing=missing)
    else: c.add("pass", "complete", "Invoice number, date and total are all present.")
    if not seen: c.add("hold", "currency", "No currency is printed on this invoice, so a person should confirm it.")
    elif cur not in c.policy["currencies"]: c.add("hold", "currency", f"This invoice is in {cur}, which is not on the list of accepted currencies.")
    ghosts = [LABEL.get(k, k.replace("_", " ")) for k, ok in f["grounded"].items() if not ok and k in ("invoice_number", "invoice_date", "total", "po_number", "bank_account", "vendor_tax_id", "due_date")]
    if ghosts: c.add("hold", "unverified", f"The {', '.join(ghosts)} read from this invoice " + ("came out differently on a second reading" if f.get("checked") == "second reading" else "could not be found again in the page text") + ", so it needs checking by eye.")
    items, tol = f["line_items"], D(c.policy["sum_tolerance"])
    if cur != c.org["currency"]: tol = min(tol, D("0.05"))   # a few cents of rounding in other currencies
    lines = sum((D(i["amount"]) for i in items), D(0)); total = D(f["total"]) if f.get("total") is not None else None; vat = D(f.get("tax")); inc = f["tax_included"]
    if inc and total:
        rate = D(f.get("tax_rate") or 18); f["factor"] = 1 + rate / 100; f["net"] = r2(total / f["factor"])
        c.add("note", "tax_inside", f"Tax is included in the price. Taking out {q_(rate)}% leaves {m(f['net'])}, which is what the PO is compared with.")
        if items and abs(lines - total) > tol: c.add("hold", "sum", f"The lines add up to {m(lines)} but the total says {m(total)}.")
    else:
        f["factor"] = D(1); f["net"] = D(f["subtotal"]) if f.get("subtotal") else lines or (total - vat if total else D(0))
        if items and f.get("subtotal") and abs(lines - D(f["subtotal"])) > tol: c.add("hold", "sum", f"The lines add up to {m(lines)} but the subtotal says {m(f['subtotal'])}.")
        if total is not None and abs(f["net"] + vat - total) > tol: c.add("hold", "sum", f"{m(f['net'])} plus tax of {m(vat)} does not equal the stated total of {m(total)}.")
        elif total and items: c.add("pass", "sum", f"Lines, tax and total add up: {m(f['net'])} + {m(vat)} = {m(total)}.")
    if total is not None and total <= 0: c.add("hold", "sum", "The total is zero or below. Credit notes are not handled here.")
    for i in items:
        if i.get("qty") and i.get("rate") and abs(D(i["qty"]) * D(i["rate"]) - D(i["amount"])) > max(tol, D(i["amount"]) / 1000): c.add("hold", "sum", f"\"{i['description']}\": {q_(i['qty'])} at {m(i['rate'])} is not {m(i['amount'])}.")
    if not items: c.add("hold", "no_lines", "No line items could be read, so quantities and prices cannot be checked.")
    if f.get("invoice_date") and date.fromisoformat(f["invoice_date"]) > date.today() + timedelta(days=1): c.add("hold", "future", f"The invoice is dated {day(f['invoice_date'])}, which is in the future.")
    b = f.get("buyer_tax_id")
    if b and norm(b) != norm(c.org["tax_id"]): c.add("hold", "wrong_buyer", f"The invoice is addressed to tax number {b}, which is not {c.org['name']}.")
    elif b: c.add("pass", "buyer", f"Billed to {c.org['name']}, tax number {c.org['tax_id']}. That is us.")

# ---------- 4. who is it from ----------
def check_vendor(c, f, text, scanned):
    g = f.get("vendor_tax_id"); v = next((v for v in c.vendors if g and norm(v["tax_id"]) == norm(g)), None); sure = bool(v)
    if v: c.add("pass", "vendor", f"Tax number {g} belongs to {v['name']}, on the vendor list.")
    else:
        head = [l.strip() for l in text.splitlines() if l.strip()][:4] + ([f["vendor_name"]] if f.get("vendor_name") else [])
        score, v = max(((fuzz.token_sort_ratio(h.lower(), n.lower()) / 100, x) for h in head for x in c.vendors for n in (x["name"], x.get("trading_name")) if n), key=lambda t: t[0], default=(0, None))
        if score < .88:
            c.add("hold", "unknown_vendor", f"{f.get('vendor_name') or 'This sender'}{' (' + g + ')' if g else ''} is not on the approved vendor list. Add the vendor before paying."); return None
        if g: c.add("hold", "gstin_mismatch", f"The name matches {v['name']}, but the tax number on the invoice ({g}) is not the one on file ({v['tax_id']})" + (", and it fails the GSTIN checksum." if v["country"] == "IN" and not is_valid(g) else "."))
        else: c.add("note", "vendor_name", f"No vendor tax number was readable. Matched to {v['name']} by name.")
    if v["status"] != "approved":
        why = f" Reason on file: {v['block_category']}. {v['block_reason']}" if v.get("block_reason") else ""; since = f" since {day(v['blocked_at'][:10])}" if v.get("blocked_at") else ""
        c.add("reject" if sure else "hold", "vendor_blocked", f"{v['name']} is blocked{since}, so it must not be paid.{why}" + ("" if sure else " The match is by name only, so a person should confirm it."), category=v.get("block_category"))
    a, i = f.get("bank_account"), f.get("ifsc")
    if a and (norm(a) != norm(v["account"]) or (i and norm(i) != norm(v["ifsc"]))):
        near = scanned and fuzz.ratio(norm(a), norm(v["account"])) > 85
        c.add("hold", "bank_changed", f"The invoice asks for payment to account ending {norm(a)[-4:]}{' (' + i + ')' if i else ''}. The account on file for {v['name']} ends {norm(v['account'])[-4:]} ({v['ifsc']})." + (" Only a digit or two differ and this is a scan, so it may be a reading error." if near else ""), phone=v["phone"], vendor=v["name"])
    elif a: c.add("pass", "bank", f"Bank account ending {norm(a)[-4:]} matches the vendor record.")
    else: c.add("note", "no_bank", "No bank details on the invoice. Payment goes to the account on file.")
    if f["currency"] not in v["currencies"]: c.add("hold", "vendor_currency", f"{v['name']} is set up to bill in {', '.join(v['currencies'])}, not {f['currency']}.")
    tax.check(c, f, v, c.org); return v

# ---------- 5. have we seen it before ----------
def check_duplicates(c, f, v):
    mine = [b for b in c.ledger if b["vendor"] == v["id"]]; n = norm(f.get("invoice_number"))
    for b in mine:
        if n and norm(b["number"]) == n:
            c.add("reject", "duplicate", f"Invoice {b['number']} from {v['name']} is already {'booked' if b['status'] == 'booked' else 'waiting for review'}, dated {day(b['date'])}.", other=b["number"]); return
    sig = lambda ls: sorted((norm(l["desc"])[:14], round(float(l["qty"] or 0), 2)) for l in ls); me = [dict(desc=i["description"], qty=i["qty"]) for i in f["line_items"]]
    for b in mine:
        amt = sum((D(l["qty"]) * D(l["price"]) for l in b["lines"]), D(0)); gap = abs((date.fromisoformat(f["invoice_date"]) - date.fromisoformat(b["date"])).days) if f.get("invoice_date") else 0
        if not amt or b.get("currency", "INR") != f["currency"] or abs(amt - D(f["net"])) / amt * 100 > D(c.policy["dup_amount_pct"]): continue
        if f.get("service_period") and b.get("period") and f["service_period"].lower() != b["period"].lower():
            if not any(x["code"] == "recurring" for x in c.findings): c.add("pass", "recurring", f"Same amount as {b['number']}, but that covered {b['period']} and this covers {f['service_period']}. A regular monthly bill, not a duplicate.")
            continue
        if gap <= c.policy["dup_days"] and me and sig(me) == sig(b["lines"]):
            c.add("hold", "near_duplicate", f"Same vendor, items, quantities and amount as {b['number']} from {day(b['date'])}, {gap} days apart. Only the invoice number and date differ.", other=b["number"], vendor=v["name"]); return
    if not any(x["code"] == "recurring" for x in c.findings): c.add("pass", "unique", f"Compared with {len(mine)} earlier invoice{'s' * (len(mine) != 1)} from {v['name']}. No match.")

# ---------- 6. which PO ----------
def source(po, i): l = po["lines"][i]; return l.get("po") or po["po"], l.get("i", i)
def billed(po, i, ledger):
    """How much of one PO line earlier invoices have used."""
    no, k = source(po, i); return sum((D(l["qty"]) for b in ledger if b["status"] == "booked" for l in b["lines"] if l["po_line"] == k and (l.get("po") or b["po"]) == no), D(0))
def names(po): return po["po"].replace(", ", " and ") if po["po"].count(",") == 1 else po["po"]
def join(ps):
    """Several POs seen as one, so an invoice can bill against all of them. Every line remembers which PO it came from."""
    if len(ps) == 1: return ps[0]
    return dict(ps[0], po=", ".join(p["po"] for p in ps), terms=ps[0].get("terms") if len({p.get("terms") for p in ps}) == 1 else None, lines=[dict(l, po=p["po"], i=i) for p in ps for i, l in enumerate(p["lines"])])
def lookup(pos, ref): return [p for x in str(ref or "").split(", ") for p in pos if p["po"] == x]
def similar(a, b): return (fuzz.token_set_ratio(a.lower(), b.lower()) * .6 + fuzz.token_sort_ratio(a.lower(), b.lower()) * .4) / 100

def score_po(c, f, po):
    """How well a PO fits: half description, 35% price, 15% whether enough is left to bill."""
    s = []
    for it in f["line_items"]:
        def one(i, l):
            rate, price = float(D(it["rate"]) / D(f["factor"])), float(l["price"]); fit = max(0, 1 - abs(rate - price) / price * 4) if po["currency"] == f["currency"] else 0
            return .5 * similar(it["description"], l["desc"]) + .35 * fit + .15 * (D(it["qty"]) <= D(l["qty"]) - billed(po, i, c.ledger))
        s.append(max(one(i, l) for i, l in enumerate(po["lines"])))
    return sum(s) / len(s) if s else 0

def find_po(c, f, v):
    ref = f.get("po_number"); mine = [p for p in c.pos if p["vendor"] == v["id"]]
    if ref:
        many = ref.split(", "); good = []
        for no in many:
            po = next((p for p in c.pos if p["po"] == no), None)
            if not po: c.add("hold", "po_unknown", f"The invoice quotes {no}, which is not in the PO book.")
            elif po["vendor"] != v["id"]: c.add("hold", "po_other_vendor", f"{no} was issued to a different vendor, not {v['name']}.")
            else:
                if po["status"] != "open": c.add("hold", "po_closed", f"{no} is {po['status']}.")
                elif len(many) == 1: c.add("pass", "po", f"{no} is quoted on the invoice, is open, and was issued to {v['name']}.")
                good.append(po)
        if len(many) == 1 and po and not good: return None
        if len(many) > 1:
            if len({p["currency"] for p in good}) > 1: c.add("hold", "po_mixed", f"{ref} are in different currencies, so one invoice cannot cover them all."); return None
            if len({p.get("terms") for p in good}) > 1: c.add("hold", "po_mixed", f"{ref} have different payment terms. A person should say which apply.")
            if len(good) == len(many) and all(p["status"] == "open" for p in good): c.add("pass", "po", f"One invoice for {len(good)} purchase orders: {names(join(good))}. All are open and were issued to {v['name']}. Each line is checked against the PO it belongs to.")
            if not good: return None
        if good: return join(good)
    ranked = sorted(((score_po(c, f, p), p) for p in mine if p["status"] == "open"), key=lambda t: -t[0])
    if not ranked or not f["line_items"]: c.add("hold", "po_none", f"No PO is quoted and {v['name']} has no open PO to compare with."); return None
    best, po = ranked[0]; second = ranked[1][0] if len(ranked) > 1 else 0
    data = dict(candidates=[dict(po=p["po"], score=round(s * 100), what=p["lines"][0]["desc"]) for s, p in ranked[:3]])
    if best * 100 >= c.policy["po_min_score"] and (best - second) * 100 >= c.policy["po_min_lead"]:
        c.add("note", "po_inferred", f"No valid PO is quoted. {po['po']} fits on description, price and open quantity, scoring {best:.0%}" + (f" against {second:.0%} for the next best, {ranked[1][1]['po']}." if len(ranked) > 1 else "."), **data); return po
    c.add("hold", "po_unclear", f"No valid PO is quoted, and no open PO is a clear match. The closest is {po['po']} at {best:.0%}.", **data); return None

# ---------- 7. do quantity and price agree ----------
def compare(c, f, po):
    rows, used, cur, pc = [], {}, f["currency"], po["currency"]; m = lambda x: money(x, pc); k = D(1); prices = True
    if cur != pc:
        a, b = c.rate(cur), c.rate(pc)
        if c.policy["cross_currency"] == "review" or not a or not b: prices = False; c.add("hold", "cross_currency", f"The invoice is in {cur} but {po['po']} is in {pc}. " + ("There is no usable exchange rate to compare them." if c.policy["cross_currency"] != "review" else "Nobody has authorised billing in another currency, so a person should check."))
        else: k = a / b; c.add("note", "cross_converted", f"The invoice is in {cur} and {po['po']} is in {pc}. The policy allows comparing at the reference rate, 1 {cur} = {k:.4f} {pc}.")
    for it in f["line_items"]:
        n = D(it["qty"]); room = lambda i: D(po["lines"][i]["qty"]) - billed(po, i, c.ledger) - used.get(i, D(0)) >= n   # the same item on two lines: use the one with enough left
        s, _, i = max((similar(it["description"], l["desc"]), room(i), i) for i, l in enumerate(po["lines"])); l = po["lines"][i]; no, k_ = source(po, i); rate = D(it["rate"]) / D(f["factor"]) * k
        row = dict(description=it["description"], po_description=l["desc"], qty=n, unit=l["unit"], rate=rate.quantize(D("0.0001")).normalize(), po_rate=D(l["price"]), ordered=D(l["qty"]), ok=True, qty_ok=True, price_ok=True, po_line=i, po=no, src=k_, currency=pc)
        if s < .60:
            row.update(ok=False, po_line=None, po=None, src=None, po_description=None, po_rate=None, ordered=None, before=None, left=None); rows.append(row)
            c.add("hold", "not_on_po", f"\"{it['description']}\" ({money(it['amount'], cur)}) is not on {names(po)}."); continue
        before = billed(po, i, c.ledger) + used.get(i, D(0)); left = D(l["qty"]) - before; used[i] = used.get(i, D(0)) + n; row.update(before=before, left=left)
        if n > left + D(c.policy["qty_tolerance"]):
            row["ok"] = row["qty_ok"] = False; x = n - left
            c.add("hold", "over_po", f"This bills {q_(n)} {l['unit']} but only {q_(left)} of the {q_(l['qty'])} ordered on {no} are left to bill. {q_(before)} were billed before. The extra {q_(x)} are worth {m(x * D(l['price']))} before tax.", extra=x, left=left, unit=l["unit"], value=x * D(l["price"]), po=no, currency=pc)
        if prices:
            p = price_check(l["price"], rate, n, c.policy["price_pct"], c.policy["price_abs"], c.rate(pc) or 0); row.update(diff_pct=p["pct"], diff_amount=p["extra"], pct_ok=p["pct_ok"], abs_ok=p["abs_ok"])
            if not p["ok"] and p["extra"] > 0:
                row["ok"] = row["price_ok"] = False; cap = money(c.policy["price_abs"], c.org["currency"]); broke = " and ".join(t for t, bad in ((f"{q_(c.policy['price_pct'])}%", not p["pct_ok"]), (f"{cap} a line", not p["abs_ok"])) if bad)
                c.add("hold", "price", f"\"{l['desc']}\" is billed at {m(rate)} against {m(l['price'])} on the PO, {p['pct']:.1f}% higher, costing {m(p['extra'])} more than agreed. That is over the limit of {broke}.", over=p["extra"], po=no, currency=pc)
            elif p["extra"]: c.add("note", "price_ok", f"\"{l['desc']}\" is billed at {m(rate)} against {m(l['price'])} on the PO, within the limits.")
        else: row["price_ok"] = None
        rows.append(row)
    for no in po["po"].split(", ") if "," in po["po"] else []:
        if not any(r["po"] == no for r in rows): c.add("note", "po_unused", f"The invoice quotes {no}, but nothing on it was ordered there.")
    if rows and prices and all(r["ok"] for r in rows): c.add("pass", "matched", f"All {len(rows)} lines agree with {names(po)} on item, price and open quantity." if len(rows) > 1 else f"The line agrees with {names(po)} on item, price and open quantity.")
    return rows

# ---------- 8. payment terms and currency ----------
def check_terms(c, f, v, po):
    a, source = terms.agreed(po, v, c.policy["default_terms"]); p = terms.parse(f.get("payment_terms")); out = dict(net=a["net"], label=terms.label(a), source=source, printed=f.get("payment_terms"), due=None, discount=None)
    if f.get("invoice_date"):
        out["due"] = (date.fromisoformat(f["invoice_date"]) + timedelta(days=a["net"])).isoformat(); clash = None
        if p and p["net"] is not None and p["net"] != a["net"]: clash = f"The invoice says {terms.label(p)} but the {source} says {out['label']}."
        elif f.get("due_date") and f["due_date"] != out["due"]: clash = f"The invoice asks for payment by {day(f['due_date'])}, but {out['label']} from the {source} makes it {day(out['due'])}."
        if clash: c.add("hold", "terms_conflict", clash + " A person should confirm which applies.")
        elif p or f.get("due_date"): c.add("pass", "terms", f"Payment terms agree with the {source}: {out['label']}, due {day(out['due'])}.")
        else: c.add("note", "terms_default", f"No payment terms are printed. Using {out['label']} from the {source}, due {day(out['due'])}.")
        same = p and p.get("pct") is not None and (p["pct"], p["days"]) == (a["pct"], a["days"])
        if a["pct"] is not None and f.get("total"):
            basis = v.get("discount_basis", "total"); d = terms.discount(f["total"], f["total"] if basis == "total" else f["net"], a["pct"], f["invoice_date"], a["days"], out["due"]); out["discount"] = dict(d, days=a["days"], basis=basis, source=source, status="agreed")
            if p and p.get("pct") is not None and not same: out["discount"]["status"] = "review"; c.add("note", "discount_conflict", f"The invoice offers {terms.label(p)} but the {source} says {out['label']}. The discount needs checking before it is used.")
            else: c.add("note", "discount", f"Paying by {day(d['deadline'])} saves {money(d['amount'], f['currency'])}, so {money(d['pay'], f['currency'])} instead of {money(f['total'], f['currency'])}." + (f" Giving that up costs about {d['yearly']}% a year." if d["yearly"] else ""))
        elif p and p.get("pct") is not None: out["discount"] = dict(status="review", pct=p["pct"], days=p["days"], source="invoice only", amount=D(0), pay=D(f.get("total")), deadline=(date.fromisoformat(f["invoice_date"]) + timedelta(days=p["days"])).isoformat(), yearly=None, eligible=D(0), days_early=0, basis=None); c.add("note", "discount_conflict", f"The invoice offers {terms.label(p)}, but no discount is agreed in the {source}. Confirm it before using it.")
    rec, why = c.fx(f["currency"]); rep = c.org["currency"]
    if not rec: c.add("hold", "fx_missing", f"The amount cannot be converted to {rep} because {why}. Without it the approval limit cannot be checked.")
    elif f["currency"] != rep: c.add("pass", "fx", f"{money(f.get('total'), f['currency'])} is {money(D(f.get('total')) * D(rec['rate']), rep)} at 1 {f['currency']} = {q_(rec['rate'])} {rep}. {rec['source']}, set on {day(rec['effective'])}.")
    return out, dict(rec, total=r2(D(f.get("total")) * D(rec["rate"]))) if rec else None

# ---------- 9. decide ----------
# When several things are wrong, lead with the one that could lose the most money.
PRIORITY = ["vendor_blocked", "duplicate", "missing", "currency", "bank_changed", "gstin_mismatch", "near_duplicate", "unknown_vendor", "wrong_buyer", "unverified", "cross_currency", "vendor_currency", "over_po", "price", "not_on_po", "fx_missing"]
rank = lambda x: PRIORITY.index(x["code"]) if x["code"] in PRIORITY else 99
# Approving cannot get past these. The cause has to be fixed first, then the invoice checked again.
HARD = {"vendor_blocked": "the vendor is blocked", "duplicate": "it is already in the system", "missing": "a required detail is missing", "over_po": "it bills more than the PO has left", "unknown_vendor": "the vendor is not on the list", "bank_changed": "the bank account does not match the vendor record",
    "gstin_mismatch": "the tax number does not match the vendor record", "po_unknown": "it has no valid PO", "po_none": "it has no PO", "po_unclear": "the PO is not clear", "po_other_vendor": "the PO belongs to another vendor", "po_closed": "the PO is closed", "fx_missing": "there is no usable exchange rate", "no_lines": "no line items could be read"}
RISK = dict(vendor_blocked=5, bank_changed=5, duplicate=5, near_duplicate=4, gstin_mismatch=4, unknown_vendor=4, over_po=3, price=3, cross_currency=3, not_on_po=3, unverified=3)

def decide(c, f, v, po, rows, tm, fx):
    total = D(f.get("total")); rep = c.org["currency"]; lim = D(c.policy["auto_approve_limit"]); base = fx["total"] if fx else None; m = lambda x: money(x, f["currency"])
    if not c.at("reject") and not c.at("hold") and base is not None and base > lim: c.add("hold", "limit", f"Everything matches, but {money(base, rep)} is above the {money(lim, rep)} limit for approval without a person.")
    rej, hold = sorted(c.at("reject"), key=rank), sorted(c.at("hold"), key=rank)
    if rej or hold:
        top = (rej or hold)[0]; hard = [x["code"] for x in rej + hold if x["code"] in HARD]
        return dict(decision="reject" if rej else "hold", code=top["code"], reason=top["text"], also=[x["text"] for x in (rej + hold)[1:]], codes=[x["code"] for x in rej + hold], hard=hard, blocked="; ".join(dict.fromkeys(HARD[x] for x in hard)), risk=max(RISK.get(x["code"], 2 if x["code"] != "limit" else 1) for x in rej + hold), **dict(zip(("next", "message"), follow_up(top, f, v, c.org))))
    guess = any(x["code"] == "po_inferred" for x in c.findings); left = sum(((D(l["qty"]) - billed(po, i, c.ledger)) * D(l["price"]) for i, l in enumerate(po["lines"])), D(0)) - sum((D(r["qty"]) * D(r["po_rate"]) for r in rows), D(0))
    return dict(decision="approve", code="approved", also=[], codes=[], hard=[], blocked="", risk=0, message=None, reason=f"{v['name']}, {m(total)}{' (' + money(base, rep) + ')' if f['currency'] != rep else ''}. Vendor, {'bank account, ' if f.get('bank_account') else ''}items, quantities and prices all agree with {names(po)}." + (" The PO number was worked out, not quoted." if guess else ""),
        next=[f"Pay {m(total)} to the account on file ending {norm(v['account'])[-4:]}" + (f", due {day(tm['due'])}." if tm and tm["due"] else "."), f"{names(po)} {'have' if ',' in po['po'] else 'has'} {money(left, po['currency'])} left to bill before tax." if left > D("0.5") else f"{names(po)} {'are' if ',' in po['po'] else 'is'} now fully billed."])

def follow_up(x, f, v, org):
    """What to do next, and a drafted message to the vendor where one helps. Internal reasons never go in it."""
    n = f.get("invoice_number") or "without a number"; code, d = x["code"], x["data"]; cur = f["currency"]; m = lambda a, k=cur: money(a, k)
    mail = lambda subj, body: dict(kind="email", subject=subj, body=f"Hello,\n\n{body}\n\nThank you,\nAccounts Payable\n{org['name']}")
    if code == "missing":
        w = " and ".join(d["missing"]); return [f"Look at the PDF. If the {w} is there, correct it here and check again.", "If it really is missing, ask the vendor for a corrected copy and reject this one."], mail(f"Your invoice has no {w}", f"We could not process your invoice{' for ' + m(f['total']) if f.get('total') else ''}{' against ' + f['po_number'] if f.get('po_number') else ''} because it has no {w}. Please send a corrected copy and we will pick it up straight away.")
    if code == "duplicate": return ["No payment. Nothing is booked a second time."], mail(f"Invoice {n}: already received", f"We already have invoice {d['other']} on file, so we have not processed this second copy. If you meant to bill for something new, please send it with its own invoice number.")
    if code == "near_duplicate": return [f"Open {d['other']} beside this one.", "Check whether a second delivery was received. If not, reject this invoice."], mail(f"Invoice {n}: is this a second supply?", f"Invoice {n} has the same items, quantities and amount as your invoice {d['other']}. Could you confirm whether it is for a separate delivery and share the delivery note? If it was sent in error, please confirm so we can cancel it.")
    if code == "bank_changed": return [f"Call {d['vendor']} on {d['phone']}, the number on file. Do not use any contact printed on the invoice.", "If they confirm the change, update the vendor record, then check this invoice again."], dict(kind="call", subject=f"{d['vendor']}, {d['phone']}", body=f"We received invoice {n} for {m(f.get('total'))} asking us to pay a different bank account. Did you change your bank details? When, and who approved it?\n\nAsk them to read out the new account number. Do not read it to them.")
    if code == "over_po": return [f"Ask the vendor for a credit note or a revised invoice for {q_(max(d['left'], D(0)))} {d['unit']}.", f"Or, if the extra was ordered, have the quantity on {d['po']} raised, then check this invoice again."], mail(f"Invoice {n}: quantity is over {d['po']}", f"Invoice {n} bills {q_(d['extra'])} {d['unit']} more than {d['po']} has left. Please send a revised invoice for {q_(max(d['left'], D(0)))} {d['unit']}, or a credit note for the difference of {m(d['value'], d['currency'])} plus tax. If the extra quantity was agreed with our purchasing team, please tell us who approved it.")
    if code == "price": return ["Ask purchasing whether the new price was agreed.", "If not, ask the vendor for a corrected invoice."], mail(f"Invoice {n}: price differs from {d['po']}", f"Invoice {n} is priced {m(d['over'], d['currency'])} above {d['po']}. Please send a corrected invoice, or tell us who agreed the new price.")
    if code in ("po_unclear", "po_none", "po_unknown"): return ["Ask whoever placed the order which PO this belongs to, enter it here and check again."], mail(f"Invoice {n}: PO number needed", f"Could you tell us which purchase order invoice {n} belongs to? We cannot match it from the details on the invoice.")
    if code == "terms_conflict": return ["Check the purchase order or contract. The agreed terms stay in force unless someone confirms a change."], mail(f"Invoice {n}: payment terms", f"The payment terms on invoice {n} are not the ones we have on file. Please confirm the terms we agreed, or send a corrected invoice.")
    if code in ("cross_currency", "vendor_currency", "currency"): return ["Ask purchasing which currency was agreed.", "If the invoice is wrong, ask the vendor for a corrected one."], mail(f"Invoice {n}: currency", f"Invoice {n} is in {cur}, which is not the currency on our order. Please send a corrected invoice, or tell us who agreed the change.")
    if code == "unknown_vendor": return ["Add the vendor after the usual checks, then check this invoice again. Reject it if nobody recognises the sender."], None
    if code == "vendor_blocked": return ["Do not pay. Tell purchasing that this vendor is still sending bills.", "If the block is a mistake, an administrator can lift it on the vendor page. Then check this invoice again."], None
    if code == "fx_missing": return ["Try again later, or ask an administrator to enter an authorised rate in the Policy Centre."], None
    if code == "limit": return ["A manager needs to approve this amount. No problems were found."], None
    return ["Check the point above against the invoice, then approve or reject."], None
