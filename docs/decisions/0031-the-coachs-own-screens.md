# 0031 — A coach sees their own people, and nobody else's

Date: 2 December 2026

## The problem

A coach is the one person in the gym who members form a relationship with.
When somebody stops coming, a message from their coach brings them back far
more often than a message from the desk. But the system gave a trainer almost
nothing: they could tick a class register and that was all. They could not see
who their people were, who had gone quiet, or how to reach them.

Opening the member list to trainers would have fixed it and broken something
worse. The member list is every member of the gym, with telephone numbers. A
trainer who leaves for the gym down the road should not be walking out with
the gym's whole book of customers.

## What was decided

**A coach gets three screens of their own, and each one only contains their
own work.** No gym-wide list, no member id in any URL, nothing to change to
somebody else's.

- **My day** — the classes and one-to-ones they are taking today, who is
  booked, and which of those people have never trained with them before.
- **My people** — everyone who has trained with them, in three groups: have
  not been in, new to you, your regulars. Each row carries the member's name,
  how many sessions they have had with this coach, when they last came, whether
  a membership is running, and their telephone number, with a WhatsApp link
  and a call link.
- **My numbers** — people trained, sessions taken, regulars, stars, people who
  joined this gym because of them, and how many of theirs have drifted.

**Who counts as "your people".** Somebody who booked a place in a class this
coach is taking, or booked a one-to-one with them, in the last 180 days, and
has not cancelled. Bookings up to a fortnight ahead count too, so a coach can
confirm a session before it happens. Nobody else is reachable from these
screens — not another coach's people, not a member who has never trained with
anyone.

**The telephone number is the point, not a side effect.** The coach is meant
to message these people. The system does not send anything: the WhatsApp link
opens the coach's own WhatsApp with the words already written, and they press
send. The same rule as everywhere else in this system.

**No money on the coach's screens.** Not what a member pays, not what their
classes earn. A coach who is shown a sales figure starts selling, and the
thing the gym actually needs from them — people who keep coming back — is
already on the screen, said in a way a coach can be proud of.

**Attendance is read two ways.** A member counts as having trained with a
coach if they were ticked off the class register, or if the desk let them in
on the day of that class. Many gyms never tick a register; their coaches
should still get working numbers.

## Why not the obvious alternatives

**Widen `member_detail` to trainers.** One line of code, and every trainer
sees every member. Rejected.

**Give the coach a copy of the gym's "at risk" list.** That list is the
owner's: it is about money at risk. The coach's list is about people who were
coming to them and stopped, which is a smaller, warmer, more actionable set.

**Store "my people" as a table.** It would drift the moment a booking was
cancelled. It is read from the bookings that already exist.

## What this is for

The gym's own reason to use this system is that it brings people back. This
is the screen where that happens: one person, one message, this week. It also
feeds the growth work in decision 0030 — the coach's figure for "people who
joined for you" is the number that makes a coach's following worth something
to the gym, and the gym's attribution data worth something to us.

## Where it lives

`apps/classes/services.py` — `my_people`, `my_numbers`, `my_day`, and the
`Person` row they return. `apps/classes/views.py` and `/gym/coach/`,
`/gym/coach/people/`, `/gym/coach/numbers/`. The menu shows them only to a
trainer who has a trainer profile at this gym.

Proved in `tests/test_coach.py`, including a coach who cannot see another
coach's person or their number.
