# 0052: Member portal redesign, and how company contracts are set up

Date: 2026-12-23 and 24
Status: Accepted by Joshua. Built where marked; the rest is the plan.

Sources: the approved member UI reference pack, and a handover from a separate
chat about the Company Officer Portal. That handover was written without seeing
the code; where it disagreed with earlier decisions, Joshua chose below.

## Member portal

- Five screens, one at a time, each approved from a screenshot of the running app.
- **Home (built):** navy member card with the QR (tap to enlarge), quick actions
  Check-in / My plan / Renew, "This week" from real records, and a streak nudge
  using the gym's own visits-per-week target. No short member ID (question 39).
- **Book (built):** tabs only for what the gym offers (Classes, Trainer, Massage,
  Places); classes booked straight from the list; branch shown when a gym has
  several. Class prices are not shown, so a member covered by a package is not
  led to think they owe money.
- **Pictures:** everything bookable has a picture. Since 2026-12-24 these are
  Joshua's 20 example photos (`static/img/pictures/`, 560 px, and `small/`, 256 px
  for lists), chosen by name in one function, `picture_for`. Public pages say they
  are examples. A named coach shows initials, never a stranger's photo. Gyms' own
  photos come later. No photo for "core" yet.
- **Train:** no exercise categories until a library exists (question 40).
  Plans show the number of exercises and the last time done.
- **Progress:** no graph. Keep "Trained together". Best lifts compared with the
  best before the last 30 days.
- **Offers:** show the promotions that exist, a link to packages, partner deals
  as "Special deals", and the existing extras. Screens, icons and code are built
  now; reward rules and numbers come later. A member never sees a reward that
  does not exist.
- **Community** goes in the bottom bar in place of Offers, which becomes a card on
  Home, plus a "Your crew" card on Home (option A+D). Shown to Joshua on real
  screenshots before it is final.

## Company contracts

- **Three steps:** the company opens the contract (name, dates); the gym fills in
  its prices; the company checks them against what was negotiated and confirms,
  or sends them back with a note. Every version is kept. No fourth step.
- **Prices** are per service. A gym enters each price once and it applies to all
  its branches; a branch may be set higher or lower. Prices are fixed for the
  contract; a change means a new contract.
- **All branches** of the gym are included, anywhere in the country.
- **Employees:** one live list per company (name, phone, staff number,
  department), valid at every contracted gym, updated any time without
  re-approving the contract. Uploads show new, changed and missing people first.
- **Suspending** a contract: platform staff only. **Ending early:** the company
  asks, platform staff approve or refuse. One click by one person must not break
  things for a company, a gym and every employee.
- **Monthly bill:** the officer can mark it Verified.
- **No messages** between officers and gyms in the app; they use official email.
  Email notifications to officers: yes, through the mailbox already set up.
- **Contract expiring soon** reminders: yes. No contract document upload.
- **Who administers:** platform staff are the gyms' IT. Company administrators
  are the company's own IT people.
- Company portal gets the same visual pass as the member portal, after it.

## Community, next stage (approved ideas)

1. A list of Rwandan foods with calories, written or signed by a verified
   nutritionist; no invented figures.
2. A weekly "Ask a nutritionist" public question-and-answer.
3. Gym-buddy suggestions from real check-in times; opt-in, same gym only.
4. A "trained together" mark when crew members check in within 30 minutes.
5. Company-sponsored nutrition talks for employees.
6. Gyms invite the nutritionists they work with (part of question 37).

Built 2026-12-24: ideas 1–5. Foods and answers come only from people with an
approved nutritionist badge, each signed with their name. Buddy suggestions need
both people to switch them on, use only the same gym's check-ins, and never show
times. "Trained together" marks crew mates who checked in within 30 minutes at
the same branch (last 30 days). Talks are planned by the company officer and
shown on employees' cards. Idea 6 waits for question 37 (how an expert without
a gym gets an account).
