"""The demo company's starting records: vendors, purchase orders and invoices already booked. Everything here is invented."""
from .gst import make

ORG = dict(name="Nilgiri Home Appliances Pvt Ltd", address="Plot 14, Bommasandra Industrial Area, Bengaluru 560099", country="IN", tax_id=make("29AAFCN4821K1Z"), currency="INR", language="en", timezone="Asia/Kolkata", date_format="medium", number_locale="auto",
    contacts=dict(manager="finance.manager@nilgiri.example", admin="administrator@nilgiri.example", ap="accounts.payable@nilgiri.example", procurement="purchasing@nilgiri.example", compliance="compliance@nilgiri.example", finance="finance.control@nilgiri.example"), auto_notify=True, auto_remind=False, auto_inbox=False, inbox_minutes=1)

def _v(id, name, city, g, acct, ifsc, phone, email, status="approved", country="IN", currencies=("INR",), terms="Net 30", **more):
    return dict(dict(id=id, name=name, trading_name="", city=city, address="", country=country, tax_id=make(g) if country == "IN" else g, account=acct, ifsc=ifsc, phone=phone, email=email, currencies=list(currencies), terms=terms, discount_basis="total",
                     status=status, block_category=None, block_reason=None, blocked_by=None, blocked_at=None, review_on=None), **more)

VENDORS = [
    _v("V-01", "Sahyadri Packaging Works LLP", "Pune", "27AALFS7314M1Z", "50200047118263", "HDFC0000149", "+91 20 5550 0141", "billing@sahyadripack.example"),
    _v("V-02", "Kaveri Precision Components Pvt Ltd", "Hosur", "33AAGCK2057P1Z", "112805001934", "ICIC0001128", "+91 4344 555 018", "accounts@kaveriprecision.example"),
    _v("V-03", "Meridian Freight and Logistics", "Bengaluru", "29ABKFM6642R1Z", "39028841756", "SBIN0007982", "+91 80 5550 0177", "ops@meridianfreight.example"),
    _v("V-04", "Brightpath Facility Services", "Bengaluru", "29AATFB9180C1Z", "918020047713560", "UTIB0000333", "+91 80 5550 0126", "invoices@brightpathfs.example"),
    _v("V-05", "Orbit Industrial Supplies", "Ahmedabad", "24AAHFO3395D1Z", "03412560001877", "HDFC0000341", "+91 79 5550 0192", "sales@orbitindustrial.example"),
    _v("V-06", "Vetri Electricals", "Coimbatore", "33AAJFV8126H1Z", "601205019944", "ICIC0006012", "+91 422 555 0163", "accounts@vetrielectricals.example"),
    _v("V-07", "Crestline Office Interiors", "Bengaluru", "29AACFC4473L1Z", "20147755310", "SBIN0004211", "+91 80 5550 0109", "hello@crestline.example", "blocked", block_category="Contractual dispute",
       block_reason="Two chair deliveries were short and the credit note is still outstanding.", blocked_by="Purchasing", blocked_at="2026-11-18T10:20:00+00:00"),
    _v("V-08", "Deccan Surface Coatings Pvt Ltd", "Hyderabad", "36AAGCD7718K1Z", "50200061904471", "HDFC0001627", "+91 40 5550 0134", "accounts@deccancoatings.example"),
    _v("V-09", "Palghat Fasteners", "Palakkad", "32AAKFP2286N1Z", "14870200003915", "FDRL0001487", "+91 491 555 0172", "sales@palghatfasteners.example"),
    _v("V-10", "Coastline Safety Gear", "Mangaluru", "29ABDFC9034T1Z", "0721101015528", "CNRB0000721", "+91 824 555 0118", "orders@coastlinesafety.example"),
    _v("V-11", "Nandi Canteen Services", "Bengaluru", "29AAPFN6157J1Z", "40118826390", "SBIN0010363", "+91 80 5550 0185", "billing@nandicanteen.example"),
    _v("V-12", "Cedar Falls Controls Inc.", "Cedar Falls, Iowa", "42-5550184", "9000018842", "110000000", "+1 319 555 0147", "billing@cedarfallscontrols.example", country="US", currencies=("USD",), terms="1/15 Net 45"),
    _v("V-13", "Rheintal Messtechnik GmbH", "Lörrach", "DE999999999", "DE89370400440532013000", "COBADEFFXXX", "+49 7621 5550 12", "rechnung@rheintal-messtechnik.example", country="DE", currencies=("EUR",)),
    _v("V-14", "Pennine Gauge Works Ltd", "Sheffield", "GB999000018", "GB82WEST12345698765432", "WESTGB2L", "+44 114 496 0133", "accounts@penninegauge.example", country="GB", currencies=("GBP",)),
]

def _p(no, vendor, date, lines, kind="goods", status="open", currency="INR", terms=None):
    return dict(po=no, vendor=vendor, date=date, kind=kind, status=status, currency=currency, terms=terms,
                lines=[dict(desc=d, qty=q, unit=u, price=p) for d, q, u, p in lines])

