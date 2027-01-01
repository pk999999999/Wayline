import math
import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.db.models.functions import Cos, Radians, Sin
from django.utils import timezone

from .models import Availability, Event, Member, Trip

ACTIVE = ("assigned", "arrived", "underway")
MAX_AGE = timedelta(seconds=45)
QUEUE_WINDOW = timedelta(minutes=5)
RADIUS_KM = 5
EARTH_KM = 6371


def nearby(rows, prefix, lat, lon):
    # Sorting by the haversine avoids inverse trig on every candidate.
    latitude = F(prefix + "latitude")
    longitude = F(prefix + "longitude")
    haversine = (
        Sin(Radians(latitude - lat) / 2.0) ** 2.0
        + math.cos(math.radians(lat))
        * Cos(Radians(latitude))
        * Sin(Radians(longitude - lon) / 2.0) ** 2.0
    )
    limit = math.sin(RADIUS_KM / (2 * EARTH_KM)) ** 2.0
    return rows.annotate(distance_score=haversine).filter(distance_score__lte=limit)


def assign(trip, driver):
    trip.operator = driver
    trip.driver = (driver.user.get_full_name() or driver.user.username)[:100]
    trip.vehicle = f"{driver.vehicle} · {driver.plate}"
    trip.pin = f"{secrets.randbelow(1000000):06d}"
    Availability.objects.filter(driver=driver).delete()


@transaction.atomic
def match(trip_id, actor):
    trip = (
        Trip.objects.select_for_update(skip_locked=True, of=("self",))
        .select_related("pickup_stop")
        .filter(pk=trip_id, state="requested", created__gte=timezone.now() - QUEUE_WINDOW)
        .first()
    )
    if not trip or not trip.category or not trip.pickup_stop_id:
        return
    stop = trip.pickup_stop
    if stop.workspace_id != trip.workspace_id:
        return
    drivers = (
        Member.objects.filter(
            workspace_id=trip.workspace_id,
            vehicle__gt="",
            service_class=trip.category,
            dispatcher=False,
            user__is_active=True,
            availability__updated__gte=timezone.now() - MAX_AGE,
        )
        .exclude(trip__state__in=ACTIVE)
        .select_related("user", "availability")
    )
    driver = (
        nearby(drivers, "availability__", stop.latitude, stop.longitude)
        .order_by("distance_score", "availability__updated", "pk")
        # A concurrent assignment deletes the availability row. Lock both rows
        # so PostgreSQL continues to the next candidate when that happens.
        .select_for_update(skip_locked=True, of=("self", "availability"))
        .first()
    )
    if not driver:
        return
    # Recheck after locking. An offline request may have committed during the scan.
    current = Availability.objects.filter(driver=driver, updated__gte=timezone.now() - MAX_AGE)
    position = nearby(current, "", stop.latitude, stop.longitude).first()
    if not position or Trip.objects.filter(operator=driver, state__in=ACTIVE).exists():
        return
    assign(trip, driver)
    trip.matched_km = round(2 * EARTH_KM * math.asin(math.sqrt(position.distance_score)), 2)
    trip.state = "assigned"
    trip.save()
    Event.objects.create(actor=actor, trip=trip, state="assigned")


def match_waiting(driver, lat, lon):
    waiting = Trip.objects.filter(
        workspace_id=driver.workspace_id,
        pickup_stop__workspace_id=driver.workspace_id,
        category=driver.service_class,
        state="requested",
        created__gte=timezone.now() - QUEUE_WINDOW,
    )
    first = nearby(waiting, "pickup_stop__", lat, lon).order_by("created", "pk").first()
    if first:
        match(first.pk, driver.user)
