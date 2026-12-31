# What is tested

203 automatic tests. They passed on SQLite and on PostgreSQL 16. Gemini, exchange rates, email and the mailbox are stand-ins here. `scripts/check_live.py` checks the real ones and records the result.

| Area | Covered |
|---|---|
| Test invoices | All 11 on the page, and 6 more used only for testing, give their expected decision and every printed value is read correctly. The three scans really have no text |
| Reading | Two readings that disagree, an invented value, a missing currency, instructions hidden in an invoice, damaged and oversized files |
| Gemini trouble | No answer, free limit, wrong key, unknown model, unusable reply. Each is explained and nothing is booked |
| Limits | Exactly at and just over the percentage, the amount and the approval limit. Bad settings refused. Old invoices keep their version |
| Purchase orders | One PO over several invoices, one invoice over several POs, part billing, overbilling, closed and unclear POs, six uploads at once |
| Currencies | USD, EUR and GBP. No rate, an old rate, a rate on the invoice date, a manual rate, invoice and PO in different currencies |
| Payments | Ageing at 0, 1, 30, 31, 60, 61, 90 and 91 days. Part, repeated and excess payments. Held and rejected invoices kept out |
| Discounts | Live offers on whatever day the demo starts, and they never change the test invoices. The 2/10 Net 30 example (37.24%), part-eligible amounts, ended, blocked, on hold, not worth it, and captured only by a payment |
| People | Every role's limits on the server, passwords online, requests from other websites |
| Approvals | Settings and rules can only be agreed by an administrator, not a manager. An analyst changes nothing alone, every kind of request, declining, withdrawing, repeats, a record that changed since |
| Exceptions | Hard stops, corrections that keep the first reading, checking again, a vendor blocked after the hold |
| Email out | Automatic: flagged to the manager and administrator, decisions to the team and vendor, one summary for a batch, nothing to a vendor after a suspected fraud, Gmail refusing the sign-in. Opened in Gmail and never called sent. The right buttons for each result, everything goes to the test inbox, an analyst cannot change the address, approval requests and answers, the list of holds. Sent once, failures leave the decision alone, no internal findings to vendors |
| Email in | Saved in the right vendor folder, the same PDF kept once, a different one with the same name kept too, odd file names, nothing fetched without the button, only the chosen dates in the company's time zone, old mail left out after a reset. Gmail settings, uploading a folder twice, one and several attachments, none, wrong type, damaged, same file, same invoice in a new file, retry, refused sign-in |

Tested by hand on PostgreSQL: the server was stopped in the middle of an invoice, and it finished after the restart.

Not tested yet: the real Gemini, exchange rate, email and mailbox services with this version, and the public site.
