# 0029 — The company officer portal: seven places

Date: 1 December 2026

## The problem

The portal had grown eight menu items in the order features were built —
This month, Employees, Today, Visits, Bills, League, Warnings, Gyms and
contracts — which is a list of what exists, not of what an officer does.

Joshua set the shape: Overview, Partner facility, Staff, Live attendance,
Notification, Billing, Verification. Two of those did not exist.

## What was decided

**Seven places, and everything the officer does is one of them.** Visits
is reached from Live attendance and from a bill; League is kept, reached
from Overview, because it is what a gym uses to argue for a renewal and
companies opt into it.

**Overview answers three questions**: what this month has cost so far,
what last month came to, and what is owed right now. "This month" is
visits at the contract price for the days gone by — no bill exists for it
and a questioned visit can still come off it, so the card says "not billed
yet" rather than letting the figure look final.

**Verification is the old Warnings page, made to say whose turn it is.**
Visits the gym's checks flagged are the officer's turn, with Accept and
Question on each. Visits this company questioned are the gym's turn, shown
without buttons. Both are held off the bill until settled, and the page
totals what is being held.

**Notification is read from the records, not kept in a table.** Bills
issued, contracts offered or ended, payments confirmed or not found,
visits flagged. A notification table would have to be written from the
gym's side, and this afternoon's work proved that cannot happen (decision
0028): a gym's session may not write a row the company owns. Anything
written twice can also disagree with the thing it describes. Reading it
back from the bills, contracts, reports and flags cannot drift.

**One field was added to `CompanyOfficer`: `notifications_seen_at`,** so
the count beside the menu means "since you looked" rather than a number
that never goes down. That needed a new row-level policy, because the
officer table was readable but not writable: `officer_marks_own_row` lets
an officer update their own row and only their own. Everything else about
an officer is still set from the gym's or the platform's side.

**Live attendance asks for itself again every thirty seconds**, answering
an HTMX request with only the figures and the table, so an officer can
leave it open on a screen. The pattern is the front desk's own live panel.

## The bug this found

The two flag kinds were used the wrong way round. `DISPUTED` is the
company's own question and `QUESTION` is one the gym raised, which reads
backwards from the names. The first version of Verification put the
officer's own questions into their in-tray, asking them to act on what they
had already said, and left the gym's questions out. Both lists are now
keyed on `DISPUTED` meaning "waiting for the gym", with a test that fails
if they are swapped again.

## What was rejected

**Cutting the menu to three items** (Home, Bills, Gyms and contracts), as
first asked. It stranded Staff, which is the only way a company removes
someone who has left, and removal is what stops that person using the
benefit.

**A notifications table written by gym-side services.** It would have hit
the same policy wall as decision 0028, and would need keeping in step with
the records it describes.

**Sending notifications out by WhatsApp or email.** Nothing in this system
sends anything itself; messaging is links a person presses send on. An
outbound channel needs a provider the project does not have, and inventing
one would be a faked integration.
