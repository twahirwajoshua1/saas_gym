# 0040: Joining on the phone: look first, three steps, pay the honest way

- The QR poster opens the gym's own page: what it offers, with prices
  (facilities, tickets, packages, massages to read). Nobody fills in a form to
  see a price. Tapping something opens the steps with it already chosen.
- Three steps with a progress bar: about you (date of birth as day / month /
  year lists, no calendar; no branch question: a member may use any branch,
  and the desk that accepts them records its branch), your choice, payment.
- One agreement: the terms and privacy notice (default in
  `apps/members/terms.py`, each gym can replace it; open question 16).
  Offers are never part of joining: the member switches them on in their app
  (`Member.wants_offers`), because consent to marketing must be specific.
- Payment: MTN MoMo or Airtel Money shows the gym's own dial string with the
  amount filled in (copy; on Android also open the dialler; iPhones cannot
  dial `*` codes from a web page). "I have paid" only marks the sign-up
  "says paid"; the receptionist checks the gym's messages and records the
  payment as usual. Or pay at reception. No code to remember any more.
- Airtel's dial string is typed by the gym, like MoMo's: we do not guess it.
- Massages are booked after joining (they need a time with a masseuse).
