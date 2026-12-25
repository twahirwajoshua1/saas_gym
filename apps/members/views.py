"""
Screens for members and packages.

Each screen collects input, calls a function in services.py and shows the
result. The words shown to people are chosen here; services only say what went
wrong (for example InvalidDetails("phone", "invalid")).
"""

from dataclasses import replace
from datetime import timedelta

import segno
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST

from apps.core import tenant_db
from apps.core.amounts import parse_rwf
from apps.gyms.models import Gym
from apps.gyms.permissions import FRONT_DESK_ROLES, MANAGER_ROLES, OWNER_ONLY
from apps.gyms.session import desk_branch
from apps.gyms.tenancy import gym_required
from apps.members import portal as member_portal
from apps.members import services
from apps.members.forms import (
    ExtendForm,
    FreezeForm,
    JoinForm,
    MemberForm,
    PackageForm,
    PhoneChangeForm,
    PriceChangeForm,
    PromotionForm,
    ServiceForm,
    UndoTicketForm,
)
from apps.members.models import (
    Member,
    Membership,
    MembershipFreeze,
    Package,
    PackageKind,
    Service,
    SignUp,
    SignUpPay,
    TicketUse,
)
from apps.modules import services as module_services
from apps.modules.catalog import TRAINING_CLASSES

PAGE_SIZE = 25


def _error_message(error: services.InvalidDetails) -> str:
    known = {
        ("name", "required"): _("Enter a name."),
        ("name", "duplicate"): _("Another package already has this name."),
        ("price_rwf", "out_of_range"): _("Enter a price above zero."),
        ("duration_count", "out_of_range"): _("Enter how long it lasts, from 1 to 999."),
        ("duration_unit", "invalid"): _("Choose how long it lasts."),
        ("services", "required"): _("Tick at least one service."),
        ("services", "unknown"): _("Tick services this gym sells."),
        ("services", "archived"): _("One of these services is no longer sold."),
        ("visit_count", "out_of_range"): _("Enter how many visits, from 1 to 999."),
        ("kind", "invalid"): _("Choose how the package works."),
        ("full_name", "required"): _("Enter the member's name."),
        ("phone", "invalid"): _("Enter a valid phone number, for example 0788 123 456."),
        ("phone", "duplicate"): _("Someone else is already registered with this number."),
        ("branch", "required"): _("Choose a branch."),
        ("branch", "invalid"): _("Choose one of this gym's branches."),
        ("date_of_birth", "in_future"): _("The date of birth cannot be in the future."),
        ("membership", "not_current"): _("Only a current or coming membership can be changed."),
        ("days", "out_of_range"): _("Enter a number of days in the allowed range."),
        ("days", "runs_into_next"): _(
            "This would run into the member's next membership. Change that one instead."
        ),
        ("reason", "required"): _("Give a reason."),
        ("start", "out_of_range"): _(
            "The freeze must start today or later, within the membership."
        ),
        ("start", "after_end"): _("The freeze must start before the membership ends."),
        ("start", "overlaps"): _("There is already a freeze on some of these days."),
        ("freeze", "already_over"): _("This freeze has already ended."),
        ("emergency_contact_phone", "invalid"): _(
            "Enter a valid phone number, or leave this empty."
        ),
        ("value", "out_of_range"): _(
            "Enter a percentage from 1 to 90, or an amount of francs above zero."
        ),
        ("ends_on", "before_start"): _(
            "The last day cannot be before the first day or in the past."
        ),
        ("starts_on", "invalid"): _("Choose the first day."),
        ("packages", "required"): _("Tick at least one package, or choose all of them."),
        ("new_price_rwf", "out_of_range"): _("Enter a price above zero."),
        ("new_price_rwf", "same"): _("That is already the price."),
        ("effective_on", "not_in_the_future"): _(
            "Choose a day after today. To change a price now, use the price boxes."
        ),
    }
    return known.get((error.field, error.reason), _("Check this value."))


def _show_error(form, error: services.InvalidDetails) -> None:
    field = error.field if error.field in form.fields else None
    form.add_error(field, _error_message(error))


# --- Members ----------------------------------------------------------------


