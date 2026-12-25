# 0061: Gym plans with Gym OS, and what happens when a gym has not paid

Date: 2026-12-25
Status: Built. Joshua decided the plans, prices, trial, annual price and the unpaid rule.

## The plans

| | Basic | Standard | Premium |
|---|---|---|---|
| Price a month | 75,000 RWF | 100,000 RWF | 150,000 RWF |
| Members | up to 100 | up to 200 | no limit |
| Branches | one | several | several |

- **Every plan:** check-in and access, members, booking all services, invoices,
  payments and receipts, renewal reminders, inactive members, coins and referrals,
  the general dashboard, companies with contracts, and the community (it belongs to
  the members, so every gym has it).
- **Standard adds:** sales and growth (the lead list) and the shop and stock.
- **Premium adds:** the advanced dashboard, the full CRM, class analytics.
- A gym says its member count when it signs up; that picks the plan after the trial.
- Passing the member limit **never refuses anybody**: the owner sees "your gym has
  grown past its plan" and the next plan.
- A gym with more than one branch cannot be on Basic.

## Paying

- One free month of Premium for every new gym. No grace days after it.
- A year costs ten months (two months free). Paid by MoMo to Gym OS or bank
  transfer; the platform records it with the reference. The Gym OS number and bank
  details are set in `.env` (`GYMOS_PAY_*`), never in the code.
- New time starts the day the current time (or the free month) ends, so paying
  early loses nothing. Changing plan takes effect at once; time already paid stays.
- Plan payments are permanent (database triggers, like all money). A mistake is
  reversed with a reason.
- Owners see a line on every page in the last 7 days; the platform's Gyms page
  lists owners at 7, 3 and 1 days with a WhatsApp reminder ready (staff press send).

## When a gym has not paid ("limited")

Like a Claude subscription: nothing is deleted and paying opens everything again at
once. Kept: check-in, members, **payments and receipts** (Joshua: so cash is never
unrecorded), plus classes, companies and community so members and company employees
are not stuck at the door because of the gym's bill. Rests: the dashboards, reports,
renewals list, sales and growth, shop and stock, Premium features. Each closed page
says what still works and, for the owner, "Renew the plan". (The extra three kept
applications are a default; see open question 43.)

## How it is built

- `apps/gyms/plans.py`: prices, limits, the trial, payments, where a gym stands.
  Paid time is worked out from the payments, never stored as a date to edit.
- `apps/modules/plans.py`: which applications and features each plan opens.
  `modules.is_enabled` now also asks the plan. A gym from before plans (no
  subscription row) keeps everything until the platform gives it a plan.
- Moving down closes applications without switching them off, so moving up again
  loses nothing.

## Dropped or deferred with Joshua (same day)

Waiting lists, recurring bookings and no-show rules (reception handles it face to
face), wearables, data copy and deletion requests (built when asked), partner
marketplace (after partnerships are signed), AI insights (a separate discussion),
store apps (after a number of users). Automatic WhatsApp sending is later; staff send.

## Simplicity (a rule from now on)

Joshua: "when it gets too nerdy or complicated beyond what I normally see, I just
abandon." Every feature must pass this before it is suggested: everyday words, no
extra tabs, nothing a member has to stop and work out. What reception does face to
face is not rebuilt as screens.
