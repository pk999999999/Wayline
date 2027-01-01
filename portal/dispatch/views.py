import uuid
from pathlib import Path

from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LogoutView
from django.core import signing
from django.core.paginator import Paginator
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import Count, Q
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .matching import ACTIVE, MAX_AGE, assign, match, match_waiting
from .models import Availability, Event, Fare, Member, Stop, Trip
from .routing import estimate, metered_fares


class TripForm(forms.Form):
    pickup = forms.CharField(max_length=180, min_length=3)
    destination = forms.CharField(max_length=180, min_length=3)
    key = forms.UUIDField(widget=forms.HiddenInput)

    def clean(self):
        data = super().clean()
        if data.get("pickup", "").casefold() == data.get("destination", "").casefold():
            self.add_error("destination", "Choose a different destination.")
        return data


def scope(user):
    member = get_object_or_404(Member.objects.select_related("workspace"), user=user)
    trips = Trip.objects.filter(workspace_id=member.workspace_id)
    if member.vehicle:
        trips = trips.filter(operator=member)
    elif not member.dispatcher:
        trips = trips.filter(rider=user)
    return member, trips


def board(request, form=None):
    member, trips = scope(request.user)
    counts = trips.aggregate(
        total=Count("id"),
        waiting=Count("id", filter=Q(state="requested")),
        active=Count("id", filter=Q(state__in=ACTIVE)),
    )
    selected = request.GET.get("state", "")
    if selected:
        trips = trips.filter(state=selected)
    page = Paginator(trips.select_related("rider").order_by("-created", "id"), 20).get_page(
        request.GET.get("page")
    )
    drivers = (
        Member.objects.filter(workspace=member.workspace, vehicle__gt="", user__is_active=True)
        .exclude(trip__state__in=ACTIVE)
        .select_related("user")
    )
    fares = Fare.objects.filter(workspace=member.workspace)
    stops = sorted({name for pair in fares.values_list("pickup", "destination") for name in pair})
    return render(
        request,
        "board.html",
        {
            "member": member,
            "counts": counts,
            "page": page,
            "selected": selected,
            "drivers": drivers if member.dispatcher else [],
            "current": trips.filter(state__in=ACTIVE).first() if member.vehicle else None,
            "online": Availability.objects.filter(
                driver=member, updated__gte=timezone.now() - MAX_AGE
            ).exists()
            if member.vehicle
            else False,
            "stops": stops,
            "states": Trip.STATES,
            "form": form or TripForm(initial={"key": uuid.uuid4()}),
        },
    )


@never_cache
@login_required
@require_GET
def index(request):
    return board(request)


@never_cache
@login_required
@require_POST
def create(request):
    member, _ = scope(request.user)
    if member.vehicle:
        return HttpResponse(status=403)
    form = TripForm(request.POST)
    if not form.is_valid():
        return board(request, form)
    data = form.cleaned_data
    route = {"pickup": data["pickup"], "destination": data["destination"]}
    fares = Fare.objects.filter(
        workspace=member.workspace,
        pickup__iexact=data["pickup"],
        destination__iexact=data["destination"],
    ).order_by("rupees")
    selected = request.POST.get("quote")
    binding = [member.pk, str(data["key"]), *route.values()]
    tariffs = []
    if "review" in request.POST or (not selected and not fares):
        journey = estimate(member.workspace, **route)
        tariffs = [] if fares else metered_fares(member.workspace, journey)
    if "review" in request.POST or tariffs:
        choices = [
            (fare, signing.dumps(binding + [fare.category, fare.rupees], salt="fare"))
            for fare in fares or tariffs
        ]
        return render(
            request,
            "review.html",
            {"form": form, "choices": choices, "journey": journey, "metered": bool(tariffs)},
        )
    category, price = "", None
    if selected:
        try:
            quote = signing.loads(selected, salt="fare", max_age=600)
            if quote[:-2] != binding:
                raise signing.BadSignature
            category, price = quote[-2:]
        except signing.BadSignature:
            form.add_error(None, "Fare expired or route changed. Review the trip again.")
            return board(request, form)
    elif fares:
        form.add_error(None, "Choose a fare for this route.")
        return board(request, form)
    defaults = dict(
        route, rider=request.user, workspace=member.workspace, category=category, rupees=price
    )
    pickup = Stop.objects.filter(workspace=member.workspace, name__iexact=data["pickup"]).first()
    with transaction.atomic():
        trip, fresh = Trip.objects.get_or_create(
            request_key=data["key"], defaults={**defaults, "pickup_stop": pickup}
        )
        if any(getattr(trip, field) != value for field, value in defaults.items()):
            return HttpResponse("Request reference conflict. Reload the board.", status=409)
        if fresh:
            Event.objects.create(trip=trip, actor=request.user, state=trip.state)
            if pickup and category:
                match(trip.pk, request.user)
    return redirect("board")