def _member_details(form) -> services.MemberDetails:
    data = form.cleaned_data
    return services.MemberDetails(
        full_name=data["full_name"],
        branch=data.get("branch"),
        gender=data["gender"],
        date_of_birth=data["date_of_birth"],
        parent_consent=data.get("parent_consent", False),
        emergency_contact_name=data["emergency_contact_name"],
        emergency_contact_phone=data["emergency_contact_phone"],
        notes=data["notes"],
        joined_because=data.get("joined_because", ""),
        invited_by=data.get("invited_by"),
        joined_note=data.get("joined_note", ""),
    )


@gym_required(*FRONT_DESK_ROLES)
def member_register(request):
    form = MemberForm(request.POST or None, gym=request.gym, at_branch=desk_branch(request))
    existing_member = None
    if request.method == "POST" and form.is_valid():
        try:
            member = services.register_member(
                by=request.assignment,
                phone=form.cleaned_data["phone"],
                details=_member_details(form),
            )
        except services.AlreadyMember as error:
            existing_member = error.member
            form.add_error("phone", _("This phone number already belongs to a member."))
        except services.InvalidDetails as error:
            _show_error(form, error)
        else:
            messages.success(request, _("%(name)s was registered.") % {"name": member.full_name})
            return redirect(reverse("members:member_detail", args=[member.public_id]) + "?new=1")

    return render(
        request, "members/member_form.html", {"form": form, "existing_member": existing_member}
    )


def _get_member(request, public_id) -> Member:
    members = Member.objects.for_gym(request.gym).select_related("person", "branch")
    return get_object_or_404(members, public_id=public_id)


@gym_required(*FRONT_DESK_ROLES)
def member_detail(request, public_id):
    member = _get_member(request, public_id)
    current = services.current_membership(member)
    return render(
        request,
        "members/member_detail.html",
        {
            "member": member,
            "memberships": services.memberships_for(member),
            "current_membership": current,
            "current_freeze": services.freeze_on(current, timezone.localdate())
            if current
            else None,
            "ticketbooks": services.ticketbooks_for(member),
            "ticket_uses_today": services.ticket_uses_on(member),
        },
    )


@gym_required(*FRONT_DESK_ROLES)
def member_edit(request, public_id):
    member = _get_member(request, public_id)
    initial = {
        "full_name": member.full_name,
        "branch": member.branch.public_id,
        "gender": member.gender,
        "date_of_birth": member.date_of_birth,
        "parent_consent": member.parent_consent,
        "emergency_contact_name": member.emergency_contact_name,
        "emergency_contact_phone": member.emergency_contact_phone,
        "notes": member.notes,
    }
    form = MemberForm(request.POST or None, gym=request.gym, editing=True, initial=initial)
    if request.method == "POST" and form.is_valid():
        details = _member_details(form)
        if form.single_branch:
            details = replace(details, branch=member.branch)
        try:
            services.update_member(by=request.assignment, member=member, details=details)
        except services.InvalidDetails as error:
            _show_error(form, error)
        else:
            messages.success(request, _("Changes saved."))
            return redirect("members:member_detail", public_id=member.public_id)

    return render(
        request,
        "members/member_form.html",
        {
            "form": form,
            "member": member,
            "cancellable": services.cancellable_memberships(member),
        },
    )


@gym_required(*FRONT_DESK_ROLES)
def member_phone_change(request, public_id):
    member = _get_member(request, public_id)
    form = PhoneChangeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.change_member_phone(
                by=request.assignment, member=member, new_phone=form.cleaned_data["phone"]
            )
        except services.InvalidDetails as error:
            _show_error(form, error)
        else:
            messages.success(request, _("Phone number changed."))
            return redirect("members:member_detail", public_id=member.public_id)

    return render(request, "members/member_phone_form.html", {"form": form, "member": member})


@gym_required(*FRONT_DESK_ROLES)
def ticket_use_undo(request, public_id):
    """Put back a prepaid visit that was ticked by mistake."""
    uses = TicketUse.objects.for_gym(request.gym).select_related("ticketbook__member")
    use = get_object_or_404(uses, public_id=public_id)
    member = use.ticketbook.member
    if use.cancelled_at is not None:
        return redirect("members:member_detail", public_id=member.public_id)

    form = UndoTicketForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.cancel_ticket_use(
                by=request.assignment, use=use, reason=form.cleaned_data["reason"]
            )
        except services.InvalidDetails as error:
            _show_error(form, error)
        else:
            messages.success(
                request,
                _("The %(service)s visit was put back.") % {"service": use.service_name},
            )
            return redirect("members:member_detail", public_id=member.public_id)

    return render(
        request, "members/ticket_undo_form.html", {"form": form, "use": use, "member": member}
    )


