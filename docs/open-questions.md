# Open questions

Things nobody has decided yet. Joshua takes these to his co-founders and brings
back an answer. **Do not decide any of these in code.** If a task depends on one,
stop and ask. When one is answered, move it to a decision record and delete it here.

1. **Who resets a forgotten password or username?** **DECIDED 2026-12-24 (0053): everyone resets their own password by email; without an email, the desk helps.** For now only the platform
   administrator (Accounts screen). Gym owner or branch manager doing it too is
   undecided; an owner with that power starts to act as IT.
2. **Streaks for coaches and massage therapists.** Agreed in principle, but not
   how "good performance" is measured. Sessions alone reward cramming short
   bookings; reviews alone invite pressure on clients.
3. **Member streak rewards.** **See decision 0053 for the coin design; what coins buy is the platform owner's call.** What a streak earns, and who pays for it.
4. **Invite a friend.** **See decision 0053: 100 coins to the inviter, 50 to the friend.** What the reward is, and who gives it.
5. **Packages.** DECIDED and built: promotions (percent or francs off, chosen packages, new
   joiners only, end date) under Discounts → Offers. Reward amounts stay with 3, 4 and 31.
6. **Mobile money.** **DECIDED 2026-12-24 (0053): both MTN and Airtel.** MTN only, or MTN and Airtel merchant accounts. With MTN
   only, Airtel members can pay but cannot be sent a payment prompt.
7. **Data law status.** **PARTLY DECIDED 2026-12-24 (0053): follow the law fully, no shortcuts. Still needs a lawyer for controller or processor.** Whether the platform is a data controller or a processor
   under law 058/2021. Needs the NCSA or a Rwandan data-protection lawyer; it
   decides where the server may live.
8. **A second sign-in step for the platform administrator** **DECIDED 2026-12-24 (0053): yes, an authenticator code for the platform administrator. BUILT: each platform account sets it up at Platform → Sign-in code; not forced until switched on there.** (an authenticator
   code) before real gyms go live.
9. **A second place for backups** **DECIDED 2026-12-24 (0053): yes; where (inside Rwanda) is still to choose. Script ready: `scripts/windows/copy-backup.ps1 -Destination <place>`; it refuses the same disk.**, so one failed disk cannot take the data and
   its backups together.
10. **Members signing in.** **DECIDED 2026-12-24 (0053): the card link stays the way in; an optional confirmed email gets a new link by email.** Members have no login today; they open their card
    from a link. Whether they ever get a username or email is undecided.
11. **A "forgot password" that sends an email or SMS.** **DECIDED 2026-12-24 (0053): by email, sent through the mailbox already set up.** Needs real sending,
    which does not exist yet. Until then every reset goes through a person.
12. **Values for the members' app.** Starting values are 1 visit a week for a
    streak, no streak reward, invite discount 10%. Each gym changes them; what
    to recommend to gyms is for the co-founders and gym owners to decide.
13. **Reward after a reversed payment.** **DECIDED 2026-12-24 (0053): the inviter keeps the reward.** Today the invite reward stays. Take it
    back, or not?
14. **Members changing their own profile picture.** **DECIDED 2026-12-24 (0053): members may upload their own photo. BUILT: it waits in the desk's Needs you list until the desk sees them and taps It is them.** Today only staff take the
    photo. Allow members to upload one, with the data-protection questions that
    brings?

15. **A member who is also company staff, when both cover the visit.** The desk
    shows both and the person says which one they are using; the receptionist
    taps it. Should the company ever be billed for someone who already paid
    their own membership for that facility? Undecided; today it is the
    person's choice at the desk.
    DECIDED 2026-12-19: when both cover the visit, the person chooses at the desk and at the entrance tablet: my package or the company.
16. **The default terms and privacy notice** (`apps/members/terms.py`) that
    people agree to when joining on their phone. A plain starting point
    written by us; a lawyer should check it before real gyms rely on it.
17. **Language of the joining page.** **DECIDED 2026-12-24 (0053): English only for now.** Kinyarwanda and English (and French?),
    with a switch? See `docs/plans/joining-and-members.md`.
