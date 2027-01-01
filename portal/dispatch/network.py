"""Rider-owned history from the configured Namma Yatri rider API."""

import json
import os
import re
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, build_opener

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import Member
from .providers import NoRedirect
from .views import scope


@transaction.atomic
def allow_otp(member, sending):
    account = Member.objects.select_for_update().get(pk=member.pk)
    now = timezone.now()
    if not account.otp_window or now >= account.otp_window + timedelta(minutes=15):
        account.otp_window = now
        account.otp_requests = account.otp_attempts = 0
    if sending:
        if account.otp_requests >= 3:
            return False
        account.otp_requests += 1
    else:
        if account.otp_attempts >= 5:
            return False
        account.otp_attempts += 1
    account.save(update_fields=["otp_window", "otp_requests", "otp_attempts"])
    return True


def rider_api(base, path, payload=None, token=None, method=None, *, api_key=""):
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "x-bundle-version": "1.0.0",
        "x-client-version": "1.0.0",
    }
    if api_key:
        headers["X-API-Key"] = api_key
    if token:
        headers["token"] = token
    req = Request(
        base.rstrip("/") + path,
        headers=headers,
        method=method,
        data=None if payload is None else json.dumps(payload).encode(),
    )
    with build_opener(NoRedirect()).open(req, timeout=6) as response:
        return json.loads(response.read(2_000_001))


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def history(request):
    member, _ = scope(request.user)
    if member.vehicle:
        return HttpResponse(status=403)
    name = f"WAYLINE_RIDER_{member.workspace_id}_"
    base, merchant = os.getenv(name + "URL", ""), os.getenv(name + "MERCHANT", "")
    api_key = os.getenv(name + "API_KEY", "")
    enabled = base.startswith("https://") and bool(merchant)
    key = f"network-{member.workspace_id}"
    connection = request.session.get(key, {})
    error, rides = "", []
    try:
        if enabled and request.method == "POST":
            if "disconnect" in request.POST:
                request.session.pop(key, None)
                return redirect("network")
            phone = request.POST.get("phone", "")
            otp = request.POST.get("otp", "")
            if not allow_otp(member, bool(phone)):
                return HttpResponse(
                    "Verification limit reached. Try again in 15 minutes.", status=429
                )
            if re.fullmatch(r"[6-9][0-9]{9}", phone):
                response = rider_api(
                    base,
                    "/auth",
                    api_key=api_key,
                    payload={
                        "merchantId": merchant,
                        "mobileCountryCode": "+91",
                        "mobileNumber": phone,
                    },
                )
                request.session[key] = {"challenge": response["authId"]}
            elif connection.get("challenge") and re.fullmatch(r"[0-9]{4}", otp):
                response = rider_api(
                    base,
                    "/auth/" + quote(connection["challenge"], safe="") + "/verify",
                    api_key=api_key,
                    payload={"otp": otp, "deviceToken": ""},
                )
                request.session[key] = {"token": response["token"]}
            else:
                raise ValueError("invalid input")
            return redirect("network")
        if enabled and connection.get("token"):
            rides = rider_api(
                base,
                "/rideBooking/list?limit=20&offset=0&onlyActive=false",
                token=connection["token"],
                api_key=api_key,
            )["list"]
    except HTTPError as exc:
        if exc.code in (401, 403) and connection.get("token"):
            request.session.pop(key, None)
            return redirect("network")
        error = "The mobility service declined the request. Check your details and try again."
    except (URLError, TimeoutError, ValueError, KeyError, OSError, TypeError):
        error = (
            "Could not complete the request. Check your input or try the mobility service later."
        )
    return render(
        request,
        "network.html",
        {"enabled": enabled, "connection": connection, "rides": rides, "error": error},
    )
