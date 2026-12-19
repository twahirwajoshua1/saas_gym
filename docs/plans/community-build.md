# Community: build instructions

Written 2026-12-19 from the decisions in `docs/plans/community.md`. This is the
single instruction document for building the Community. Read `CLAUDE.md`,
`docs/plans/community.md` and `docs/open-questions.md` first.

## How to work

- **Joshua has approved this whole document.** Build it stage by stage, in order.
- **If something is not decided here, stop and ask Joshua.** Do not choose for
  him. Add a line to `docs/open-questions.md` when a new undecided thing appears.
- **Never weaken an existing test**, least of all `tests/test_tenant_isolation.py`.
- After each stage, all of these must pass before committing:
  `.venv/bin/pytest -q`, `.venv/bin/ruff check . && .venv/bin/ruff format --check .`,
  `.venv/bin/lint-imports`, `.venv/bin/python manage.py makemigrations --check --dry-run`.
- Before each commit: `git add -A; git diff --cached | grep -c "$(printf '%s%s' 78227 7261)"` must
  print 0 (the number is split on purpose so it is never written in the repository). Run the commit as a separate command (grep exits 1 on a count of 0).
- **Commit after each stage. Push only once, after the last stage**, then report to
  Joshua: what was built, what is faked or partial (nothing should be), what needs
  his check on a real phone, and the server steps (pull, migrate, collectstatic,
  restart, plus any new setting), one at a time.
- Commit trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`
  and `Claude-Session: https://claude.ai/code/session_01FrPZUhTseH7krCHjiKZ5TN`.
- Postgres in this container stops often: `pg_ctlcluster 16 main start`. Mass
  "connection refused" errors mean that, not a code failure.
- English only. Plain words in the interface. Every page must work at 390 px wide
  with no sideways scroll; check with headless Chrome (`/usr/bin/google-chrome`).

## The one design rule that matters most

There are two separate areas of data. Keep them apart.

1. **Gym data** (members, payments, visits, staff, settings). Unchanged. Every
   table is a `GymOwnedModel`, read with `.for_gym(gym)`, with a row-level
   security policy. Nothing in this build relaxes that.
2. **Community data** (profiles, posts, likes, follows, crews, messages, reports).
   Shared nationwide. These tables are **plain `models.Model`, never
   `GymOwnedModel`**, and have **no RLS policy**. They hold only what a person chose
   to share: username, photo, posts. **No phone, email, membership, payment or
   check-in rows are copied into them.**

Community code never reads another gym's gym data. It reads the gym data of the
gym it was opened from (the tenant already set), and it keeps its own small
nationwide records for the few facts it needs across gyms (see `GymLink` and
`WeekTally`). If a feature seems to need another gym's gym data, stop and ask.

Required test (Stage 1): `tests/test_community_boundary.py` asserting that no
community model subclasses `GymOwnedModel`, that no community model has a field
named or containing `phone`, `email`, `payment`, `membership`, `card_token`, and
that `tests/test_tenant_isolation.py` still covers every `GymOwnedModel`.

## Where the code goes

- New app `apps/community` (models, services, views, urls, templates, tests).
- Add it to the import-linter layers in `pyproject.toml` **between
  `apps.frontdesk` and `apps.massage`**. It may import attendance, members, team,
  gyms, people, audit, core, modules. The member app, dashboard and platform admin
  (above it) render its pages and call its services.
- Business rules in `apps/community/services.py`, following the project pattern:
  services take the acting profile (or `by: StaffAssignment` for staff actions),
  raise `InvalidDetails(field, reason)` for bad input, `PermissionDenied` for
  forbidden actions, and call `audit.record(...)` (with `gym=None` for nationwide
  actions) for anything worth explaining later. Views contain no rules.
- A new module code `COMMUNITY = "community"` in `apps/modules/catalog.py`, off by
  default. `CLAUDE.md` says "nine applications"; update it to ten.

---

## Stage 1: foundations

**Sign-up asks for date of birth (both sign-ups)**
- The phone sign-up (`JoinForm`, `PhoneBookingForm`) and the reception register
  form (`MemberForm`) **require date of birth**. Store it on `SignUp` (new field)
  and on `Member.date_of_birth` (exists) when the sign-up is accepted.
- If the date makes the person under 18, a tick appears: "My parent or guardian
  agrees that I can post in the community" (phone) or "The parent or guardian
  agrees" (reception, ticked by the receptionist). Store `Member.parent_consent`
  (new boolean). The tick is shown only for under-18s.
