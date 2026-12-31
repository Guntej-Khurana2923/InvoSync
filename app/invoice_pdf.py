"""Draws invoice PDFs, for the test invoices and for "Make a test invoice" on a purchase order."""
from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from .money import SYMBOL, D, r2
W, H = A4
def en(x): return f"{r2(x):,.2f}"
def eu(x): return en(x).translate(str.maketrans(",.", ".,"))   # 1.746,00

WORDS = dict(title="TAX INVOICE", no="Invoice No", date="Invoice Date", po="PO Number", terms="Payment Terms", due="Due Date", to="Bill to", cols=["#", "Description", "Qty", "Unit", "Rate", "Amount"], sub="Subtotal", total="Grand Total", pay="Payment details", name="Account name", acct="A/c No", code="IFSC", tax_id="GSTIN", foot="Computer generated invoice.")
US = dict(WORDS, title="INVOICE", no="Invoice #", date="Date", po="PO Number", terms="Terms", total="Total due", acct="Account No", code="Routing No", tax_id="EIN", foot="Thank you for your business.")
GB = dict(US, no="Invoice No", date="Invoice Date", acct="IBAN", code="BIC", tax_id="VAT No")
DE = dict(title="RECHNUNG", no="Rechnungsnummer", date="Rechnungsdatum", po="Bestellnummer", terms="Zahlungsziel", due="Fällig am", to="Rechnung an", cols=["Pos", "Bezeichnung", "Menge", "Einh.", "Einzelpreis", "Gesamt"], sub="Nettobetrag", total="Gesamtbetrag", pay="Bankverbindung", name="Kontoinhaber", acct="IBAN", code="BIC", tax_id="USt-IdNr.", foot="Steuerfreie Ausfuhrlieferung.")