POS = [
    _p("PO-4082", "V-09", "2026-07-30", [("Hex bolt M8 x 25 zinc plated", 9000, "nos", 3.4)], status="closed"),
    _p("PO-4090", "V-06", "2026-09-22", [("LED panel light 40 W 2x2 ft", 100, "nos", 1180)], status="closed"),
    _p("PO-4098", "V-04", "2026-09-25", [("Housekeeping services, Bommasandra plant, monthly", 12, "month", 86000)], kind="recurring"),
    _p("PO-4101", "V-01", "2026-12-01", [("Corrugated carton 5-ply 600x400x400 mm", 2000, "nos", 62), ("Bubble wrap roll 1 m x 100 m", 40, "roll", 850), ("BOPP packing tape 48 mm", 300, "nos", 48)]),
    _p("PO-4107", "V-02", "2026-10-12", [("Compressor mounting bracket CB-12", 1200, "nos", 410)]),
    _p("PO-4112", "V-05", "2026-11-18", [("Ball bearing 6204-2RS", 800, "nos", 145), ("Lithium grease EP2 18 kg pail", 24, "pail", 3950)]),
    _p("PO-4120", "V-03", "2026-11-30", [("Inbound container haulage, Chennai Port to Bengaluru plant, 20 ft", 6, "trip", 38500)]),
    _p("PO-4121", "V-03", "2026-11-30", [("Pallet storage and handling, Whitefield warehouse", 200, "pallet", 420)]),
    _p("PO-4125", "V-06", "2026-12-04", [("LED panel light 40 W 2x2 ft", 150, "nos", 1180)]),
    _p("PO-4126", "V-08", "2026-11-24", [("Powder coating RAL 9016 white", 900, "kg", 320)]),
    _p("PO-4127", "V-09", "2026-11-27", [("Hex bolt M8 x 25 zinc plated", 20000, "nos", 3.4), ("Nyloc nut M8", 20000, "nos", 1.6)]),
    _p("PO-4128", "V-10", "2026-12-02", [("Safety shoes S3", 120, "pair", 1650), ("Safety helmet, yellow", 80, "nos", 310)]),
    _p("PO-4129", "V-11", "2026-11-28", [("Canteen meals, December", 4200, "meal", 62)]),
    _p("PO-4130", "V-02", "2026-12-03", [("Hinge pin HP-08", 5000, "nos", 18)]),
    _p("PO-4131", "V-05", "2026-12-07", [("V-belt B-52", 60, "nos", 420)]),
    _p("PO-4132", "V-01", "2026-12-15", [("Foam corner guard set", 3000, "set", 14)]),
    _p("PO-4133", "V-06", "2026-12-18", [("Copper cable 2.5 sq mm, 90 m coil", 40, "coil", 2450)]),
    _p("PO-4134", "V-08", "2026-12-21", [("Epoxy primer, grey, 20 L", 30, "drum", 4100)]),
    _p("PO-4135", "V-08", "2026-12-22", [("High temperature masking tape 25 mm", 400, "roll", 95)]),
    _p("PO-4136", "V-06", "2026-12-05", [("Annual electrical maintenance, Bommasandra plant", 1, "year", 423728.81)], terms="2/10 Net 30"),
    _p("PO-4140", "V-13", "2026-11-20", [("Drucksensor PS-40, 0 bis 10 bar", 12, "pcs", 145.5), ("Kalibrierzertifikat", 12, "pcs", 18.25)], currency="EUR"),
    _p("PO-4141", "V-12", "2026-11-25", [("Temperature controller TC-9", 10, "pcs", 220), ("Mounting kit", 10, "pcs", 30)], currency="USD"),
    _p("PO-4142", "V-14", "2026-12-01", [("Dial pressure gauge 100 mm", 20, "pcs", 38.5)], currency="GBP"),
]

def _h(vendor, no, date, po, lines, period=None, paid=0):
    return dict(vendor=vendor, number=no, date=date, po=po, period=period, paid=paid,
                lines=[dict(po_line=i, desc=d, qty=q, price=p) for i, d, q, p in lines])

HISTORY = [
    _h("V-09", "PF/2207", "2026-08-20", "PO-4082", [(0, "Hex bolt M8 x 25 zinc plated", 9000, 3.4)]),
    _h("V-06", "VE-0871", "2026-10-10", "PO-4090", [(0, "LED panel light 40 W 2x2 ft", 100, 1180)], paid=60000),
    _h("V-04", "BFS/26-27/0418", "2026-10-31", "PO-4098", [(0, "Housekeeping services, Bommasandra plant, monthly", 1, 86000)], "October 2026", paid=101480),
    _h("V-04", "BFS/26-27/0463", "2026-11-30", "PO-4098", [(0, "Housekeeping services, Bommasandra plant, monthly", 1, 86000)], "November 2026"),
    _h("V-02", "KPC/2611", "2026-11-05", "PO-4107", [(0, "Compressor mounting bracket CB-12", 500, 410)], paid=241900),
    _h("V-02", "KPC/2648", "2026-11-27", "PO-4107", [(0, "Compressor mounting bracket CB-12", 450, 410)]),
    _h("V-05", "OIS-2291", "2026-12-02", "PO-4112", [(0, "Ball bearing 6204-2RS", 400, 145), (1, "Lithium grease EP2 18 kg pail", 12, 3950)]),
]

