# 0044 — Sign up first, then buy; a member is somebody who has paid

Date: 2026-12-17. Replaces the "lock when a package ends" part of 0043.

- **Tapping a price opens the sign-up form at once** (name and phone first), with
  that choice already made. "Become a member" opens the same form with the list
  of what is sold near the bottom. There is no separate "what would you like" step.
- **A day pass is bought the same way** as a package: sign up, pay by mobile
  money or at reception, and the desk's one Accept records the money and the
  receipt. Somebody already a member buys it too; the desk matches them to their
  own record by phone, and typing a number never shows anybody's details.
- **A member is anybody who has paid for anything** (package, day pass, massage,
  class). Only somebody who never paid sees the "waiting for your first
  membership" page. Partner deals stay for people with something paid right now.
- **Phones get cards, not a table**: one card per facility or package, only the
  prices that are sold, as buttons. Wide screens keep the table.
- **Style and script links carry a fingerprint** (`portal.css?v=3fa9c2d1`), so
  phones and Cloudflare fetch every update at once.
