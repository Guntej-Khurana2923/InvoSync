"""Tax checks, by country. Small on purpose: anything it does not know goes to a person. This is not a tax compliance engine."""
import re
from .money import D
EU_RATES = {"DE": (19, 7), "FR": (20, 10, D("5.5"), D("2.1")), "ES": (21, 10, 4), "NL": (21, 9)}   # standard and reduced rates, plus 0
EU_ID = {"DE": r"DE\d{9}", "FR": r"FR[A-Z0-9]{2}\d{9}", "ES": r"ES[A-Z0-9]\d{7}[A-Z0-9]", "NL": r"NL\d{9}B\d{2}"}

def check(c, f, v, org):
    here, there = org["country"], v.get("country", "IN"); types = set(f.get("tax_types") or []) & {"IGST", "CGST", "SGST"}; tax = D(f.get("tax"))
    if here == there == "IN":
        if not types: return
        same = v["tax_id"][:2] == org["tax_id"][:2]; right = "CGST and SGST" if same else "IGST"; where = "the same" if same else "another"
        if ("IGST" in types) == same: c.add("hold", "tax_type", f"{v['name']} is in {where} state, so this should carry {right}, not {' and '.join(sorted(types))}. Paying it as is puts the tax credit at risk.")
        else: c.add("pass", "tax_type", f"{' and '.join(sorted(types))} is the right tax for a vendor in {where} state.")
    elif here == there and here in EU_RATES:
        if not re.fullmatch(EU_ID[here], v["tax_id"].replace(" ", "")): c.add("note", "vat_id", f"{v['tax_id']} does not look like a {here} VAT number.")
        rate = (tax / D(f["net"]) * 100) if D(f.get("net")) else D(0); near = next((r for r in (0, *EU_RATES[here]) if abs(rate - r) < D("0.15")), None)
        if near is None: c.add("hold", "tax_type", f"The VAT works out at {rate:.1f}%, which is not a {here} rate.")
        else: c.add("pass", "tax_type", f"VAT of {near}% is a valid {here} rate.")
    elif here == there: c.add("hold", "tax_unsupported", f"Tax rules for {here} are not set up, so a person should check the tax.")
    elif types and there != "IN": c.add("hold", "tax_type", f"{v['name']} is outside India but the invoice charges Indian GST.")
    elif tax: c.add("hold", "tax_unsupported", f"This is a cross-border invoice with tax of {tax} charged. The right treatment depends on the supply, so a person should check it.")
    else: c.add("pass", "tax_cross_border", f"Cross-border supply from {there} with no foreign tax charged. Import tax or reverse charge is handled separately by your tax team.")
