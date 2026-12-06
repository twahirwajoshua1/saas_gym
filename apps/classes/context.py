"""
Tells every page whether the person signed in gives massages.

This lives in the classes app rather than beside the other role flags in
`gyms`, because whether somebody gives massages is written on their trainer
page, and `gyms` sits below `classes` and may not read it.
"""

from apps.classes.models import TrainerProfile
from apps.gyms.models import Role


def trainer_work(request):
    """
    `gives_massages` is for the menu: a trainer who only takes classes should
    never be shown a massage diary, a massage tab, or anybody's notes.

    `job_name` is what this person is called on the screen: a masseuse has
    the trainer role, because that is the role for staff who work with
    members, but she is not a trainer and must not be labelled one.

    `has_trainer_profile` is what the coach's own screens hang off. A person
    with the trainer role but no profile yet has no people and no figures,
    so they are not shown doors that open onto nothing.
    """
    assignment = getattr(request, "assignment", None)
    if assignment is None or assignment.role != Role.TRAINER:
        return {}
    profile = (
        TrainerProfile.objects.for_gym(assignment.gym)
        .filter(staff=assignment)
        .only("gives_massages", "takes_personal_sessions")
        .first()
    )
    return {
        "gives_massages": profile is not None and profile.gives_massages,
        "has_trainer_profile": profile is not None,
        # What to call them on the screen. A masseuse is not a trainer.
        "job_name": profile.job_name if profile is not None else None,
    }