18. **What makes a streak week count** on the joining and welcome screens:
    2 visits suggested (today's default is 1). Set by each gym?
19. **Build order** for the joining plan: join page first, then discounts,
    brand settings, partner perks. Confirm before starting.
    DECIDED 2026-12-19: all four parts are built; question closed.
20. **Can an offer and a reward add up?** **DECIDED 2026-12-24 (0053): they add up. BUILT: the offer comes off the list price first, then the reward's percentage off what is left; the receipt names both. Two offers on one package still do not add up: the bigger one is used.** Today the bigger one wins and the
    other is not spent (decision 0042). Should a member ever get both?
21. **Partner deals for the whole platform.** **DECIDED 2026-12-24 (0053): platform-negotiated deals that each gym owner joins or declines, beside each gym's own deals.** Today each gym writes its own.
    Should we ever agree deals with a partner once for every gym?
22. **Automatic WhatsApp receipts.** Sending a receipt with nobody tapping
    needs WhatsApp's paid business service, set up for each gym. Decide with
    the co-founders whether to buy it. Until then, Accept shows a "Send receipt
    on WhatsApp" button that opens the gym's own WhatsApp with the message written.
    DECIDED 2026-12-19: no paid automatic sending. We help each gym set up the free WhatsApp Business app and its tools; the button stays.
23. **What a class costs for somebody without a package.** Today it is the day
    price of the facility with the same name (Aerobics class, Aerobics day
    price). Should the owner set the price on the class itself instead?
    DECIDED 2026-12-19: the owner sets the session price on each class; a walk-in without a package pays it.
24. **A gym's own web address.** Each gym's public page is at
    `/g/<short address>` on our domain. Should a gym be able to point its own
    domain (for example `uptownngym.rw`) at it, and is that a paid extra? It needs
    DNS and a certificate per gym.
    DECIDED 2026-12-19: keep the address on our domain. Offer a free one-page gym website from the public page. Own domain stays a possible paid extra later.
25. **An AI assistant inside the product.** **ON HOLD 2026-12-24 (0053).** Ideas: a receptionist helper that
    drafts follow-up messages (she sends them herself from the gym's own
    WhatsApp), an owner advisor, and a trainer/nutritionist for members.
    Undecided: (a) whether to do it at all, since running our own model needs a
    GPU server in Rwanda (a 24 GB card is about US$1,600 before the server, power
    and upkeep) and somebody to maintain it; (b) whether a hosted model may see
    member data at all (law 058/2021, article 50: personal data stays in Rwanda
    unless the NCSA authorises); (c) who pays, the gym or us; (d) the
    nutritionist idea conflicts with "health content is not built". Paused by
    Joshua on 2026-12-18. Nothing is built.
26. **Who writes and checks the health, nutrition and training content.** The
    sample library is written only as general, clearly marked sample material.
    Before real gyms' members see it, who reviews it (a qualified trainer or
    nutritionist?), who writes the real tutorials, and who is responsible if a
    tip is wrong?
    DECIDED 2026-12-19: coaches, and the gym itself (owner picks which staff may post for it), can post. Experts sign up openly and apply for a verified badge (profession plus proof, checked by platform staff). Who writes and checks the content is the poster's own responsibility; the badge shows who is verified.
27. **The email address the system sends from and to.** Report alerts (and
    any other email) need a real mailbox to send from, for example one on
    edcldesignsolution.com, and an address that receives the admin alerts.
    Joshua will share it after deciding with the co-founders. Until then, reports
    show only in the admin's notification space; no email is pretended.
    DECIDED 2026-12-19: alert addresses are managed in the app by platform staff. The sending mailbox login stays in the server's .env.
28. **Under-18s in the community.** Treated like everyone for now (posting,
    being seen nationwide). Revisit once real members use it: teen protections,
    parent consent, limits. See `docs/plans/community.md`.
    DECIDED 2026-12-19: no limits for under-18s; nothing in a gym is non-public. Keep as is.
29. **A store app (App Store / Play Store).** Deferred by Joshua on 2026-12-19
    until enough users ask for it; no fees with no users. Cost when it comes: Apple
    US$99 a year, Google US$25 once, a cloud build service (no Mac needed; free tier
    may do), yearly rebuilds and store reviews, a privacy policy. Server impact is
    small. It is the only way to read the phone's step count. Until then the member
    app imitates a store app as an installable web app.
30. **A scheduler on the Windows server.** Some jobs must run on their own, for
    example removing names from viewing records after 12 months, cleanup, and
    sending reminders. The idea is Windows' built-in Task Scheduler running one
    nightly command. Joshua wants this discussed in detail first: what runs, when,
    under which account, and what happens if a run fails.
    DECIDED 2026-12-19: Windows Task Scheduler runs one nightly command, safe to run twice, each run recorded, admin warned if no success in 26 hours.
31. **Streak targets, bonuses and promotions.** **See decision 0053 (weekly promise 1–4 visits, freezes still to design).** The community streak mechanism is
    built with placeholders (2 visits a week, badges at 4, 12, 52 weeks, no
    rewards). What the real targets are, and whether streaks earn bonuses,
    discounts or promotions, and who pays for them, is to be discussed.
32. **What "crew against crew" compares.** Built as: my crew's visits this month
    against the crew of each of my crew members (a crew is a person plus their
    crew). The community has no named, shared crews, so there is no other fair
    way to compare yet. Does he want named teams instead?
    DECIDED 2026-12-19: crew against crew is dropped. Crews become named groups with their own chat (up to 5 crews each, 21 people per crew, creator is admin, anyone may leave).
33. **Back-dating visits.** A visit is added to a person's community record only
    if they already had a community profile when they checked in. Visits from
    before they first opened Community are not counted. Should past check-ins
    count too?
    DECIDED 2026-12-19: no back-dating. Visits from before someone joined Community are not counted.
34. **Who counts as a friend you can add to a crew without asking.** **DECIDED 2026-12-24 (0053): members may follow each other; privacy, private accounts and blocking settled when built.** Joshua said friends
    who follow each other. The community has no member-to-member follow, only following
    coaches and gyms, so it was built as: somebody you already share a crew with. Is
    that right, or should members be able to follow each other?
