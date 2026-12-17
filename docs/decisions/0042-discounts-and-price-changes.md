# 0042 — Gym discounts and price changes

Date: 2026-12-17.

- **Two things, not one.** A *price change* sets a package's new price from a
  date (35,000 becomes 30,000 on 1 January). An *offer* takes a percentage or
  an amount off for a period, for chosen packages or all, optionally for new
  joiners only. No free trials: a gym uses an offer instead.
- **Price changes apply on the day, on first use.** There is no scheduler:
  the first sale or page view on or after the date changes the price, and the
  change is written to the audit log with no person as actor.
- **The invoice remembers the offer** (promotion and amount off on the line).
  Invoices are never edited; a mistake is reversed, as always.
- **An offer never takes off more than 90%.**
- **Offer and reward do not add up: the bigger one wins.** The losing reward is
  not spent. This is a default, not a decision: see open question 20.
- **A sign-up keeps the offer it saw**, even if the offer ended before reception
  accepted it (`promotion_day`).
- The price shown to the left is the old one, struck through; the new one is
  beside it.
