"""Screens for platform staff: gyms, their owners and their applications."""

from datetime import date
from functools import wraps
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts import services as accounts
from apps.accounts.models import SignInEvent, User
from apps.audit.models import AuditEntry
from apps.coins import services as coin_services
from apps.coins.models import CoinReward
from apps.community import experts, moderation
from apps.community import experts as community_experts
from apps.community.models import ExpertAccess, Profession
from apps.corporate import services as corporate
from apps.corporate.models import Company, CompanyOfficer, CompanyRequest, Contract
from apps.gyms import plans as gym_plans
from apps.gyms.models import Branch, Gym
from apps.members import portal as member_portal
from apps.members.models import PlatformDeal
from apps.members.services import InvalidDetails
from apps.modules import services as modules
from apps.platformadmin import backups, jobs, services
from apps.training import services as training
from apps.training.models import Exercise, MuscleGroup

MESSAGES = {
    "phone_invalid": "Enter a valid phone number for the owner.",
    "owner_name_required": "Enter the owner's name.",
    "gym_name_required": "Enter the gym's name.",
    "reason_required": "Give a reason for suspending the gym.",
    "reset_self": "Use Change password for your own account.",
    "members_invalid": "Write the number of members as a number, for example 90.",
}


def platform_staff_required(view):
    @wraps(view)
    @login_required
    def wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            raise PermissionDenied("Only platform staff may open this page.")
        return view(request, *args, **kwargs)

    return wrapped


@platform_staff_required
def gym_list(request):
    rows = services.gyms_with_counts()
    contracts = corporate.contracts_for_platform()
    totals = {
        "gyms": len(rows),
        "gyms_active": sum(1 for row in rows if row["gym"].is_active),
        "active": sum(row["active"] for row in rows),
        "members": sum(row["members"] for row in rows),
        "companies": corporate.companies_with_counts().count(),
        "contracts": sum(len(contracts[key]) for key in ("asked", "suspended", "running")),
    }
    return render(
        request,
        "platformadmin/gym_list.html",
        {"rows": rows, "totals": totals, "reminders": services.plan_reminders()},
    )


@platform_staff_required
def gym_create(request):
    values = {"gym_name": "", "owner_name": "", "owner_phone": "", "members": ""}
    error = ""
    if request.method == "POST":
        values = {key: request.POST.get(key, "") for key in values}
        try:
            created = services.register_gym(user=request.user, **values)
        except services.PlatformProblem as problem:
            error = MESSAGES.get(problem.reason, "This cannot be done.")
        else:
            return render(request, "platformadmin/gym_created.html", {"created": created})
    return render(request, "platformadmin/gym_form.html", {"values": values, "error": error})


@platform_staff_required
def gym_detail(request, public_id):
    gym = get_object_or_404(Gym, public_id=public_id)
    return render(
        request,
        "platformadmin/gym_detail.html",
        {
            "gym": gym,
            "statuses": modules.module_status(gym),
            "branches": Branch.objects.for_gym(gym),
            "recent": AuditEntry.objects.for_gym(gym).filter(action__startswith="module.")[:10],
            "standing": gym_plans.standing(gym),
            "plans": gym_plans.ORDER,
            "plan_payments": list(gym_plans.payments(gym)[:20]),
        },
    )


@platform_staff_required
@require_POST
def gym_plan(request, public_id):
    """Start the free month, change the plan, record a payment or reverse one."""
    gym = get_object_or_404(Gym, public_id=public_id)
    action = request.POST.get("action", "")
    try:
        if action == "start":
            services.start_trial(user=request.user, gym=gym)
        elif action == "plan":
            services.set_plan(user=request.user, gym=gym, plan=request.POST.get("plan", ""))
        elif action == "pay":
            services.record_plan_payment(
                user=request.user,
                gym=gym,
                months=request.POST.get("months", ""),
                method=request.POST.get("method", ""),
                reference=request.POST.get("reference", ""),
                amount=request.POST.get("amount", ""),
            )
        elif action == "reverse":
            services.reverse_plan_payment(
                user=request.user,
                gym=gym,
                payment_id=request.POST.get("payment", ""),
                reason=request.POST.get("reason", ""),
            )
        else:
            raise services.PlatformProblem("Choose what to do.")
    except services.PlatformProblem as problem:
        messages.error(request, MESSAGES.get(problem.reason, problem.reason))
    else:
        messages.success(request, "Saved.")
    return redirect("platformadmin:gym_detail", public_id=gym.public_id)


