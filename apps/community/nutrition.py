"""
Food and people (decision 0052, community ideas 1–4).

1. Rwandan foods with their energy, added and signed only by a verified
   nutritionist, so no figure is invented.
2. "Ask a nutritionist": anyone asks in public; a verified nutritionist answers.
3. Gym-buddy suggestions: people at the same gym who check in at the same times,
   only between two people who both switched it on.
4. "Trained together": crew mates who checked in within 30 minutes of you.
"""

from collections import defaultdict
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from apps.attendance.models import CheckIn
from apps.community.blocked_words import contains_blocked_word
from apps.community.models import (
    CrewMember,
    ExpertCredential,
    ExpertStatus,
    FoodItem,
    NutritionQuestion,
    Profession,
    Profile,
    ProfileKind,
)
from apps.gyms.models import Gym
from apps.members.services import InvalidDetails

QUESTIONS_PER_WEEK = 2
BUDDY_DAYS = 30
BUDDY_MINUTES = 60
BUDDY_MIN_DAYS = 2
TOGETHER_MINUTES = 30


def is_nutritionist(profile: Profile | None) -> bool:
    """A verified nutritionist: badge approved by the platform team."""
    if profile is None or profile.person_id is None:
        return False
    return ExpertCredential.objects.filter(
        person_id=profile.person_id,
        profession=Profession.NUTRITIONIST,
        status=ExpertStatus.APPROVED,
    ).exists()


def _require_nutritionist(profile: Profile) -> None:
    if not is_nutritionist(profile):
        raise PermissionDenied("Only a verified nutritionist can do this.")


def _line(value: str, field: str, longest: int, required: bool = True) -> str:
    value = " ".join((value or "").split())
    if required and not value:
        raise InvalidDetails(field, "required")
    if len(value) > longest:
        raise InvalidDetails(field, "too_long")
    if contains_blocked_word(value):
        raise InvalidDetails(field, "blocked_word")
    return value


# --- 1. Rwandan foods ------------------------------------------------------------


def foods(query: str = ""):
    found = FoodItem.objects.filter(withdrawn_at__isnull=True).select_related("signed_by")
    if query.strip():
        found = found.filter(name__icontains=query.strip())
    return found


@transaction.atomic
def add_food(profile: Profile, *, name: str, portion: str, kcal, note: str = "") -> FoodItem:
    _require_nutritionist(profile)
    try:
        kcal = int(str(kcal).strip())
    except ValueError as error:
        raise InvalidDetails("kcal", "invalid") from error
    if not 0 <= kcal <= 5000:
        raise InvalidDetails("kcal", "invalid")
    return FoodItem.objects.create(
        name=_line(name, "name", 80),
        portion=_line(portion, "portion", 60),
        kcal=kcal,
        note=_line(note, "note", 200, required=False),
        signed_by=profile.person,
    )


@transaction.atomic
def withdraw_food(profile: Profile, food: FoodItem) -> None:
    """Any verified nutritionist may withdraw a figure they find wrong; it is kept, not shown."""
    _require_nutritionist(profile)
    if food.withdrawn_at is None:
        food.withdrawn_at = timezone.now()
        food.save(update_fields=["withdrawn_at"])


# --- 2. Ask a nutritionist --------------------------------------------------------


def answered(limit: int = 40):
    return (
        NutritionQuestion.objects.filter(answered_at__isnull=False, hidden_at__isnull=True)
        .select_related("answered_by", "asked_by")
        .order_by("-answered_at")[:limit]
    )


def waiting():
    return NutritionQuestion.objects.filter(
        answered_at__isnull=True, hidden_at__isnull=True
    ).select_related("asked_by")


def mine_waiting(profile: Profile):
    return waiting().filter(asked_by=profile)


@transaction.atomic
def ask(profile: Profile, question: str) -> NutritionQuestion:
    if profile.kind == ProfileKind.GYM:
        raise PermissionDenied("A gym does not ask questions here.")
    week_ago = timezone.now() - timedelta(days=7)
    if (
        NutritionQuestion.objects.filter(asked_by=profile, asked_at__gte=week_ago).count()
        >= QUESTIONS_PER_WEEK
    ):
        raise InvalidDetails("question", "too_many")
    return NutritionQuestion.objects.create(
        asked_by=profile, question=_line(question, "question", 300)
    )


