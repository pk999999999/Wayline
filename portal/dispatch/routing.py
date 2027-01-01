import json
import math
import os
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from django.core.cache import cache

from .models import Fare, Stop
from .providers import NoRedirect


def estimate(workspace, pickup, destination):
    prefix = f"WAYLINE_ROUTING_{workspace.pk}_"
    base = os.getenv(prefix + "URL", "").rstrip("/")
    if not base:
        return None
    try:
        parsed = urlsplit(base)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.query
            or parsed.fragment
        ):
            return None
        stops = Stop.objects.filter(workspace=workspace)
        start = stops.get(name__iexact=pickup)
        end = stops.get(name__iexact=destination)
        coords = f"{start.longitude},{start.latitude};{end.longitude},{end.latitude}"
        key = f"route:{workspace.pk}:{coords}"
        cached = cache.get(key)
        if cached:
            return cached
        req = Request(f"{base}/route/v1/driving/{coords}?overview=false&steps=false")
        api_key = os.getenv(prefix + "API_KEY")
        if api_key:
            req.add_header("X-API-Key", api_key)
        with build_opener(NoRedirect()).open(req, timeout=2) as response:
            data = json.loads(response.read(65536))
        if data["code"] != "Ok":
            return None
        route = data["routes"][0]
        metres, seconds = float(route["distance"]), float(route["duration"])
        if not (0 < metres <= 2000000 and 0 < seconds <= 172800):
            return None
        result = {
            "km": round(metres / 1000, 1),
            "minutes": math.ceil(seconds / 60),
            "metres": math.ceil(metres),
        }
        cache.set(key, result, 300)
        return result
    except (
        Stop.DoesNotExist,
        Stop.MultipleObjectsReturned,
        HTTPException,
        OSError,
        ValueError,
        IndexError,
        KeyError,
        TypeError,
        OverflowError,
    ):
        return None


def metered_fares(workspace, route):
    """Operator-defined base fee plus a whole-rupee per-km tariff."""
    config = os.getenv(f"WAYLINE_ROUTING_{workspace.pk}_TARIFFS", "")
    if not config or not route:
        return []
    try:
        tariffs = json.loads(config)
        if not isinstance(tariffs, dict) or len(tariffs) > 20:
            return []
        offers = []
        for name, amounts in tariffs.items():
            if (
                not name.strip()
                or len(name) > 32
                or not isinstance(amounts, list)
                or len(amounts) != 2
            ):
                return []
            if not all(type(amount) is int and 0 <= amount <= 10000 for amount in amounts):
                return []
            base, rate = amounts
            price = base + (route["metres"] * rate + 999) // 1000
            if 0 < price <= 1000000:
                offers.append(Fare(category=name, rupees=price))
        return sorted(offers, key=lambda fare: fare.rupees)
    except ValueError:
        return []
