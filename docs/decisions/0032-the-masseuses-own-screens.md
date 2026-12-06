# 0032 — A masseuse's own screens, and "due" by each person's own rhythm

Date: 2 December 2026

## The problem

A massage is the highest-margin hour a gym sells, and the only thing in the
building that people book by name. A masseuse already had a day page, but it
showed her today's bookings, her hours, and a list of people gone quiet for
six weeks or more. She could not see her regulars at all, she could not see
her own empty time, and she could not answer a request somebody had asked of
her: the desk had to.

Worse, the six-week rule was wrong for most of her clients. Somebody who
books every fortnight has gone long before six weeks; somebody who comes once
a month is annoyed by a message after two.

She was also shown two menu items called "My day" — hers and the coach's one
from decision 0031 — because a masseuse is a trainer profile too.

## What was decided

**One set of three screens for whoever is on the floor.** A massage
therapist gets hers, a trainer gets the coach's from decision 0031, and the
menu shows one set, never both. Her day is massages, because massages are
all she does.

- **My day** — everything she is doing today in time order, the requests
  waiting for her answer, her empty times today and tomorrow, who is due, and
  her hours. Her private note is on each row, and on no page anybody else can
  open.
- **My people** — her clients in three groups: due now, your regulars, been
  once. Name, massages with her, when they last came, what they take, her own
  note, their telephone number, WhatsApp and call.
- **My numbers** — massages given, people, how many came back, what she
  earned, what her work brought the gym, and how many of hers are overdue.
  Month by month.

**Due follows each person's own rhythm.** The system averages the gaps between
that person's own massages and calls them due when that long has passed. A
fortnightly client is chased after a fortnight, a monthly one after a month.
Somebody who has only been once has no rhythm yet, so the gym's own number is
used — four weeks by default, set by the owner on the massage rules page.
Anybody already booked in is left out, because she is about to see them.

**She answers requests asked of her.** She knows whether she can take it. The
desk and managers keep their say as well, so nothing sits unanswered while
she is working. A masseuse cannot answer a request asked of somebody else.

**She sees money; a coach does not.** Decision 0031 kept money off the coach's
screens deliberately. Massage is different: these gyms pay per massage given,
so hiding the figure would hide her own pay. Each massage type carries a flat
commission the owner sets, and it may not be more than the price.

**A flat amount, not a share of the price.** A company that agreed a
discounted rate in its contract must not cut the masseuse's pay for the same
hour of work. The amount is copied onto the booking when it is made, like the
price, so changing the rate later cannot rewrite what she already earned.

**The system pays nobody.** The figure is what she earned by the gym's own
rate; payroll happens outside this system, as it always has.

## Why not the obvious alternatives

**Keep the flat six-week rule.** Simple, and wrong for almost everybody. The
owner's number is still there for people the system knows nothing about yet.

**A percentage of the price.** Follows the money, but punishes her for the
gym's discounts and changes her pay every time a price list is edited.

**Let the masseuse book people in herself.** Tempting, and refused: booking
touches money and the day price, and the desk is where that belongs. She can
answer and she can message; she cannot write a booking.

**Giving massages and training people are two trades, and nobody holds both.**
A massage therapist takes no classes and no one-to-one training. This is not
a preference on a form, it is a rule in the service:

- Ticking "this person is a massage therapist" turns one-to-one training off
  and keeps it off.
- A class cannot be given to a therapist; she is not even offered in the list.
- A trainer who still has classes or one-to-one sessions ahead of them
  cannot be turned into a therapist until somebody else takes that work.
- A trainer cannot be booked for a massage, and is not offered in the
  massage diary.
- A therapist with massages still booked cannot be turned back into a
  trainer, because a trainer may not give massages and those bookings would
  be left with nobody able to take them.

The last of these needed a way for the massage module to object to a change
made in the classes module, which sits below it and may not read the massage
diary. Rather than bend the layer rules, classes keeps a short list of
checks, and massage adds its own when the application starts
(`classes.services.add_trade_guard`).

**She is not called a trainer either.** She holds the trainer role, because
that is the role for staff who work with members on the floor, but no screen
says she trains anybody. Her trade comes from her own page: "Massage
therapist" when she gives massages, "Trainer" otherwise. That is what the
sidebar shows under her name, and what the staff list and her own page show.
The role keeps one name in the database, because a second role with exactly
the same permissions would be a different lie.

## Also changed

The sample data now gives each masseuse months of massages behind her — people
with their own rhythms, somebody about due, somebody who came once and never
came back — and a commission of about a quarter of the price. Without it the
screens were empty in every demonstration. Those rows are written straight to
the table, because the booking service refuses a day that has gone by, and
should.

Signing in now lands a trainer with no trainer page on the timetable rather
than a 404.

Wording across the gym: "Trainers" is now "Trainers and therapists", "Mark a
trainer as a masseuse" is now "Tick 'gives massages' on a staff member's
page", and the role picker says that trainers and massage therapists share
one role. The word "masseuse" is feminine and these gyms employ men as well,
so the screens say "massage therapist".

## Where it lives

`apps/massage/services.py` — `my_clients`, `due_now`, `my_numbers`,
`requests_for`, `gaps_for`, `come_back_text`, `_may_answer`, and the `Client`
row they return. Screens at `/gym/my-day/`, `/gym/my-day/people/`,
`/gym/my-day/numbers/`. Proved in `tests/test_masseuse.py`, including a
masseuse who cannot see another's client or answer another's request.
