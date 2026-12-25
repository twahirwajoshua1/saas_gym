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
- **Search** (the round button): looks through every tab; ignores case and accents; knows
  other words (pool, piscine, koga → swimming; spa → sauna, massage; fitness → gym) from
  `SEARCH_WORDS` in `members/services.py`; forgives one wrong letter ("masage").
- The cover is a short band; "What members get" and the photos come after the prices.

## Why by length, not by activity

People's real decision is how much to commit (try once, a month, a year), and in Kigali
the first question is "how much per day / per month?". The tabs are the same in every
gym, usually fit on one screen, and a gym's speciality (jiu-jitsu) needs no setting: it
simply appears as rows. The cost: a swimmer looks in two or three tabs; search covers it.

## Removed

The two price tables (`_join_table.html`) and the phone period tabs from 0055.
