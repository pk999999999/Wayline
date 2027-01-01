import os
from urllib.error import HTTPError, URLError
from urllib.parse import quote

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import Confirmation, Stop
from .network import rider_api
from .views import scope


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def book(request):
    member, _ = scope(request.user)
    org = member.workspace_id
    base = os.getenv(f"WAYLINE_RIDER_{org}_URL", "")
    api_key = os.getenv(f"WAYLINE_RIDER_{org}_API_KEY", "")
    key = f"network-{org}"
    connection = request.session.get(key, {})
    token = connection.get("token")
    if member.vehicle or not token or not base.startswith("https://"):
        return redirect("network")
    stops = Stop.objects.filter(workspace_id=org).order_by("name")
    error = ""
    offers = []
    try:
        if request.method == "POST" and "pickup" in request.POST:
            start = get_object_or_404(stops, pk=int(request.POST["pickup"]))
            end = get_object_or_404(stops, pk=int(request.POST.get("destination", "")))
            if start == end:
                error = "Choose two different stops."
            else:
                payload = {
                    "fareProductType": "ONE_WAY",
                    "contents": {"origin": start.location(), "destination": end.location()},
                }
                response = rider_api(base, "/rideSearch", payload, token, api_key=api_key)
                request.session[key] = {
                    "token": token,
                    "search": response["searchId"],
                    "route": f"{start.name} → {end.name}",
                }
                return redirect("book")
        elif request.method == "POST" and "confirm" in request.POST:
            offer = request.POST["confirm"]
            if offer not in connection.get("offers", []):
                error = "Refresh the available quotes."
            else:
                attempt, fresh = Confirmation.objects.get_or_create(
                    workspace_id=org,
                    search_id=connection["search"],
                    defaults={"user": request.user, "quote_id": offer},
                )
                if fresh:
                    response = rider_api(
                        base,
                        "/rideSearch/quotes/" + quote(offer, safe="") + "/confirm",
                        None,
                        token,
                        method="POST",
                        api_key=api_key,
                    )
                    attempt.booking_id = response["bookingId"]
                    attempt.save(update_fields=["booking_id"])
                if attempt.user_id == request.user.pk and attempt.booking_id:
                    request.session[key] = {"token": token}
                    return redirect("network")
                error = (
                    "Confirmation is pending. Check Network rides before making another request."
                )
        if connection.get("search"):
            response = rider_api(
                base,
                "/rideSearch/" + quote(connection["search"], safe="") + "/results",
                token=token,
                api_key=api_key,
            )
            offers = [item["onDemandCab"] for item in response["quotes"] if "onDemandCab" in item]
            request.session[key] = {**connection, "offers": [item["id"] for item in offers]}
    except (URLError, HTTPError, TimeoutError, OSError, KeyError, ValueError, TypeError):
        error = "The service could not verify this request. Check Network rides for any pending booking."
    return render(
        request,
        "book.html",
        {"stops": stops, "route": connection.get("route"), "offers": offers, "error": error},
    )
