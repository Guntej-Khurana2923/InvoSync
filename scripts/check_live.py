"""Real checks, no stand-ins: Gemini reads the test invoices that need it, and the exchange rate, email and mailbox services are contacted.
Uses temporary data, so nothing in the app changes. Results are saved in live-results.md. Add --send to email yourself a real test message."""
import os, pathlib, sys, time
ROOT = pathlib.Path(__file__).parents[1]; os.environ.update(DB_PATH=":memory:", STAGE_PAUSE="0"); sys.path.insert(0, str(ROOT)); import app; os.environ.pop("DATABASE_URL", None)   # never touch the real database
from app import fx, inbox, mailer, main, reader, seed
rows = []
def add(area, what, ok, note): rows.append((area, what, {True: "PASS", False: "FAIL", None: "NOT RUN"}[ok], note)); print(f"{rows[-1][2]:8}{area}: {what}. {note}", flush=True)
def ai():
    if not reader.ai_enabled(): return add("Gemini", "Reading invoices", None, "No GEMINI_API_KEY in .env")
    right = of = bad = 0; t_all = []
    for n, s in enumerate(x for x in seed.SAMPLES if x["method"] in ("scan", "ai")):
        if n: time.sleep(float(os.environ.get("SCAN_GAP", "8")))   # stay inside the free limit
        t = time.time(); id = main.start(s["id"] + ".pdf", (ROOT / "samples" / f"{s['id']}.pdf").read_bytes(), "sample", s["id"], "lab", True)
        while (d := main.get(id))["status"] in ("queued", "running"): time.sleep(.1)
        t_all.append(time.time() - t); want = {"approve": "approved", "hold": "hold", "reject": "rejected"}[s["decision"]]
        if d["status"] == "error": add("Gemini", s["title"], False, d["error"]); continue
        g = main.grade(d, main.TRUTH[s["id"]]); right += g["right"]; of += g["of"]; wrong = "; ".join(f"{w['field']} read as {w['read']}, printed {w['printed']}" for w in g["wrong"]); bad += d["outcome"] == "approved" and (want != "approved" or bool(g["wrong"])); why = "" if d["outcome"] == want else f" Expected {want}, got {d['outcome']}: {d['result']['reason']}"
        add("Gemini", s["title"], not wrong and not why, f"{g['right']} of {g['of']} values, {t_all[-1]:.1f} s. {wrong}{why}")
    if of: add("Gemini", "All together", right == of and not bad, f"{right} of {of} values right ({right / of:.0%}), {bad} wrongly approved, average {sum(t_all) / len(t_all):.1f} s")
def rates():
    for c in ("USD", "EUR", "GBP"):
        try: r, on = fx.fetch(c, "INR"); add("Exchange rates", f"{c} to INR", True, f"1 {c} = {r} INR, set on {on}")
        except Exception as e: add("Exchange rates", f"{c} to INR", False, type(e).__name__)
def box():
    if not inbox.ready(): return add("Mailbox", "Sign in", None, "No IMAP settings in .env")
    try: m = inbox.connect(); m.select("INBOX", readonly=True); m.logout(); add("Mailbox", "Sign in", True, "Accepted")
    except Exception as e: add("Mailbox", "Sign in", False, inbox.why(e))
def mail():
    if not mailer.provider(): return add("Email", "Send a message", None, "No Gmail or Resend settings in .env")
    if "--send" not in sys.argv: return add("Email", "Send a message", None, "Run again with --send to send one to the first allowed address")
    try: mailer.transmit({"to": [mailer.demo_inbox() or next(iter(mailer.allowed()), "") or mailer.account()], "subject": "InvoSync test message", "text": "If you can read this, sending works."}); add("Email", "Send a message", True, f"Accepted by {mailer.provider()}. Check the inbox to confirm it arrived.")
    except Exception as e: add("Email", "Send a message", False, str(e)[:150])
if __name__ == "__main__":
    rates(); box(); mail(); ai()
    (ROOT / "live-results.md").write_text(f"# Live results\n\nRun on {time.strftime('%d %b %Y, %H:%M')} with {reader.MODEL}. These contacted the real services.\n\n| Area | Check | Result | Details |\n| --- | --- | --- | --- |\n" + "".join(f"| {a} | {b} | {c} | {d} |\n" for a, b, c, d in rows), encoding="utf-8"); print("\nSaved in live-results.md")
