"""Pure calculations; all parking schedule times use Asia/Singapore."""
from datetime import datetime, timedelta, time
from math import asin, cos, isfinite, radians, sin, sqrt
from statistics import mean
from zoneinfo import ZoneInfo

SG = ZoneInfo("Asia/Singapore")


def current_availability(reading, now):
    """Describe a current reading without treating missing data as a full car park."""
    valid = reading and all(isinstance(reading.get(key), (int, float)) and not isinstance(reading.get(key), bool)
                            and isfinite(reading[key]) for key in ('available', 'total'))
    valid = valid and reading["total"] > 0 and 0 <= reading["available"] <= reading["total"]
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
    """Parse an ISO time (or take a datetime) and return it in Singapore time; naive times are taken as Singapore time."""
    value = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if value.tzinfo is None:
        value = value.replace(tzinfo=SG)
    return value.astimezone(SG)


def distance_m(lat1, lon1, lat2, lon2):
    """Great-circle (haversine) distance in metres between two points."""
    a, b = radians(lat1), radians(lat2)
    h = sin((b - a) / 2)**2 + cos(a) * cos(b) * sin(radians(lon2 - lon1) / 2)**2
    return 6371000 * 2 * asin(min(1, sqrt(h)))


def estimate_cost(rate, arrival, minutes):
    """Minute-based EPS-style estimate, capped separately for each overnight period.

    Integer cents avoid float rounding. This is a configurable estimate, not a
    reproduction of every HDB payment system, grace period or tariff exception.
    """
    if not 1 <= minutes <= 1440:
        raise ValueError("Duration must be between 1 and 1440 minutes")
    if rate.get("kind") in SCHEDULED_KINDS:
        return estimate_scheduled_cost(rate, arrival, minutes)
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
        date = moment.date() if not night or clock >= time(22, 30) else moment.date() - timedelta(days=1)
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
    return {"amount": round(total / 100, 2), "currency": "SGD", "verified": bool(rate.get("verified")),
            "basis": rate.get("label", "Configured minute-based tariff"),
            "arrival": arrival, "departure": arrival + timedelta(minutes=minutes),
            "duration_minutes": minutes, "breakdown": breakdown,
            "tariff": {"standard_cents_per_minute": rate["cents_per_minute"],
                       "peak_cents_per_minute": rate.get("peak_cents_per_minute", rate["cents_per_minute"]) if rate.get("central") else None,
                       "night_cap_amount": cap / 100 if cap is not None else None,
                       "free_sunday_daytime": bool(rate.get("free_sunday"))},
            "caveat": "Estimate only; excludes grace periods and unconfigured holiday or special tariffs."}


# ---------------------------------------------------------------------------
# Scheduled tariffs: per-session (HDB motorcycles) and time bands (URA).
#
# rules["kind"] == "session": {"session_cents": 65}
#   One charge for each daytime (07:00-22:30) or overnight (22:30-07:00)
#   session the stay touches, as for HDB motorcycle lots.
# rules["kind"] == "bands": {"system": "coupon"|"electronic", "bands": [
#     {"start": "08:30", "end": "17:00", "weekday": [50, 30],
#      "saturday": [50, 30], "sunday_ph": null}, ...]}
#   [cents, minutes] means cents per block of that many minutes; null or zero
#   cents means free. Minutes outside every band are free, as at URA car
#   parks outside charging hours. An end before the start wraps past midnight;
#   an end equal to the start covers the whole day.
#   Electronic parking is charged pro rata per minute; coupon parking per
#   started block within each continuous stretch at one rate.
# Public holidays are treated as ordinary days (no holiday calendar).
# ---------------------------------------------------------------------------
SCHEDULED_KINDS = {"session", "bands"}
DAY_TYPES = ("weekday", "saturday", "sunday_ph")


def clock_minutes(value):
    """Minutes after midnight for an 'HH:MM' time."""
    hours, minutes = value.split(":")
    result = int(hours) * 60 + int(minutes)
    if not (0 <= int(hours) < 24 and 0 <= int(minutes) < 60):
        raise ValueError(f"Invalid clock time {value!r}")
    return result


def day_type(moment):
    """The tariff day type of a moment: weekday, saturday or sunday_ph."""
    return "sunday_ph" if moment.weekday() == 6 else "saturday" if moment.weekday() == 5 else "weekday"


