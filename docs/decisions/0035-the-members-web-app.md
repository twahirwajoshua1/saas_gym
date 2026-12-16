# 0035: The members' web app

The member's private link now opens a small web app: five tabs (Membership,
Progress, Invite, Journey, Profile), dark theme, can be put on the phone's home
screen. Members still have no username or password: the link is the key.

- **Check-in** (the gym chooses, Settings → Members' app): reception scans the
  member (always works); the member scans a printed card; or the member scans a
  door tablet whose code changes every 30 seconds. Self-scan checks the code,
  optionally the phone's location, the membership, and one visit a day. Refusals
  show on the desk in "Needs you". No selfie check-in: rejected by Joshua.
- **Member photo**: taken by staff at registration, kept in the database as a
  small JPEG, shown to reception and the member only if the gym turns it on.
- **Streak and invite reward** are settings the owner changes (visits a week,
  % off after N weeks, invite %). A reward is written once with the percentage of
  that day and used once, as % of ONE month's price, on a monthly-or-longer
  membership. The friend always pays full price.
- **Paying**: the Pay button opens the phone dialler with a string the gym
  copied from its provider. "I have paid" tells reception; reception records
  the payment and the receipt. Nothing is checked with a provider.
- **Notices** are worked out from existing data when the member opens them. No
  texts or push messages are sent.
- Instagram and Snapchat: the phone's own Share button (a web page cannot post
  to them). Language setting: later.
- Known gap: a reward earned from a payment that is later reversed is not taken
  back. Reversals are rare and visible in the audit log; revisit if it happens.

## Update (December 2026): light or dark

The app is no longer dark only. Each member picks Automatic, Light or Dark on
their profile; Automatic follows the phone's own setting. The pick is kept on
that phone (browser storage), not in the database, so nothing is sent to the
gym and a second phone starts on Automatic. Both looks share one stylesheet
(`static/css/portal.css`) and the same design as the staff side.