35. **Should the nightly job also issue the corporate bills?** **DECIDED 2026-12-24 (0053): never automatic; a person checks the bill before issuing it. BUILT: the evening command only lists ready bills; Companies > Bills > Check and issue shows every line first.** The command
    `issue_corporate_bills` already exists and is safe to run twice (a bill is issued once),
    but it creates money documents, so it is not in the nightly job. Joshua decides whether
    it joins the same nightly run, or is scheduled on its own.
36. **A late-night email when the nightly job is missed.** The warning shows on the
    platform pages. An email cannot come from the job itself when the job is not running; it
    would need a second, separate check. Not built.

37. **Expert sign-up without a gym.** **DECIDED AND BUILT 2026-12-24: every nutritionist joins a gym as a member, then asks for the badge. The few with exceptional talent are signed up by the platform team (Platform > Experts): verified at once, no gym, a personal link sent from our own WhatsApp.** Built: any member or coach can ask for a verified badge
    (profession plus a picture of the proof, checked by platform staff, picture deleted after
    the decision). NOT built: a stranger creating a brand-new account as a nutritionist. The
    system has no public sign-up today, and cannot confirm a phone number is really theirs
    (no real SMS check), so anybody could register with somebody else's number and block that
    person. Options: (a) platform staff create the expert's account after speaking to them;
    (b) open sign-up, accepting the risk; (c) wait for a real SMS or email check. Joshua decides.

38. **What "Need you now" on the desk counts.** **DECIDED 2026-12-24 (0053): count everything in the list.** Today it counts only problems at the door
    (cards refused, unknown cards). The "Needs you" list right under it also shows sign-ups
    waiting to pay, massage requests and member requests, so the card can say 0 while three
    people are listed. Option: count everything in the list (already on the page, no new
    logic). Joshua decides.

39. **A short member ID, and who it belongs to.** **DECIDED 2026-12-24 (0053): no short member ID; the company staff number stays.** The approved Home design showed a code
    like "UPT10234"; it was left out (2026-12-23). A gym prefix does not fit contract
    members, who can train at several gyms, so the ID would belong to the person, not the
    gym. Nothing needs it today (the QR and name/phone search do the job), and it can be
    generated for existing members at any time. Joshua and co-founders decide if and when.
40. **An exercise library, grouped by muscle group.** **DECIDED 2026-12-24 (0053): plans choose from the library, "type your own" still allowed; pictures uploaded by Joshua. BUILT: Platform > Exercises (name, muscle group, equipment, how-to, picture); members browse it from Train; plan names suggest it.** The approved Train design has an
    "Exercise Categories" entry (chest, back, legs, shoulders, arms, glutes), but the app has
    no exercise library: members type their own exercises into plans. Left out of the Train
    screen for now (2026-12-23); it will be built. To decide with the co-founders: grouping
    (muscle group, equipment, or both), what each exercise shows (name, how-to, picture,
    video link), where pictures come from (our own or licensed, never copied from other
    apps), and whether plans pick exercises from the library.
41. **Coin rules that need a record we do not keep yet (0053).** **DECIDED AND BUILT 2026-12-24: as proposed: a coach confirms a record post; an entry before the challenge closes finishes it; reliable week = 3+ sessions with clients who came, none called off by the coach; the receptionist types the cash counted at closing.** Built from existing
    records: every member, coach and desk rule except these four. (a) "Coach-confirmed
    personal record": lifts are self-logged; who confirms, and how? (b) "Challenge
    finished": which challenges count (community challenges are ranked, not finished)?
    (c) "Reliable week" and "a regular client reaches 4 weeks in a row" for coaches: what
    counts as a session the coach cancelled? (d) "Clean shift": closing a shift stores the
    totals but no counted-versus-expected difference, so a clean shift cannot be proven
    yet. Joshua decides; nothing is paid for these until then.
42. **A class with more than one coach (0053).** **BUILT 2026-12-24.** The rule "each coach 10 + 2 per person"
    needs classes to record several coaches; today a class has one. Until then the one
    coach gets 10 + 5 per person.
43. **Design refresh defaults (0054).** Taken while Joshua was away, to be checked: same five
    member tabs inside Community; labelled example cover photo; the three-step bar on joining;
    the owner's membership ring; the platform's four figures; the coach's two figures; the
    member dark mode kept, with lighter blue buttons; "Refer" on Home; "Take payment" and
    "Book a class" on the desk; public pages one column on a computer.
44. **Member app mockup defaults (0055).** The Offers banner uses the example class photo;
    the member's name stays small on the card under the plan name.
45. **Staff phone tabs (0056).** Which four places each role gets along the bottom of a
    phone (owner: Today, Members, Sessions, Money; desk: Home, Members, Sessions, My shift;
    coach: My day, My people, Sessions, My numbers; therapist: My day, My people, My numbers).
46. **Community birthday page (0058).** It still asks with three lists (day, month, year);
    the sign-ups now use one typed box. Change it to match?