# --- Packages ---------------------------------------------------------------


def _discounts_page(request, promotion_form=None, change_form=None):
    packages = services.packages_on_sale(request.gym).order_by("name")
    today = timezone.localdate()
    offers = list(services.promotions_for_owner(request.gym))
    return render(
        request,
        "members/discounts.html",
        {
            "promotion_form": promotion_form
            or PromotionForm(
                initial={"starts_on": today, "ends_on": today + timedelta(days=30)},
                packages=packages,
            ),
            "change_form": change_form or PriceChangeForm(packages=packages),
            "running": [o for o in offers if o.runs_on(today)],
            "coming": [o for o in offers if o.stopped_at is None and o.starts_on > today],
            "past": [o for o in offers if o.stopped_at is not None or o.ends_on < today][:10],
            "scheduled": services.scheduled_price_changes(request.gym),
            "nav_section": "packages",
        },
    )


@gym_required(*OWNER_ONLY)
def discounts(request):
    """Offers with dates, and price changes on a date. Owner only."""
    return _discounts_page(request)


@gym_required(*OWNER_ONLY)
@require_POST
def promotion_create(request):
    packages = services.packages_on_sale(request.gym).order_by("name")
    form = PromotionForm(request.POST, packages=packages)
    if form.is_valid():
        data = form.cleaned_data
        try:
            value = parse_rwf(data["value"])
            services.create_promotion(
                by=request.assignment,
                name=data["name"],
                kind=data["kind"],
                value=value if value is not None else 0,
                starts_on=data["starts_on"],
                ends_on=data["ends_on"],
                packages=data["packages"],
                all_packages=data["scope"] == "all",
                new_joiners_only=data["who"] == "new",
            )
        except services.InvalidDetails as error:
            _show_error(form, error)
        else:
            messages.success(request, _("The offer is set."))
            return redirect("members:discounts")
    return _discounts_page(request, promotion_form=form)


@gym_required(*OWNER_ONLY)
@require_POST
def promotion_stop(request, public_id):
    promotion = get_object_or_404(services.promotions_for_owner(request.gym), public_id=public_id)
    services.stop_promotion(by=request.assignment, promotion=promotion)
    messages.success(request, _("The offer has been stopped."))
    return redirect("members:discounts")


@gym_required(*OWNER_ONLY)
@require_POST
def price_change_add(request):
    packages = services.packages_on_sale(request.gym).order_by("name")
    form = PriceChangeForm(request.POST, packages=packages)
    if form.is_valid():
        data = form.cleaned_data
        try:
            services.schedule_price_change(
                by=request.assignment,
                package=data["package"],
                new_price_rwf=parse_rwf(data["new_price"]) or 0,
                effective_on=data["effective_on"],
            )
        except services.InvalidDetails as error:
            _show_error(form, error)
        else:
            messages.success(request, _("The price change is planned."))
            return redirect("members:discounts")
    return _discounts_page(request, change_form=form)


@gym_required(*OWNER_ONLY)
@require_POST
def price_change_cancel(request, change_id):
    change = get_object_or_404(services.scheduled_price_changes(request.gym), pk=change_id)
    services.cancel_price_change(by=request.assignment, change=change)
    messages.success(request, _("The price change was called off."))
    return redirect("members:discounts")


