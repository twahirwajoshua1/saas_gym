# 0045 — Massage times and class places from the gym's public page

Date: 2026-12-17.

- **Tapping a massage or a class opens a booking page**: pick a time or a
  session, give a name and phone, say how you will pay. One page, one submit.
  (The picking comes before the details, not after: one screen fewer.)
- **The time or place is held from the moment somebody asks**, paid or "pay at
  reception". First to ask keeps it. A sign-up that reception takes off the
  list ("did not come") frees it again. Nothing is freed on a timer.
- **A class at home is full when it is full.** Somebody still at home is told so.
- **Reception can always let in somebody who has come** (`add_at_the_door`),
  even into a full class or after booking closed. Such places are marked "added
  at the door", so the owner can see how often a class overflows.
- **One Accept does everything**: the person becomes a member (or is matched to
  their own record by phone), the massage or place is booked, the money and the
  receipt are written down. The receipt page has the "Send on WhatsApp" button.
- **What a class costs** is the day price of the facility with the same name
  (`ClassType.service`, filled in when the class is saved). A class with no such
  price cannot be signed up for on the phone. See open question 23.