- Existing members with no date of birth are asked for it the first time they open
  Community (one screen, then on).
- Existing tests that create members without a date of birth through these forms
  will fail; fix them by supplying a date, never by making the field optional.

**Profiles**
- `Profile`: `person` (FK `people.Person`), `kind` (`member` or `trainer`),
  `username` (unique, 3 to 30 characters, lowercase letters, digits, `_` and `.`,
  not a reserved word), `photo` (small JPEG bytes, `BinaryField`, optional),
  `about` (max 150), `birth_date` (copied from the member record, for the under-18
  rule; never displayed), `parent_consent`, `posting_blocked`, `removed_at`,
  `created_at`, `last_feed_seen_at`. Unique together: `person`, `kind`.
- **A trainer is always a trainer**: a person who is staff with role TRAINER gets a
  `trainer` profile through the staff login; if the same person is also a member,
  their member profile is a separate profile. Never merge them.
- **Who may enter**: a member who has ever paid at any gym
  (`members.is_active_member(m) or billing.payments_for(m).exists()`, the same test
  as the member lock) from a gym with COMMUNITY switched on; a **corporate
  employee** with an active employee card at such a gym (paid for by their company,
  so treated exactly like a paying member; their profile uses the employee's
  `Person`); or a trainer at such a gym. Members and employees enter from their
  card link; trainers from the staff side.
- First visit: choose a username (and optional photo). Then the feed.
- **Under-18 with parent consent can do everything an adult can.**
- **Under-18 without parent consent** (the tick was not ticked at sign-up): can view, like, follow, save and search.
  Cannot post, enter challenges, create or join meet-ups, add to crew, or send or
  receive messages or message requests. Explain this kindly on the screen. A profile turns adult on the 18th
  birthday without any job (compare `birth_date` with today when checking).
- `GymLink`: `profile`, `gym` (FK `Gym`), `since`. Created **only** when the profile
  is opened from that gym (member or employee card of that gym, or a staff
  assignment at that gym). Never shown on the profile. Used for the "My gym" feed,
  the owner's statistics, gym leaderboards, and which coaches may verify. This is the sanctioned way to know a
  person's gyms without reading other gyms' gym data.

**Gym finder ("find a gym near me")**
- Only gyms whose public page is switched on (`PortalSettings.site_on`) appear.
- New nationwide table `gyms.PublicListing` (not gym-owned): `gym` (one-to-one),
  `name`, `site_slug`, `latitude`, `longitude`, `district`, `street_address`. It is
  written by `members.portal.update_settings` whenever the public page is saved,
  and deleted when the page is switched off. It holds only what the public page
  already shows.
- Add `district` to the public page settings: a choice of Rwanda's 30 districts
  (constant list in `apps/gyms/districts.py`).
- Page `Community › Find a gym`: a "Use my location" button (browser location,
  asked only when tapped, **never stored or sent to any service**; distance is
  computed in the page or passed once to our server and not saved) and a district
  picker. Results: name, district, distance when known; tap opens the gym's public
  page.

**Module switch**: Community pages 404 for a gym with COMMUNITY off. A person
linked through another gym where it is on can still use Community from there.

**Tests (at least)**: the boundary test above; date of birth required on all three
forms; the consent tick appears only for under-18s and is stored; under-18 without
consent is refused each forbidden action; username rules and uniqueness;
never-paid people cannot enter; a trainer and a member who are the same person
have two profiles; `GymLink` is created only from that gym's context; the finder
lists only gyms with the page on and never shows another gym's private settings;
location is not saved; module off means 404.

## Stage 2: posts and the feed

- `Post`: `author` (Profile), `kind` (`tip`, `tutorial`, `record`, `challenge`,
  `entry`, `meetup`), `topic` (`training`, `nutrition`, `health`, `recovery`,
  `equipment`, `classes`, `other`), `text` (max 2,000), `link_url`, `link_kind`
  (`youtube`, `instagram`, `facebook`, `threads`, `tiktok`, or empty), `photo`
  (small JPEG bytes, optional), `created_at`, `deleted_at`, `hidden_at`,
  `hidden_reason`. **Posts have no gym label.** Nobody is asked to choose a gym.
- **Links**, cheapest first. Validate the link's shape and kind on the server; store
  only the link. Render on the page, with no server call to any outside service:
  - YouTube: an iframe at `https://www.youtube-nocookie.com/embed/<id>` with the
    IFrame API, plus an "Open in YouTube" button. Accept `youtube.com/watch?v=`,
    `youtu.be/`, `youtube.com/shorts/`.
  - Instagram, Threads, TikTok: each platform's standard embed markup (the
    blockquote with the permalink and the platform's embed script), plus an "Open
    in …" button. Facebook: the platform's post/video embed iframe.
  - If an embed does not load (deleted video, private account, embedding switched
    off), the "Open in …" button still works and the page says "This post could not
    be shown here."