@gym_required(*FRONT_DESK_ROLES)
def package_list(request):
    packages = Package.objects.for_gym(request.gym)
    all_services = services.services_for(request.gym, active_only=False).select_related(
        "massage_type"
    )
    grid = services.price_grid(request.gym)
    massages = {s.pk for s in all_services if _is_massage(s)}
    facilities = [s for s in all_services if s.pk not in massages]
    from_grid = {cell.package.pk for row in grid for cell in row.cells if cell.package} | {
        bundle.pk for row in grid for bundle in row.bundles
    }
    return render(
        request,
        "members/package_list.html",
        {
            "grid": grid,
            # Massages are priced on the Massage types page, per visit only.
            "price_rows": [row for row in grid if row.service.pk not in massages],
            "lengths": [label for _key, _count, _unit, label in services.GRID_LENGTHS],
            "grid_keys": [(key, label) for key, _count, _unit, label in services.GRID_LENGTHS],
            "bundle_rows": [row for row in grid if row.bundles],
            # The grid already shows these, so the list below it holds only
            # what the grid cannot express: bundles across several services.
            "active_packages": [p for p in packages if p.is_active and p.pk not in from_grid],
            "archived_packages": [p for p in packages if not p.is_active],
            "all_services": sorted(facilities, key=lambda s: s.name.lower()),
            "active_services": [s for s in facilities if s.is_active],
            "bundle_count": sum(len(row.bundles) for row in grid),
            "suggested_names": [
                name
                for name in services.COMMON_FACILITIES
                if name.lower() not in {s.name.lower() for s in all_services}
            ],
        },
    )


def _is_massage(service) -> bool:
    try:
        return service.massage_type is not None
    except Service.massage_type.RelatedObjectDoesNotExist:
        return False


def _read_grid(posted, grid):
    """
    What the owner typed into each box. An empty box means "stop selling".

    Returns the prices, the door prices, and the boxes that hold something
    other than a whole number. If any box is wrong nothing is saved, because a
    price is used later by tickets, bills and receipts.
    """
    prices: dict[tuple[int, str], int | None] = {}
    door: dict[int, int] = {}
    wrong: list[str] = []
    for row in grid:
        typed = (posted.get(f"door-{row.service.public_id}") or "").strip()
        if typed:
            amount = parse_rwf(typed)
            if amount is None or amount <= 0:
                wrong.append(f"{row.name} · {_('At the door')}")
            else:
                door[row.service.pk] = amount
        for cell in row.cells:
            typed = (posted.get(cell.field_name) or "").strip()
            if not typed:
                prices[(row.service.pk, cell.key)] = None
                continue
            amount = parse_rwf(typed)
            if amount is None or amount <= 0:
                wrong.append(f"{row.name} · {cell.label}")
            else:
                prices[(row.service.pk, cell.key)] = amount
    return prices, door, wrong


@gym_required(*OWNER_ONLY)
@require_POST
def price_grid_save(request):
    """Save every box in one go, so setting a season of prices is one visit."""
    grid = [
        row
        for row in services.price_grid(request.gym)
        if not Service.objects.filter(pk=row.service.pk, massage_type__isnull=False).exists()
    ]
    prices, door, wrong = _read_grid(request.POST, grid)
    if wrong:
        messages.error(
            request,
            _("Nothing was saved. Use whole numbers only, for example 30000, in: %(boxes)s.")
            % {"boxes": ", ".join(wrong)},
        )
        return redirect("members:package_list")
    try:
        changed = services.save_price_grid(by=request.assignment, prices=prices)
        for row in grid:
            amount = door.get(row.service.pk)
            if amount and amount != row.service.price_rwf:
                services.update_service(
                    by=request.assignment,
                    service=row.service,
                    name=row.service.name,
                    price_rwf=amount,
                )
                changed += 1
    except services.InvalidDetails as error:
        messages.error(request, _("Check the prices: %(field)s.") % {"field": error.field})
    else:
        if changed:
            messages.success(
                request,
                ngettext("%(n)s price saved.", "%(n)s prices saved.", changed) % {"n": changed},
            )
        else:
            messages.info(request, _("Nothing changed."))
    return redirect("members:package_list")


@gym_required(*OWNER_ONLY)
@require_POST
def ticket_bundle_add(request, public_id):
    """Add one ticket bundle to one service: so many visits, at one price."""
    service = get_object_or_404(
        Service.objects.for_gym(request.gym), public_id=public_id, is_active=True
    )
    visits = parse_rwf(request.POST.get("visits"))
    price = parse_rwf(request.POST.get("price_rwf"))
    problems = []
    if not visits or visits > 999:
        problems.append(_("how many tickets (a whole number from 1 to 999)"))
    if not price:
        problems.append(_("the price (a whole number of francs, for example 20000)"))
    if problems:
        messages.error(
            request,
            _("%(name)s tickets were not added. Check %(what)s.")
            % {"name": service.name, "what": _(" and ").join(problems)},
        )
        return redirect("members:package_list")
    services.add_ticket_bundle(
        by=request.assignment, service=service, visits=visits, price_rwf=price
    )
    messages.success(request, _("Added."))
    return redirect("members:package_list")


