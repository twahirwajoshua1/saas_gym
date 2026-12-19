# Community (discussion notes, not built yet)

Started 2026-12-18. Joshua's rule: everything discussed is built and tested
before launch; whether a gym gets it is a separate decision (module switch).

## Decided

- **One member app**: card, gyms, bookings, and a **Community** section (name for
  now). Signed-in members only.
- **Gym data stays locked to its gym** (both locks). Community content (posts,
  challenges, likes, follows) is shared **nationwide**, in separate tables that hold
  only what a person chose to post: first name, photo, gym name, text, link or
  photo. No phone, membership or payments.
- **Who posts**: members and trainers, directly, no approval. Kinds: tip,
  tutorial, record, challenge; others answer a challenge with their own entry.
- **Media, cheapest first**: links (YouTube plays inside the page via the
  privacy-enhanced player plus an "Open in YouTube" button; Instagram, Facebook,
  Threads via Meta's no-token embed; TikTok if its embed checks out). Fallback:
  a small photo upload, shrunk on the phone (~200 KB, location data removed).
  No video hosting on our server. Posts never disappear.
- Small notice when posting video: "Only film people who agreed".
- **Likes** visible to everyone. Members **follow** trainers. Feeds: All,
  Following, My gym. Save, mark done, "New" mark, search by topic.
- Nutrition/health posts carry "General guidance, not medical advice".
- **Verified badge**: a coach who works at the poster's gym verifies a record or
  challenge entry; green badge with the coach's name. Interactive idea: the member
  calls the coach in when filming, so the coach watches and verifies.
- **Under-18s**: at sign-up an under-18 ticks "I have my parent's consent to
  post". With it they post like everyone; without it they can view but not post or
  message. Otherwise treated like everyone; revisit with real data (Q28).
- **Approach**: build the simple version and fix real incidents when they
  happen, rather than designing for problems that may never come.
- Authors delete their own posts.
- **Statistics**: per post, opened / watched to the end / likes. Trainer sees own
  posts, owner sees the gym's. Counts only, never names.
- **Moderation is ours, not the owner's**: blocked words at posting (EN, RW, FR),
  Report button, reports in the platform admin's notification space (email too
  once Q27 is settled), auto-hide after 3 reports until reviewed, admin removes,
  restores, stops someone posting; all audited.
- **View records** (who watched what): after 12 months the names are removed;
  the anonymous rows are kept for trends.
- **Crew** (workout buddies), not followers: after training together, one asks
  "Add to my crew" and the other accepts. Small circles of people at a similar
  level. Members can still follow trainers.
- **Meet-ups**: "Gym at 6:00 tomorrow, chest day"; crew and followers tap "I'm
  in" with a short line; others from other gyms may join (e.g. a run).
- **Private messages**: yes, to build a relationship with someone you trained with.

- **Crew limit: 21 people.** Private messages only between crew members.

- **Profile**: one community profile per person, never tied to one gym (a
  contract employee may use several gyms). Shows a **username the person
  chooses** (unique) and an optional photo; no gym list on the profile.
- **Trainers** sign in with their staff login and have a trainer profile, kept
  separate from any member profile ("a trainer is always a trainer").
- **Who enters Community**: anyone who has ever paid at any gym, plus trainers.
- A gym removing a member does not remove their community profile. Bad behaviour
  (e.g. assault) is reported; our admin can remove the person and everything they
  posted from the community entirely.
- **Find a gym near me**: a member (e.g. an employee working in Kayonza) can find
  the nearest sport facility. Instead of listing gyms on profiles.
- **Date of birth is required** at sign-up (phone and reception). Under-18s get
  the parent-consent tick on both.
- **Gym finder** lists only gyms that switched on their public page.
- **Push notifications** approved; the key pair is created on the server and kept
  in the server's settings file, never in chat or the repository.
- **English only** for now, including the blocked-words list.
- **Scheduler**: sensitive, to be discussed in detail (Q30). Until then the
  nightly jobs exist as commands but are not scheduled.
- **Building**: Sonnet builds from one instruction document, commits after each
  stage, pushes at the end.

- **No gym labels on posts.** A coach verifies entries of people who train at a
  gym where the coach works; the badge shows only the coach.
- **"Hide my activity"** works like WhatsApp's last seen: hide yours and you
  cannot see others'. Crew sees your progress unless you hide it.
- **Gym leaderboards: top 5** per category: attendance, weight loss, weight gain
  (percentage change and progress to goal, never kg), and each class type.
- **Message requests**: one message to someone outside your crew, until accepted.
- **Corporate employees** enter Community like paying members.
- **Call my coach** removed; replaced by "Ask a coach to witness".

## Still being discussed

- Whether the app suggests people at a similar level (opt-in, same gym).
- **Gym league**: gym against gym, built and tested now; a gym joins only by the
  owner's deliberate choice (switched off by default).
- **Competitions** (inspired by step-count apps): leaderboards on visits,
  streaks, coach-verified records, challenge entries, meet-ups kept; crew vs crew,
  gym vs gym. Daily/weekly seasons, badges, "X passed you" nudges, daily caps.
- **Steps**: a web app cannot read the phone's step count (Apple Health / Health
  Connect are native-only). Store app deferred until users ask (Q29).
- **Gym league details** (what is compared, who sees what): to be designed later.
- **Until a store app**: the member app behaves like one as an installable web
  app (home-screen icon, full screen, push notifications, icon badge, offline
  card, camera for photos). Step workarounds still being discussed.
