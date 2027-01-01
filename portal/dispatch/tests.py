import uuid
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase

from .models import Confirmation, Event, Member, Stop, Trip, Workspace


class DispatchFlows(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.team = Workspace.objects.create(name="City")
        other = Workspace.objects.create(name="Airport")
        for name, org, dispatcher in [("rider", cls.team, False), ("peer", cls.team, False),
                                      ("operator", cls.team, True), ("outsider", other, True)]:
            user = User.objects.create_user(name)
            Member.objects.create(user=user, workspace=org, dispatcher=dispatcher)
            setattr(cls, name, user)

    def setUp(self):
        self.client.force_login(self.rider)
        self.data = {"key": str(uuid.uuid4()), "pickup": "Central Station", "destination": "Airport"}
        self.client.post("/trips/", self.data)
        self.trip = Trip.objects.get()
        self.action = f"/trips/{self.trip.pk}/state/"

    def test_retries(self):
        self.assertEqual(self.client.post("/trips/", self.data).status_code, 302)
        self.assertEqual(self.client.post("/trips/", {**self.data, "pickup": "Market"}).status_code, 409)
        self.assertEqual(Trip.objects.count(), 1)
        self.assertEqual(Event.objects.count(), 1)

    def test_scope(self):
        for user in [self.peer, self.outsider]:
            self.client.force_login(user)
            self.assertNotContains(self.client.get("/"), "Central Station")
            self.assertEqual(self.client.post(self.action, {"state":"cancelled"}).status_code, 404)

    def test_dispatch(self):
        self.assertEqual(self.client.post(self.action, {"state":"assigned", "driver":"Indu"}).status_code, 403)
        self.client.force_login(self.operator)
        self.assertContains(self.client.get("/"), "Central Station")
        for state in ("assigned", "completed"):
            self.assertEqual(self.client.post(self.action, {"state":state, "driver":"Indu"}).status_code, 302)
        self.assertEqual(self.client.post(self.action, {"state":"cancelled"}).status_code, 409)
        self.assertEqual(Event.objects.count(), 3)

    def test_validation_and_cancel(self):
        self.assertContains(self.client.post("/trips/", {**self.data, "destination": "central station"}), "different destination")
        self.assertEqual(self.client.post(self.action, {"state":"cancelled"}).status_code, 302)
        self.assertContains(self.client.get("/?state=cancelled"), "Central Station")

    def test_auth_csrf(self):
        csrf_client = Client(enforce_csrf_checks=True)
        self.assertEqual(csrf_client.get("/").status_code, 302)
        csrf_client.force_login(self.rider)
        self.assertEqual(csrf_client.post(self.action, {"state":"cancelled"}).status_code, 403)

    def test_network(self):
        self.assertContains(self.client.get("/network/"), "Service offline")
        prefix = f"WAYLINE_RIDER_{self.team.pk}_"
        with patch.dict("os.environ", {prefix+"URL":"https://operator.example/v2", prefix+"MERCHANT":"CITY"}), patch("dispatch.network.rider_api") as api:
            api.side_effect = [{"authId":"challenge"}, {"token":"private-rider-token"}, {"list":[{"id":"ride-123", "status":"COMPLETED"}]}]
            self.client.post("/network/", {"phone":"9876543210"})
            self.client.post("/network/", {"otp":"1234"})
            result = self.client.get("/network/")
            self.assertContains(result, "ride-123")
            self.assertNotContains(result, "private-rider-token")
            self.assertEqual(api.call_args.kwargs["token"], "private-rider-token")
            self.client.post("/network/", {"disconnect":"1"})
            self.assertContains(self.client.get("/network/"), "Send verification code")

    def test_book_network_ride(self):
        first, second = [Stop.objects.create(workspace=self.team, name=name, latitude=12, longitude=77 + index)
                         for index, name in enumerate(["Airport", "Central"])]
        session = self.client.session
        session[f"network-{self.team.pk}"] = {"token": "private-token"}
        session.save()
        with patch.dict("os.environ", {f"WAYLINE_RIDER_{self.team.pk}_URL":"https://operator.example/v2"}), patch("dispatch.rides.rider_api") as api:
            api.side_effect = [{"searchId":"search-1"}, {"quotes":[{"onDemandCab":{"id":"cab-1","vehicleVariant":"SEDAN","estimatedTotalFare":180}}]}, {"bookingId":"booking-1"}]
            result = self.client.post("/network/book/", {"pickup":first.pk,"destination":second.pk})
            self.assertEqual(result.status_code, 302)
            self.assertContains(self.client.get("/network/book/"), "SEDAN")
            self.assertRedirects(self.client.post("/network/book/", {"confirm":"cab-1"}), "/network/", fetch_redirect_response=False)
            self.assertEqual(Confirmation.objects.get().booking_id, "booking-1")
            self.assertEqual(api.call_args.args[1], "/rideSearch/quotes/cab-1/confirm")
            self.client.post("/network/book/", {"confirm":"cab-1"})
            self.assertEqual(api.call_count, 3)

    def test_rider_invitation(self):
        self.assertEqual(self.client.post("/invites/").status_code, 403)
        self.client.force_login(self.operator)
        response = self.client.post("/invites/")
        path = response.context["url"].removeprefix("http://testserver")
        visitor = Client()
        password = uuid.uuid4().hex
        result = visitor.post(path, {"username":"invited.rider","password1":password,"password2":password})
        self.assertRedirects(result, "/")
        member = Member.objects.get(user__username="invited.rider")
        self.assertEqual(member.workspace, self.team)
        self.assertFalse(member.dispatcher)
        self.assertEqual(Client().get(path).status_code, 404)