@platform_staff_required
@require_POST
def gym_module(request, public_id):
    gym = get_object_or_404(Gym, public_id=public_id)
    try:
        services.set_module(
            user=request.user,
            gym=gym,
            code=request.POST.get("module", ""),
            on=request.POST.get("on") == "yes",
        )
    except modules.ModuleError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, "Saved.")
    return redirect("platformadmin:gym_detail", public_id=gym.public_id)


@platform_staff_required
@require_POST
def gym_active(request, public_id):
    gym = get_object_or_404(Gym, public_id=public_id)
    try:
        services.set_gym_active(
            user=request.user,
            gym=gym,
            active=request.POST.get("active") == "yes",
            reason=request.POST.get("reason", ""),
        )
    except services.PlatformProblem as problem:
        messages.error(request, MESSAGES.get(problem.reason, "This cannot be done."))
    else:
        messages.success(request, "Saved.")
    return redirect("platformadmin:gym_detail", public_id=gym.public_id)


# --- Companies (corporate wellness) ----------------------------------------------

COMPANY_MESSAGES = {
    "name": "Enter the company's name.",
    "officer_name": "Enter the officer's full name.",
    "officer_phone": "Enter a valid phone number for the officer.",
    "officer_email": "That email does not look right. You can leave it empty.",
    "reason": "Give a reason for switching the company off.",
}
OFFICER_PROBLEMS = {"already_officer": "This person is already an officer of this company."}


@platform_staff_required
def company_list(request):
    return render(
        request,
        "platformadmin/company_list.html",
        {
            "companies": corporate.companies_with_counts(),
            "requests": corporate.open_company_requests(),
        },
    )


@platform_staff_required
def rewards(request):
    """What coins buy (decision 0053): our decision, set here. Nothing shows until added."""
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "add":
                made = coin_services.add_reward(
                    user=request.user,
                    name=request.POST.get("name", ""),
                    coins=request.POST.get("coins", ""),
                    description=request.POST.get("description", ""),
                )
                messages.success(request, f"Added: {made.name} for {made.coins} coins.")
            elif action in ("on", "off"):
                reward = get_object_or_404(CoinReward, public_id=request.POST.get("reward"))
                coin_services.switch_reward(user=request.user, reward=reward, on=action == "on")
                messages.success(
                    request, f"{reward.name}: {'offered' if action == 'on' else 'off'}."
                )
        except InvalidDetails:
            messages.error(request, "Give the reward a name and a number of coins.")
        return redirect("platformadmin:rewards")
    return render(
        request,
        "platformadmin/rewards.html",
        {
            "rewards": CoinReward.objects.all(),
            "claims": coin_services.claims_for_platform(),
        },
    )


@platform_staff_required
def deals(request):
    """Deals agreed with partners for every gym; each gym owner joins or declines."""
    if request.method == "POST":
        try:
            if request.POST.get("action") == "stop":
                deal = get_object_or_404(PlatformDeal, public_id=request.POST.get("deal"))
                member_portal.stop_platform_deal(user=request.user, deal=deal)
                messages.success(request, f"Stopped: {deal.partner}.")
            else:
                until = request.POST.get("valid_until") or None
                member_portal.create_platform_deal(
                    user=request.user,
                    partner=request.POST.get("partner", ""),
                    title=request.POST.get("title", ""),
                    details=request.POST.get("details", ""),
                    code=request.POST.get("code", ""),
                    valid_until=date.fromisoformat(until) if until else None,
                )
                messages.success(request, "Added. Gym owners see it in their settings.")
        except (InvalidDetails, ValueError):
            messages.error(request, "Fill in who it is from and what members get; dates ahead.")
        return redirect("platformadmin:deals")
    counts = member_portal.platform_deal_counts()
    rows = list(PlatformDeal.objects.all())
    for deal in rows:
        deal.joined, deal.declined = counts.get(deal.id, (0, 0))
    return render(request, "platformadmin/deals.html", {"deals": rows})


