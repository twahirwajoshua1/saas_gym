"""Writes the one fact the community keeps from a check-in: who visited which gym on which day."""

import logging

from django.db import transaction

from apps.community.models import Profile, ProfileKind, WeekTally

log = logging.getLogger(__name__)


def tally_check_in(sender, instance, created, **kwargs):
    """
    When a check-in is saved, remember "this profile visited this gym on this day"
    (only if the person has a community profile). Nothing else is copied, and a
    problem here can never stop a check-in.
    """
    if not created:
        return
    try:
        member = instance.member
        profile = Profile.objects.filter(
            person_id=member.person_id, kind=ProfileKind.MEMBER, removed_at__isnull=True
        ).first()
        if profile is None:
            return
        with transaction.atomic():
            WeekTally.objects.get_or_create(
                profile=profile, day=instance.checked_in_on, gym_id=instance.gym_id
            )
    except Exception:  # noqa: BLE001 - the check-in matters more than the tally
        log.exception("Could not write the community tally for check-in %s", instance.pk)
