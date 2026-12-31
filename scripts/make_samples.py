"""Draws the 17 test invoices in samples/, and truth.json with what is really printed on each one.
Fourteen are normal PDFs. Three are scans: a picture inside a PDF, with no text to read."""
import io, json, pathlib, random, sys
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageFilter
from reportlab.pdfgen import canvas
from app.invoice_pdf import A4, DE, H, US, W, draw, eu, taxes_for
from app.seed import ORG, SAMPLES, VENDORS
OUT = pathlib.Path(__file__).parents[1] / "samples"; V = {v["id"]: v for v in VENDORS}; TRUTH = {}

def grain(im, seed): random.seed(seed); return Image.blend(im, Image.merge("RGB", [Image.effect_noise(im.size, 24)] * 3), .08)
def tilt(angle): return lambda im: im.rotate(angle, fillcolor=(244, 244, 244), resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(.6))
def phone(im):
    """Taken at an angle on a desk, with a shadow across one side."""
    w, h = im.size; desk = Image.new("RGB", (w + 260, h + 260), (118, 92, 70)); desk.paste(im, (130, 130)); a, b = desk.size
    desk = desk.transform(desk.size, Image.QUAD, (30, 0, 0, b - 20, a - 10, b, a - 90, 50), Image.BICUBIC, fillcolor=(118, 92, 70)); shade = Image.linear_gradient("L").rotate(90).resize(desk.size).point(lambda p: 120 + p * 135 // 255)
    return ImageChops.multiply(desk, Image.merge("RGB", [shade] * 3)).filter(ImageFilter.GaussianBlur(.7))
def as_scan(make, path, damage, seed):
    b = io.BytesIO(); t = make(b); im = pdfium.PdfDocument(b.getvalue())[0].render(scale=200 / 72).to_pil().convert("RGB"); grain(damage(im), seed).save(path, "PDF", resolution=200, quality=72); return t

def freight(fn, v):
    """No PO, one bundled line, tax inside the price."""
    c = canvas.Canvas(fn, pagesize=A4); c.setFont("Times-Bold", 21); c.drawCentredString(W / 2, H - 60, v["name"].upper()); c.setFont("Times-Roman", 11); c.drawCentredString(W / 2, H - 77, f"Transport contractors, {v['city']}"); c.drawCentredString(W / 2, H - 92, "GSTIN: " + v["tax_id"]); c.rect(40, 210, W - 80, H - 320)
    c.setFont("Times-Bold", 13); c.drawCentredString(W / 2, H - 130, "FREIGHT BILL"); c.setFont("Times-Roman", 12); c.drawString(52, H - 160, "Bill No: MFL-1187"); c.drawRightString(W - 52, H - 160, "Date: 18-12-2026"); c.drawString(52, H - 185, "To: " + ORG["name"]); c.drawString(52, H - 202, "GSTIN: " + ORG["tax_id"]); c.line(40, H - 220, W - 40, H - 220)
    c.setFont("Times-Bold", 11); y = H - 238
    for x, t, r in [(52, "Particulars", 0), (375, "Trips", 1), (460, "Rate", 1), (W - 52, "Amount", 1)]: (c.drawRightString if r else c.drawString)(x, y, t)
    c.line(40, y - 8, W - 40, y - 8); c.setFont("Times-Roman", 12); y -= 32; c.drawString(52, y, "Container haulage Chennai Port to Bengaluru, 20 ft"); c.drawRightString(375, y, "2"); c.drawRightString(460, y, "45,430.00"); c.drawRightString(W - 52, y, "90,860.00")
    c.setFont("Times-Bold", 13); c.drawString(52, 262, "Total Payable"); c.drawRightString(W - 52, 262, "90,860.00"); c.setFont("Times-Roman", 11); c.drawString(52, 240, "Rates inclusive of GST 18%"); c.drawString(52, 224, "Vehicles KA 01 AB 1204 and KA 01 AB 1377"); c.drawString(52, 180, f"A/c No: {v['account']}"); c.drawString(52, 164, f"IFSC: {v['ifsc']}"); c.drawRightString(W - 52, 120, "For " + v["name"]); c.save()
    return dict(invoice_number="MFL-1187", invoice_date=None, po_number=None, currency="INR", vendor_tax_id=v["tax_id"], total=90860.0, bank_account=v["account"], line_items=[dict(qty=2.0, rate=45430.0, amount=90860.0)])

def main():
    OUT.mkdir(exist_ok=True); [p.unlink() for p in OUT.glob("*.pdf")]
    def go(sid, iso, make, damage=None):
        n = int(sid[:2]); name = next(s["id"] for s in SAMPLES if s["id"].startswith(sid)); path = OUT / f"{name}.pdf"; t = as_scan(make, path, damage, n) if damage else make(str(path)); t["invoice_date"] = iso; TRUTH[name] = dict(fields=t)
    def inv(vid, no, on, po, items, **k): v = V[vid]; return lambda fn: draw(fn, v, ORG, no, on, po, items, taxes_for(v, ORG), **k)
    carton = [("Corrugated carton 5-ply 600x400x400 mm", 2000, "nos", 62), ("Bubble wrap roll 1 m x 100 m", 40, "roll", 850), ("BOPP packing tape 48 mm", 300, "nos", 48)]; orbit = [("Ball bearing 6204-2RS", 400, "nos", 145), ("Lithium grease EP2 18 kg pail", 12, "pail", 3950)]
    go("01", "2026-12-16", inv("V-01", "SPW/2026/1187", "16 Dec 2026", "PO-4101", carton, color="#8A4B1F", terms="Net 30"))
    go("02", "2026-12-19", inv("V-02", "KPC/2703", "19/12/2026", "PO-4107", [("Compressor mounting bracket CB-12", 300, "nos", 410)], color="#24476B", layout="band", terms="Net 30"))
    go("03", "2026-12-21", inv("V-05", "OIS-2319", "21-12-2026", "PO-4112", orbit, color="#444444"), tilt(.35))
    go("04", "2026-12-18", lambda fn: freight(fn, V["V-03"]), tilt(-.4))
    go("05", "2026-12-22", inv("V-06", "VE-0932", "22 December 2026", "PO-4125", [("LED panel light 40 W 2x2 ft", 150, "nos", 1180)], color="#1E6B57", layout="band", terms="Net 30", bank=dict(account="77120100045821", ifsc="KKBK0008063")))
    go("06", "2026-12-26", inv("V-08", "DSC/1115", "26 Dec 2026", "PO-4134", [("Epoxy primer, grey, 20 L", 30, "drum", 4305)], color="#7A3B2E", terms="Net 30"))
    go("07", "2026-12-20", inv("V-01", None, "20 Dec 2026", "PO-4132", [("Foam corner guard set", 3000, "set", 14)], color="#8A4B1F"))
    go("08", "2026-12-23", inv("V-07", "COI-0774", "23 Dec 2026", None, [("Ergonomic office chair, mesh back", 12, "nos", 7450)], color="#3C5A3C"))
    go("09", "2026-12-02", inv("V-05", "OIS-2291", "02-12-2026", "PO-4112", orbit, color="#444444"))
    go("10", "2026-12-28", inv("V-04", "BFS/26-27/0511", "28 Dec 2026", "PO-4098", [("Housekeeping services, Bommasandra plant, monthly", 1, "month", 86000)], color="#5B4A7A", layout="plain", extra=[("Service period", "December 2026")]))
    go("11", "2026-12-29", inv("V-12", "CFC-20418", "December 29, 2026", "PO-4141", [("Temperature controller TC-9", 10, "pcs", 220), ("Mounting kit", 10, "pcs", 30)], cur="USD", color="#7A1F2B", layout="plain", words=US, terms="1/15 Net 45", sign="$"))
    go("12", "2026-12-12", inv("V-13", "RM-2026-0418", "12.12.2026", "PO-4140", [("Drucksensor PS-40, 0 bis 10 bar", 12, "Stk", 145.5), ("Kalibrierzertifikat", 12, "Stk", 18.25)], cur="EUR", color="#2F4F4F", words=DE, terms="30 Tage netto", m=eu))
    go("13", "2026-12-30", inv("V-06", "VE-0960", "30 December 2026", "PO-4136", [("Annual electrical maintenance, Bommasandra plant", 1, "year", 423728.81)], color="#1E6B57", layout="band", terms="2/10 Net 30"))
    go("14", "2026-12-26", inv("V-08", "DSC/1122", "26 Dec 2026", "PO-4126", [("Powder coating RAL 9016 white", 300, "kg", 320)], color="#7A3B2E"), phone)
    go("15", "2026-11-10", inv("V-09", "PF/2391", "10 Nov 2026", "PO-4127", [("Hex bolt M8 x 25 zinc plated", 8000, "nos", 3.4), ("Nyloc nut M8", 8000, "nos", 1.6)], color="#4B5D23", layout="plain", terms="Net 30", due="10 Dec 2026"))
    go("16", "2026-12-29", inv("V-10", "CSG-771", "29 Dec 2026", "PO-4128", [("Safety shoes S3", 60, "pair", 1650), ("Safety helmet, yellow", 40, "nos", 310)], color="#B4560F", layout="band", terms="Net 30"))
    go("17", "2026-12-28", inv("V-08", "DSC/1130", "28 Dec 2026", "PO-4126, PO-4135", [("Powder coating RAL 9016 white", 200, "kg", 320), ("High temperature masking tape 25 mm", 400, "roll", 95)], color="#7A3B2E", terms="Net 30"))
    (OUT / "truth.json").write_text(json.dumps(TRUTH, indent=1), encoding="utf-8")
    (OUT / "what-to-expect.txt").write_text("Test invoices\n\nThe Test Laboratory runs these without touching your real records. Uploading them books them for real, so uploading one twice gives a duplicate.\nThe scans, 07 and 12 need a Gemini key.\n\nFile | Expected | What it shows\n" + "\n".join(f"{s['id']}.pdf | {dict(approve='Approved', hold='On hold', reject='Rejected')[s['decision']]} | {s['title']}" for s in SAMPLES) + "\n", encoding="utf-8"); print(len(TRUTH), "invoices written")
if __name__ == "__main__": main()
