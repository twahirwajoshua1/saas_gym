# 0057: The joining page is a menu by length, with search

Date: 2026-12-25
Status: Built. Decided with Joshua after comparing four mock-ups (by activity, by
length, folding cards) and a Kigali bar's QR menu he liked.

## What it is

- **Tabs by how long you commit:** One session · Monthly · 3 months · Year · Packages ·
  Tickets. A tab with nothing to sell is not shown. It opens on **Monthly** (the main
  product for most gyms), or the first tab when a gym sells nothing monthly.
- **One price per row, and the price is the button** ("30,000 / month"). Tapping it opens
  the same sign-up form as before, with that choice made.
- **Massage lives inside:** per session under One session; a monthly plan, if a gym ever
  sells one, under Monthly. No Massage tab.
- **Packages** show in their length tab and again in Packages, where each package is one
  card with all its lengths as buttons.
- A one-day package is shown but paid at reception, as it was in the old table.
- **Search** (the round button) updates on every letter and shows only what **starts with**
  the letters typed ("s" → sauna, swimming, Swedish…; "sw" → swimming, Swedish). It looks
  through every tab and ignores case and accents. Other words for a thing (pool, piscine,
  koga → swimming; spa → sauna, massage) count from the third letter, so "s" does not
  bring up the gym because of "strength". Only when nothing starts with what was typed
  does it forgive one wrong letter ("masage"). Words: `SEARCH_WORDS` in `members/services.py`.
- **Every tab in sight:** on a phone the tabs wrap onto a second line instead of hiding
  off the right edge, so nobody thinks Monthly is all there is (Joshua, 2026-12-25).
- The cover is a short band; "What members get" and the photos come after the prices.

## Why by length, not by activity

People's real decision is how much to commit (try once, a month, a year), and in Kigali
the first question is "how much per day / per month?". The tabs are the same in every
gym, usually fit on one screen, and a gym's speciality (jiu-jitsu) needs no setting: it
simply appears as rows. The cost: a swimmer looks in two or three tabs; search covers it.

## Removed

The two price tables (`_join_table.html`) and the phone period tabs from 0055.
