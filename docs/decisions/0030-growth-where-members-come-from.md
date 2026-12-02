# 0030 — Growth: where members come from, trials, and what is leaking

Date: 2 December 2026

## The problem

Three or four other products already do check-in for Rwandan gyms. Nothing
about a turnstile wins a gym owner, and the thing he actually wants is more
people through the door.

The system could count how many members a gym had. It could not say where a
single one of them came from, whether anything the gym tried was working, or
what the people quietly drifting away were worth. So it could not make the
one argument an owner cares about.

## What was decided

**Every member is asked one question when they are written down.** Walked
in, invited by a member, came on a trial pass, came for a coach, through
their company, found us online, something else. Plus, where it applies, the
member who brought them and a note naming the coach, company or campaign.

Asked once, at registration, and not asked again when the record is edited:
changing it later would quietly rewrite what the gym learned about its own
month. Everyone registered before this existed has it blank, and the figures
say "not recorded" rather than pretending they were walk-ins.

**Naming the inviter is enough.** A receptionist who picks the member who
brought them but forgets the dropdown still gets a referral recorded: the
service sets the reason itself.

**A trial pass is a package the gym marks as one**, not a new kind of
object. Everything already built then works unchanged: it is sold like a
package, it opens the door like a membership, it appears on the bill like
any sale. The mark is what lets the gym count how many trials turned into
members.

**A trial counts as converted when that member buys something that is not a
trial, on or after the day the trial started.** Nothing records the
conversion; it is read off what they bought, so it cannot drift from the
truth. A purchase that started before the trial does not count: that person
was already a member, and the pass was not a way in.

**A trial pass may be free.** This is a change to an existing rule: a
package's price had to be at least one franc. "Come and try it for three
days" is a real offer, and charging a franc for it would be theatre. The
guard still applies to every other package.

**The owner gets a growth screen**: joined, left, net, where the new members
came from, how trials are doing, and — the part that matters — members who
are still paid up but have stopped coming, with what each is worth.

Joined and left are counted from different things on purpose. Joined is
people written down. Left is memberships that ran out and were not renewed,
because a gym loses a member when they stop paying, not when somebody
remembers to mark them gone.

**The desk gets the trials list**, because the receptionist is the one who
converts them, and a trial nobody speaks to ends quietly.

## Why these three and not more features

A gym owner is not short of software. The claim that wins him is "you lost
fourteen members last month worth RWF 275,000, and here they are by name" —
and no claim about bringing in customers can be made at all without
recording where customers came from. The source field is small and makes
every later growth feature provable. Referral rewards and the coach's own
channel both feed the same figures and come next.

## The bugs this found

**November disappeared.** The month buttons stepped back 31 days at a time,
so from 1 December they landed on 31 October. They are built from month
starts now, with a test that fails if a gap other than one month appears.

**Picking a past month included this one.** The window ran from the chosen
day until today, so November showed November and December together. A month
button now means that month.

## What was rejected

**A separate trial object.** It would have needed its own door rules, its
own sale path and its own reporting, all of which already exist for
packages.

**Storing "converted" on the trial.** Anything written twice can disagree
with the thing it describes. Reading it from the member's purchases cannot.

**Letting the source be edited later.** It would turn a record of what
happened into an opinion about what happened.