@transaction.atomic
def answer(profile: Profile, question: NutritionQuestion, text: str) -> NutritionQuestion:
    _require_nutritionist(profile)
    text = (text or "").strip()
    if not text:
        raise InvalidDetails("answer", "required")
    if len(text) > 1500:
        raise InvalidDetails("answer", "too_long")
    if contains_blocked_word(text):
        raise InvalidDetails("answer", "blocked_word")
    if question.answered_at is not None:
        raise InvalidDetails("answer", "already")
    question.answer = text
    question.answered_by = profile.person
    question.answered_at = timezone.now()
    question.save(update_fields=["answer", "answered_by", "answered_at"])
    return question


@transaction.atomic
def hide_question(profile: Profile, question: NutritionQuestion) -> None:
    """A nutritionist removes a question that is not about food (or is unkind)."""
    _require_nutritionist(profile)
    question.hidden_at = timezone.now()
    question.save(update_fields=["hidden_at"])


# --- 3. Gym buddies ---------------------------------------------------------------


def _check_in_times(gym: Gym, since):
    times = defaultdict(list)
    for person_id, at in (
        CheckIn.objects.for_gym(gym)
        .filter(checked_in_on__gte=since)
        .values_list("member__person_id", "checked_in_at")
    ):
        times[person_id].append(at)
    return times


def buddy_suggestions(profile: Profile, gym: Gym | None, limit: int = 5) -> list[dict]:
    """
    People at the same gym who came at about the same time (within an hour) on
    at least two days in the last 30, who also switched suggestions on.
    Nothing is suggested to or about anyone who has not switched it on.
    """
    if gym is None or not profile.buddy_suggestions or profile.person_id is None:
        return []
    since = timezone.localdate() - timedelta(days=BUDDY_DAYS)
    times = _check_in_times(gym, since)
    mine = times.get(profile.person_id, [])
    if not mine:
        return []
    crew_mates = set(
        CrewMember.objects.filter(crew__members__profile=profile).values_list(
            "profile__person_id", flat=True
        )
    )
    others = Profile.objects.filter(
        kind=ProfileKind.MEMBER,
        buddy_suggestions=True,
        removed_at__isnull=True,
        username__isnull=False,
        person_id__in=[p for p in times if p != profile.person_id and p not in crew_mates],
    )
    found = []
    for other in others:
        days = {
            a.date()
            for a in mine
            for b in times[other.person_id]
            if a.date() == b.date() and abs((a - b).total_seconds()) <= BUDDY_MINUTES * 60
        }
        if len(days) >= BUDDY_MIN_DAYS:
            found.append({"profile": other, "days": len(days)})
    found.sort(key=lambda row: -row["days"])
    return found[:limit]


@transaction.atomic
def set_buddy_suggestions(profile: Profile, on: bool) -> None:
    profile.buddy_suggestions = on
    profile.save(update_fields=["buddy_suggestions"])


# --- 4. Trained together ----------------------------------------------------------


def trained_together(profile: Profile, people: list, gym: Gym | None, days: int = 30) -> dict:
    """
    {person id: days in the last `days` when they checked in within 30 minutes
    of you at the same branch}. Only this gym's check-ins are read.
    """
    if gym is None or profile.person_id is None:
        return {}
    since = timezone.localdate() - timedelta(days=days)
    wanted = {p.person_id for p in people if p.person_id} | {profile.person_id}
    rows = (
        CheckIn.objects.for_gym(gym)
        .filter(checked_in_on__gte=since, member__person_id__in=wanted)
        .values_list("member__person_id", "branch_id", "checked_in_at")
    )
    mine = [(b, at) for p, b, at in rows if p == profile.person_id]
    together = defaultdict(set)
    for p, branch, at in rows:
        if p == profile.person_id:
            continue
        for my_branch, my_at in mine:
            if branch == my_branch and abs((at - my_at).total_seconds()) <= TOGETHER_MINUTES * 60:
                together[p].add(at.date())
    return {p: len(d) for p, d in together.items()}