@platform_staff_required
def exercises(request):
    """The exercise library (question 40): the same for every gym, written by us."""
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            found = None
            if request.POST.get("exercise"):
                found = get_object_or_404(Exercise, public_id=request.POST.get("exercise"))
            if action in ("on", "off") and found is not None:
                training.switch_exercise(user=request.user, exercise=found, on=action == "on")
            else:
                upload = request.FILES.get("picture")
                saved = training.save_exercise(
                    user=request.user,
                    name=request.POST.get("name", ""),
                    muscle_group=request.POST.get("muscle_group", ""),
                    equipment=request.POST.get("equipment", ""),
                    how_to=request.POST.get("how_to", ""),
                    picture=upload.read() if upload else None,
                    exercise=found,
                )
                video = request.FILES.get("video")
                if video:
                    if video.size > settings.EXERCISE_VIDEO_MAX_BYTES:
                        raise InvalidDetails("video", "too_big")
                    training.save_exercise_video(
                        user=request.user, exercise=saved, data=video.read()
                    )
                elif request.POST.get("remove_video") == "yes":
                    training.remove_exercise_video(user=request.user, exercise=saved)
                messages.success(request, f"Saved: {saved.name}.")
        except InvalidDetails as problem:
            texts = {
                ("name", "taken"): "Another exercise already has that name.",
                ("picture", "not_a_picture"): "That picture cannot be used (JPEG or PNG).",
                ("muscle_group", "invalid"): "Choose a muscle group.",
                ("video", "not_mp4"): "The exercise was saved, but the video must be an MP4 file.",
                ("video", "too_big"): "The exercise was saved, but the video is over 20 MB.",
            }
            messages.error(request, texts.get((problem.field, problem.reason), "Give it a name."))
        return redirect("platformadmin:exercises")
    return render(
        request,
        "platformadmin/exercises.html",
        {
            "items": Exercise.objects.defer("picture").order_by("muscle_group", "name"),
            "groups": MuscleGroup.choices,
            "editing": Exercise.objects.filter(public_id=request.GET.get("edit")).first()
            if request.GET.get("edit")
            else None,
        },
    )


@platform_staff_required
def expert_signups(request):
    """
    Sign up the few exceptional experts who belong to no gym (decided 2026-12-24).
    Every other nutritionist joins a gym as a member and asks for the badge.
    """
    if request.method == "POST":
        try:
            if request.POST.get("action") == "revoke":
                access = get_object_or_404(ExpertAccess, pk=request.POST.get("access"))
                community_experts.revoke_access(request.user, access)
                messages.success(request, f"{access.person.full_name}'s link no longer works.")
            else:
                access = community_experts.sign_up_expert(
                    request.user,
                    full_name=request.POST.get("full_name", ""),
                    phone=request.POST.get("phone", ""),
                    profession=request.POST.get("profession", ""),
                )
                messages.success(request, f"{access.person.full_name} is verified. Send the link.")
                return redirect(f"{reverse('platformadmin:experts')}?new={access.pk}")
        except InvalidDetails as problem:
            texts = {
                ("phone", "invalid"): "That phone number is not right.",
                ("full_name", "required"): "Give their name.",
                ("profession", "invalid"): "Choose their profession.",
            }
            messages.error(request, texts.get((problem.field, problem.reason), "Check it."))
        return redirect("platformadmin:experts")
    rows = []
    for access in community_experts.signed_up_experts():
        link = request.build_absolute_uri(reverse("community:x_home", args=[access.token]))
        text = (
            f"Hello {access.person.full_name.split()[0]}, welcome to Gym Business OS. "
            f"This is your personal link; keep it to yourself: {link}"
        )
        access.whatsapp_url = f"https://wa.me/{access.person.phone.lstrip('+')}?text={quote(text)}"
        access.link = link
        rows.append(access)
    return render(
        request,
        "platformadmin/experts.html",
        {"rows": rows, "professions": Profession.choices, "new": request.GET.get("new")},
    )


@platform_staff_required
def contract_list(request):
    """Running company contracts: early-end requests first, then suspended, then the rest."""
    return render(
        request,
        "platformadmin/contract_list.html",
        {**corporate.contracts_for_platform(), "today": timezone.localdate()},
    )


@platform_staff_required
@require_POST
def contract_action(request, public_id):
    contract = get_object_or_404(Contract, public_id=public_id)
    action, note = request.POST.get("action"), request.POST.get("note", "")
    try:
        if action == "suspend":
            corporate.suspend_contract(user=request.user, contract=contract, reason=note)
        elif action == "resume":
            corporate.resume_contract(user=request.user, contract=contract, note=note)
        elif action in ("end_approve", "end_refuse"):
            corporate.decide_end_request(
                user=request.user, contract=contract, approve=action == "end_approve", note=note
            )
    except InvalidDetails:
        messages.error(request, "Write a reason: the company sees it.")
    else:
        messages.success(request, f"Done: {contract.company.name} at {contract.gym.name}.")
    return redirect("platformadmin:contract_list")


