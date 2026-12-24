# 0054: The design refresh from Joshua's mockups

Date: 2026-12-25
Status: Built. Joshua approved the plan and asked for defaults where a choice was open;
each default below is marked **(default)** and listed in open question 43 for his check.

The mockups are the visual reference; the app stays the source of truth for what it does.
No data, rule, permission or money logic changed.

## Agreed with Joshua

- **One blue for everything you press:** `#1757f0` (white text on it reads at 5.7 to 1).
  It replaces black buttons in the member app and the old darker blue on staff pages.
  It is also the default gym colour until a gym picks its own.
- **Member tabs:** Home, Book, Train, Progress, Community. Plan it, do it, see it, share it.
  Train sits in the middle, under the thumb. Classes are the first choice inside Book;
  offers are a card on Home and in Offers; Me opens from the photo at the top right.
- **White menu for every staff place** (desk, owner, coach, company, platform). The current
  row is filled blue, and the job name ("Owner", "Receptionist", "Company") sits at the top.
  The navy company menu (2026-12-24) is gone.
- **Only what is real:** no card or bank-transfer payments, no "activated" before reception
  has the money, no coach "75% of plan" bars, no uptime or subscription figures on the
  platform page, and example photos are labelled "Example photo".

## Defaults taken (Joshua to check)

- **(default)** Inside Community, a member keeps the same five tabs at the bottom; "Find a
  gym" and "Me" move to icons at the top. Employees, coaches and experts keep the
  community's own three tabs, because they have no member app around it.
- **(default)** When a gym has no cover photo, the gym page and joining page show an example
  gym photo with an "Example photo" label, instead of a plain colour.
- **(default)** Joining shows three steps at the top: Plan, Your details, Payment. They mark
  where you are; the form itself did not change.
- **(default)** The owner's "Active members are on" line became a ring chart with each
  package's count and share. A member on two packages counts in both, as before.
- **(default)** The platform's gyms page opens with four figures it really keeps: gyms,
  active members, companies, approved contracts.
- **(default)** The coach's day opens with two figures (classes today, one-to-ones today);
  times sit in a blue chip; people get initials, not photos.
- **(default)** Dark mode for members stays; its main buttons are a lighter blue.
- **(default)** Member Home has a fourth quick action, "Refer", when the gym has invites on.
- **(default)** The desk adds "Take payment" (the unpaid invoices) and "Book a class" (the
  timetable) beside "Register member" and "Sell a day pass". The search box is the check-in.
- **(default)** Public pages stay one phone-width column on a computer, as in the mockups.

## Reusable pieces

`static/css/app.css` section 18 (tiles with an icon chip, ring chart, time chip, menu role
label) and the "Design refresh" blocks at the end of `portal.css` and `community.css`
(step bar, community tiles). Templates: `members/_cover.html`, `members/_steps.html`.
