# 0072: The desk without internet

Date: 2026-12-25
Status: Built (the simple version agreed: check-in and cash). Joshua: "if it doesn't
need us to pay a lot of money for that".

- While online, the desk page quietly keeps on the computer the offline desk and the
  list of members who may come in the next days: name, last 4 phone digits, package,
  valid until. Nothing more.
- Desk → "Without internet" (or the same address when the internet is down): type a
  name or the phone's last 4 digits; **Let in** or **Cash**. A member whose membership
  has ended shows in red.
- What is done is kept in the browser and sent by itself when the internet is back;
  sending twice changes nothing (one check-in per member per day). A check-in for a
  day with no valid membership is not saved and the desk is told who.
- **Cash** cannot get a receipt offline (receipt numbers come from the server). It
  arrives as a note on the desk, "Cash taken while the internet was down", and
  reception records it as a normal payment, which makes the receipt, then ticks it off.
- Costs nothing to run: it uses the browser's own storage. Limits: the computer must
  have opened the desk once while online that day; check-ins older than 72 hours are
  not accepted; classes, shop and sign-ups still need the internet.