def band_rate(rate, moment):
    """The band covering this minute and its price.

    Returns (band index, [cents, block minutes]) when charged, (band index, None)
    when the band publishes no charge for this day type (free), and (None, None)
    when no band covers the minute: the operator publishes no rate for that time.
    """
    minute = moment.hour * 60 + moment.minute
    for index, band in enumerate(rate.get("bands", [])):
        start, end = clock_minutes(band["start"]), clock_minutes(band["end"])
        # Equal start and end means the band covers the whole day.
        inside = True if start == end else start <= minute < end if start < end else minute >= start or minute < end
        if inside:
            price = band.get(day_type(moment))
            if price and price[0] > 0 and price[1] > 0:
                return index, price
            return index, None
    return None, None


def unpublished_minutes_of_day(rate):
    """Minutes of the day (0-1439) that no band covers."""
    if rate.get("kind") != "bands":
        return set()
    base = datetime(2026, 1, 5, tzinfo=SG)   # Any date: coverage depends only on the clock.
    return {m for m in range(1440) if band_rate(rate, base + timedelta(minutes=m))[0] is None}


def money_text(cents):
    """Format cents as dollars, for example 65 -> '$0.65'."""
    return f"${cents / 100:.2f}"


def tariff_summary(rate):
    """Plain-language lines describing a session or time-band tariff for the cost breakdown."""
    if rate["kind"] == "session":
        price = money_text(rate["session_cents"])
        return [f"{price} per lot for each day session, 07:00–22:30",
                f"{price} per lot for each night session, 22:30–07:00"]
    names = {"weekday": "Mon–Fri", "saturday": "Sat", "sunday_ph": "Sun/PH"}
    lines = []
    for band in rate.get("bands", []):
        prices = []
        for key in DAY_TYPES:
            price = band.get(key)
            prices.append(f"{names[key]} {money_text(price[0])} per {price[1]} min"
                          if price and price[0] > 0 and price[1] > 0 else f"{names[key]} free")
        lines.append(f"{band['start']}–{band['end']}: " + ", ".join(prices))
    if unpublished_minutes_of_day(rate):
        lines.append("Outside these hours: no charge published, so the cost is shown as unknown")
    lines.append("Coupon parking: charged per started block" if rate.get("system") == "coupon"
                 else "Electronic parking: charged per minute")
    return lines