@platform_staff_required
@require_POST
def company_request_close(request, public_id):
    asked = get_object_or_404(CompanyRequest, public_id=public_id)
    try:
        corporate.close_company_request(
            request=asked, outcome=request.POST.get("outcome", ""), actor=request.user.person
        )
    except InvalidDetails:
        messages.error(request, "Write what happened, so the gym knows.")
    else:
        messages.success(request, f"{asked.company_name}: done. {asked.gym.name} can see it.")
    return redirect("platformadmin:company_list")


@platform_staff_required
@require_POST
def company_officer_admin(request, public_id, officer_id):
    company = get_object_or_404(Company, public_id=public_id)
    officer = get_object_or_404(CompanyOfficer, pk=officer_id, company=company)
    try:
        corporate.set_officer_admin(
            officer=officer, admin=request.POST.get("admin") == "yes", actor=request.user.person
        )
    except InvalidDetails:
        messages.error(request, "The company needs at least one administrator.")
    return redirect("platformadmin:company_detail", public_id=company.public_id)


@platform_staff_required
def company_create(request):
    values = {"name": "", "tin": ""}
    error = ""
    if request.method == "POST":
        values = {key: request.POST.get(key, "") for key in values}
        try:
            created = corporate.create_company(actor=request.user.person, **values)
        except InvalidDetails as problem:
            error = COMPANY_MESSAGES.get(problem.field, "Check what you entered.")
        else:
            messages.success(
                request,
                f"{created.company.name} is registered. Its code for gyms is "
                f"{created.company.code}. Add its officer below.",
            )
            return redirect("platformadmin:company_detail", public_id=created.company.public_id)
    return render(request, "platformadmin/company_form.html", {"values": values, "error": error})


@platform_staff_required
def company_detail(request, public_id):
    company = get_object_or_404(Company, public_id=public_id)
    return render(
        request,
        "platformadmin/company_detail.html",
        {"company": company, **corporate.company_overview(company)},
    )


@platform_staff_required
@require_POST
def company_update(request, public_id):
    company = get_object_or_404(Company, public_id=public_id)
    try:
        corporate.update_company(
            company=company,
            name=request.POST.get("name", ""),
            tin=request.POST.get("tin", ""),
            actor=request.user.person,
        )
    except InvalidDetails as problem:
        messages.error(request, COMPANY_MESSAGES.get(problem.field, "Check what you entered."))
    else:
        messages.success(request, "Saved.")
    return redirect("platformadmin:company_detail", public_id=company.public_id)


@platform_staff_required
@require_POST
def company_active(request, public_id):
    company = get_object_or_404(Company, public_id=public_id)
    try:
        corporate.set_company_active(
            company=company,
            active=request.POST.get("active") == "yes",
            reason=request.POST.get("reason", ""),
            actor=request.user.person,
        )
    except InvalidDetails as problem:
        messages.error(request, COMPANY_MESSAGES.get(problem.field, "Check what you entered."))
    else:
        messages.success(request, "Saved.")
    return redirect("platformadmin:company_detail", public_id=company.public_id)


@platform_staff_required
@require_POST
def company_officer_add(request, public_id):
    company = get_object_or_404(Company, public_id=public_id)
    try:
        added = corporate.add_officer(
            company=company,
            full_name=request.POST.get("officer_name", ""),
            phone=request.POST.get("officer_phone", ""),
            email=request.POST.get("officer_email", ""),
            actor=request.user.person,
            admin=request.POST.get("admin") == "yes",
        )
    except InvalidDetails as problem:
        messages.error(
            request,
            OFFICER_PROBLEMS.get(problem.reason)
            or COMPANY_MESSAGES.get(problem.field, "Check what you entered."),
        )
        return redirect("platformadmin:company_detail", public_id=company.public_id)
    return render(
        request,
        "platformadmin/officer_added.html",
        {"company": company, "added": added},
    )


@platform_staff_required
@require_POST
def company_officer_remove(request, public_id, officer_id):
    company = get_object_or_404(Company, public_id=public_id)
    officer = get_object_or_404(CompanyOfficer, pk=officer_id, company=company)
    corporate.remove_officer(officer=officer, actor=request.user.person)
    messages.success(request, f"{officer.person.full_name} is no longer an officer here.")
    return redirect("platformadmin:company_detail", public_id=company.public_id)


def _date(text):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


