import uuid
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from .models import Fare, Member, Trip, Workspace


class FleetTests(TestCase):
    def setUp(self):
        self.org = Workspace.objects.create(name="Central")
        self.owner = self.member("dispatch", dispatcher=True)
        self.rider = self.member("rider")
        self.driver = self.member("driver", vehicle="Blue sedan", plate="TEST123")
        self.other = self.member("other", vehicle="Green sedan", plate="TEST234")
        self.client.force_login(self.rider.user)
        self.data = {"pickup": "Station", "destination": "Airport", "key": str(uuid.uuid4())}
        self.client.post("/trips/", self.data)
        self.trip = Trip.objects.get()
        self.url = f"/trips/{self.trip.pk}/"

    def member(self, name, **kwargs):
        return Member.objects.create(
            workspace=self.org, user=User.objects.create_user(name), **kwargs
        )

    def change(self, member, state, **kwargs):
        self.client.force_login(member.user)
        return self.client.post(self.url + "state/", {"state": state, **kwargs}).status_code

    def assign(self):
        self.assertEqual(self.change(self.owner, "assigned", operator=self.driver.pk), 302)
        self.trip.refresh_from_db()

    def test_flow(self):
        self.assign()
        self.client.force_login(self.rider.user)
        self.assertContains(self.client.get(self.url), self.trip.pin)
        self.assertContains(self.client.get(self.url), "TEST123")
        self.assertEqual(self.change(self.driver, "completed"), 409)
        self.assertEqual(self.change(self.driver, "arrived"), 302)
        self.assertNotContains(self.client.get(self.url), self.trip.pin)
        self.assertEqual(self.change(self.driver, "underway", pin=self.trip.pin), 302)
        self.assertEqual(self.change(self.rider, "cancelled"), 409)
        self.assertEqual(self.change(self.driver, "completed"), 302)
        self.client.force_login(self.rider.user)
        self.assertEqual(self.client.post(self.url + "rate/", {"rating": 6}).status_code, 400)
        self.assertEqual(self.client.post(self.url + "rate/", {"rating": 5}).status_code, 302)
        self.assertEqual(self.client.post(self.url + "rate/", {"rating": 1}).status_code, 404)
        self.trip.refresh_from_db()
        self.assertEqual(self.trip.rating, 5)
        self.assertFalse(self.trip.pin)

    def test_pin_limits(self):
        self.assign()
        self.change(self.driver, "arrived")
        for _ in range(5):
            self.assertEqual(self.change(self.driver, "underway", pin="invalid"), 400)
        self.assertEqual(self.change(self.driver, "underway", pin=self.trip.pin), 429)
        self.assertEqual(self.change(self.rider, "cancelled"), 302)

    def test_driver_conflict(self):
        self.assign()
        self.client.force_login(self.rider.user)
        self.client.post("/trips/", dict(self.data, key=str(uuid.uuid4())))
        second = Trip.objects.exclude(pk=self.trip.pk).get()
        self.url = f"/trips/{second.pk}/"
        self.assertEqual(self.change(self.owner, "assigned", operator=self.driver.pk), 409)
        self.assertEqual(self.change(self.owner, "assigned", operator=self.other.pk), 302)

    def test_location(self):
        self.assign()
        coordinates = {"lat": 21.14, "lon": 79.08}
        self.client.force_login(self.other.user)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url + "location/", coordinates).status_code, 404)
        self.client.force_login(self.driver.user)
        self.assertEqual(
            self.client.post(self.url + "location/", dict(coordinates, lat="nan")).status_code, 400
        )
        self.assertEqual(self.client.post(self.url + "location/", coordinates).status_code, 200)
        self.client.force_login(self.rider.user)
        self.assertContains(self.client.get(self.url), "Open map")
        self.assertEqual(self.change(self.rider, "cancelled"), 302)
        self.trip.refresh_from_db()
        self.assertIsNone(self.trip.located)
        self.assertIsNone(self.trip.latitude)

    def test_fixed_fares(self):
        Fare.objects.create(
            workspace=self.org, pickup="Station", destination="Airport", category="City", rupees=180
        )
        data = dict(self.data, key=str(uuid.uuid4()))
        result = self.client.post("/trips/", dict(data, review=""))
        token = result.context["choices"][0][1]
        self.assertContains(result, "₹180")
        for invalid in (
            dict(data, quote=token + "x"),
            dict(data, destination="Another", quote=token),
            data,
        ):
            self.client.post("/trips/", invalid)
        self.assertEqual(Trip.objects.count(), 1)
        self.client.post("/trips/", dict(data, quote=token, rupees=1))
        self.assertEqual(Trip.objects.get(request_key=data["key"]).rupees, 180)

    @override_settings(LIVE=True)
    def test_registered_only(self):
        self.assertEqual(self.change(self.owner, "assigned", driver="Unknown"), 400)

    def test_network_secret(self):
        prefix = f"WAYLINE_RIDER_{self.org.pk}_"
        with (
            patch.dict(
                "os.environ",
                {
                    prefix + "URL": "https://example.org/v2",
                    prefix + "MERCHANT": "test",
                    prefix + "API_KEY": "test-key",
                },
            ),
            patch("dispatch.network.rider_api") as api,
        ):
            api.return_value = {"authId": "sample"}
            response = self.client.post("/network/", {"phone": "9876543210"}, follow=True)
            self.assertEqual(api.call_args.kwargs["api_key"], "test-key")
            self.assertNotContains(response, "test-key")

    def test_otp_limits_survive_disconnect(self):
        prefix = f"WAYLINE_RIDER_{self.org.pk}_"
        with (
            patch.dict(
                "os.environ",
                {prefix + "URL": "https://example.org/v2", prefix + "MERCHANT": "test"},
            ),
            patch("dispatch.network.rider_api") as api,
        ):
            api.return_value = {"authId": "sample"}
            for _ in range(3):
                self.assertEqual(
                    self.client.post("/network/", {"phone": "9876543210"}).status_code, 302
                )
                self.client.post("/network/", {"disconnect": "1"})
            self.assertEqual(
                self.client.post("/network/", {"phone": "9876543210"}).status_code, 429
            )
            self.assertEqual(api.call_count, 3)

    def test_no_cross_tenant_assignment(self):
        self.driver.workspace = Workspace.objects.create(name="Other")
        self.driver.save()
        self.assertEqual(self.change(self.owner, "assigned", operator=self.driver.pk), 404)
        self.trip.refresh_from_db()
        self.assertEqual(self.trip.state, "requested")
