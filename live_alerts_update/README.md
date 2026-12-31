# InvoSync

From invoice to decision.

Finance teams get hundreds of vendor invoices a month. Someone opens each PDF, finds the purchase order, checks the numbers and decides whether to pay. Most are fine. The few that aren't are easy to miss, and those are the expensive ones.

InvoSync does the checking. It approves, holds or rejects each invoice and says why. After that it keeps track of when the money is due.

**AI reads. Rules decide. Humans handle exceptions.**

## What happens to an invoice

1. **Open the file** and see if it's a normal PDF or a scan.
2. **Read the details.** Normal PDFs are read without AI. Gemini only takes over for scans and layouts the simple reader can't manage.
3. **Check it's complete and adds up.**
4. **Check the vendor**, their bank account and the type of tax.
5. **Look for duplicates**, including the same bill with a new number.
6. **Find the purchase order**, or work out which one fits.
7. **Compare quantity and price**, counting what earlier invoices already used.
8. **Check payment terms and currency.**
9. **Decide.**

I kept AI away from the decision on purpose. It's good at reading messy pages, but it can be confidently wrong. So whatever it reads is looked up again on the page, or read twice if it's a scan, and then checked against the totals, the vendor list and the PO.

## Who does what

The app is built around the AP analyst, who sees six pages: Overview, Process invoices, Invoice register, On hold, Purchase orders and Vendors.

An analyst can suggest any change, like approving a held invoice or updating a vendor's bank account. Nothing happens until a finance manager agrees, and nobody can approve their own request. If the record changes in the meantime, the request can't be used. An administrator can do everything, including changing the rules.

## What else is in it

- **Overview.** What was approved, held and rejected, and what is unpaid, partly paid, paid and overdue.
- **On hold.** Held invoices in order of urgency. Some problems can't be approved away: a blocked vendor, a changed bank account or more than the PO has left. You fix the cause and check again.
- **Look.** Light and dark, with a switch in the menu. Ctrl K finds any invoice, vendor or page.
- **Lists.** Every list has the same bar on top: choose a vendor, sort it, or group it by vendor, status or month.
- **Settings.** Company, emails and approval rules in small tabs. The analyst and the manager can ask for a change, and only an administrator can agree. Limits can be tried in a simulator first, and old invoices keep the version that judged them.
- **Start fresh.** Clears all test data and goes back to the first day. Anyone signed in can press it, after confirming.
- **Other currencies.** Dollars, euros and pounds are matched in their own currency, then converted with a dated European Central Bank reference rate. It isn't a live market rate.
- **Payments.** Due dates, ageing, part payments and early payment discounts, compared with what borrowing would cost. It records payments. It never makes them.
- **Email.** Every invoice on hold is sent to the manager and the administrator, and every approval or rejection goes out as an update, to the vendor too. A batch gets one summary. It never writes to a vendor about a suspected fraud. You can also open a ready-written email in Gmail and change it before sending.
- **Invoices by email.** When you press the button, it looks in a test Gmail account for the dates you choose, saves each PDF in a folder for that vendor (`invoices_from_email`), then checks it. The folder is chosen by the sender's address or a vendor name in the subject. That is only filing: the invoice still has to match the vendor record. The same attachment is never taken twice, even from a second email. You can also upload a folder yourself.
- **Practice invoices.** Ten of them, on the Process invoices page, one for each kind of problem. `upload_demo/` has two more to upload yourself. Administrators also get a test laboratory with the expected result and the real printed values, so you can see exactly what was read right or wrong. The laboratory runs on a separate copy of the data.
- **Roles, an audit trail and five languages.** The detailed explanations are still in English.

## Running it on Windows

You need Python 3.11 to 3.14. In this folder:

```
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

Open http://localhost:8000. Continue as the AP analyst, or pick another role.

For scans, copy `.env.example`, name the copy `.env`, paste in a Gemini key and restart. Everything else in that file is optional. Don't share `.env`.

## Testing

```
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

These use stand-ins for Gemini, exchange rates and email, so they're quick and free. They can't prove the real services work. This does:

```
.\.venv\Scripts\python.exe scripts\check_live.py
```

It sends the scans to the real Gemini, fetches real rates and saves what happened in `live-results.md`. Anything that isn't set up is marked NOT RUN, not passed. `TESTING.md` lists what is covered.

## Putting it online

The `Dockerfile` works on Render. Set these there:

| Setting | Why |
|---|---|
| `GEMINI_API_KEY` | Reading scans |
| `ADMIN_PASSWORD`, `MANAGER_PASSWORD` | Without them, only the analyst role can sign in online |
| `OPEN_ROLES` | Optional. `manager` lets anyone enter as the manager without a password, which suits a demo with invented data. `manager,admin` opens both |
| `DATABASE_URL` | A PostgreSQL address. Without it, data is lost when the server restarts |
| `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD` | Collecting invoices from a test Gmail account, and sending updates from a laptop |
| `VENDOR_GMAIL`, `MANAGER_GMAIL`, `ADMIN_GMAIL` | Test accounts that play the other people |
| `MAIL_SCRIPT_URL`, `MAIL_SCRIPT_KEY` | Sending updates online. Free hosting blocks Gmail, so a small script in the same Gmail account does it. The steps are in `google_script/send_alerts.gs` |
| `RESEND_API_KEY`, `EMAIL_DEMO_INBOX` | Another way to send updates online |
| `TICK_TOKEN` | Lets an outside scheduler call `/api/tick`, because a free server sleeps |

## Where things are

| File | What's in it |
|---|---|
| `app/main.py` | Routes, the queue and the nine steps |
| `app/engine.py` | The checks and the decision |
| `app/reader.py` | Reading PDFs, with and without Gemini |
| `app/policy.py` | Limits and their versions |
| `app/fx.py`, `app/terms.py`, `app/tax.py` | Exchange rates, payment terms and discounts, tax |
| `app/mailer.py`, `app/inbox.py` | Email out and in |
| `app/auth.py` | Sign-in and roles |
| `app/db.py` | Storage, for SQLite and PostgreSQL |
| `app/seed.py` | The made-up company, vendors and orders |
| `static/lang.txt` | Every phrase in five languages. Opens in Excel |

## Choices I made

- A higher price needs to pass both limits: 2%, and Rs 1,000 a line in the reporting currency.
- Payment terms come from the PO first, then the vendor agreement, then the company default. If the invoice says something else, it's held.
- An invoice and PO in different currencies go to a person unless the policy says otherwise.
- An analyst can check an invoice again without asking, because that only re-runs the rules.
- Two identical deliveries within 45 days are held. I'd rather someone checks than pays twice.

## What it doesn't do

- It checks what was ordered, not what arrived. Goods receipts are what I'd add next.
- One PO per invoice, and no credit notes.
- Tax checks cover Indian GST and basic German, French, Spanish and Dutch rates. Anything else goes to a person. It is not a tax compliance tool.
- One company per installation.
- Ageing uses the rate saved with each invoice. It isn't an accounting revaluation.
- The company, vendors and invoices are all invented.

I used AI coding tools to build this.
