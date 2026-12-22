"""Marketplace adapters, using only the providers' published APIs."""
import re
import logging
from urllib.parse import urlparse
import httpx
from pydantic import ValidationError
from sqlalchemy import func, select
from .config import config
from .db import Audit
from .schemas import ListingInput, Settings, now

logger = logging.getLogger(__name__)
# SerpApi authenticates via a query parameter. Do not log request URLs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
CANADIAN_PROVINCES = {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}


def listing_id_from_url(url):
    parsed = urlparse(str(url))
    match = re.fullmatch(r"/marketplace/item/(\d+)/?", parsed.path)
    if parsed.scheme == "https" and parsed.hostname in {"facebook.com", "www.facebook.com", "m.facebook.com"} and match:
        return match.group(1)
    return None


def normalize_serpapi(item):
    """SerpApi documents a city label, without verified item coordinates."""
    listing_id = str(item["listing_id"])
    if listing_id_from_url(item["link"]) != listing_id:
        raise ValueError("Invalid Marketplace listing link")
    location = item.get("location") or ""
    province = location.rsplit(",", 1)[-1].strip().upper()
    currency = str(item.get("currency") or "").upper()
    price = str(item.get("price") or "")
    if currency and currency != "CAD":
        raise ValueError("Non-CAD listing")
    if not currency and not (price.startswith(("CA$", "C$")) or
                             (price.startswith("$") and province in CANADIAN_PROVINCES)):
        raise ValueError("Unverified CAD currency")
    return ListingInput(
        provider="serpapi", external_id=listing_id, title=item["title"],
        asking=item["extracted_price"], url=f"https://www.facebook.com/marketplace/item/{listing_id}/",
        images=[item["thumbnail"]] if item.get("thumbnail") else [],
        description=item.get("description") or "",
        seller_reference=str((item.get("seller") or {}).get("id") or ""),
        location_label=location, published_at=item.get("listed_at"),
    )


class SerpApiProvider:
    def __init__(self, prefs: Settings, keyword: str):
        self.prefs = prefs
        self.keyword = keyword

    def discover(self):
        if not config.serpapi_ready:
            raise ValueError("SerpApi requires credentials and documented authorization")
        params = {
            "engine": "facebook_marketplace", "api_key": config.serpapi_api_key,
            "q": self.keyword, "lat": self.prefs.latitude, "lon": self.prefs.longitude,
            "radius": self.prefs.radius, "min_price": self.prefs.minimum_asking,
            "sort_by": "creation_time_descend", "delivery_method": "local_pick_up",
            "availability": "available", "no_cache": str(config.serpapi_no_cache).lower(),
        }
        try:
            response = httpx.get("https://serpapi.com/search.json", params=params, timeout=30)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            raise ValueError("SerpApi request failed or rate limited") from None
        if payload.get("error") or payload.get("search_metadata", {}).get("status") not in (None, "Success"):
            raise ValueError("SerpApi search failed")
        listings = []
        for item in payload.get("organic_results", []):
            try:
                listing = normalize_serpapi(item)
                if listing.asking >= self.prefs.minimum_asking:
                    listings.append(listing)
            except (ValidationError, KeyError, TypeError, ValueError):
                logger.info("Skipped Marketplace result with incomplete or invalid fields")
        return listings


def usage(db, action, *, monthly=True):
    query = select(func.count(Audit.id)).where(Audit.action == action)
    if monthly:
        month = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        query = query.where(Audit.created_at >= month)
    return db.scalar(query) or 0


def reserve_scan(db, prefs):
    """Persist a quota reservation before any network request."""
    if not config.serpapi_ready or not prefs.keywords:
        return None
    if usage(db, "serpapi_search") >= config.serpapi_monthly_limit:
        return None
    last = db.scalar(select(Audit).where(Audit.action == "serpapi_search").order_by(Audit.id.desc()).limit(1))
    if last:
        timestamp = last.created_at
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=now().tzinfo)
        if (now() - timestamp).total_seconds() < max(prefs.poll_seconds, config.serpapi_poll_seconds):
            return None
    keyword = prefs.keywords[usage(db, "serpapi_search", monthly=False) % len(prefs.keywords)]
    db.add(Audit(action="serpapi_search", data={"keyword": keyword}))
    return keyword


class ReduckProvider:
    """Use a user-paired Chrome device and the published seller messaging script."""
    base = "https://reduck.ai/api"

    @staticmethod
    def _headers():
        return {"X-API-Key": config.reduck_api_key, "Reduck-Version": "2026-12-11"}

    def submit(self, listing_id, message):
        if not config.reduck_ready or not re.fullmatch(r"\d+", listing_id):
            raise ValueError("Reduck is unavailable or the listing ID is invalid")
        response = httpx.post(
            self.base + "/scripts/reduck/facebook.com/message_marketplace_seller/runs",
            headers=self._headers(), timeout=35,
            json={"browser": "device", "device_id": config.reduck_device_id,
                  "args": {"listing": listing_id, "message": message, "send": True},
                  "wait_seconds": 25},
        )
        response.raise_for_status()
        return response.json()

    def get_run(self, run_id):
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", run_id):
            raise ValueError("Invalid Reduck run ID")
        response = httpx.get(self.base + "/runs/" + run_id, headers=self._headers(), timeout=15)
        response.raise_for_status()
        return response.json()
