import uuid
from typing import ClassVar

from django.contrib.auth.models import User
from django.db import models


class Workspace(models.Model):
    name = models.CharField(max_length=100, unique=True)


class Member(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    dispatcher = models.BooleanField(default=False)
    vehicle = models.CharField(max_length=80, blank=True)
    plate = models.CharField(max_length=20, blank=True)
    service_class = models.CharField(max_length=32, blank=True)
    otp_window = models.DateTimeField(null=True)
    otp_requests = models.PositiveSmallIntegerField(default=0)
    otp_attempts = models.PositiveSmallIntegerField(default=0)


class Availability(models.Model):
    driver = models.OneToOneField(Member, on_delete=models.CASCADE, primary_key=True)
    latitude = models.FloatField()
    longitude = models.FloatField()
    updated = models.DateTimeField(auto_now=True, db_index=True)


class Fare(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE)
    pickup = models.CharField(max_length=180)
    destination = models.CharField(max_length=180)
    category = models.CharField(max_length=32)
    rupees = models.PositiveIntegerField()

    class Meta:
        unique_together = ("workspace", "pickup", "destination", "category")


class Trip(models.Model):
    STATES: ClassVar = [
        (s, s.title())
        for s in ("requested", "assigned", "arrived", "underway", "completed", "cancelled")
    ]
    operator = models.ForeignKey(Member, null=True, on_delete=models.PROTECT)
    pickup_stop = models.ForeignKey("Stop", null=True, on_delete=models.SET_NULL)
    matched_km = models.FloatField(null=True)
    vehicle = models.CharField(max_length=110, blank=True)
    category = models.CharField(max_length=32, blank=True)
    rupees = models.PositiveIntegerField(null=True)
    pin = models.CharField(max_length=6, blank=True)
    failures = models.PositiveSmallIntegerField(default=0)
    rating = models.PositiveSmallIntegerField(null=True)
    latitude = models.FloatField(null=True)
    longitude = models.FloatField(null=True)
    located = models.DateTimeField(null=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request_key = models.UUIDField(unique=True)
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    rider = models.ForeignKey(User, on_delete=models.PROTECT)
    pickup = models.CharField(max_length=180)
    destination = models.CharField(max_length=180)
    driver = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=12, choices=STATES, default="requested")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["operator"],
                condition=models.Q(state__in=["assigned", "arrived", "underway"]),
                name="one_live_trip_per_driver",
            ),
            models.CheckConstraint(
                condition=models.Q(rating__range=(1, 5)) | models.Q(rating=None),
                name="valid_trip_rating",
            ),
        ]
        indexes: ClassVar = [
            models.Index(
                fields=["workspace", "category", "created"],
                condition=models.Q(state="requested"),
                name="matching_queue",
            ),
            models.Index(fields=["workspace", "-created"]),
            models.Index(fields=["workspace", "state", "-created"]),
            models.Index(fields=["rider", "-created"]),
        ]


class Event(models.Model):
    trip = models.ForeignKey(Trip, on_delete=models.PROTECT)
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    state = models.CharField(max_length=12)
    created = models.DateTimeField(auto_now_add=True)


class Stop(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE)
    name = models.CharField(max_length=180)
    latitude = models.FloatField()
    longitude = models.FloatField()

    class Meta:
        unique_together = ("workspace", "name")

    def location(self):
        return {
            "gps": {"lat": self.latitude, "lon": self.longitude},
            "address": {"street": self.name},
        }


class Invitation(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE)
    digest = models.CharField(max_length=64, unique=True)
    expires = models.DateTimeField()
    used = models.BooleanField(default=False)


class Confirmation(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    user = models.ForeignKey(User, on_delete=models.PROTECT)
    search_id = models.CharField(max_length=180)
    quote_id = models.CharField(max_length=180)
    booking_id = models.CharField(max_length=180, blank=True)

    class Meta:
        unique_together = ("workspace", "search_id")
