"""Exact money. Computers store 0.1 slightly wrong, so amounts use Decimal, which works in tens like people do."""
import re
from decimal import ROUND_HALF_UP, Decimal

SYMBOL = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}

def D(x):
    if isinstance(x, Decimal): return x
    return Decimal("0") if x in (None, "") else Decimal(str(x))

def r2(x): return D(x).quantize(Decimal("0.01"), ROUND_HALF_UP)

def money(x, cur="INR"):
    """₹2,03,432 for rupees (Indian grouping), $2,500.00 for the rest."""
    x = r2(x); sign = "-" if x < 0 else ""; whole, dec = str(abs(x)).split(".")
    if cur == "INR":
        h, t = whole[:-3], whole[-3:]
        if h: t = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", h) + "," + t
        return sign + "₹" + t + ("" if dec == "00" else "." + dec)
    return f"{sign}{SYMBOL.get(cur, cur + ' ')}{int(whole):,}.{dec}"

def qty(x):
    x = D(x); return f"{x:f}".rstrip("0").rstrip(".") if "." in f"{x:f}" else f"{x:f}"
