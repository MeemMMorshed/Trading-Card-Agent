from sqlalchemy import select
from .db import Listing, Job, Preferences, Audit
from .schemas import Settings, ListingInput, now, Identification, Comparable
from .policy import geography, valuation, maximum_offer, economics, assess_risk
from .providers import identify, SimulationPricing, PokemonCatalogPricing


def settings(db, lock=False):
    stmt = select(Preferences).where(Preferences.id == 1)
    if lock:
        stmt = stmt.with_for_update()
    pref = db.scalar(stmt)
    return Settings.model_validate(pref.data) if pref else Settings()


def ingest(db, incoming: ListingInput):
    listing = db.scalar(select(Listing).where(Listing.provider == incoming.provider,
                                               Listing.external_id == incoming.external_id).with_for_update())
    data = incoming.model_dump(mode="json")
    if listing and incoming.provider in {"serpapi", "notification", "ebay"}:
        # Preserve operator-verified location while the provider's location and seller stay the same.
        if (listing.data.get("location_label") == incoming.location_label
                and listing.data.get("seller_reference") == incoming.seller_reference):
            for field in ("latitude", "longitude", "uncertainty_km"):
                data[field] = listing.data.get(field)
            if not data["description"]:
                data["description"] = listing.data.get("description", "")
    if listing and listing.data == data:
        return listing
    if listing:
        if listing.data["asking"] != incoming.asking:
            listing.history = listing.history + [{"asking": incoming.asking, "at": now().isoformat()}]
        price_only = {**listing.data, "asking": incoming.asking} == data
        listing.data = data
        listing.revision += 1
        if not price_only or not listing.result.get("manual_review"):
            listing.result = {}
        listing.status = "queued"
    else:
        listing = Listing(provider=incoming.provider, external_id=incoming.external_id, data=data,
                          history=[{"asking": incoming.asking, "at": now().isoformat()}])
        db.add(listing)
    db.flush()
    db.add(Job(listing_id=listing.id, revision=listing.revision))
    db.flush()
    return listing


def evaluate(db, listing, evidence=None, manual_identity=None):
    prefs = settings(db)
    data = ListingInput.model_validate(listing.data)
    distance, geo = geography(data, prefs)
    previous = listing.result or {}
    if previous.get("manual_review") and manual_identity is None:
        manual_identity = Identification.model_validate(previous["identification"])
        if evidence is None:
            evidence = [Comparable.model_validate(sale) for sale in previous["pricing_evidence"]]
    result = {"distance": distance, "geography": geo}
    listing.status = "rejected"
    listing.result = result
    if data.expires_at and data.expires_at <= now():
        result["reason"] = "Listing ended"
        return
    if not data.available:
        result["reason"] = "Listing unavailable"
        return
    if geo != "verified" or data.asking < prefs.minimum_asking:
        if (geo in {"unknown_location", "uncertain_boundary"}
                and data.provider in {"serpapi", "notification", "ebay"}
                and data.available and data.asking >= prefs.minimum_asking):
            listing.status = "review"
        return
    if not any(k.casefold() in (data.title + " " + data.description).casefold() for k in prefs.keywords):
        return
    identification = manual_identity or identify(db, data)
    if manual_identity:
        result["manual_review"] = True
    result["identification"] = identification.model_dump(mode="json")
    listing.status = "review"
    if not identification.complete or any(c.confidence < .8 for c in identification.cards):
        listing.result = dict(result)
        return
    if data.provider == "simulation":
        evidence = [sale for c in identification.cards for sale in SimulationPricing().prices(c)]
    elif evidence is None:
        import httpx
        try:
            evidence = [sale for card in identification.cards for sale in PokemonCatalogPricing().prices(card)]
        except (httpx.HTTPError, ValueError, KeyError):
            evidence = []
    result["pricing_evidence"] = [sale.model_dump(mode="json") for sale in (evidence or [])]
    market = valuation(identification.cards, evidence or [])
    result["valuation"] = market
    risk = assess_risk(data, identification.cards)
    result["risk"] = risk
    if market:
        value = market["market_value"]
        cap = maximum_offer(value, data.asking, distance, prefs)
        result["maximum_offer"] = cap
        result["economics"] = economics(value, cap, distance, prefs)
        if data.asking < value * .25:
            risk["score"] = max(.6, risk["score"])
            risk["reasons"].append("unusually low asking price")
        if cap > 0 and market["confidence"] >= prefs.minimum_confidence and risk["score"] <= prefs.maximum_risk and value < prefs.manual_verification_value:
            listing.status = "eligible"
            result["score"] = round(result["economics"]["profit"] * market["confidence"] / (1+distance) * (1-risk["score"]), 2)
    listing.result = dict(result)


def process(db, job):
    listing = db.scalar(select(Listing).where(Listing.id == job.listing_id).with_for_update())
    if not listing or listing.revision != job.revision:
        job.status = "superseded"
        return
    evaluate(db, listing)
    job.status = "done"
    db.add(Audit(action="listing_evaluated", data={"listing_id": listing.id, "status": listing.status}))
