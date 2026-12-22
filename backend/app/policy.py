from datetime import timedelta
from math import asin, cos, radians, sin, sqrt
from statistics import median
from .schemas import Settings, ListingInput, Card, Comparable, now


def distance_km(a, b, c, d):
    x, y = radians(c-a), radians(d-b)
    h = sin(x/2)**2 + cos(radians(a))*cos(radians(c))*sin(y/2)**2
    return 6371.0088 * 2 * asin(sqrt(min(1, h)))


def geography(listing: ListingInput, settings: Settings):
    if listing.latitude is None or listing.longitude is None or listing.uncertainty_km is None:
        return None, "unknown_location"
    distance = distance_km(settings.latitude, settings.longitude, listing.latitude, listing.longitude)
    if distance > settings.radius + 1e-8:
        return distance, "outside_radius"
    if distance + listing.uncertainty_km > settings.radius + 1e-8:
        return distance, "uncertain_boundary"
    return distance, "verified"


def identity(card: Card):
    return tuple(str(getattr(card, field)).casefold().strip() for field in (
        "catalog_id", "name", "set_name", "collector_number", "language", "edition",
        "variant", "holo", "condition", "grading_company", "grade", "product_type"
    ))


def valuation(cards, evidence):
    individual = 0
    used = []
    confidence = 1.
    for card in cards:
        if not card.catalog_id or not card.language or not card.edition or not card.variant or not card.condition or card.confidence < .8:
            return None
        matches = [sale for sale in evidence if identity(sale.card) == identity(card)
                   and sale.kind == "completed_sale" and now()-timedelta(days=90) <= sale.sold_at <= now()]
        unique = {(sale.source, str(sale.url), sale.sold_at, sale.amount_cad): sale for sale in matches}
        matches = list(unique.values())
        if len(matches) < 3:
            return None
        midpoint = median(sale.amount_cad for sale in matches)
        matches = [sale for sale in matches if .5 * midpoint <= sale.amount_cad <= 1.5 * midpoint]
        if len(matches) < 3:
            return None
        values = sorted(sale.amount_cad for sale in matches)
        individual += median(values) * .9 * card.quantity
        confidence = min(confidence, card.confidence, min(.95, .75 + .05*len(matches)))
        used.extend(sale.model_dump(mode="json") for sale in matches)
    if not cards:
        return None
    liquidation = individual * (.85 if sum(c.quantity for c in cards) > 1 else 1)
    return {"individual_value": round(individual, 2), "market_value": round(liquidation, 2),
            "confidence": confidence, "evidence": used, "method": "90-day exact completed sales, median less 10%, collection discount 15%"}


def economics(value, price, distance, settings):
    fees = value * settings.selling_fee
    transport = distance * 2 * settings.transportation_per_km
    acquisition = price + transport
    profit = value - acquisition - fees - settings.shipping - settings.other_expenses
    return {"price": price, "resale": value, "fees": round(fees, 2),
            "transport": round(transport, 2), "shipping": settings.shipping,
            "profit": round(profit, 2), "roi": round(100 * profit / acquisition, 2) if acquisition else 0}


def maximum_offer(value, asking, distance, settings):
    fees = value * settings.selling_fee
    transport = 2 * distance * settings.transportation_per_km
    revenue = value - fees - settings.shipping - settings.other_expenses
    cap = min(value * settings.maximum_fraction, asking, settings.maximum_purchase,
              revenue - transport - settings.minimum_profit,
              revenue / (1 + settings.minimum_roi/100) - transport)
    return max(0, int(cap*100 + 1e-8)/100)


def assess_risk(listing, cards):
    text = (listing.title + " " + listing.description).lower()
    reasons = [word for word in ("replica", "proxy", "advance payment", "gift card", "wire transfer", "fake") if word in text]
    if any(c.confidence < .8 for c in cards):
        reasons.append("uncertain identity")
    return {"score": min(1, .1 + .4*len(reasons)), "reasons": reasons}
