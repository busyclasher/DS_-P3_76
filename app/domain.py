"""Pure calculations; all parking schedule times use Asia/Singapore."""
from datetime import datetime, timedelta, time
from math import asin, cos, radians, sin, sqrt
from statistics import mean
from zoneinfo import ZoneInfo

SG = ZoneInfo("Asia/Singapore")

def current_availability(reading, now):
    """Describe a current reading without treating missing data as a full car park."""
    valid = reading and reading["total"] > 0 and 0 <= reading["available"] <= reading["total"]
    age = (parse_time(now) - parse_time(reading["timestamp"])).total_seconds() if valid else -1
    if age < 0:
        return {"available": None, "total": None, "updated_at": None,
                "age_seconds": None, "stale": True, "status": "unknown", "available_percent": None}
    stale = age > 600
    return {"available": reading["available"], "total": reading["total"],
            "updated_at": reading["timestamp"], "age_seconds": int(age), "stale": stale,
            "status": "stale" if stale else "full" if reading["available"] == 0 else "available",
            "available_percent": round(100 * reading["available"] / reading["total"], 1)}

def parse_time(value):
    value = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if value.tzinfo is None:
        value = value.replace(tzinfo=SG)
    return value.astimezone(SG)

def distance_m(lat1, lon1, lat2, lon2):
    a, b = radians(lat1), radians(lat2)
    h = sin((b-a)/2)**2 + cos(a)*cos(b)*sin(radians(lon2-lon1)/2)**2
    return 6371000 * 2 * asin(min(1, sqrt(h)))

def estimate_cost(rate, arrival, minutes):
    """Minute-based EPS-style estimate, capped separately for each overnight period.

    Integer cents avoid float rounding. This is a configurable estimate, not a
    reproduction of every HDB payment system, grace period or tariff exception.
    """
    if not 1 <= minutes <= 1440:
        raise ValueError("Duration must be between 1 and 1440 minutes")
    arrival = parse_time(arrival).replace(second=0, microsecond=0)
    periods = {}
    for i in range(minutes):
        moment = arrival + timedelta(minutes=i)
        clock = moment.time()
        night = clock >= time(22, 30) or clock < time(7)
        free = rate.get("free_sunday") and moment.weekday() == 6 and not night
        cents = rate["cents_per_minute"]
        peak = rate.get("central") and moment.weekday() < 6 and time(7) <= clock < time(17)
        if peak:
            cents = rate.get("peak_cents_per_minute", cents)
        date = moment.date() if not night or clock >= time(22, 30) else moment.date()-timedelta(days=1)
        key = ("overnight" if night else "daytime", date.isoformat())
        period = periods.setdefault(key, {"period": key[0], "start": moment,
            "end": moment, "minutes": 0, "standard_minutes": 0,
            "peak_minutes": 0, "free_minutes": 0, "subtotal_cents": 0})
        period["end"] = moment + timedelta(minutes=1)
        period["minutes"] += 1
        period["free_minutes" if free else "peak_minutes" if peak else "standard_minutes"] += 1
        period["subtotal_cents"] += 0 if free else cents
    cap = rate.get("night_cap_cents")
    total, breakdown = 0, []
    for period in periods.values():
        subtotal = period.pop("subtotal_cents")
        applicable_cap = cap if period["period"] == "overnight" else None
        charged = min(subtotal, applicable_cap) if applicable_cap is not None else subtotal
        total += charged
        breakdown.append(period | {"amount_before_cap": subtotal / 100, "amount": charged / 100,
            "cap_amount": applicable_cap / 100 if applicable_cap is not None else None,
            "cap_applied": charged < subtotal, "cap_savings": (subtotal - charged) / 100})
    return {"amount": round(total/100, 2), "currency": "SGD", "verified": bool(rate.get("verified")),
            "basis": rate.get("label", "Configured minute-based tariff"),
            "arrival": arrival, "departure": arrival + timedelta(minutes=minutes),
            "duration_minutes": minutes, "breakdown": breakdown,
            "tariff": {"standard_cents_per_minute": rate["cents_per_minute"],
                       "peak_cents_per_minute": rate.get("peak_cents_per_minute", rate["cents_per_minute"]) if rate.get("central") else None,
                       "night_cap_amount": cap / 100 if cap is not None else None,
                       "free_sunday_daytime": bool(rate.get("free_sunday"))},
            "caveat": "Estimate only; excludes grace periods and unconfigured holiday or special tariffs."}

def forecast(readings, arrival, now=None):
    arrival = parse_time(arrival)
    now = parse_time(now or datetime.now(SG))
    valid = [r for r in readings if 0 <= r["available"] <= r["total"] and r["total"] > 0 and parse_time(r["timestamp"]) <= now]
    latest = max(valid, key=lambda r: parse_time(r["timestamp"]), default=None)
    # Average within each date first so polling frequency does not overweight days.
    buckets = {}
    for r in valid:
        when = parse_time(r["timestamp"])
        if when.weekday() == arrival.weekday() and when.hour == arrival.hour:
            buckets.setdefault(when.date().isoformat(), []).append(r["available"]/r["total"])
    if latest and len(buckets) >= 2:
        fraction = mean(mean(values) for values in buckets.values())
        return {"available": round(fraction * latest["total"]), "fraction": fraction,
                "method": "weekday-hour average", "sample_days": len(buckets), "confidence": "baseline"}
    if latest and timedelta(0) <= now-parse_time(latest["timestamp"]) <= timedelta(minutes=10):
        return {"available": latest["available"], "fraction": latest["available"]/latest["total"],
                "method": "latest-reading fallback", "sample_days": len(buckets), "confidence": "low"}
    return {"available": None, "fraction": None, "method": "insufficient history", "sample_days": len(buckets), "confidence": "unknown"}

def prediction_from_summary(summary, latest, now):
    """Turn day-weighted historical fractions and the latest capacity into a forecast."""
    sample_days = summary["sample_days"] if summary else 0
    if latest and sample_days >= 2 and latest["total"] > 0:
        fraction = summary["fraction"]
        return {"available": round(fraction * latest["total"]), "fraction": fraction,
                "method": "weekday-hour average", "sample_days": sample_days, "confidence": "baseline"}
    if latest and latest["total"] > 0 and 0 <= latest["available"] <= latest["total"]:
        age = parse_time(now) - parse_time(latest["timestamp"])
        if timedelta(0) <= age <= timedelta(minutes=10):
            return {"available": latest["available"], "fraction": latest["available"] / latest["total"],
                    "method": "latest-reading fallback", "sample_days": sample_days, "confidence": "low"}
    return {"available": None, "fraction": None, "method": "insufficient history",
            "sample_days": sample_days, "confidence": "unknown"}

def rank(options, preference="balanced"):
    weights = {"balanced": (.45, .30, .25), "availability": (.7, .15, .15), "cost": (.2, .65, .15), "distance": (.2, .15, .65)}
    if preference not in weights:
        raise ValueError("Unknown ranking preference")
    if not options:
        return []
    max_cost = max(1, max(o["cost"]["amount"] for o in options))
    max_dist = max(1, max(o["distance_m"] for o in options))
    wa, wc, wd = weights[preference]
    for o in options:
        fraction = o["prediction"]["fraction"]
        o["score"] = round(100*(wa*(fraction if fraction is not None else 0) + wc*(1-o["cost"]["amount"]/max_cost) + wd*(1-o["distance_m"]/max_dist)), 1)
    return sorted(options, key=lambda o: (-o["score"], o["distance_m"], o["id"]))
