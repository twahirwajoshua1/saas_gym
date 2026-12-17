# Plan: the joining page and keeping members coming

Agreed with Joshua on 17 December 2026. Not built yet. Read this before working
on the page behind the gym's QR code, member status, discounts or gym branding.

## Why

Paper sign-ups gave the gym money but no way to follow up. The system must get
people to sign up, keep their contact, and keep them coming. Research: members
who reach 4+ visits a month stay about 7 months longer; most leave in month 2.
So the page's job is to sell a membership, and the app's job is 4 visits in
the first month.

## Decided

**Words.** "Day pass" everywhere (member page, desk, owner screens, reports).
One visit and a daily pass are the same thing.

**Prices on the join page are two tables.** Columns: Day pass, Monthly,
Quarterly, Yearly. Dash where the gym does not sell it.
- Table 1: one facility per row (Gym, Swimming, Sauna…).
- Table 2: packages, one row per set of facilities, so "Daily pass (all
  facilities)" and an all-facilities monthly share a row. Unusual lengths
  (e.g. 2 weeks) go in a small "Other" list.
- Tickets and massages are below, never in the tables.
- Day prices are shown but not tappable ("Paid at reception on the day").
  Tapping a monthly or longer price starts joining with it chosen.

**Only combinations the gym defines.** No build-your-own, no price rule. Four
services make at most 11 packages; only the ones the gym sells are shown.

**Two states only.** Member = active package. Not a member = everyone else.
- Signed up but never paid: on the desk's follow-up list (that is the lead list).
- Package ran out: can log in, see history, big "Renew"; everything else locked.
- No free accounts. Promotions and perks are for members only.

**No free trials** (the gym's choice, not ours, and not built). Gyms use
discounts instead.

**Gym discounts, two tools:**
- Price change from a date (35,000 → 30,000). Old price kept in history.
- Promotion with dates: percent or fixed amount, all or chosen packages,
  everyone or new joiners, ends on its own. Shown ~~35,000~~ **30,000**
  (regular price on the left). Each invoice records the promotion used.

**Age and gender optional at joining.** Gender is a two-tap choice; never
guessed from names (many Rwandan names are unisex, and the law wants accurate
data). Age is asked with a reason and a "Skip" when booking a class.

**Brand.** Each gym gets logo, brand colour and 3–5 of its own photos. No stock
photos. With none, a bold cover in the gym's colour with its name. We give gyms
a short "take 3 daylight photos" checklist.

## The page (proposed design)

1. Cover in the gym's colour, photo, logo, name; a real member count only when
   it is large enough; one big "Become a member" button.
2. "What members get": four picture tiles (card on your phone, weekly streak,
   member deals, health tips once the content exists).
3. The two price tables in rounded cards; "Most popular" mark.
4. Tickets and massages as small cards. Button stays at the bottom.

Joining in 2 steps: pick a price (already picked if tapped), then name, phone,
man/woman, one terms tick, pay by MoMo / Airtel / reception. Welcome screen:
the member card in the gym's colours, "Week 1: come twice this week", and a
"4 visits in your first month" goal.

## Later

- **Partner perks** for active members (e.g. a poultry company's member
  price): a "Member deals" page with a code to show at the shop.
- **Health, nutrition and fitness content** for members.

## Never

No invented numbers, reviews or countdowns. No pretend payment checks: "I have
paid" only tells the desk. The desk sign-up must stay as quick as the phone
one, because many people have no smartphone.

## Proposed build order

1. Join page, welcome screen, weekly streak goal.
2. Gym discounts.
3. Brand settings.
4. Partner perks. Content after that.

Progress (2026-12-17): step 1, discounts, brand, partner deals, the lock for
people who are not members, and the age reminder are built. Health content
is not built and is not advertised. English only; the page is ready to translate.

Still open: questions 17–19 in `docs/open-questions.md`.
