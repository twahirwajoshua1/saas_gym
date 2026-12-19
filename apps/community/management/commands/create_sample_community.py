"""
Fills the community with invented people and content so every page can be seen working.

    python manage.py create_sample_community            (after create_sample_gyms)
    python manage.py create_sample_community --force    (empties the community first)
    python manage.py create_sample_community --wipe     (only empties it)

Every person is invented (they are the sample gyms' invented members and coaches).
The video and post links below are real public posts by official organisations
(the World Health Organization and the UK's NHS), kept in SAMPLE_LINKS. Some may
stop working later; that is fine, they are only for testing the players.
For demonstrations and testing only.
"""

import re
from datetime import date, timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.community import challenges, competitions, moderation, posts, social
from apps.community import services as community
from apps.community.links import parse_link
from apps.community.models import Profile, WeekTally
from apps.community.wipe import wipe_community
from apps.core import tenant_db
from apps.gyms.models import Gym, Role, StaffAssignment
from apps.members import services as members
from apps.members.models import Member
from apps.modules import services as module_services
from apps.modules.catalog import COMMUNITY

# Official public posts. "youtube_short" and the Instagram post are the only ones of
# their kind found; the Shorts' channel could not be confirmed as official.
SAMPLE_LINKS = {
    "youtube": [
        "https://www.youtube.com/watch?v=vCCD1xHKpZc",  # WHO: Let's get moving
        "https://www.youtube.com/watch?v=wBG8ICzplZ4",  # WHO: physical activity, new data
        "https://www.youtube.com/watch?v=oK3HfP7Wdmw",  # WHO: #HealthyAtHome challenge page
        "https://www.youtube.com/watch?v=Z_d4rVxZTmY",  # NHS: general cool down, 10 minutes
        "https://www.youtube.com/watch?v=06SW69PYAXI",  # NHS: working your abs, 10 minutes
        "https://www.youtube.com/watch?v=nbTbfUb6b0Q",  # NHS: toning your waist, 10 minutes
        "https://www.youtube.com/watch?v=oLu9kwDzBdg",  # NHS: aerobic warm-up
    ],
    "youtube_short": ["https://www.youtube.com/shorts/bbc4k6Rd1I4"],  # physical activity benefits
    "instagram": ["https://www.instagram.com/p/B9jzQ-ghetK/"],  # WHO
    "facebook": [
        "https://www.facebook.com/WHO/videos/12-tips-to-be-healthy/1851051221606919/",
        "https://www.facebook.com/WHO/videos/beactive-30-minutes-a-day-5-days-a-week/273273359952147/",
    ],
    "tiktok": [
        "https://www.tiktok.com/@who/video/6798585004302683398",
        "https://www.tiktok.com/@who/video/6803716831640046853",
    ],
}

GYM_NAMES = ["Uptownn", "Fitfactory"]
MEMBERS_PER_GYM = 12

TIPS = [
    ("training", "Warm up for five minutes before lifting. Your joints will thank you."),
    ("recovery", "Sleep is part of the programme. Seven hours beats an extra set."),
    ("nutrition", "Drink water through the day, not only after training."),
    ("training", "Keep your back flat on the squat. Lighter weight, better form."),
    ("equipment", "Check the collar on the barbell before every set."),
    ("health", "Rest a day when a muscle hurts sharply. Soreness is fine, pain is not."),
]


def _slug(name: str, taken: set) -> str:
    base = re.sub(r"[^a-z0-9]", "", name.split(" ")[0].lower())[:12] or "member"
    candidate, n = base, 1
    while candidate in taken or len(candidate) < 3:
        n += 1
        candidate = f"{base}{n}"
    taken.add(candidate)
    return candidate