@login_required
@require_POST
def transition(request, trip_id):
    member, trips = scope(request.user)
    target = request.POST.get("state")
    if target != "cancelled" and not (member.dispatcher or member.vehicle):
        return HttpResponse(status=403)
    with transaction.atomic():
        trip = get_object_or_404(trips.select_for_update(), pk=trip_id)
        if (
            target == "cancelled"
            and trip.state in ("requested", "assigned", "arrived")
            and not member.vehicle
        ):
            pass
        elif target == "assigned" and member.dispatcher and trip.state == "requested":
            operator = request.POST.get("operator", "")
            if operator.isdecimal() and len(operator) <= 18:
                driver = get_object_or_404(
                    Member.objects.select_for_update(of=("self",)).select_related("user"),
                    pk=int(operator),
                    workspace_id=member.workspace_id,
                    vehicle__gt="",
                    user__is_active=True,
                )
                if driver.service_class and trip.category and trip.category != driver.service_class:
                    return HttpResponseBadRequest("Choose a driver in the booked service class.")
                assign(trip, driver)
            else:
                trip.driver = request.POST.get("driver", "").strip()
                if settings.LIVE or not 1 <= len(trip.driver) <= 100:
                    return HttpResponseBadRequest("Select a registered driver.")
        elif target == "arrived" and trip.state == "assigned" and member.pk == trip.operator_id:
            pass
        elif target == "underway" and trip.state == "arrived" and member.pk == trip.operator_id:
            if trip.failures >= 5:
                return HttpResponse(
                    "PIN locked. Contact dispatch to cancel and rebook.", status=429
                )
            if request.POST.get("pin") != trip.pin:
                trip.failures += 1
                trip.save(update_fields=["failures"])
                return HttpResponseBadRequest("Incorrect PIN. Return to the trip to retry.")
            trip.pin = ""
        elif target == "completed" and (
            (trip.state == "underway" and member.pk == trip.operator_id)
            or (trip.state == "assigned" and not trip.operator_id and member.dispatcher)
        ):
            pass
        else:
            return HttpResponse(
                "Trip status changed or action unavailable. Refresh your trips.", status=409
            )
        if target in ("completed", "cancelled"):
            trip.pin = ""
            trip.latitude = trip.longitude = trip.located = None
        trip.state = target
        try:
            with transaction.atomic():
                trip.save()
        except IntegrityError:
            return HttpResponse("Driver already on a trip. Choose another driver.", status=409)
        Event.objects.create(trip=trip, actor=request.user, state=target)
    if member.vehicle:
        return redirect("detail", trip_id=trip_id)
    return redirect("board")


@never_cache
@login_required
@require_GET
def detail(request, trip_id):
    member, trips = scope(request.user)
    trip = get_object_or_404(trips, pk=trip_id)
    if trip.located and (timezone.now() - trip.located).total_seconds() > 90:
        trip.located = None
    return render(
        request,
        "detail.html",
        {
            "member": member,
            "trip": trip,
            "active": trip.state in ACTIVE,
            "events": trip.event_set.order_by("created"),
        },
    )


@login_required
@require_POST
def rate(request, trip_id):
    _, trips = scope(request.user)
    value = request.POST.get("rating", "")
    if value not in ("1", "2", "3", "4", "5"):
        return HttpResponseBadRequest("Choose a score from 1 to 5.")
    if not trips.filter(pk=trip_id, rider=request.user, state="completed", rating=None).update(
        rating=int(value)
    ):
        raise Http404
    return redirect("detail", trip_id=trip_id)


@login_required
@require_POST
def locate(request, trip_id):
    member, trips = scope(request.user)
    if not member.vehicle:
        return HttpResponse(status=403)
    location = {"latitude": None, "longitude": None, "located": None}
    if "stop" not in request.POST:
        try:
            lat, lon = float(request.POST["lat"]), float(request.POST["lon"])
        except (KeyError, ValueError):
            return HttpResponseBadRequest()
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return HttpResponseBadRequest()
        location.update(latitude=lat, longitude=lon, located=timezone.now())
    if not trips.filter(pk=trip_id, state__in=ACTIVE).update(**location):
        raise Http404
    return JsonResponse({"saved": True})


class SignOut(LogoutView):
    def post(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            Availability.objects.filter(driver__user=request.user).delete()
        return super().post(request, *args, **kwargs)


@never_cache
@login_required
@require_POST
def availability(request):
    member, trips = scope(request.user)
    if not member.vehicle or not member.service_class or member.dispatcher:
        return HttpResponse(status=403)
    with transaction.atomic():
        driver = Member.objects.select_for_update().get(pk=member.pk)
        active = trips.filter(state__in=ACTIVE).first()
        if active:
            return JsonResponse({"trip": active.pk})
        if "stop" in request.POST:
            Availability.objects.filter(driver=driver).delete()
            return JsonResponse({"online": False})
        if (
            "refresh" in request.POST
            and not Availability.objects.filter(
                driver=driver, updated__gte=timezone.now() - MAX_AGE
            ).exists()
        ):
            return JsonResponse({"online": False})
        try:
            lat, lon = float(request.POST["lat"]), float(request.POST["lon"])
        except (KeyError, ValueError):
            return HttpResponseBadRequest()
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return HttpResponseBadRequest()
        Availability.objects.update_or_create(
            driver=driver, defaults={"latitude": lat, "longitude": lon}
        )
    Availability.objects.filter(updated__lt=timezone.now() - MAX_AGE).delete()
    match_waiting(driver, lat, lon)
    active = trips.filter(state__in=ACTIVE).first()
    return JsonResponse({"online": not active, "trip": active.pk if active else None})


def asset(request, filename):
    if filename not in ("city.png", "trip.js", "style.css"):
        raise Http404
    response = FileResponse(Path(__file__).with_name(filename).open("rb"))
    response["Cache-Control"] = "public, max-age=3600"
    return response


@require_GET
def readiness(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM dispatch_trip LIMIT 1")
    except DatabaseError:
        return HttpResponse("unavailable", status=503, content_type="text/plain")
    if settings.LIVE and not (settings.BASE_DIR / "source.zip").is_file():
        return HttpResponse("source missing", status=503, content_type="text/plain")
    return HttpResponse("ready", content_type="text/plain")


def source(request):
    archive = settings.BASE_DIR / "source.zip"
    if not archive.is_file():
        raise Http404("Release source unavailable")
    return FileResponse(archive.open("rb"), as_attachment=True, filename="wayline-source.zip")