- **Photos**: the phone shrinks the picture before upload (canvas, longest side
  1280 px, JPEG quality 0.8). The server refuses anything over 400 KB, opens it with
  Pillow, and **re-encodes it as JPEG**, which removes location and other hidden
  data. Stored as bytes in the database, like the gym's own photos. Served by a
  view that checks the viewer may see the post.
- When the post has a video link, show the small notice: "Only film people who
  agreed to be filmed."
- Posts with topic `nutrition` or `health` always show "General guidance, not
  medical advice."
- **Feeds**: All (everyone), Following (trainers I follow and my crew, Stage 4),
  My gym (posts by people linked, through `GymLink`, to any gym I am linked to). Newest first, 20 per page. A "New"
  mark on posts since `last_feed_seen_at`. Search by topic and by words in the text.
- `Like` (profile, post; unique). Counts are visible to everyone.
- `Follow` (follower profile, trainer profile; unique). Only trainer profiles can be
  followed.
- `Save` (profile, post; unique): "Saved" list.
- Authors delete their own posts: set `deleted_at`, wipe `text`, `link_url` and
  `photo`. The row stays so reports can refer to it. Deleted posts never show.
- A trainer profile shows a "Coach" label.

**Tests (at least)**: each link kind accepted and a non-matching link refused;
photo over 400 KB refused; uploaded photo comes out re-encoded with no EXIF; the
disclaimer appears on nutrition/health posts; one like per person; only trainers
can be followed; delete wipes the content and hides it everywhere; the three feeds
show the right posts; a post has no gym field.

## Stage 3: challenges, verification, statistics

- A `challenge` post has `unit` (`reps`, `seconds`, `kg`, `km`, `minutes`),
  `higher_is_better` (boolean) and an optional `ends_on`. An `entry` post answers
  one challenge (`challenge` FK) and has `result` (number). The challenge page shows
  a leaderboard: verified entries first, then the rest, each sorted by result.
- `Verification`: `post` (a `record` or `entry`), `coach` (trainer Profile),
  `created_at`. **A coach may verify only entries by people who train at a gym where
  that coach works** (the coach's and the author's `GymLink`s share a gym). This
  check is invisible to users. The post shows a green "Verified by @coachname"
  badge and nothing about any gym. A coach can
  withdraw their own verification. Audit both.
- **"Ask a coach to witness"** (no phone calls, no phone numbers shown): before or
  while doing a challenge or record, the member picks a coach from the gyms they
  train at and
  sends "Come and witness my challenge". The coach gets an in-app notification (and
  a push, Stage 6) with the member's username and the challenge. The coach comes,
  watches in person, and verifies the posted entry. `WitnessRequest` (member
  profile, coach profile, challenge or record, created_at, answered_at, status).
- `PostView`: `profile` (nullable), `post`, `opened_at`, `finished` (boolean),
  `done` (boolean). One row per profile and post. "Opened" when the post's page or
  embed is opened; "finished" when the YouTube IFrame API reports the end; "done"
  when the member taps "Mark as done".
- **Statistics**: per post, opened, finished and likes. A trainer sees their own
  posts' figures. An owner or branch manager sees the figures of posts made by
  their own gym's trainers (page in the owner view, `apps/dashboard`). **Counts only, never names.**
- Command `community_forget_old_views`: sets `profile` to null on `PostView` rows
  older than 12 months. **Do not schedule it** (open question 30); it is run by hand
  until then.

**Tests (at least)**: leaderboard order with verified first and both directions of
`higher_is_better`; a coach can verify a member of a gym the coach works at and
not a member of another gym; a member cannot verify; withdrawing removes the badge;
a witness request can be sent only to a coach at a gym the member trains at, and
notifies that coach; no phone number is ever shown; statistics show counts and
never usernames; an owner sees only posts by their own gym's trainers; the command
removes names only from rows older than 12 months and leaves the counts unchanged.

## Stage 4: crews, meet-ups, messages, notifications

- **Crew**: `CrewLink` (from profile, to profile, `status` pending/accepted,
  created, accepted_at). "Add to my crew" sends a request; the other accepts or
  declines. Mutual once accepted. **At most 21 accepted crew members per profile**;
  refuse beyond that on both sides. Either side can remove the link.