@gym_required(*OWNER_ONLY)
@require_POST
def facilities_save(request):
    """The owner ticks what the gym actually has."""
    ticked = set(request.POST.getlist("offered"))
    offered = {
        service.pk
        for service in Service.objects.for_gym(request.gym)
        if str(service.public_id) in ticked
    }
    changed = services.set_facilities(by=request.assignment, offered=offered)
    messages.success(
        request,
        ngettext("%(n)s facility changed.", "%(n)s facilities changed.", changed) % {"n": changed}
        if changed
        else _("Nothing changed."),
    )
    return redirect("members:package_list")


@gym_required(*OWNER_ONLY)
@require_POST
def facility_add(request):
    """
    Add something the gym has that is not on the list yet, with its prices:
    the day pass (required) and, if it sells them, monthly, quarterly, annual.
    A wrong number saves nothing, and the message says which box.
    """
    name = request.POST.get("name", "")
    price = parse_rwf(request.POST.get("price_rwf"))
    if not price:
        messages.error(
            request, _("Give the price of a day pass as a whole number, for example 5000.")
        )
        return redirect("members:package_list")
    lengths: dict[str, int | None] = {}
    for key, _count, _unit, label in services.GRID_LENGTHS:
        typed = (request.POST.get(f"price_{key}") or "").strip()
        if not typed:
            lengths[key] = None
            continue
        amount = parse_rwf(typed)
        if not amount:
            messages.error(
                request,
                _("%(box)s: write the price in whole francs, for example 30000.") % {"box": label},
            )
            return redirect("members:package_list")
        lengths[key] = amount
    try:
        service = services.add_facility(
            by=request.assignment, name=name, price_rwf=price, prices=lengths
        )
    except services.InvalidDetails as error:
        messages.error(
            request,
            _("A facility with that name already exists.")
            if error.reason == "duplicate"
            else _("Give the facility a name."),
        )
    else:
        messages.success(request, _("%(name)s was added.") % {"name": service.name})
    return redirect("members:package_list")


@gym_required(*OWNER_ONLY)
def package_create(request):
    form = PackageForm(request.POST or None, gym=request.gym)
    if request.method == "POST" and form.is_valid():
        try:
            package = services.create_package(by=request.assignment, **form.cleaned_data)
        except services.InvalidDetails as error:
            _show_error(form, error)
        else:
            messages.success(request, _("%(name)s was added.") % {"name": package.name})
            return redirect("members:package_list")
    return render(request, "members/package_form.html", {"form": form})


def _get_package(request, public_id) -> Package:
    return get_object_or_404(Package.objects.for_gym(request.gym), public_id=public_id)


@gym_required(*OWNER_ONLY)
def package_edit(request, public_id):
    package = _get_package(request, public_id)
    initial = {
        "name": package.name,
        "price_rwf": package.price_rwf,
        "kind": package.kind,
        "services": package.included_services.all(),
        "visit_count": package.visit_count,
        "duration_count": package.duration_count,
        "duration_unit": package.duration_unit,
        "valid_for": "visits"
        if package.kind == PackageKind.COUNT
        else f"{package.duration_count}-{package.duration_unit}",
        "runs_out": f"{package.duration_count}-{package.duration_unit}"
        if package.kind == PackageKind.COUNT and package.duration_count
        else "",
    }
    form = PackageForm(request.POST or None, initial=initial, gym=request.gym)
    if request.method == "POST" and form.is_valid():
        try:
            services.update_package(by=request.assignment, package=package, **form.cleaned_data)
        except services.InvalidDetails as error:
            _show_error(form, error)
        else:
            messages.success(request, _("Changes saved."))
            return redirect("members:package_list")
    return render(request, "members/package_form.html", {"form": form, "package": package})


@gym_required(*OWNER_ONLY)
@require_POST
def package_set_active(request, public_id):
    package = _get_package(request, public_id)
    active = request.POST.get("active") == "yes"
    services.set_package_active(by=request.assignment, package=package, active=active)
    if active:
        messages.success(request, _("%(name)s can be sold again.") % {"name": package.name})
    else:
        messages.success(request, _("%(name)s was archived.") % {"name": package.name})
    return redirect("members:package_list")


