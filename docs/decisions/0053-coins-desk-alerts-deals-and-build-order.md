# 0053: Coins, desk alerts, deals, member email, and the build order

Date: 2026-12-24
Status: Accepted by Joshua. Nothing here is built yet unless marked.

Sources: a research report on streaks and rewards (another chat, reviewed here;
its numbers broke its own 1–3% cost budget, so earning was rebuilt below), and
Joshua's answers on the open questions.

## Coins

- **One wallet per person**, not per gym: members, company employees, coaches,
  therapists and receptionists all earn into it. A person who is both staff and
  member has one wallet.
- **What coins buy, and what they are worth, is the platform owner's decision**,
  made later. Coins are never cash or mobile money.
- **Only proven events earn**, and every coin entry points to the record that
  earned it (check-in, payment, session, message tap). Corrections are reversals;
  a balance is never edited.
- Nothing is earned for self-logged workouts, steps, posts, likes or payments.

**Members** (weekly target: each member promises 1–4 visits; option A):

| Activity | Coins | Limit |
|---|---|---|
| Check-in at the gym | 10 | 1 a day |
| Class attended (marked as came) | 10 | 1 a day |
| Personal trainer session | 10 (on top of the check-in) | 1 a day |
| Weekly promise kept | 10 per visit promised (1→10 … 4→40) | weekly |
| 4 / 12 / 52 weeks in a row | 50 / 150 / 500 | once per streak |
| First visit ever | 20 | once |
| Back after 3+ weeks away (paid on the 2nd visit within 2 weeks) | 20 | once per 3 months |
| Friend invited pays a full month | 100 to the inviter | 5 a month |
| Invited friend's first visit | 50 | once |
| Crew members check in within 30 minutes | 5 each | 1 a day |
| Coach-confirmed personal record | 20 | 1 a week |
| Challenge finished | 30 | per challenge |
| Profile completed (email confirmed) | 20 | once |
| Visit in birthday week | 20 | once a year |

**Coaches and massage therapists** (reward quality, not session counts):

| Activity | Coins |
|---|---|
| Session with a client who checked in that day | 10, no limit |
| Class taught | 10 + 5 per person who came; with several coaches, each 10 + 2 per person |
| Same client books again within 30 days | 10, once per client a month |
| A regular client reaches 4 weeks in a row | 20 |
| Reliable week (3+ sessions, none cancelled on a client) | 10 |
| 4 / 12 / 52 reliable weeks | 50 / 150 / 500 |
| Client taps "Thank you" after a real session (system pays) | 5, once per session |

No coins per rating. Classes will need to record more than one trainer.

**Receptionists** (follow-ups pay most, since they bring members back):

| Activity | Coins |
|---|---|
| Messaged a member ending soon who renews within 7 days | 20 |
| Messaged a member whose membership ended (1–60 days) who renews | 60 |
| Messaged a quiet member (2+ weeks away) who checks in within 7 days | 30 |
| Registered a new member who pays | 40 |
| Day pass sold | 5 |
| Member's card or QR scanned at her desk | 2, at most 50 a shift |
| Shift closed with zero cash difference / a whole month of them | 10 / 50 |

Manual check-ins and members scanning themselves earn the desk nothing: a manual
check-in rests on the receptionist's word, and paying for it would invite fake
visits, which for company employees are billed. The WhatsApp button must record
who messaged whom and when before it opens WhatsApp. If two people messaged a
member, the last one before the renewal gets the coins.

### How coins are built (2026-12-24)

- Coins are worked out once a night from the records (nightly job, step "Coins"),
  looking back 45 days. Each entry names its source, so nothing is paid twice;
  an entry whose record no longer counts (a reversed payment, a cancelled class)
  gets a reversing entry. Entries cannot be changed or deleted (database trigger).
- Coins are earned only through the nightly step, except "Thank you", which
  pays the coach at once. A promise change counts from the next Monday.
- The wallet belongs to the person, not to a gym. Only the person sees it.
  Message taps belong to a gym and are isolated like every gym table.
- Rewards are added by the platform team (Platform → Rewards). The person gets
  a 6-letter code and the desk hands the reward over (Home → Reward code).
- Not built yet (open questions 41, 42): coach-confirmed records, finished
  challenges, coaches' reliable weeks and client streaks, clean shifts, and
  classes with several coaches.

## Receptionist desk

- "Need you now" counts everything in the "Needs you" list (question 38).
- A fourth figure, "Ending in 7 days", opening the renewals list.
- Pop-ups at the branch where it happened: green when someone checks themselves
  in (gone after 5 seconds, many at once stack into one), red when someone is
  refused (stays until tapped, offers "Renew now"). Two sounds, one for yes and
  one for no. No mute button: the device's volume is the control. Browsers play
  sound only after the first tap on the page, which happens with the first scan.

## Deals

Three kinds, all shown to members the same way: platform-wide (the coin rewards,
the same everywhere); deals the platform negotiates that each gym owner joins or
declines (built 2026-12-24: Platform → Deals; owners answer in Members app
settings; the latest answer counts and every answer is kept); and a gym's own
deals (built). Offers, rewards and promotions can add
up for a member (question 20).

## Members' email and sign-in

Email is optional and confirmed by a link. The profile shows a completion ring
until it is full. With an email, a member resets their password and gets a new
card link by email; without one, the desk helps. The card link stays the way in
(question 10).

## Other answers

Both MTN and Airtel (6). Follow the law fully; a lawyer settles controller or
processor and checks the terms (7, 16). A sign-in code for the platform
administrator (8) and a second backup place in Rwanda (9). Members may upload
their own photo (14). English only for now (17). The inviter keeps the reward if
the friend's payment is reversed (13). AI assistant on hold (25). Members may
follow each other; privacy, private accounts and blocking are settled when it is
built (34). Company bills are always checked by a person before they are issued
(35). No short member ID (39). Plans choose exercises from the library, with
"type your own" still allowed (40). Book gets a Cancel booking button.

## Build order

1. Member portal: Train, Progress, Offers (and Cancel booking on Book).
2. Desk: the count, "Ending in 7 days", pop-ups and sounds.
3. Community in the menu (A+D), profile ring, confirmed email, card link by email.
4. Company contracts: three steps, prices, suspend and end rules, Verified,
   expiring-soon reminders, officer emails.
5. Coins.
6. Platform deals gyms join; then the community ideas from decision 0052.
7. Before real gyms: the administrator's sign-in code, a second backup place,
   the company portal restyle.
