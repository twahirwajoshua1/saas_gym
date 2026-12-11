# 0036. Places, the training log and five tabs

Status: proposed, waiting for the owner's approval.

## What
- The members' app has five tabs: Home, Book, Train, Progress, Offers. Invite is a card on Home; Profile is the top-right icon; notices are the bell.
- New app `places`: floor, studio, pool, sauna, boxing, courts, other. Open places are walk-in; slot places can be booked (pool lanes, courts, boxing). What a package allows follows from its services. No kids area, café or bar.
- New app `training`: lifting plans (written by the member or a trainer), sets with "last time", swims/runs/other with laps and pace, weight with a smoothed trend and a goal.
- Invited friends get a one-time welcome discount (`friend_percent`, default 10). The invite page can show the gym's own photo.
- Massage requests from members wait until the gym accepts them.

## Limits
- The scale-photo reader runs on the phone with Tesseract.js from a CDN: needs internet, untested on real scales; the member always confirms the number.
- "Remind me" is a calendar file, not a text message.
- `create_demo_gym` makes one clearly named test gym; money records cannot be deleted, so use it on test installs only.

## Server steps
`git pull`, `pip install -r requirements.txt` (Pillow), `manage.py migrate` (members 0028, places 0001-0002, training 0001-0002), `collectstatic --noinput`, restart the service.