# --- Services (single sessions) ------------------------------------------------


@gym_required(*OWNER_ONLY)
def service_create(request):
    form = ServiceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            service = services.create_service(by=request.assignment, **form.cleaned_data)
        except services.InvalidDetails as error:
            _show_error(form, error)
        else:
            messages.success(request, _("%(name)s was added.") % {"name": service.name})
            return redirect("members:package_list")
    return render(request, "members/service_form.html", {"form": form})


def _get_service(request, public_id) -> Service:
    return get_object_or_404(Service.objects.for_gym(request.gym), public_id=public_id)


@gym_required(*OWNER_ONLY)
def service_edit(request, public_id):
    service = _get_service(request, public_id)
    initial = {"name": service.name, "price_rwf": service.price_rwf}
    form = ServiceForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            services.update_service(by=request.assignment, service=service, **form.cleaned_data)
        except services.InvalidDetails as error:
            _show_error(form, error)
        else:
            messages.success(request, _("Changes saved."))
            return redirect("members:package_list")
    return render(request, "members/service_form.html", {"form": form, "service": service})


@gym_required(*OWNER_ONLY)
@require_POST
def service_set_active(request, public_id):
    service = _get_service(request, public_id)
    active = request.POST.get("active") == "yes"
    services.set_service_active(by=request.assignment, service=service, active=active)
    if active:
        messages.success(request, _("%(name)s can be sold again.") % {"name": service.name})
    else:
        messages.success(request, _("%(name)s was archived.") % {"name": service.name})
    return redirect("members:package_list")


# --- Freezing and extending ---------------------------------------------------


def _get_membership(request, public_id) -> Membership:
    memberships = Membership.objects.for_gym(request.gym).select_related("member")
    return get_object_or_404(memberships, public_id=public_id)


@gym_required(*MANAGER_ROLES)
def membership_adjust(request, public_id):
    """Extend or freeze one membership, and see its freezes."""
    membership = _get_membership(request, public_id)
    extend_form = ExtendForm(request.POST if request.POST.get("action") == "extend" else None)
    freeze_form = FreezeForm(request.POST if request.POST.get("action") == "freeze" else None)

    if request.method == "POST":
        form = extend_form if request.POST.get("action") == "extend" else freeze_form
        if form.is_valid():
            data = form.cleaned_data
            try:
                if form is extend_form:
                    services.extend_membership(
                        by=request.assignment,
                        membership=membership,
                        days=data["days"],
                        reason=data["reason"],
                    )
                else:
                    services.freeze_membership(
                        by=request.assignment,
                        membership=membership,
                        start=data["start"],
                        days=data["days"],
                        reason=data["reason"],
                    )
            except services.InvalidDetails as error:
                _show_error(form, error)
            else:
                messages.success(
                    request,
                    _("Saved. The membership now ends on %(day)s.")
                    % {"day": membership.end_date.strftime("%d %b %Y")},
                )
                return redirect("members:member_detail", public_id=membership.member.public_id)

    return render(
        request,
        "members/membership_adjust.html",
        {
            "membership": membership,
            "member": membership.member,
            "extend_form": extend_form,
            "freeze_form": freeze_form,
            "freezes": services.freezes_for(membership),
            "today": timezone.localdate(),
        },
    )


@gym_required(*MANAGER_ROLES)
@require_POST
def freeze_end(request, public_id):
    freezes = MembershipFreeze.objects.for_gym(request.gym).select_related("membership__member")
    freeze = get_object_or_404(freezes, public_id=public_id)
    try:
        services.end_freeze(by=request.assignment, freeze=freeze)
    except services.InvalidDetails as error:
        messages.error(request, _error_message(error))
    else:
        messages.success(request, _("The freeze was ended. The member can come in."))
    return redirect("members:member_detail", public_id=freeze.membership.member.public_id)


# --- Signing up on your own phone -------------------------------------------


# Members who come four times in their first month are far more likely to stay
# (decision 0041), so the welcome screen sets that as the first goal.
FIRST_MONTH_VISITS = 4


