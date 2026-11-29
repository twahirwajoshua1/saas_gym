# 0025: The printed receipt is the line; a wrong sale is cancelled, not edited

Date: 2026-11-30
Status: Accepted (built; for the founder's review with pilot gyms)

## The problem

Nothing in the system could put right a sale that was wrong.

- A membership could never be cancelled. `Membership.cancelled_at` was read in
  a dozen places and written by nothing, so a wrong package was permanent.
- The only money tool was reversing a payment, which is owner-only and puts
  the amount back onto what the member owes. So a correction left a member
  carrying a debt they never incurred, in the debtor list, chased for renewal.
- With the wrong membership still in place, selling the right one was refused:
  "already has a membership covering these dates".
- A member who changed SIM card could never have their phone number changed,
  so they became unfindable by phone and their receipts went to a dead number.

## The decisions

### A sale is sold when it is paid for, and the receipt is the line

This was already the rule in the form (full or part payment, no "pay later"),
and it is now the rule for corrections too. Before the receipt prints she can
change anything, because nothing is saved until she submits. Once it prints,
that sale is final: it is not edited, and there is no refund for a customer
who says the next day that he wanted something else.

The exception is overpayment. Money paid above the price of the thing bought
was never owed, so it goes back whenever it is found. That is not a refund for
a change of mind; it is handing back what was never the gym's.

### Cancelling is the one way to undo a sale, and it is not a new idea

Stopping a badly behaved member and undoing a wrong sale are the same act, so
they are one action: **Cancel this subscription**, with a reason that must be
typed. It cancels the membership and its invoice together.

Nothing is deleted. The invoice is never updated either, because the database
physically refuses to (`billing_invoice` has a trigger and a `REVOKE`; see
0002_permanent_and_isolated). Instead a new `InvoiceCancellation` record is
written next to it, exactly as `Reversal` already works for a payment.

Money already paid stays paid. Only what is **still owed** comes off the
ledger: cancelling a sale that was paid in full moves no money at all, and
cancelling one that was half paid clears only the unpaid half. Reversing the
whole amount would have left the books saying the gym owed the member money.

### It lives behind the customer, not on their page

Cancel is reached by clicking the customer and then Edit, alongside the other
corrections. The member's page itself stays a record to read.

Only a subscription still running, or sold and not yet started, can be
cancelled. One that has already run its course is left alone: there is nothing
to stop and no money to put right, so cancelling it would say something untrue.

### Anyone at the front desk may cancel, and the owner sees it the same day

A receptionist may cancel, including a paid sale, with no restriction to her
own sale or her own shift. A rule like that would block honest corrections
while a dishonest person simply waited for their own shift.

The controls are elsewhere, and they are stronger. The customer walks out
holding a printed receipt, and is refused at the door the moment his card is
scanned, so a cancelled-and-pocketed sale produces a complaining customer.
And **Cancelled today** now appears on the owner's Today page with the member,
the package, the price, who cancelled it, at what time, and the reason.

Note what the cash count does *not* do: it does not catch this. A sale taken
and then cancelled nets to zero, so the drawer balances. That is why the
visibility matters. Set against how theft happens today without any of this —
take the cash and never record the sale at all, leaving no trace — a
cancellation is loud: a name, a time, and a reason someone had to type.

### A phone number can be changed, and the old one is kept

Changing it is its own small screen, reached from Edit, separate from the
member's other details, because the number identifies the person across the
whole platform. The name is not editable there. The old number is written to
the audit log, so the change has a trail rather than being a silent swap.

## What was considered and rejected

- **Editing a sale in place after the receipt.** Rejected: a paper receipt
  cannot be un-written once it is handed over, and the software should not
  pretend otherwise.
- **Cancelling into the shift the sale belonged to.** Rejected with the whole
  cross-shift scheme it required: closed shifts are signed and permanent, and
  the simpler rule made the arithmetic honest without anyone having to think
  about it.
- **Restricting the receptionist to her own sale in her own shift.** Rejected
  in favour of visibility to the owner, as above.
- **Flagging cancellations that have no replacement sale after them.** A
  sharper signal, but the receipt and the owner's daily list already cover it.
  Worth revisiting if cancellations ever look suspicious in real use.
