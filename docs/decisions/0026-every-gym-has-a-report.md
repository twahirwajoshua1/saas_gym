# 0026 — Every gym has a report, with or without company contracts

Date: 30 November 2026

## The problem

"Reports" in the side menu was the company billing report: how many visits
each company's staff took, what that company will be billed. It was only
shown when Corporate Wellness was switched on.

That left a plain gym — one whose members pay for themselves, which is most
of them — with no report at all. Imbaraga Fitness Studio has no company
contracts, so its receptionist and its owner saw no Reports item in the menu
and had nowhere to look at the month that had just passed.

Joshua's decision: the report must be the same whether the gym has contracts
or not. What differs is the filter, not the page.

## What was decided

**One Reports page, at `gym/reports/`, for every gym.** Owner, branch manager
and receptionist all reach it. Nothing about it depends on a module being on,
beyond leaving out figures the gym does not keep (a gym without Payments and
Finance has no money to report; one without Attendance has no check-ins).

**It shows, for a stretch of days:**

- money collected, and the same total split by payment method;
- subscriptions sold, how many and what they came to, and split by package;
- how many check-ins there were.

**Under the figures, the two lists behind them**: every subscription sold
(date, member, package, amount) and every check-in (date, time, member, how
they came in). Ten rows of each at first, with "View all" opening one list in
full, a hundred rows to a page. Joshua asked for exactly this: "she must see
few as us but have a button to view all".

**Filters: from, to, and part of a member's name.** A gym with company
contracts also gets a company filter. Left alone, the report covers this
month so far.

**The PDF and the Excel file hold what the filters are showing**, not a fixed
month. The page and both downloads read the filters through one function, so
a download can never say something different from the screen. On a "View all"
screen the file holds that one list; otherwise it holds the summary and both
lists.

**A cancelled sale is not a sale.** `sales_between` leaves out memberships
that were cancelled (decision 0025), so a wrong sale that was undone does not
sit in the month's figures. The money side already handles itself: cancelling
reverses what was still owed.

**The company billing report stays, moved to `gym/companies/reports/`.** It
answers a different question — what a company owes — and it is reached from a
"Billing report" button inside the new page. Its old address, `gym/reports/`,
now belongs to the report every gym has. The two kinds of money are kept
apart on the page, with a line saying the company figures are what will be
billed, not money already collected.

## What was rejected

**Showing company money and member money as one total.** They are not the
same thing: a member pays at the desk today, a company is billed and pays
later. Adding them would produce a number that is true of nothing. Joshua
agreed ("yes that different").

**Leaving the report gated on Corporate Wellness and building a second,
separate page for plain gyms.** Two pages, two things to keep working, and a
gym that signs its first company contract would suddenly have two reports.

**Letting a report cover any stretch of days at all.** A request for ten
years of check-ins would read them all into memory. More than 400 days is
shortened, and the page says so.

**Reaching into attendance and billing from the dashboard to build the
queries.** Each list is built by the application that owns the data
(`billing.sales_between`, `attendance.check_ins_between`); the dashboard only
decides which ones to ask for and for which days.