class Command(BaseCommand):
    help = "Fill the community with invented people and posts (for demonstrations only)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Empty the community first.")
        parser.add_argument("--wipe", action="store_true", help="Only empty the community.")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("DEBUG is off, so this looks like a real installation.")
        for link_list in SAMPLE_LINKS.values():
            for link in link_list:
                parse_link(link)  # a typo here should stop the command, not the page
        if options["wipe"] or options["force"]:
            removed = wipe_community()
            self.stdout.write(f"Emptied the community ({sum(removed.values())} rows).")
            if options["wipe"]:
                return
        if Profile.objects.exists():
            raise CommandError("The community already has people. Use --force to start again.")
        gyms = list(Gym.objects.filter(name__in=GYM_NAMES).order_by("id"))
        if not gyms:
            raise CommandError("Run create_sample_gyms first.")
        self.taken: set = set()
        self.people: dict[int, dict] = {}
        self.rng = 0
        for gym in gyms:
            self.people[gym.pk] = self._people_of(gym)
        for gym in gyms:
            self._content(gym, self.people[gym.pk])
        if len(gyms) > 1:
            self._across(gyms)
        self.stdout.write(
            self.style.SUCCESS(
                f"Done: {Profile.objects.count()} profiles, "
                f"{posts.visible_posts().count()} posts. Open a member's card, then Community."
            )
        )

    # --- People ---

    def _people_of(self, gym: Gym) -> dict:
        if not module_services.is_enabled(gym, COMMUNITY):
            module_services.enable_module(gym=gym, code=COMMUNITY)
        tenant_db.set_current_gym(gym.pk)
        chosen = [
            m
            for m in Member.objects.for_gym(gym).select_related("person").order_by("id")
            if members.is_active_member(m)
        ][:MEMBERS_PER_GYM]
        profiles = []
        for index, member in enumerate(chosen):
            profile = community.enter_as_member(member)
            if profile.birth_date is None:
                community.set_birth_date(profile, born=date(1980 + index % 15, 3, 1 + index))
            community.choose_username(profile, _slug(member.person.full_name, self.taken))
            profiles.append(profile)
        coaches = []
        for assignment in StaffAssignment.objects.for_gym(gym).filter(
            role=Role.TRAINER, is_active=True
        )[:2]:
            profile = community.enter_as_staff(assignment)
            if profile.birth_date is None:
                community.set_birth_date(profile, born=date(1990, 6, 15))
            name = _slug(assignment.person.full_name, self.taken)
            community.choose_username(profile, f"{name}_coach")
            coaches.append((profile, assignment))
        self.stdout.write(f"{gym.name}: {len(profiles)} members, {len(coaches)} coaches")
        return {"members": profiles, "coaches": coaches, "gym": gym}

    # --- Content ---

    def _content(self, gym: Gym, people: dict) -> None:
        tenant_db.set_current_gym(gym.pk)
        member_profiles = people["members"]
        coaches = people["coaches"]
        links = SAMPLE_LINKS
        made = []
        # Coaches teach with videos.
        for n, (coach, _a) in enumerate(coaches):
            youtube = links["youtube"][(n * 3) % len(links["youtube"])]
            made.append(
                posts.create_post(
                    coach,
                    kind="tutorial",
                    topic="training",
                    text="Follow along, slowly and with good form.",
                    link_url=youtube,
                )
            )
            made.append(posts.create_post(coach, kind="tip", topic="nutrition", text=TIPS[2][1]))
        # Members share tips, records and links.
        for n, profile in enumerate(member_profiles):
            topic, text = TIPS[n % len(TIPS)]
            made.append(posts.create_post(profile, kind="tip", topic=topic, text=text))
        shared = (
            links["youtube"][1:4]
            + links["youtube_short"]
            + links["instagram"]
            + links["facebook"]
            + links["tiktok"]
        )
        for n, link in enumerate(shared):
            profile = member_profiles[(n * 2) % len(member_profiles)]
            made.append(
                posts.create_post(
                    profile, kind="tip", topic="training", text="Worth a watch.", link_url=link
                )
            )
        records = []
        for n, profile in enumerate(member_profiles[:4]):
            records.append(
                posts.create_post(
                    profile,
                    kind="record",
                    topic="training",
                    text=f"New personal best: {60 + n * 10} kg deadlift.",
                )
            )
        # Likes, follows, saves.
        everyone = member_profiles + [c for c, _a in coaches]
        for n, post in enumerate(made + records):
            for liker in everyone[: 2 + n % 5]:
                if liker.pk != post.author_id:
                    posts.set_like(liker, post, True)
        for n, profile in enumerate(member_profiles):
            for coach, _a in coaches:
                if n % 2 == 0:
                    posts.set_follow(profile, coach, True)
        for profile in member_profiles[:3]:
            posts.set_save(profile, made[0], True)
        # Challenges, entries and verification by a coach of this gym.
        if coaches:
            coach, assignment = coaches[0]
            pushups = challenges.create_challenge(
                coach,
                topic="training",
                text="Most push-ups in one minute. Proper form only.",
                unit="reps",
                higher_is_better=True,
                ends_on=timezone.localdate() + timedelta(days=21),
            )
            sprint = challenges.create_challenge(
                member_profiles[0],
                topic="training",
                text="Fastest 1 km run. Treadmill or outdoors.",
                unit="seconds",
                higher_is_better=False,
            )
            entries = []
            for n, profile in enumerate(member_profiles[:6]):
                entries.append(
                    challenges.enter_challenge(profile, pushups, result=28 + n * 4, text="Done!")
                )
                challenges.enter_challenge(profile, sprint, result=300 - n * 9)
            for entry in entries[3:5]:
                challenges.verify(coach, entry, gym=gym)
            challenges.verify(coach, records[0], gym=gym)
            challenges.request_witness(member_profiles[5], coach, pushups)
        # Crews, meet-ups, messages.
        morning = social.create_crew(member_profiles[0], f"{gym.name} early birds")
        for friend in member_profiles[1:4]:
            social.invite(member_profiles[0], morning, friend)
            social.accept_invite(friend, morning)
        social.say(member_profiles[0], morning, "Training tomorrow at 6?")
        social.say(member_profiles[1], morning, "Yes, see you there.")
        weekend = social.create_crew(member_profiles[4], "Weekend runners")
        social.invite(member_profiles[4], weekend, member_profiles[5])
        social.accept_invite(member_profiles[5], weekend)
        social.send_message(member_profiles[4], member_profiles[5], "Saturday run?")
        social.invite(member_profiles[4], weekend, member_profiles[0])  # an invitation to answer
        meetup = social.create_meetup(
            member_profiles[0],
            topic="training",
            text="Easy 5 km together. All paces welcome.",
            starts_at=timezone.now() + timedelta(days=3),
            place=gym.name,
        )
        for profile in member_profiles[1:4]:
            social.join_meetup(profile, meetup, "I'm in")
        # Visits over the last three weeks.
        today = timezone.localdate()
        for n, profile in enumerate(member_profiles):
            for back in range(0, 21):
                if (back + n) % 3 == 0 or back % 7 in (1, 4) and n % 2 == 0:
                    WeekTally.objects.get_or_create(
                        profile=profile, gym=gym, day=today - timedelta(days=back)
                    )
        self.stdout.write(f"{gym.name}: content created")

    def _across(self, gyms: list) -> None:
        """People from different gyms meet: a message request, a meet-up join, one open report."""
        a_people = self.people[gyms[0].pk]["members"]
        b_people = self.people[gyms[1].pk]["members"]
        social.send_message(b_people[0], a_people[0], "How did you gain that strength so fast?")
        meetup = posts.visible_posts().filter(kind="meetup").first()
        if meetup is not None:
            social.join_meetup(b_people[1], meetup, "From the other gym")
        spammy = posts.create_post(
            b_people[2], kind="tip", topic="training", text="Buy cheap supplements now!!!"
        )
        moderation.report(a_people[1], post=spammy, reason="spam", note="Looks like an advert.")
        competitions.set_hide_activity(b_people[3], True)
