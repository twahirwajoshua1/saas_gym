# 0071: The door log

Date: 2026-12-25
Status: Built. Joshua: one gym has fingerprint readers (unknown if they work); build
the log first and the hardware later.

- Desk → "Door log": one day at a time, everybody who came in (members and company
  staff, how they got in, who let them in, which branch) and everybody turned away (and
  why), newest first, with the day's two totals.
- It reads what is already recorded (check-ins, company visits, refused scans), so it
  needs nothing new from reception.
- **Hardware is not connected.** No fingerprint reader or turnstile talks to Gym OS
  yet; pretending otherwise would break the "never fake an integration" rule. When a
  gym has one, we see its make and model and add it so its entries join this log.
