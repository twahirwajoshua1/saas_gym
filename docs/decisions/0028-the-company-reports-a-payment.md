# 0028 — The company reports a payment; only the gym records it

Date: 1 December 2026

## The problem

A company paying its gym bills had no way to say so. The bill stayed
Overdue on its screen until someone at the gym noticed the transfer and
recorded it, so the company kept being chased for money it had already
sent, and the gym kept chasing bills that were already paid.

Joshua asked for the company to be able to "tick or close what he have
paid". The obvious version of that breaks a standing rule: if the payer can
mark a bill paid, the gym's books can say money arrived when it did not.

## What was decided

**A report is a claim, not money.** The company enters the date, the amount
and the transfer reference. The bill owes exactly what it owed before. The
page says so: "This tells Umucyo Wellness Centre to look for the money. The
bill stays open until they confirm it arrived."

**Only the gym turns a report into a payment.** On its bills page the gym
sees "Payments to check" with the company, the amount, the bill and the
reference. Confirming it records a real payment through the existing
`record_bill_payment`, with the reported amount, reference and date, and
the bill becomes Paid. Rejecting it requires a reason, which the company
sees on its own bill page.

**The database enforces the split, not just the service.** The row-level
policy on `corporate_paymentreport` lets the company insert a report and
never update one, and lets the gym update one and never insert one. A test
proves it: running as the company's own role, an `UPDATE` that would mark a
report confirmed changes no rows.

**One report waits per bill.** A database constraint allows a single report
with no outcome per bill, so a company cannot bury a gym in claims. Once a
report is answered, the next one can be made — a part payment, then another.

**The report is not permanent, the payment is.** The gym writes its
decision onto the report row, so that table has no permanence trigger. The
payment it creates is a `corporate_billpayment` like any other: permanent,
reversible only by a recorded reversal.

**Today's visits** were added beside this, as a page in the portal: who came
in today, what they used and what it cost, with the day's total and how many
staff came. The month view already existed; the day did not.

## What the two locks caught while building

Both of these were written, and the database refused them. They are worth
recording, because the same mistake will look reasonable again.

**The company's session cannot write the gym's audit trail.** The first
version of `report_bill_payment` called `audit.record(...)`. It runs in the
company's session, where no gym is set, and the audit table's policy
rightly refused the row. Removed: the company's own log and the report row
are the record until the gym answers.

**The gym's session cannot write the company's log.** The mirror image, in
`confirm_payment_report` and `reject_payment_report`, which called
`log(company, ...)`. Removed for the same reason. The company reads the
outcome off the report itself, which both sides can see.

## What was rejected

**Letting the tick mark the bill paid outright.** Simplest for the company
and the reason this decision exists. It would let a payer write into the
payee's books, which is the one thing the money rules exist to prevent.

**Making the tick a private note that the gym never sees.** It would have
been honest and easy, but it solves nothing: the gym still chases a paid
bill, because nobody told it anything.

**Letting the gym edit the amount while confirming.** A gym that received
something different from what was reported rejects the report, says why, and
records what actually arrived. Otherwise the confirmation would quietly
disagree with the claim it is answering, and neither side could show what the
other had said.