@platform_staff_required
def sign_in_log(request):
    """Who signed in, who failed, who is locked. For platform administrators only."""
    kind = request.GET.get("kind", "")
    if kind not in SignInEvent.Kind.values:
        kind = ""
    gym = None
    try:
        if request.GET.get("gym"):
            gym = Gym.objects.filter(public_id=request.GET["gym"]).first()
    except ValidationError:
        gym = None
    events = services.sign_in_log(
        user=request.user,
        kind=kind,
        search=request.GET.get("q", ""),
        gym=gym,
        since=_date(request.GET.get("since")),
        until=_date(request.GET.get("until")),
    )
    page = Paginator(events, services.SIGN_IN_ROWS_PER_PAGE).get_page(request.GET.get("page"))
    rows = [{"event": e, "device": services.describe_device(e.device)} for e in page.object_list]
    query = request.GET.copy()
    query.pop("page", None)
    return render(
        request,
        "platformadmin/sign_in_log.html",
        {
            "page": page,
            "rows": rows,
            "today": timezone.localdate(),
            "locked": services.locked_now(user=request.user),
            "kinds": SignInEvent.Kind.choices,
            "gyms": Gym.objects.order_by("name"),
            "chosen": {
                "kind": kind,
                "q": request.GET.get("q", ""),
                "gym": request.GET.get("gym", ""),
                "since": request.GET.get("since", ""),
                "until": request.GET.get("until", ""),
            },
            "query": query.urlencode(),
        },
    )


@platform_staff_required
@require_POST
def sign_in_unlock(request):
    try:
        removed = accounts.unlock_sign_in(
            identifier=request.POST.get("key", ""), by=request.user.person.full_name
        )
    except ValueError:
        messages.error(request, "That cannot be unlocked.")
    else:
        messages.success(request, "Unlocked." if removed else "That name was not locked.")
    return redirect("platformadmin:sign_in_log")


def _gym_from(text):
    try:
        return Gym.objects.filter(public_id=text).first() if text else None
    except ValidationError:
        return None


@platform_staff_required
def account_list(request):
    """Everyone who signs in, narrowed by a search, what they do and where."""
    search = request.GET.get("q", "")
    kind = request.GET.get("kind", "")
    gym = _gym_from(request.GET.get("gym"))
    page = Paginator(
        services.list_accounts(user=request.user, search=search, kind=kind, gym=gym),
        services.ACCOUNTS_PER_PAGE,
    ).get_page(request.GET.get("page"))
    users = list(page.object_list)
    places = services.where_they_work(users)
    rows = [{"account": u, "places": places[u.id]} for u in users]
    query = request.GET.copy()
    query.pop("page", None)
    return render(
        request,
        "platformadmin/account_list.html",
        {
            "page": page,
            "rows": rows,
            "me": request.user,
            "kinds": services.ACCOUNT_KINDS,
            "gyms": Gym.objects.order_by("name"),
            "chosen": {"q": search, "kind": kind, "gym": request.GET.get("gym", "")},
            "query": query.urlencode(),
        },
    )


@platform_staff_required
def account_detail(request, user_id):
    """One person's sign-in details, with the buttons to change them."""
    account = get_object_or_404(User.objects.select_related("person"), pk=user_id)
    recent = services.sign_in_log(user=request.user).filter(user=account)[:8]
    return render(
        request,
        "platformadmin/account_detail.html",
        {
            "account": account,
            "places": services.where_they_work([account])[account.id],
            "recent": [{"event": e, "device": services.describe_device(e.device)} for e in recent],
            "today": timezone.localdate(),
            "me": request.user,
        },
    )


@platform_staff_required
@require_POST
def account_reset_password(request, user_id):
    account = get_object_or_404(User, pk=user_id)
    try:
        password = services.reset_password(by=request.user, account=account)
    except services.PlatformProblem as problem:
        messages.error(request, MESSAGES.get(problem.reason, "This cannot be done."))
        return redirect("platformadmin:account_detail", user_id=account.pk)
    return render(
        request,
        "platformadmin/password_reset.html",
        {"account": account, "password": password},
    )


@platform_staff_required
@require_POST
def account_update(request, user_id):
    account = get_object_or_404(User, pk=user_id)
    try:
        accounts.change_account_details(
            account=account,
            username=request.POST.get("username", ""),
            email=request.POST.get("email", ""),
            by=request.user,
        )
    except accounts.UsernameProblem as problem:
        text = {
            "invalid": "A username uses letters, digits, dots and dashes, and is not only digits.",
            "taken": "That username is already used by someone else.",
        }
        messages.error(request, text.get(problem.reason, "That username cannot be used."))
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, "Saved.")
    return redirect("platformadmin:account_detail", user_id=account.pk)


