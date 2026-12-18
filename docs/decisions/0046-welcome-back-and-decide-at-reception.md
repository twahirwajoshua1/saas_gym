# 0046 — Welcome back, and "I'll decide at reception"

Date: 2026-12-17.

- **A member on their own phone is welcomed by name** ("Welcome back,
  Clarisse") and does not retype their details. Recognition uses the secret card
  link the member app remembers on that phone. Typing somebody's phone number
  never recognises, welcomes or shows anyone. A card from another gym is not
  recognised. "Not you?" forgets the phone.
- Their details are filled in by the server, not trusted from the form. A
  recognised member who picks a package goes to their own renewal page; a day
  pass, massage or class goes through the usual sign-up and desk Accept.
- The greeting uses the real last visit. Never visited: "Welcome, Clarisse"
  (never "back", which would be untrue). Visited in the last 14 days: "Welcome
  back". 14 days or more: "Welcome back ... it's been a while: 3 weeks since your
  last visit" (months after 60 days). The 14 is `A_WHILE_DAYS` in members services.
- Visits live in the attendance module, above members, so the member app hands
  members a way to read the last visit when the app starts
  (`register_last_visit_source`). No upward import.
- **"I'll decide at reception"** is one more choice on the join list. It has no
  price, so it can only be paid at reception. The desk's Accept screen asks
  "Which package?", and one Accept then registers, sells and records the money.
