# 0043 — Brand, partner deals, and who is a member

Date: 2026-12-17.

- **Brand.** Each gym sets a colour, a logo and up to 5 photos for its joining
  page and member card. A colour too pale for white text is refused. Stored in
  the database (so it stays in Rwanda with everything else), shrunk on upload.
- **Partner deals** are written by the gym owner: partner, what members get,
  an optional code and last day. The system does not talk to the partner or
  check the code (no pretend integration). They show on the member app's
  Offers tab, only to members with an active membership.
- **Two states only:** a member has something paid that has not run out
  (`is_active_member`); anybody else joined but is not a member. No free accounts.
- **Not a member:** booking, training, inviting and massage pages show a
  "membership has ended / waiting for your first membership" page with Renew.
  Their card, progress, payments, offers and renewing stay open.
- **Age reminder** above the classes: birthday and gender, optional, with Skip
  (hidden for two weeks). It never blocks a booking, and saving it leaves the
  emergency contact alone.
- Fixed on the way: the member app crashed for anybody whose membership had
  ended (naive and aware dates compared in the notices).
