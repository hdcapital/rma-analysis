"""Conservative subject-scoped extraction. Missing evidence is never 'free'.

The app schema is not yet live-validated (profile requests currently get 403).
Each extracted metric carries its source; JSON paths can be configured after
inspecting field_inventory.csv. Arrays belonging to other agents are excluded.
"""
import datetime as dt
import hashlib
import json
import re
from urllib.parse import urlsplit

from .document import Document

STATES = {"new south wales": "NSW", "victoria": "VIC", "queensland": "QLD",
          "western australia": "WA", "south australia": "SA", "tasmania": "TAS",
          "australian capital territory": "ACT", "northern territory": "NT"}
STATE_CODES = set(STATES.values())


def walk(value, path=""):
    yield path, value
    if isinstance(value, dict):
        for key, child in value.items():
            yield from walk(child, path + "/" + str(key).replace("~", "~0").replace("/", "~1"))
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from walk(child, path + "/" + str(i))


def select(value, pointer):
    """JSON pointer plus '*' for one dict/list level. Returns (path, value)."""
    nodes = [("", value)]
    for part in pointer.strip("/").split("/") if pointer else []:
        key = part.replace("~1", "/").replace("~0", "~")
        result = []
        for path, obj in nodes:
            if isinstance(obj, (dict, list)):
                items = obj.items() if isinstance(obj, dict) else enumerate(obj)
                result.extend((path + "/" + str(k), v) for k, v in items
                              if key == "*" or str(k) == key)
        nodes = result
    return nodes


def number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (float, int)):
        return value if value >= 0 else None
    m = re.fullmatch(r"\s*\$?([\d,]+(?:\.\d+)?)\s*([km])?\s*", str(value), re.I)
    if not m:
        return None
    return float(m[1].replace(",", "")) * {None: 1, "k": 1000, "m": 1000000}[m[2].lower() if m[2] else None]


def day(value, as_of):
    """Keep relative dates approximate; never silently present them as exact."""
    if not isinstance(value, str):
        return None, None
    value = value.strip()
    try:
        d = dt.date.fromisoformat(value[:10])
        return (d.isoformat(), "exact") if d <= as_of else (None, None)
    except ValueError:
        pass
    for fmt in ("%d %B %Y", "%d %b %Y", "%b %d, %Y", "%B %d, %Y"):
        try:
            d = dt.datetime.strptime(value, fmt).date()
            return (d.isoformat(), "exact") if d <= as_of else (None, None)
        except ValueError:
            pass
    m = re.fullmatch(r"(?:about |over |almost )?(\d+) (day|week|month|year)s? ago", value, re.I)
    if m:
        delta = int(m[1]) * {"day": 1, "week": 7, "month": 30, "year": 365}[m[2].lower()]
        return (as_of - dt.timedelta(days=delta)).isoformat(), "approximate"
    if value.lower() in {"today", "yesterday"}:
        return (as_of - dt.timedelta(days=value.lower() == "yesterday")).isoformat(), "approximate"
    return None, None


def same_subject(obj, code, url):
    for key in ("agentCode", "agentId", "code", "id", "profileCode"):
        if str(obj.get(key, "")) == code:
            return True
    for key in ("url", "@id"):
        value = obj.get(key)
        if isinstance(value, str) and urlsplit(value).path.rstrip("/") == urlsplit(url).path.rstrip("/"):
            return True
    return False


def profile_roots(rec, config):
    roots = []
    for path in config.get("profile_object_paths", []):
        roots.extend(select(rec, path))
    # Configured roots are still subject checked, so a broad wildcard cannot
    # accidentally turn a competitor's subscription into this agent's tier.
    if not roots:
        roots = list(walk(rec.get("ng_state"), "/ng_state")) + list(walk(rec.get("ld_json"), "/ld_json"))
    return [(p, v) for p, v in roots if isinstance(v, dict)
            and same_subject(v, rec["code"], rec["url"])]


ALIASES = {
    "name": ["/name", "/fullName", "/displayName"],
    "state": ["/address/addressRegion", "/address/state", "/state"],
    "agency": ["/worksFor/name", "/agency/name", "/agencyName"],
    "agency_code": ["/agency/code", "/agency/agencyCode"],
    "review_count": ["/aggregateRating/reviewCount", "/reviewCount", "/totalReviews"],
    "rating": ["/aggregateRating/ratingValue", "/rating"],
    "explicit_tier": ["/subscription/planName", "/subscriptionTier", "/planName"],
    "premium_flag": ["/isPremium", "/isPremiumProfile"],
    "branded_flag": ["/isBranded", "/isBrandedProfile"],
    "latest_review": ["/lastReviewDate", "/latestReviewDate"],
    "sold_12m": ["/statistics/soldLast12Months", "/soldLast12Months"],
    "for_sale": ["/statistics/propertiesForSale", "/propertiesForSale"],
    "average_sale_price": ["/statistics/averageSalePrice", "/averageSalePrice"],
    "median_days_on_market": ["/statistics/medianDaysOnMarket", "/medianDaysOnMarket"],
    "gallery": ["/mediaGallery"],
    "video_testimonials": ["/videoTestimonials"],
    "reviews": ["/reviews", "/review"],
    "awards": ["/awards"],
    "leaderboards": ["/leaderboardEntries"],
    "properties": ["/properties", "/soldProperties"],
}