def draw(fn, v, org, no, date, po, items, taxes=(), cur="INR", color="#2B4C6F", layout="line", words=WORDS, terms=None, due=None, extra=(), bank=None, m=en, sign=""):
    """items: (description, quantity, unit, price). taxes: (name, percent)."""
    c = canvas.Canvas(str(fn) if not hasattr(fn, "write") else fn, pagesize=A4); color = HexColor(color); w = words; sub = sum((D(q) * D(p) for _, q, _, p in items), D(0)); tax = [(f"{k} @ {r}%", r2(sub * D(r) / 100)) for k, r in taxes]; total = sub + sum((t for _, t in tax), D(0)); face = "Times" if layout == "plain" else "Helvetica"; reg, bold = ("Times-Roman", "Times-Bold") if face == "Times" else ("Helvetica", "Helvetica-Bold")
    ident = [f"{v['city']}{'' if v['country'] != 'IN' else ', India'}", f"{w['tax_id']}: {v['tax_id']}"]
    if layout == "band":
        c.setFillColor(color); c.rect(0, H - 92, W, 92, fill=1, stroke=0); c.setFillColor(white); c.setFont(bold, 19); c.drawString(40, H - 45, v["name"]); c.setFont(reg, 9)
        for i, t in enumerate(ident): c.drawString(40, H - 62 - 13 * i, t)
        c.setFillColor(black); c.setFont(bold, 14); c.drawString(40, H - 122, w["title"]); top = H - 148
    elif layout == "plain":
        c.setFont(bold, 21); c.drawString(40, H - 56, v["name"]); c.setFont(reg, 10); c.drawRightString(W - 40, H - 74, ident[0]); c.drawRightString(W - 40, H - 88, ident[1]); c.setFont(bold, 20); c.setFillColor(color); c.drawRightString(W - 40, H - 54, w["title"]); c.setFillColor(black); top = H - 118
    else:
        c.setFillColor(color); c.setFont(bold, 17); c.drawString(40, H - 55, v["name"]); c.setFillColor(black); c.setFont(reg, 9)
        for i, t in enumerate(ident): c.drawString(40, H - 70 - 13 * i, t)
        c.setStrokeColor(color); c.setLineWidth(2); c.line(40, H - 95, W - 40, H - 95); c.setLineWidth(.6); c.setFont(bold, 13); c.drawString(40, H - 118, w["title"]); top = H - 145
    c.setFont(reg, 10); y = top
    for k, t in [(w["no"], no), (w["date"], date), (w["po"], po), (w["terms"], terms), (w["due"], due), *extra]:
        if t: c.drawString(40, y, f"{k}: {t}"); y -= 15
    c.setFont(bold, 9); c.drawString(330, top, w["to"]); c.setFont(reg, 9)
    for i, t in enumerate([org["name"], *org["address"].split(", ", 1), f"GSTIN: {org['tax_id']}"]): c.drawString(330, top - 13 * (i + 1), t)
    y = min(y, top - 70) - 20; xs = [(46, 0), (72, 0), (370, 1), (380, 0), (470, 1), (W - 48, 1)]; put = lambda x, r, t: (c.drawRightString if r else c.drawString)(x, y, t)
    if layout == "plain": c.setLineWidth(1); c.line(40, y + 14, W - 40, y + 14); c.line(40, y - 6, W - 40, y - 6); c.setFont(bold, 10)
    else: c.setFillColor(color); c.rect(40, y - 6, W - 80, 20, fill=1, stroke=0); c.setFillColor(white); c.setFont(bold, 9)
    for (x, r), h in zip(xs, w["cols"]): put(x, r, h)
    c.setFillColor(black); c.setFont(reg, 9.5); y -= 24
    for i, (d, q, u, p) in enumerate(items):
        q = D(q)
        for (x, r), t in zip(xs, [str(i + 1), d, f"{q.normalize():,f}" if m is en else f"{q.normalize():f}", u, sign + m(p), sign + m(q * D(p))]): put(x, r, t)
        c.setStrokeColor(HexColor("#CCCCCC")); c.setLineWidth(.6); c.line(40, y - 7, W - 40, y - 7); y -= 22
    y -= 10
    for k, t in [(w["sub"], sub), *tax]: c.setFont(reg, 9.5); c.drawString(350, y, k); c.drawRightString(W - 48, y, sign + m(t)); y -= 17
    c.setFont(bold, 11); c.drawString(350, y, f"{w['total']} ({cur})"); c.drawRightString(W - 48, y, sign + m(total)); y -= 42
    b = bank or v; c.setFont(bold, 9); c.drawString(40, y, w["pay"]); c.setFont(reg, 9)
    for i, t in enumerate([f"{w['name']}: {v['name']}", f"{w['acct']}: {b['account']}", f"{w['code']}: {b['ifsc']}"]): c.drawString(40, y - 13 * (i + 1), t)
    c.setFont(reg, 8); c.drawString(40, 50, w["foot"]); c.save()
    f = dict(invoice_number=no, invoice_date=None, po_number=po, currency=cur, vendor_tax_id=v["tax_id"], subtotal=float(sub), total=float(total), bank_account=b["account"], line_items=[dict(qty=float(D(q)), rate=float(D(p)), amount=float(r2(D(q) * D(p)))) for _, q, _, p in items])
    return dict(f, tax=float(sum((t for _, t in tax), D(0)))) if tax else f

def taxes_for(v, org):
    if v["country"] != "IN" or org["country"] != "IN": return []
    return [("CGST", 9), ("SGST", 9)] if v["tax_id"][:2] == org["tax_id"][:2] else [("IGST", 18)]

def for_po(fn, v, org, number, on, po, items, cur, terms):
    w = WORDS if v["country"] == "IN" else US if v["country"] == "US" else GB
    return draw(fn, v, org, number, on.strftime("%d %b %Y"), po, items, taxes_for(v, org), cur, words=w, terms=terms, sign="" if cur == "INR" else SYMBOL[cur])
