# 0062: Members pay from their phone into the gym's own MTN or Airtel account

Date: 2026-12-25
Status: Built, switched off until a gym connects. Joshua: "build the real API, off until set up".

- **Money goes straight to the gym's own merchant account.** Gym OS never holds it.
  Each owner connects their own MTN MoMo (Collection) and/or Airtel Money keys under
  Settings → Mobile money. Keys are stored encrypted with a key made from SECRET_KEY.
- **Nothing shows until it works.** Saving keys tests them with the provider at once
  (a real token request). Members see "Pay … now" only after a passed test and the
  owner pressing "Let members pay this way". Without it, the old way stays (pay code,
  "I have paid", reception records it).
- **The member's network decides the provider** from the number (078/079 MTN,
  072/073 Airtel). Their phone shows the provider's prompt; they type their PIN there.
  The payments page asks every 4 seconds for up to 3 minutes.
- **We believe only our own question to the provider.** A message to our callback
  address (MTN, when `PUBLIC_BASE_URL` is set) only makes us ask; its contents are
  ignored, because anybody could send anything there.
- **Recorded once.** When the provider says paid, the payment and receipt are made with
  the request's ID as the idempotency key, method MTN or Airtel, the provider's
  transaction number as the reference, and no receiver (nobody at the desk took it).
- **Bill paid another way meanwhile:** the request is marked "Paid, reception to
  check" and nothing more is recorded; a person decides (refund or credit).
- Tested against a stand-in that answers like the providers' published APIs. It has
  **not yet run against MTN's or Airtel's real sandbox**: that needs the gym's (or
  Gym OS's) developer account keys, and this build machine cannot reach them.
  First step on the server: connect sandbox keys and pay a test amount.
