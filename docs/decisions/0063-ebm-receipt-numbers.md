# 0063: The EBM receipt number is typed at reception

Date: 2026-12-25
Status: Built. Joshua chose "record EBM receipt numbers now".

- Gym OS does **not** connect to the RRA's EBM (that needs RRA certification, and
  pretending would break the "never fake an integration" rule). The gym keeps printing
  RRA receipts on its own EBM machine or app.
- Reception types the number from that receipt on the Gym OS receipt page, so every
  payment can be matched to its RRA receipt. It shows on the receipt afterwards.
- The Money page lists this week's payments that still have no EBM number.
- Permanent like all money records: a wrong number is replaced by a newer one with a
  reason; both stay. Front-desk roles may do it.
