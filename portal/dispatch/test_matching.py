import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import close_old_connections, connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone

from .matching import match
from .models import Availability, Fare, Member, Stop, Trip, Workspace


def fleet():
    org = Workspace.objects.create(name="Fleet")
    rider = User.objects.create_user("rider")
    Member.objects.create(workspace=org, user=rider)
    stop = Stop.objects.create(workspace=org, name="Station", latitude=21.14, longitude=79.09)
    Fare.objects.create(
        workspace=org, pickup="Station", destination="Airport", category="City", rupees=220
    )
    return org, rider, stop


def driver(org, name, category="City"):
    return Member.objects.create(
        workspace=org,
        user=User.objects.create_user(name),
        vehicle="Sedan",
        plate=name,
        service_class=category,
    )


class MatchTests(TestCase):
    def setUp(self):
        self.org, self.rider, self.stop = fleet()
        self.near = driver(self.org, "near")
        self.far = driver(self.org, "far")

    def online(self, member, lat):
        self.client.force_login(member.user)
        return self.client.post("/driver/availability/", {"lat": lat, "lon": 79.09})

    def book(self):
        self.client.force_login(self.rider)
        data = {"key": str(uuid.uuid4()), "pickup": "Station", "destination": "Airport"}
        result = self.client.post("/trips/", dict(data, review=""))
        data["quote"] = result.context["choices"][0][1]
        self.assertEqual(self.client.post("/trips/", data).status_code, 302)
        self.assertEqual(self.client.post("/trips/", data).status_code, 302)
        return Trip.objects.get(request_key=data["key"])

    def test_nearest_and_reuse(self):
        self.online(self.far, 21.17)
        self.online(self.near, 21.141)
        trip = self.book()
        self.assertEqual(trip.operator, self.near)
        self.assertAlmostEqual(trip.matched_km, 0.11, places=2)
        self.assertEqual(trip.event_set.count(), 2)
        self.assertFalse(Availability.objects.filter(driver=self.near).exists())
        self.assertEqual(self.book().operator, self.far)
        self.assertEqual(self.online(self.near, 21.14).json()["trip"], str(trip.pk))

    def test_eligibility(self):
        self.online(driver(Workspace.objects.create(name="Other"), "foreign"), 21.14)
        self.online(driver(self.org, "wrong", "XL"), 21.14)
        self.online(self.near, 21.14)
        Availability.objects.filter(driver=self.near).update(
            updated=timezone.now() - timedelta(seconds=50)
        )
        self.online(self.far, 21.22)
        self.assertEqual(self.book().state, "requested")

    def test_driver_arrives_later(self):
        trip = self.book()
        self.assertEqual(self.online(self.near, 21.14).json()["trip"], str(trip.pk))
        trip.refresh_from_db()
        self.assertEqual(trip.operator, self.near)

    def test_offline_cancel_and_expiration(self):
        self.online(self.near, 21.14)
        self.client.post("/driver/availability/", {"stop": 1})
        trip = self.book()
        self.assertEqual(trip.state, "requested")
        self.client.post(f"/trips/{trip.pk}/state/", {"state": "cancelled"})
        expired = self.book()
        Trip.objects.filter(pk=expired.pk).update(created=timezone.now() - timedelta(minutes=6))
        self.assertTrue(self.online(self.near, 21.14).json()["online"])
        self.assertFalse(Trip.objects.filter(operator=self.near).exists())

    def test_logout_and_late_refresh(self):
        self.online(self.near, 21.14)
        self.client.post("/logout/")
        self.assertFalse(Availability.objects.exists())
        self.client.force_login(self.near.user)
        result = self.client.post(
            "/driver/availability/", {"lat": 21.14, "lon": 79.09, "refresh": 1}
        )
        self.assertFalse(result.json()["online"])

    def test_invalid_driver_or_coordinates(self):
        self.client.force_login(self.rider)
        self.assertEqual(self.client.post("/driver/availability/", {}).status_code, 403)
        self.assertEqual(self.online(self.near, "NaN").status_code, 400)
        self.assertFalse(Availability.objects.exists())

    def test_distance_quotes_and_timeout(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.rider)
        Stop.objects.create(workspace=self.org, name="Airport", latitude=21.09, longitude=79.05)
        prefix = f"WAYLINE_ROUTING_{self.org.pk}_"
        config = {
            prefix + "URL": "https://routes.example",
            prefix + "API_KEY": "route-secret",
            prefix + "TARIFFS": '{"City":[45,14]}',
        }
        data = {"key": str(uuid.uuid4()), "pickup": "Station", "destination": "Airport"}
        with patch.dict("os.environ", config), patch("dispatch.routing.build_opener") as opener:
            client = opener.return_value.open
            client.return_value.__enter__.return_value.read.return_value = (
                b'{"code":"Ok","routes":[{"distance":10010,"duration":601}]}'
            )
            review = self.client.post("/trips/", dict(data, review=""))
            self.assertContains(review, "11 min")
            self.assertContains(review, "₹220")
            self.assertNotContains(review, "route-secret")
            self.assertIn("79.09,21.14;79.05,21.09", client.call_args.args[0].full_url)
            Fare.objects.all().delete()
            review = self.client.post("/trips/", dict(data, review=""))
            self.assertContains(review, "₹186")
            self.assertEqual(client.call_count, 1)
            token = review.context["choices"][0][1]
            self.client.post("/trips/", dict(data, quote=token, rupees=1))
            self.assertEqual(Trip.objects.get().rupees, 186)
            cache.clear()
            client.side_effect = TimeoutError()
            self.assertContains(
                self.client.post("/trips/", dict(data, review="")), "no published fare"
            )


@skipUnlessDBFeature("has_select_for_update_skip_locked")
class ConcurrentMatchTests(TransactionTestCase):
    def run_matching(self, capacity):
        org, rider, stop = fleet()
        for n in range(capacity):
            account = driver(org, f"driver{n}")
            Availability.objects.create(driver=account, latitude=21.14 + n * 0.001, longitude=79.09)
        trips = [
            Trip.objects.create(
                workspace=org,
                rider=rider,
                request_key=uuid.uuid4(),
                pickup="Station",
                pickup_stop=stop,
                destination="Airport",
                category="City",
                rupees=220,
            )
            for _ in range(4)
        ]
        start = Barrier(len(trips))

        def attempt(trip):
            close_old_connections()
            try:
                start.wait(timeout=10)
                match(trip.pk, rider)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(trips)) as pool:
            list(pool.map(attempt, trips))
        assigned = Trip.objects.filter(state="assigned")
        self.assertEqual(assigned.count(), capacity)
        self.assertEqual(assigned.values("operator").distinct().count(), capacity)

    def test_simultaneous_requests(self):
        self.run_matching(1)
        self.assertEqual(Trip.objects.filter(state="requested").count(), 3)

    def test_workers_continue_to_next_available_driver(self):
        self.run_matching(4)
        self.assertFalse(Availability.objects.exists())