- **Meet-ups**: a `meetup` post with `starts_at`, `place` (a gym from the finder
  list or free text, e.g. "Kimihurura roundabout") and a short note. `MeetupJoin`
  (profile, post, note max 100). "I'm in" adds a join; "I can't come" removes it.
  Anyone may join, including people from other gyms. Visible in All, and first in
  the crew's and followers' Following feed.
- **Meet-up reliability**: after the meet-up day, count whether each joiner checked
  in that day at the meet-up's gym (if the place is a gym), using `WeekTally`'s day
  records from Stage 7. Show "You showed up 9 of 10 times". Only the person sees
  their own figure.
- **Private messages**: `Message` (sender, recipient, text max 1,000, sent_at,
  read_at). Crew members message each other freely.
- **Message requests** (for someone outside your crew, e.g. "How did you gain
  that?"): `Conversation` with `status` (`request`, `accepted`, `ignored`). A person
  outside the crew can send **one message**, which arrives as a request. The
  receiver accepts (normal conversation from then on) or ignores it. Until it is
  accepted the sender cannot send more. Ignoring is silent. Blocked words, reports
  and the under-18 rule apply. Removing someone from the crew does not delete old
  messages. A conversation page refreshes every
  10 seconds (no live-chat machinery).
- **Notifications** (in the app): `Notification` (recipient, kind, text, link,
  created_at, read_at). Created for: crew request, crew accepted, new message, a
  crew member's or followed coach's new meet-up, verification of your post, a
  report decision about your post. A bell with an unread count.

**Tests (at least)**: crew request and accept; the 22nd crew member is refused on
both sides; a stranger can send exactly one message request and no second message
until it is accepted; accepting opens the conversation; ignoring keeps the sender
from sending more; crew members message freely; under-18 without consent cannot message or join; meet-up join and leave;
message requests notify the receiver; notifications are created for each listed event and are only visible to their
recipient.

## Stage 5: moderation (our job, not the gym owner's)

- **Blocked words**: an English list in `apps/community/blocked_words.py`, matched as
  whole words, case-insensitive, on post text, usernames, about text and messages.
  A match refuses the text with a plain message. Keep the starter list short and
  sensible; Joshua will extend it. Kinyarwanda comes later.
- `Report`: `reporter` (Profile), target (a post, a message, or a profile),
  `reason` (`offensive`, `nudity`, `violence`, `spam`, `in_this_video_without_consent`,
  `other`), `note`, `created_at`, `resolved_at`, `resolved_by`, `outcome`.
  One report per reporter per target.
- **Three different reporters hide a post automatically** (`hidden_at`,
  `hidden_reason="reports"`) until reviewed.
- **Platform admin** (`apps/platformadmin`, platform staff only): a "Reports" page
  with an unread count in the menu, each report with the content, and actions:
  dismiss, hide post, restore post, stop this person posting, remove this person
  from the community (sets `removed_at`; hides and wipes all their posts, messages,
  likes, crew links and follows). Every action is audited (`gym=None`).
- **Email to the admin is not built**; it waits for open question 27. Nothing
  pretends to send email.
- The gym owner is not asked to do anything. They are not shown reports.
- A gym removing or archiving a member does **not** touch the community profile.

**Tests (at least)**: blocked word refused in each text field; one report per
person per target; the third reporter hides the post and the second does not;
only platform staff reach the Reports page; each action works and is audited;
removing a person wipes their content everywhere; a removed person cannot enter.

## Stage 6: behaving like a store app (installable web app)

- A service worker served at `/sw.js` by a view (scope `/`), with
  `Service-Worker-Allowed: /`. It caches the member card page so the card opens
  without internet, and handles push messages and the icon badge.
- Keep the existing per-card manifest; set `display: standalone` and proper icons.
- An "Add to Home Screen" guide page (iPhone and Android steps, with the share-icon
  description), linked from Community.
- **Push notifications**: `PushSubscription` (profile, endpoint unique, p256dh,
  auth, created_at). Library `pywebpush` (add to `requirements.txt`). Settings
  `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` read from the
  environment. **If they are missing, push is off and the "Turn on notifications"
  button is hidden. Never pretend.** Push is sent at the moment the in-app
  notification is created, with a short timeout; a failure is logged and never
  breaks the action. Dead subscriptions (HTTP 404/410) are deleted.
- **Push text carries no personal detail**: "New message in Community", "Someone
  wants to add you to their crew". The detail is seen only after opening the app.
- The icon badge shows the unread notification count (Badging API where supported).
- Command `make_push_keys` prints a new key pair **for Joshua to put into the
  server's `.env` himself**. Keys never go into the repository or the chat.

**Tests (at least)**: `/sw.js` served with the right headers; subscribe and
unsubscribe; no push attempted without keys; push payloads contain no username,
message text or phone; a 410 response removes the subscription; a push failure
does not stop the action (mock the sender). Real-phone behaviour goes on Joshua's
checklist.

## Stage 7: competitions on gym data

- `WeekTally` (nationwide, not gym-owned): `profile`, `day`, `gym` (FK). One row
  per profile per day per gym, written when a check-in is recorded. Use a
  `post_save` receiver on `attendance.CheckIn` registered in the community app's
  `ready()`; it finds the member's profile through `person` and writes only
  "this profile visited this gym on this day". Nothing else is copied.
- **Weekly streaks**: the community streak counts weeks in a row reaching a weekly
  target. Rest days never break it. **Build the mechanism only**: the target, the
  badge points and any bonus or reward are settings with placeholder values
  (target 2 visits, badges at 4, 12 and 52 weeks, no rewards). What the real
  targets, bonuses and promotions are is open question 31; do not invent rewards.
- **"Hide my activity"** setting on the profile, **off by default**, working like
  WhatsApp's "last seen": when off, your crew sees your visits and progress and you
  appear on your gym's leaderboards; when on, nobody sees them, you are on no
  leaderboard, **and you cannot see anyone else's either**. Everyone always sees
  their own ranking privately ("You are #14 of 120 at Uptownn this week").
- **Crew view**: each crew member's visits this week and month, streak, and weight
  progress, for crew members who do not hide their activity.
- **Gym leaderboards, top 5 per category**, this week and this month, shown to the
  gym's linked people who do not hide their activity, listing only people who do
  not hide theirs:
  - **Attendance**: most visits (from `WeekTally`).
  - **Weight loss** and **weight gain**: from the existing `training.WeightLog`
    and `training.BodyGoal`, read in that gym's own tenant. Ranked by **percentage
    change this month**; also show **progress towards the person's goal** ("+2% this
    month, 70% of the way to the goal"). **Never show a weight in kg.**
  - **One per class type** (e.g. Spinning, Aerobics): classes attended, from that
    gym's own class records.
  These read only the gym's own data in its own tenant; no gym's data is shown to
  another gym. Each row links to the person's profile, where others can send a
  message request.
- **Crew against crew**: total visits of each crew this month.
- **Challenge leaderboards** are in Stage 3.
- **Gym league (gym against gym) is not built** in this round; its design comes
  later.

**Tests (at least)**: a check-in writes one tally row and a second check-in the
same day does not add another; the receiver copies nothing but profile, day and
gym; "Hide my activity" removes the person from every leaderboard and crew view
**and** hides all others' figures from them; weight boards show percentages and goal
progress and never kilograms; each class-type board counts only that class; a
leaderboard never includes another gym's people; streak with a missed week resets and a week with rest days does not; crew totals; leaderboards show usernames only.

## Stage 8: sample data, checks, Joshua's checklist

- Extend the sample data (a separate command `create_sample_community`, run after
  `create_sample_gyms`): profiles with usernames, trainer profiles, tips, tutorials,
  challenges with entries and verifications, likes, follows, crews, meet-ups,
  messages, message requests, one open report. **All people are invented.** For
  links, find real public posts with web search and put them in a list
  `SAMPLE_LINKS` in the command: exercise and nutrition videos from **official
  organisations** (e.g. a national health service or a sports federation), not
  private individuals, at least 6 YouTube (including one YouTube Shorts) and 2 each
  from Instagram, Facebook and TikTok where an official public post can be found.
  Some may stop working later; that is acceptable for testing.
- The future "wipe everything before the first client" must include every community
  table and `gyms.PublicListing`. Add them to whatever wipes the sample data, and a
  test proving it.
- Headless check at 390 px of every new page: no sideways scroll, readable text,
  buttons large enough to tap. Fix what fails.
- Write Joshua a short checklist (in the final chat message, not a document) for a
  real iPhone and Android: install to home screen, card offline, notifications on,
  a YouTube post plays inside the page and goes full screen, speed control,
  Instagram and TikTok embeds, photo upload from the camera, crew message
  notification arrives, icon badge.

## What is not in this build

Steps, the store app (Q29), the gym league design, email alerts (Q27), "people at
your level" suggestions, Kinyarwanda, the scheduler (Q30), AI (Q25).
