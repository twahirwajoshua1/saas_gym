# 0027 — Renewing from the member's own card

Date: 1 December 2026

## The problem

The member's card told them things it gave them no way to act on. An expired
card said "Your membership ended on 23 November. Renew at reception." A card
with a debt said "Still to pay: RWF 2,000." Both were dead ends: no prices,
no way to start, nothing but a sentence.

Joshua wants the member to be able to renew from the card, and to pay by
mobile money: tap renew, see what you are renewing, tap it, and a prompt
arrives on your phone to approve with your PIN.

## What was decided

**Built now: the screens up to the moment of payment.**

- The card has a Renew button whenever the gym sells a membership.
- The renew page lists what the member could renew into, the package they
  are already on first, each with its price, the days it would cover, and
  the services it includes.
- Choosing one shows the price, the dates, the services, and the number that
  would be charged.
- That last page says plainly that the gym has not connected mobile money
  and the member should pay at reception. It is not a button that pretends.

**Nothing is written down by any of this.** The offers are worked out on each
request from the packages on sale; no invoice, no membership, no record of
the member having looked. A renewal starts the day after the present one
ends (`next_start_date`), so renewing early never loses days.

**Books of visits are not offered as renewals.** A book of massages is a new
purchase, not a renewal of anything, and it is still sold at the desk.

## What the payment behind it will have to do

Decided in discussion, not yet built. Recorded here so the next piece starts
from the same place.

**The prompt only works on the network the gym's account is on.** MTN's
Collections API (`requesttopay`) pushes to MTN wallets; it cannot reach an
Airtel wallet. A gym with an MTN account can therefore prompt MTN members
only. Airtel members can still pay that MTN number themselves — Rwanda has
had interoperability through eKash since May 2022, dialling *182*1*2# — but
nobody can push them a prompt, so their payment has to be confirmed rather
than requested. Prompting both networks means the gym holding both an MTN
and an Airtel merchant account. That choice is still open.

**Nothing is written until the money is confirmed.** A member who taps pay
and never enters their PIN must not be left owing anything, and our money
records are permanent and cannot be quietly removed (decision 0002 and the
`no_change` triggers). So the invoice, the payment, the receipt and the
membership are all written in one go when the provider says the money
arrived, and an abandoned attempt leaves nothing behind.

**Each gym collects into its own account.** Credentials belong to the gym,
not to the platform, which follows the standing rule that money goes to each
gym's own MoMo account. Production credentials come from MTN's partner
portal after KYC and a signed contract, per gym.

**It cannot be verified from the build environment.** This workspace reaches
package registries and GitHub only, so no call to MTN's sandbox can be made
or tested here. The first real prompt has to be fired from a machine with
credentials and network access, and the sandbox only accepts EUR, not RWF.

## What was rejected

**A "Pay now" button that does nothing yet.** It would be a faked
integration in all but name, and the standing rule forbids pretending.

**Sending the member to WhatsApp or a phone call instead.** Considered as a
stopgap for the dead end, and it would work, but the gym record holds no
phone number or address anywhere in the system yet. Contact details per
branch were agreed as a separate, later piece.

**Writing the invoice when the member taps pay, and cancelling it if they
never approve.** This would put a debt on the member's record for a tap, and
clearing it would mean cancelling a financial record that should never have
existed. The ledger stays clean instead.
