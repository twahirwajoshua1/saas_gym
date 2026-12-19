# 0048 — Community: shared tables, three doors, who may enter

Date: 2026-12-19. Full plan: `docs/plans/community-build.md`.

- Community tables are shared across the country and are **not** gym-owned
  (no row-level security). They hold only what a person chose to share. They
  never copy a phone, email, payment, membership or card link
  (`tests/test_community_boundary.py`). Gym data stays locked as before.
- The bridge to gym data is `GymLink` (a profile trains at a gym), written only
  when Community is opened from that gym. Never shown.
- Three doors, one set of pages: a member's card link, an employee's card link,
  a coach's staff login. Addresses are made once in `apps/community/urls.py`.
- Who enters: anybody who has ever paid at a gym with Community on; a
  corporate employee whose company has a running contract with such a gym
  (the company pays, so they count as paying; their gym link is that gym); a
  coach with the Trainer role. A trainer is always a trainer: a separate profile.
- Date of birth is required on both phone sign-ups and at reception. Under 18
  with the parent's tick can do everything; without it they can only look, like,
  follow, save and search. Existing members without a date are asked once.
- Community pages send `Referrer-Policy: same-origin`, not `no-referrer`: with
  `no-referrer` a browser sends `Origin: null` on a form and Django refuses it.
- Audit lines are written to the gym the request is acting in (the web role may
  only write its own gym's); nationwide actions by platform staff use no gym.
