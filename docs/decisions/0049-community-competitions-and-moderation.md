# 0049. Community: challenges, crews, moderation, push, competitions

Decided with Joshua in `docs/plans/community-build.md`; this records how it was built.

- **Same rule as 0048:** community tables are not gym-owned and hold no phone, email,
  payment or card data. Gym data is read one gym at a time, in that gym's own tenant,
  and only to produce usernames and percentages.
- **Service modules by topic:** `challenges.py` (challenges, entries, verification,
  witness, view counts), `social.py` (crew, meet-ups, messages), `moderation.py`
  (reports and platform actions), `push.py`, `competitions.py` (streaks, boards),
  `wipe.py`. Views stay thin.
- **Verification** is allowed only when coach and author share a `GymLink`. The badge
  never names a gym.
- **Messages:** crew members write freely; a stranger gets one request until accepted;
  replying accepts it; ignoring is silent.
- **Moderation is ours:** reports go to platform staff only. Three different reporters
  hide a post until reviewed. Removing a person wipes their content. All staff actions
  are audited with no gym.
- **Push is real or off.** Without the three VAPID settings nothing is sent and the
  button is hidden. A push says only "New message in Community"; a failure is logged and
  never stops the action.
- **"Hide my activity"** works like WhatsApp's last seen: hide yours and you cannot see
  others'. Everyone still sees their own rank privately.
- **Weights** appear only as percentages and goal progress, never kilograms.
- **Open questions added:** 32 (what "crew against crew" compares), 33 (counting visits
  from before someone joined the community).