def _o(vendor, no, ago, po, terms, desc, qty, unit, price): return dict(vendor=vendor, number=no, ago=ago, po=po, terms=terms, desc=desc, qty=qty, unit=unit, price=price)
# Approved bills with an early payment discount. Their dates count back from the day the demo starts, so there is always something worth deciding.
OFFERS = [
    _o("V-03", "MFL-1171", 7, "PO-4150", "2/10 Net 30", "Dedicated truck hire, Bengaluru to Pune", 4, "trip", 52500),
    _o("V-09", "PF/2420", 4, "PO-4151", "3/15 Net 45", "Stainless anchor bolt M12 x 100", 3000, "nos", 38.5),
    _o("V-08", "DSC/1098", 2, "PO-4152", "1/20 Net 45", "Zinc phosphate primer, 20 L", 36, "drum", 5150),
    _o("V-10", "CSG-758", 5, "PO-4153", "0.5/20 Net 60", "Cut-resistant gloves", 900, "pair", 185),
    _o("V-11", "NCS/311", 1, "PO-4154", "2/30 Net 60", "Canteen equipment rental, quarterly", 1, "quarter", 148000),
    _o("V-01", "SPW/2026/1160", 3, "PO-4155", "1.5/45 Net 90", "Printed outer carton, refrigerator", 2400, "nos", 142),
]

def _s(id, title, kind, method, decision, note, checks): return dict(id=id, title=title, kind=kind, method=method, decision=decision, note=note, checks=checks)
SAMPLES = [
    _s("01-clean-match", "Clean match", "normal", "digital", "approve", "Three lines, PO quoted, everything agrees.", "All checks pass"),
    _s("02-split-po-overbilled", "Third part-bill goes over the PO", "edge", "digital", "hold", "One PO split into three invoices. The first two used 950 of 1,200, and this one asks for 300.", "Quantity left on the PO"),
    _s("17-one-bill-two-pos", "One invoice for two POs", "edge", "digital", "approve", "The other way round. Each line has to be matched to the right PO, and part of one stays open.", "Several POs, line by line"),
    _s("03-same-bill-new-number", "Same bill, new invoice number", "edge", "scan", "hold", "Passes a check on invoice numbers alone.", "Lookalike invoices"),
    _s("04-no-po-tax-inside", "No PO, tax hidden in the total", "edge", "scan", "approve", "The vendor has two open POs, so the right one has to be worked out.", "PO scoring, tax taken out"),
    _s("05-bank-details-changed", "Everything matches except the bank account", "edge", "digital", "hold", "A common payment fraud.", "Bank account against the vendor record"),
    _s("06-price-raised", "Price is higher than agreed", "edge", "digital", "hold", "Each drum costs 5% more than the PO.", "Price limits from the Policy Centre"),
    _s("07-missing-number", "No invoice number", "edge", "ai", "hold", "The AI is asked to look again, and must not invent one.", "Missing details"),
    _s("08-blocked-vendor", "Vendor is blocked", "edge", "digital", "reject", "Shows the recorded reason for the block.", "Vendor status"),
    _s("09-exact-duplicate", "Exact duplicate", "edge", "digital", "reject", "An invoice that is already booked.", "Invoice number history"),
    _s("10-monthly-repeat", "Same amount every month, and that is fine", "normal", "digital", "approve", "Must not be mistaken for a duplicate.", "Service period"),
    _s("11-us-dollars", "US invoice in dollars", "international", "digital", "approve", "$2,500 against a dollar PO, reported in rupees. 1% off if paid in 15 days.", "Same-currency match, live reference rate"),
    _s("12-german-euros", "German invoice in euros", "international", "ai", "approve", "German headings and number format, 1.746,00 not 1,746.00.", "AI reading, exchange rate"),
    _s("13-early-payment", "2% off for paying early", "payment", "digital", "hold", "Terms are 2/10 Net 30. Over the automatic limit, so a manager approves it first.", "Discount and yearly return"),
    _s("14-phone-photo", "Photo taken on a phone", "normal", "scan", "approve", "Tilted and in shadow, with no text in the file.", "Two AI readings compared"),
    _s("15-already-overdue", "Arrived late and already overdue", "payment", "digital", "approve", "Dated 10 November on 30-day terms.", "Due date and ageing"),
    _s("16-email-demo", "The one to email", "email", "digital", "approve", "Send this PDF to the connected inbox, then press Sync now.", "Email collection"),
]
EXTRA = {"09-exact-duplicate", "10-monthly-repeat", "12-german-euros", "14-phone-photo", "15-already-overdue", "16-email-demo"}   # used by the automatic tests, kept off the page so a demo stays short
SHOWN = [s for s in SAMPLES if s["id"] not in EXTRA]