def _gym_for_join(public_id):
    """
    The gym behind a sign-up link. Nobody is signed in, so the database is
    told which gym this page is for before anything is read or written.
    """
    gym = get_object_or_404(Gym, public_id=public_id, is_active=True)
    tenant_db.set_current_gym(gym.pk)
    return gym


def _pay_methods(rules):
    """The ways to pay this gym offers on its sign-up page."""
    methods = []
    if rules.momo_dial or rules.momo_code:
        methods.append((SignUpPay.MOMO, _("MTN MoMo")))
    if rules.airtel_dial:
        methods.append((SignUpPay.AIRTEL, _("Airtel Money")))
    methods.append((SignUpPay.DESK, _("At reception")))
    return methods


# The cookie the member app sets on a member's own phone (see memberapp.views.COOKIE).
MEMBER_COOKIE = "gymos_member"


def join(request, public_id):
    """
    The gym's own page, reached by the QR poster. No sign-in.

    It opens on what the gym offers, with prices in two tables, so nobody has
    to fill in a form to see a price. Tapping a price (or "Become a member")
    opens two short steps: your choice, then you and how you will pay.
    """
    gym = _gym_for_join(public_id)
    rules = member_portal.settings_for(gym)
    packages = services.packages_on_sale(gym)
    methods = _pay_methods(rules)
    # A member who opens this page on their own phone is welcomed by name and
    # does not type their details again. Only their own phone is recognised.
    known = None
    if request.GET.get("not_me"):
        response = redirect("members:join", public_id=public_id)
        response.delete_cookie(MEMBER_COOKIE)
        return response
    known = services.known_visitor(gym, request.COOKIES.get(MEMBER_COOKIE, ""))
    posted = request.POST or None
    if known is not None and posted is not None:
        posted = posted.copy()
        posted["full_name"] = known.full_name
        posted["phone"] = known.person.phone
        if known.date_of_birth:
            # Already on file: they are not asked again.
            posted["dob_day"] = known.date_of_birth.day
            posted["dob_month"] = known.date_of_birth.month
            posted["dob_year"] = known.date_of_birth.year
            posted["parent_consent"] = "on" if known.parent_consent else ""
        if not posted.get("service"):
            # Joining or renewing a package is done in their own app, not here.
            return redirect("memberapp:card_renew", token=known.card_token)
    form = JoinForm(
        posted,
        packages=packages,
        day_services=services.day_pass_services(gym),
        pay_methods=methods,
    )
    already = None
    invite = member_portal.member_for_code(gym, request.POST.get("ref") or request.GET.get("ref"))

    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            signup = services.create_signup(
                gym,
                full_name=data["full_name"],
                phone=data["phone"],
                package=data["package"],
                service=data["service"],
                decide_later=data["later"],
                gender=data["gender"],
                date_of_birth=data["date_of_birth"],
                parent_consent=data["parent_consent"],
                emergency_contact_name=data["emergency_contact_name"],
                emergency_contact_phone=data["emergency_contact_phone"],
                pay_method=data["pay_method"],
                invited_by=member_portal.member_for_code(gym, request.POST.get("ref", "")),
            )
        except services.AlreadyMember as problem:
            already = problem.member
        except services.AlreadySignedUp as problem:
            return redirect(
                "members:joined", gym_id=gym.public_id, public_id=problem.signup.public_id
            )
        except services.InvalidDetails as error:
            _show_error(form, error)
        else:
            return redirect("members:joined", gym_id=gym.public_id, public_id=signup.public_id)

    offer = services.join_page(gym)
    return render(
        request,
        "members/join.html",
        {
            "gym": gym,
            "rules": rules,
            "form": form,
            "offer": offer,
            "menu": services.join_menu(offer),
            "perks": _member_perks(gym, rules),
            "brand": member_portal.brand_for(gym),
            "already": already,
            "invite": invite,
            # Coming back with mistakes opens the steps again, at the first one wrong.
            "open_steps": request.method == "POST",
            "picked": request.GET.get("pick", ""),
            "picked_service": request.GET.get("pick_service", ""),
            "day_services": services.day_pass_services(gym),
            "known": known,
            "birth_known": bool(known and known.date_of_birth),
            "greeting": services.greeting_for(known) if known else None,
        },
    )


