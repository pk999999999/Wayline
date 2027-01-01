from django.contrib.auth.views import LoginView
from django.urls import path

from . import views
from .invites import invite, join
from .network import history
from .rides import book

urlpatterns = [
    path("", views.index, name="board"),
    path("trips/", views.create),
    path("driver/availability/", views.availability),
    path("trips/<uuid:trip_id>/state/", views.transition),
    path("login/", LoginView.as_view(template_name="login.html")),
    path("logout/", views.SignOut.as_view()),
    path("style.css", views.asset, {"filename": "style.css"}),
    path("source/", views.source),
    path("assets/<str:filename>", views.asset),
    path("trips/<uuid:trip_id>/", views.detail, name="detail"),
    path("trips/<uuid:trip_id>/rate/", views.rate),
    path("trips/<uuid:trip_id>/location/", views.locate),
    path("network/", history, name="network"),
    path("network/book/", book, name="book"),
    path("ready/", views.readiness),
    path("invites/", invite),
    path("join/<slug:token>/", join, name="join"),
]