def estimate_scheduled_cost(rate, arrival, minutes):
    """Cost for session and time-band tariffs, in the same shape as estimate_cost()."""
    from fractions import Fraction
    arrival = parse_time(arrival).replace(second=0, microsecond=0)
    moments = [arrival + timedelta(minutes=i) for i in range(minutes)]
    charges = [Fraction(0)] * minutes   # cents charged at each minute
    charged = [False] * minutes         # whether the minute falls in a charged band/session
    unpublished = [False] * minutes     # whether no band covers the minute (rate not published)

    def session_key(moment):
        """The daytime or overnight session a minute belongs to; overnight belongs to the evening it started."""
        clock = moment.time()
        night = clock >= time(22, 30) or clock < time(7)
        date = moment.date() if not night or clock >= time(22, 30) else moment.date() - timedelta(days=1)
        return ("overnight" if night else "daytime", date)

    if rate["kind"] == "session":
        seen = set()
        for i, moment in enumerate(moments):
            key = session_key(moment)
            charged[i] = True
            if key not in seen:
                seen.add(key)
                charges[i] = Fraction(rate["session_cents"])
    else:
        coupon = rate.get("system") == "coupon"
        run_start, run_key, run_price = None, None, None

        def close(end):
            """Charge the coupon blocks for the stretch at one price that ends at this minute."""
            if run_key is not None and coupon:
                blocks = -(-(end - run_start) // run_price[1])
                charges[run_start] += blocks * run_price[0]
        for i, moment in enumerate(moments):
            index, price = band_rate(rate, moment)
            unpublished[i] = index is None
            # Adjacent bands with the same price form one continuous coupon stretch.
            key = None if price is None else (day_type(moment), tuple(price))
            if key != run_key:
                close(i)
                run_start, run_key, run_price = i, key, price
            if price is not None:
                charged[i] = True
                if not coupon:
                    charges[i] = Fraction(price[0], price[1])
        close(minutes)

    periods = {}
    for i, moment in enumerate(moments):
        key = session_key(moment)
        period = periods.setdefault(key, {"period": key[0], "start": moment, "end": moment, "minutes": 0,
                                          "standard_minutes": 0, "peak_minutes": 0, "free_minutes": 0,
                                          "unpublished_minutes": 0, "subtotal": Fraction(0)})
        period["end"] = moment + timedelta(minutes=1)
        period["minutes"] += 1
        period["standard_minutes" if charged[i] else "unpublished_minutes" if unpublished[i] else "free_minutes"] += 1
        period["subtotal"] += charges[i]
    total, breakdown = 0, []
    for period in periods.values():
        cents = int(period.pop("subtotal") + Fraction(1, 2))   # round half up to whole cents
        total += cents
        # A period with unpublished minutes has an unknown cost, never an assumed free one.
        amount = None if period["unpublished_minutes"] else cents / 100
        breakdown.append(period | {"amount_before_cap": amount, "amount": amount, "cap_amount": None,
                                   "cap_applied": False, "cap_savings": 0.0})
    missing = sum(unpublished)
    caveat = "Estimate only; excludes grace periods, public holidays and special tariffs."
    if missing:
        caveat = (f"The operator publishes no charge for {missing} minute{'s' if missing != 1 else ''} of this stay, "
                  "so the total is unknown rather than free. " + caveat)
    return {"amount": None if missing else round(total / 100, 2), "currency": "SGD",
            "unpublished_minutes": missing, "verified": bool(rate.get("verified")),
            "basis": rate.get("label", "Configured tariff"),
            "arrival": arrival, "departure": arrival + timedelta(minutes=minutes),
            "duration_minutes": minutes, "breakdown": breakdown,
            "tariff": {"kind": rate["kind"], "standard_cents_per_minute": None, "peak_cents_per_minute": None,
                       "night_cap_amount": None, "free_sunday_daytime": False, "summary": tariff_summary(rate)},
            "caveat": caveat}


def forecast(readings, arrival, now=None):
    """Weekday and hour forecast computed directly from raw readings.

    The reference version of prediction_from_summary(): readings are averaged within each date,
    then across dates. With fewer than two dates it falls back to a reading at most ten minutes old.
    """
    arrival = parse_time(arrival)
    now = parse_time(now or datetime.now(SG))
    valid = [r for r in readings if 0 <= r["available"] <= r["total"] and r["total"] > 0 and parse_time(r["timestamp"]) <= now]
    latest = max(valid, key=lambda r: parse_time(r["timestamp"]), default=None)
    # Average within each date first so polling frequency does not overweight days.
    buckets = {}
    for r in valid:
        when = parse_time(r["timestamp"])
        if when.weekday() == arrival.weekday() and when.hour == arrival.hour:
            buckets.setdefault(when.date().isoformat(), []).append(r["available"] / r["total"])
    if latest and len(buckets) >= 2:
        fraction = mean(mean(values) for values in buckets.values())
        return {"available": round(fraction * latest["total"]), "fraction": fraction,
                "method": "weekday-hour average", "sample_days": len(buckets), "confidence": "baseline"}
    if latest and timedelta(0) <= now - parse_time(latest["timestamp"]) <= timedelta(minutes=10):
        return {"available": latest["available"], "fraction": latest["available"] / latest["total"],
                "method": "latest-reading fallback", "sample_days": len(buckets), "confidence": "low"}
    return {"available": None, "fraction": None, "method": "insufficient history", "sample_days": len(buckets), "confidence": "unknown"}


def prediction_from_summary(summary, latest, now):
    """Turn day-weighted historical fractions and valid latest capacity into a baseline."""
    sample_days = summary.get('sample_days', 0) if summary else 0
    if not isinstance(sample_days, int) or isinstance(sample_days, bool) or sample_days < 0:
        sample_days = 0
    fraction = summary.get('fraction') if summary else None
    valid_fraction = isinstance(fraction, (int, float)) and not isinstance(fraction, bool) and isfinite(fraction) and 0 <= fraction <= 1
    reading = current_availability(latest, now)
    if reading['total'] is not None and sample_days >= 2 and valid_fraction:
        return {"available": round(fraction * reading['total']), "fraction": fraction,
                "method": "weekday-hour average", "sample_days": sample_days, "confidence": "baseline"}
    if reading['total'] is not None and not reading['stale']:
        return {"available": reading['available'], "fraction": reading['available'] / reading['total'],
                "method": "latest-reading fallback", "sample_days": sample_days, "confidence": "low"}
    return {"available": None, "fraction": None, "method": "insufficient history",
            "sample_days": sample_days, "confidence": "unknown"}


def forecast_evidence(prediction, latest, arrival, now, start, end, history_days, mode):
    """Explain observed support without inventing calibrated statistical confidence."""
    arrival, now = parse_time(arrival), parse_time(now)
    reading = current_availability(latest, now)
    source = {'weekday-hour average': 'historical', 'latest-reading fallback': 'latest'}.get(prediction['method'], 'unavailable')
    warnings = ['Sample support is not measured forecast accuracy or a probability of finding a space.']
    if mode == 'demo':
        warnings.append('This estimate uses synthetic demonstration data.')
    if source == 'historical':
        explanation = 'Availability fractions are averaged within each matching date, then equally across dates for this weekday and hour. The fraction is scaled to the latest known capacity.'
        if reading['stale']:
            warnings.append('The capacity reading is stale; the historical baseline still uses that last known total.')
    elif source == 'latest':
        explanation = 'There is not enough usable history for the historical baseline. This repeats a reading no more than 10 minutes old; it does not predict changes before arrival.'
        warnings.append('A recent-reading fallback is low-support guidance, especially for an arrival far in the future.')
    else:
        explanation = 'No arrival estimate can be supported by the available history and capacity reading.'
        if prediction['sample_days'] < 2:
            warnings.append('At least two matching dates are required for a historical baseline.')
        if reading['total'] is None:
            warnings.append('No valid capacity reading is available; unknown does not mean the car park is full.')
        elif reading['stale']:
            warnings.append('The latest reading is older than 10 minutes and cannot be used as a recent-reading fallback.')
    return {'source': source, 'sample_days': prediction['sample_days'], 'minimum_sample_days': 2,
            'matching_weekday': arrival.weekday(), 'matching_hour': arrival.hour,
            'history_days': history_days, 'window_start': start, 'window_end': end,
            'window_basis': 'hour_start' if mode == 'live' else 'reading_timestamp',
            'arrival': arrival, 'generated_at': now,
            'lead_minutes': max(0, round((arrival - now).total_seconds() / 60)),
            'capacity_total': reading['total'], 'capacity_updated_at': reading['updated_at'],
            'capacity_stale': reading['stale'], 'synthetic': mode == 'demo',
            'explanation': explanation, 'warnings': warnings}


def rank(options, preference="balanced", ordering="recommended"):
    """Score and sort search results by availability, cost and distance.

    Each factor is scaled from 0 to 1 against the other results and weighted by the chosen
    preference. The 'priority' ordering sorts by the preferred factor first and the score after.
    Every result gets a ranking_evidence block that explains its points.
    """
    weights = {"balanced": (.45, .30, .25), "availability": (.7, .15, .15), "cost": (.2, .65, .15), "distance": (.2, .15, .65)}
    if preference not in weights:
        raise ValueError("Unknown ranking preference")
    if ordering not in {"recommended", "priority"}:
        raise ValueError("Unknown result ordering")
    if not options:
        return []
    # An unknown price (operator publishes none for part of the stay) earns no cost points.
    max_cost = max(1, max((o["cost"]["amount"] for o in options if o["cost"]["amount"] is not None), default=0))
    max_dist = max(1, max(o["distance_m"] for o in options))
    wa, wc, wd = weights[preference]
    primary = preference if ordering == "priority" and preference != "balanced" else "score"
    secondary = ["score_desc", "distance_m_asc", "id_asc"]
    order_rules = {"score": secondary,
                   "cost": ["known_cost_first", "cost_asc", *secondary],
                   "availability": ["known_availability_first", "fraction_desc", *secondary],
                   "distance": ["distance_m_asc", "score_desc", "id_asc"]}
    for o in options:
        fraction = o["prediction"]["fraction"]
        amount = o["cost"]["amount"]
        cost_factor = 0 if amount is None else 1 - amount / max_cost
        o["score"] = round(100 * (wa * (fraction if fraction is not None else 0) + wc * cost_factor + wd * (1 - o["distance_m"] / max_dist)), 1)
        factors = {"availability": fraction if fraction is not None else 0,
                   "cost": cost_factor,
                   "distance": 1 - o["distance_m"] / max_dist}
        selected_weights = dict(zip(("availability", "cost", "distance"), (wa, wc, wd)))
        o["ranking_evidence"] = {
            "preference": preference, "weights": selected_weights, "factors": factors,
            "points": {key: 100 * selected_weights[key] * value for key, value in factors.items()},
            "cost_scale": max_cost, "distance_scale_m": max_dist,
            "availability_missing": fraction is None,
            "cost_missing": amount is None,
            "ordering": ordering, "primary_sort": primary,
            "tie_break": order_rules[primary],
        }

    def sort_key(option):
        """Sort key for the chosen primary factor, with ties broken by score, distance and ID."""
        fallback = (-option["score"], option["distance_m"], option["id"])
        if primary == "cost":
            amount = option["cost"]["amount"]
            return (amount is None, amount if amount is not None else 0, *fallback)
        if primary == "availability":
            fraction = option["prediction"]["fraction"]
            return (fraction is None, -fraction if fraction is not None else 0, *fallback)
        if primary == "distance":
            return (option["distance_m"], -option["score"], option["id"])
        return fallback
    return sorted(options, key=sort_key)