@platform_staff_required
def report_list(request):
    done = request.GET.get("done") == "1"
    return render(
        request,
        "platformadmin/report_list.html",
        {"rows": moderation.reports_list(request.user, show_resolved=done), "done": done},
    )


@platform_staff_required
def report_detail(request, report_id):
    report = get_object_or_404(moderation.Report, pk=report_id)
    return render(
        request,
        "platformadmin/report_detail.html",
        {"report": moderation.one_report(request.user, report.pk)},
    )


@platform_staff_required
@require_POST
def report_act(request, report_id):
    """One button on a report: dismiss, hide, restore, stop posting, or remove the person."""
    report = get_object_or_404(moderation.Report, pk=report_id)
    actions = {
        "dismiss": moderation.dismiss,
        "hide": moderation.hide_post,
        "restore": moderation.restore_post,
        "stop": moderation.stop_posting,
        "remove": moderation.remove_person,
    }
    action = actions.get(request.POST.get("action", ""))
    if action is None:
        raise PermissionDenied("Unknown action.")
    try:
        action(request.user, report)
    except InvalidDetails:
        messages.error(request, "That action does not apply to this report.")
        return redirect("platformadmin:report_detail", report_id=report.pk)
    messages.success(request, "Done.")
    return redirect("platformadmin:report_list")


@platform_staff_required
def alert_emails(request):
    """Who is emailed when a community report arrives. Added and removed here, never in code."""
    error = ""
    if request.method == "POST":
        try:
            if request.POST.get("remove"):
                moderation.remove_alert_address(request.user, int(request.POST["remove"]))
            else:
                moderation.add_alert_address(request.user, request.POST.get("email", ""))
        except (InvalidDetails, ValueError) as problem:
            error = {
                ("email", "invalid"): "That does not look like an email address.",
                ("email", "already_there"): "That address is already on the list.",
                ("email", "too_many"): f"At most {moderation.ALERT_ADDRESSES_MAX} addresses.",
            }.get(
                (getattr(problem, "field", ""), getattr(problem, "reason", "")),
                "That did not work.",
            )
        else:
            messages.success(request, "Saved.")
            return redirect("platformadmin:alert_emails")
    return render(
        request,
        "platformadmin/alert_emails.html",
        {
            "addresses": moderation.alert_addresses(request.user),
            "email_ready": moderation.email_is_set_up(),
            "error": error,
        },
    )


@platform_staff_required
def nightly(request):
    """The last runs of the nightly job, so a missed or failed night is easy to see."""
    return render(
        request,
        "platformadmin/nightly.html",
        {
            "runs": jobs.recent_runs(),
            "steps": [label for label, _ in jobs.STEPS],
            "restore_tests": jobs.restore_tests(),
            "backup_runs": backups.runs("backup"),
            "copy_runs": backups.runs("copy"),
        },
    )


@platform_staff_required
def expert_list(request):
    return render(
        request, "platformadmin/expert_list.html", {"rows": experts.waiting(request.user)}
    )


@platform_staff_required
def expert_detail(request, credential_id):
    credential = get_object_or_404(experts.ExpertCredential, pk=credential_id)
    return render(
        request,
        "platformadmin/expert_detail.html",
        {"credential": experts.one(request.user, credential.pk)},
    )


@platform_staff_required
def expert_proof(request, credential_id):
    """The picture of the proof, for the person checking it. It is gone once decided."""
    credential = get_object_or_404(experts.ExpertCredential, pk=credential_id)
    picture = experts.one(request.user, credential.pk).proof
    if not picture:
        raise Http404("No picture is kept.")
    response = HttpResponse(bytes(picture), content_type="image/jpeg")
    response["Cache-Control"] = "no-store"
    return response


@platform_staff_required
@require_POST
def expert_act(request, credential_id):
    credential = get_object_or_404(experts.ExpertCredential, pk=credential_id)
    actions = {
        "approve": lambda: experts.approve(request.user, credential),
        "refuse": lambda: experts.refuse(request.user, credential, request.POST.get("reason", "")),
        "revoke": lambda: experts.revoke(request.user, credential, request.POST.get("reason", "")),
    }
    action = actions.get(request.POST.get("action", ""))
    if action is None:
        raise PermissionDenied("Unknown action.")
    try:
        action()
    except InvalidDetails:
        messages.error(request, "That does not apply to this request any more.")
        return redirect("platformadmin:expert_detail", credential_id=credential.pk)
    messages.success(request, "Done.")
    return redirect("platformadmin:expert_list")