def _member_perks(gym, rules) -> list[dict]:
    """
    What members of this gym really get, for the joining page. Only things the
    app does today and the gym has switched on: nothing is promised that is
    not there.
    """
    perks = [
        {
            "icon": "card",
            "title": _("Your card on your phone"),
            "text": _("Show it at the entrance. No paper, nothing to lose."),
        },
        {
            "icon": "flame",
            "title": _("Your weekly streak"),
            "text": ngettext(
                "Come once a week and watch it grow.",
                "Come %(n)s times a week and watch it grow.",
                rules.streak_visits_per_week,
            )
            % {"n": rules.streak_visits_per_week},
        },
    ]
    if module_services.is_enabled(gym, TRAINING_CLASSES):
        perks.append(
            {
                "icon": "calendar",
                "title": _("Book classes"),
                "text": _("See the timetable and keep your place from your phone."),
            }
        )
    if rules.referral_percent:
        perks.append(
            {
                "icon": "gift",
                "title": _("Bring a friend"),
                "text": _("%(p)s%% off a month for you when a friend you invite joins.")
                % {"p": rules.referral_percent},
            }
        )
    if rules.streak_reward_percent:
        perks.append(
            {
                "icon": "star",
                "title": _("Rewards for showing up"),
                "text": _("%(p)s%% off a month after %(w)s weeks in a row.")
                % {"p": rules.streak_reward_percent, "w": rules.streak_reward_weeks},
            }
        )
    return perks


def joined(request, gym_id, public_id):
    """
    What happens next. Paying by mobile money: the gym's code with the amount
    filled in, to copy (or dial on Android), then "I have paid". Paying at
    reception: give your name there. Nothing here records a payment.

    The link carries the gym as well as the sign-up, because nobody is signed
    in: the database has to be told which gym this page is for before the
    sign-up can be read at all.
    """
    gym = _gym_for_join(gym_id)
    signup = get_object_or_404(SignUp.objects.for_gym(gym), public_id=public_id)
    if request.method == "POST" and request.POST.get("paid") == "yes":
        try:
            services.says_paid(signup)
        except services.InvalidDetails:
            pass
        return redirect("members:joined", gym_id=gym.public_id, public_id=signup.public_id)
    rules = member_portal.settings_for(gym)
    dial = {SignUpPay.MOMO: rules.momo_dial, SignUpPay.AIRTEL: rules.airtel_dial}.get(
        signup.pay_method, ""
    )
    return render(
        request,
        "members/joined.html",
        {
            "gym": gym,
            "signup": signup,
            "rules": rules,
            "code": member_portal.pay_code(dial, signup.price_rwf),
            "brand": member_portal.brand_for(gym),
            # The habit that keeps people: 4 visits in the first month.
            "first_month_visits": FIRST_MONTH_VISITS,
        },
    )


def join_logo(request, public_id):
    """The gym's logo, for its joining page and members' cards. Public, like the page."""
    gym = _gym_for_join(public_id)
    data = member_portal.logo_of(gym)
    if data is None:
        raise Http404
    response = HttpResponse(data, content_type="image/png")
    response["Cache-Control"] = "public, max-age=3600"
    return response


def join_photo(request, public_id, photo_id):
    """One of the gym's own photos, for its joining page. Public, like the page."""
    gym = _gym_for_join(public_id)
    data = member_portal.gym_photo_bytes(gym, photo_id)
    if data is None:
        raise Http404
    response = HttpResponse(data, content_type="image/jpeg")
    response["Cache-Control"] = "public, max-age=3600"
    return response


def join_terms(request, public_id):
    """The terms and privacy notice a person agrees to when joining."""
    gym = _gym_for_join(public_id)
    return render(
        request,
        "members/join_terms.html",
        {"gym": gym, "terms": member_portal.terms_for(gym)},
    )


@gym_required(*MANAGER_ROLES)
def join_link(request):
    """
    The link people open on their own phone to join this gym.

    It goes on a poster at the door, usually as a QR code. The link carries
    the gym, not a person, so it can be shown to anybody.
    """
    where = request.build_absolute_uri(reverse("members:join", args=[request.gym.public_id]))
    return render(
        request,
        "members/join_link.html",
        {
            "link": where,
            "qr": segno.make(where, error="m").svg_inline(
                scale=5, dark="#0b1220", light="#ffffff", omitsize=True
            ),
            "packages": services.packages_on_sale(request.gym),
        },
    )