def normalise(rec, config):
    if rec.get("entity_type") != "agent" or rec.get("vertical") != "sales" or rec.get("status") != 200:
        return None
    if not rec.get("code") or not rec.get("fetched_at"):
        return None
    canonical = rec.get("meta", {}).get("canonical", "")
    if canonical:
        parts = urlsplit(canonical).path.strip("/").split("/")
        if len(parts) < 2 or parts[0] != "real-estate-agent" or parts[1].rsplit("-", 1)[-1] != rec["code"]:
            return None
    as_of = dt.date.fromisoformat(rec["fetched_at"][:10])
    roots = profile_roots(rec, config)
    evidence, conflicts = {}, []

    def field(key):
        found = []
        for base, root in roots:
            for path in config.get("field_paths", {}).get(key, ALIASES.get(key, [])):
                found.extend((base + p, v) for p, v in select(root, path) if v is not None and v != "")
        distinct = {json.dumps(v, sort_keys=True, ensure_ascii=False) for _, v in found}
        if len(distinct) > 1:
            conflicts.append(key)
            return None
        if found:
            evidence[key] = found[0][0]
            return found[0][1]
        return None

    data = {key: field(key) for key in ALIASES}
    doc = Document(rec.get("raw_html", ""))
    nodes = list(doc.root.walk())
    headings = [n for n in nodes if n.tag == "h1"]
    # A real profile must have a subject identity, not merely an HTTP 200 shell.
    title = rec.get("meta", {}).get("title", "")
    if re.search(r"access denied|just a moment|captcha|verify you are human", title, re.I):
        return None
    if not roots and not (headings and rec.get("page") == "overview"
                          and re.search(r"reviews|properties", title, re.I)):
        return None
    if data["name"] is None and headings:
        data["name"] = " ".join(headings[0].text().split())
        evidence["name"] = "html:h1"
    # Ignore navigation/footer and other-agent recommendations. Only use the
    # profile introduction for headline review count and agency affiliation.
    heading_index = nodes.index(headings[0]) if headings else len(nodes)
    intro = []
    for n in nodes[heading_index + 1:]:
        if n.tag in {"h2", "footer"}:
            break
        intro.extend(c.strip() for c in n.children if isinstance(c, str) and c.strip())
        if data["agency"] is None and n.tag == "a" and "/real-estate-agency/" in n.attrs.get("href", ""):
            data["agency"] = " ".join(n.text().split())
            evidence["agency"] = "html:introduction/agency-link"
    intro_text = " ".join(intro)
    if data["review_count"] is None and "review_count" not in conflicts:
        m = re.search(r"\(([\d,]+) reviews?\)", intro_text, re.I)
        if m:
            data["review_count"] = number(m[1])
            evidence["review_count"] = "html:introduction/review-count"

    sections = {"reviews": [], "properties": []}
    section = None
    for n in nodes[heading_index + 1:]:
        if n.tag in {"h2", "h3", "footer"}:
            text = n.text().strip().lower()
            if n.tag == "footer":
                section = None
            elif n.tag == "h2":
                section = "reviews" if "reviews" in text else "properties" if "properties" in text else None
        if section:
            sections[section].append(n)

    review_dates = []
    review_rows = data["reviews"] if isinstance(data["reviews"], list) else [data["reviews"]] if isinstance(data["reviews"], dict) else []
    for r in review_rows:
        if isinstance(r, dict):
            raw_date = r.get("datePublished", r.get("reviewDate", r.get("createdAt")))
            d, precision = day(raw_date, as_of)
            if d:
                review_dates.append({"date": d, "precision": precision, "source": evidence["reviews"],
                                     "review_id": str(r.get("id", r.get("url", "")))})
    for n in sections["reviews"]:
        # Only date labels/time tags, not sentences inside review text.
        values = [n.attrs["datetime"]] if n.tag == "time" and "datetime" in n.attrs else [c.strip() for c in n.children if isinstance(c, str)]
        for raw_date in values:
            d, precision = day(raw_date, as_of)
            if d:
                review_dates.append({"date": d, "precision": precision, "source": "html:reviews/date", "review_id": ""})
    latest, precision = day(data["latest_review"], as_of)
    dates = review_dates + ([{"date": latest, "precision": precision, "source": evidence["latest_review"], "review_id": ""}] if latest else [])
    most_recent = max(dates, key=lambda d: d["date"]) if dates else None

    state = str(data["state"] or "").strip()
    state = STATES.get(state.lower(), state.upper())
    if state not in STATE_CODES:
        state = "UNKNOWN"
    tier_raw = str(data["explicit_tier"] or "").strip().lower()
    # Explicit tier is a displayed label, still not proof of current payment.
    tier = tier_raw if tier_raw in {"free", "build", "amplify", "attract"} else "unknown"
    signals = {"premium_profile": data["premium_flag"] if isinstance(data["premium_flag"], bool) else None,
               "branded_profile": data["branded_flag"] if isinstance(data["branded_flag"], bool) else None,
               "gallery": bool(data["gallery"]) if isinstance(data["gallery"], list) else None,
               "video_testimonials": bool(data["video_testimonials"]) if isinstance(data["video_testimonials"], list) else None}
    if tier == "unknown" and any(signals[k] is True for k in ("premium_profile", "branded_profile")):
        tier = "paid_unknown"
    if tier == "free" and any(signals[k] is True for k in ("premium_profile", "branded_profile")):
        tier = "unknown"
        conflicts.append("tier_and_features")
    paid = True if tier in {"build", "amplify", "attract", "paid_unknown"} else False if tier == "free" else None
    agency = str(data["agency"] or "")
    franchise = next((name for name, pattern in config["franchise_patterns"].items()
                      if re.search(pattern, agency, re.I)), "Other / unclassified" if agency else "UNKNOWN")

    properties = []
    for p in data["properties"] if isinstance(data["properties"], list) else []:
        if not isinstance(p, dict):
            continue
        sold_date, _ = day(p.get("soldDate", ""), as_of)
        properties.append({"property_id": str(p.get("id", p.get("url", ""))),
                           "sold_date": sold_date, "sold_price": number(p.get("soldPrice")),
                           "days_on_market": number(p.get("daysOnMarket")),
                           "source": evidence["properties"]})
    # Public property cards: require an explicit 'Sold' label, never use guide prices.
    seen_cards = set()
    for n in sections["properties"]:
        if n.tag != "a" or "/property/" not in n.attrs.get("href", ""):
            continue
        card = n.parent
        for _ in range(4):
            if card is None or card.tag in {"main", "body", "root"}:
                break
            text = " ".join(card.text().split())
            links = {c.attrs.get("href") for c in card.walk() if c.tag == "a" and "/property/" in c.attrs.get("href", "")}
            if len(links) == 1 and re.search(r"\bSold\b", text):
                key = n.attrs["href"]
                match = re.search(r"\bSold\s+([A-Za-z]+ \d{1,2}, \d{4})", text)
                price = re.search(r"(?<![\w])\$([\d,]+(?:\.\d+)?[km]?)", text, re.I)
                if key not in seen_cards:
                    seen_cards.add(key)
                    properties.append({"property_id": key, "sold_date": day(match[1], as_of)[0] if match else None,
                                       "sold_price": number(price[1]) if price and not re.search(r"guide|range", text, re.I) else None,
                                       "days_on_market": None, "source": "html:properties/sold-card"})
                break
            card = card.parent
    prop_text = " ".join(c for n in sections["properties"] for c in n.children if isinstance(c, str))
    m = re.search(r"has ([\d,]+) properties for sale and sold ([\d,]+) properties in the last 12 months", prop_text)
    if m:
        for key, raw in (("for_sale", m[1]), ("sold_12m", m[2])):
            if data[key] is None and key not in conflicts:
                data[key], evidence[key] = number(raw), "html:properties/summary"
    reviews_count = number(data["review_count"])
    for row in review_dates + properties:
        row["source_url"] = rec["url"]
    days_since = (as_of - dt.date.fromisoformat(most_recent["date"])).days if most_recent else None
    # Old visible reviews do not prove all reviews are old: label only what we see.
    activity = ("recent_review_observed" if days_since is not None and days_since <= config["dormant_after_days"]
                else "only_old_reviews_observed" if days_since is not None else "no_reviews" if reviews_count == 0 else "unknown")
    return {
        "agent_id": rec["code"], "name": data["name"], "url": rec["url"],
        "observed_at": rec["fetched_at"], "page": rec["page"], "state": state,
        "agency": agency, "agency_code": data["agency_code"], "franchise": franchise,
        "tier": tier, "paid_proxy": paid, "tier_confidence": "explicit_label" if tier_raw == tier else "feature_proxy" if paid else "unknown",
        "signals": signals, "review_count": reviews_count, "rating": number(data["rating"]),
        "latest_observed_review": most_recent["date"] if most_recent else None,
        "review_date_precision": most_recent["precision"] if most_recent else None,
        "days_since_observed_review": days_since, "activity": activity,
        "review_dates": review_dates, "review_history_complete": False,
        "awards": data["awards"] if isinstance(data["awards"], list) else None,
        "leaderboards": data["leaderboards"] if isinstance(data["leaderboards"], list) else None,
        "properties": properties, "property_history_complete": False,
        "sold_12m": number(data["sold_12m"]), "for_sale": number(data["for_sale"]),
        "average_sale_price": number(data["average_sale_price"]),
        "median_days_on_market": number(data["median_days_on_market"]),
        "evidence": evidence, "conflicts": sorted(set(conflicts)),
        "source_sha256": hashlib.sha256(json.dumps(rec, sort_keys=True).encode()).hexdigest(),
    }
