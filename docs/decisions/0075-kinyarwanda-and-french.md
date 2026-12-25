# 0075: Kinyarwanda and French

Date: 2026-12-25
Status: First part built; **Joshua checks every Kinyarwanda and French sentence before
release** (he said "let's do it, I will check").

- Every page can now show English, Kinyarwanda or French. Each person chooses with
  three buttons (English · Kinyarwanda · Français): members in their profile and at
  the bottom of the joining page, staff under Settings. The choice stays on that phone
  or computer.
- **Translated so far (698 of 3,243 sentences):** everything a member sees in the
  members' app (home, card, book, train, progress, offers, profile, payments, renew,
  check-in, receipts), the joining page, the gym's public page, company cards and the
  company invitation, and the messages members get after pressing a button.
- **Not translated yet:** the staff and owner screens and the community. They show in
  English when another language is chosen, never broken.
- Words are kept in `locale/<rw|fr>/LC_MESSAGES/django.po` (to read and correct) and
  `django.mo` (what the server uses, rebuilt with `msgfmt`). Dates still show month
  names in English inside some sentences.
- Kinyarwanda "Book" is "Teganya" so it fits the phone's bottom bar.
