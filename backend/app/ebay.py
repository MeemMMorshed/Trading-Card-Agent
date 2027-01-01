"""Read-only eBay Canada Browse integration."""
import logging
import re
from time import monotonic
from urllib.parse import urlsplit, quote

import httpx
from pydantic import ValidationError

from .config import config
from .schemas import ListingInput, Settings, now

logger = logging.getLogger(__name__)
API = "https://api.ebay.com"
_token = None
_expires = 0.0


def application_token():
    global _token, _expires
    if _token and monotonic() < _expires:
        return _token
    response = httpx.post(
        API + "/identity/v1/oauth2/token",
        auth=(config.ebay_client_id, config.ebay_client_secret),
        data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"},
        timeout=15,
    )
    response.raise_for_status()
    body = response.json()
    _token = body["access_token"]
    _expires = monotonic() + max(0, int(body["expires_in"]) - 60)
    return _token


def canonical_url(url):
    parsed = urlsplit(str(url))
    match = re.fullmatch(r"/itm/(?:[^/]+/)?(\d{9,15})/?", parsed.path)
    if parsed.scheme != "https" or parsed.hostname not in {"www.ebay.ca", "ebay.ca", "www.ebay.com", "ebay.com"} or not match:
        raise ValueError("Use a direct eBay item link")
    return "https://www.ebay.ca/itm/" + match.group(1)


def normalize(item):
    location = item.get("itemLocation") or {}
    price = item["price"]
    if price["currency"] != "CAD" or location.get("country") != "CA" or (
            item.get("convertedFromCurrency") or price.get("convertedFromCurrency")):
        raise ValueError("Only Canadian listings priced in CAD are supported")
    if "BEST_OFFER" not in item.get("buyingOptions", []):
        raise ValueError("Listing does not support Best Offer")
    url = canonical_url(item["itemWebUrl"])
    item_id = item["itemId"]
    if not re.fullmatch(r"v1\|\d+\|0", item_id) or item_id.split("|")[1] != url.rsplit("/", 1)[-1]:
        raise ValueError("eBay item ID does not match the URL")
    image = (item.get("image") or {}).get("imageUrl")
    return ListingInput(
        provider="ebay", external_id=item_id, title=item["title"], asking=price["value"],
        description=item.get("shortDescription") or "", url=url, images=[image] if image else [],
        location_label=", ".join(filter(None, (location.get("city"), location.get("stateOrProvince"),
                                               location.get("postalCode")))),
        published_at=item.get("itemCreationDate"), expires_at=item.get("itemEndDate"),
        seller_reference=(item.get("seller") or {}).get("username", ""),
    )


class EbayProvider:
    def __init__(self, prefs: Settings):
        self.prefs = prefs

    def request(self, path, params=None):
        global _token
        if not config.ebay_ready or not self.prefs.ebay_postal_code:
            raise ValueError("eBay requires approved production keys and a Canadian pickup postal code")
        response = httpx.get(
            API + "/buy/browse/v1/" + path,
            headers={"Authorization": "Bearer " + application_token(), "X-EBAY-C-MARKETPLACE-ID": "EBAY_CA"},
            params=params, timeout=20,
        )
        if response.status_code == 401:
            _token = None
        response.raise_for_status()
        return response.json()

    def search(self, keyword):
        filters = [
            "pickupCountry:CA", "pickupPostalCode:" + self.prefs.ebay_postal_code,
            f"pickupRadius:{self.prefs.radius:g}", "pickupRadiusUnit:km",
            "deliveryOptions:{SELLER_ARRANGED_LOCAL_PICKUP}",
            f"price:[{self.prefs.minimum_asking:g}..]", "priceCurrency:CAD",
        ]
        payload = self.request("item_summary/search", {
            "q": keyword, "filter": ",".join(filters), "sort": "newlyListed", "limit": 50,
        })
        if not isinstance(payload, dict) or "errors" in payload or not isinstance(payload.get("itemSummaries", []), list):
            raise ValueError("Invalid eBay search response")
        listings = []
        for item in payload.get("itemSummaries", []):
            try:
                listing = normalize(item)
                if listing.asking >= self.prefs.minimum_asking and (
                        not listing.expires_at or listing.expires_at > now()):
                    listings.append(listing)
            except (KeyError, TypeError, ValueError, ValidationError):
                logger.debug("Skipped unsupported or invalid eBay item")
        return listings


    def refresh(self, previous: ListingInput):
        """Check a tracked item even when it falls outside the newest search results."""
        if previous.expires_at and previous.expires_at <= now():
            return previous.model_copy(update={"available": False})
        item = self.request("item/" + quote(previous.external_id, safe=""))
        if item.get("itemId") != previous.external_id:
            raise ValueError("Unexpected eBay item ID")
        if ("BEST_OFFER" not in item.get("buyingOptions", [])
                or any(row.get("estimatedAvailabilityStatus") == "OUT_OF_STOCK"
                       for row in item.get("estimatedAvailabilities", []))):
            return previous.model_copy(update={"available": False})
        current = normalize(item)
        if not current.description:
            current.description = previous.description
        if not current.published_at:
            current.published_at = previous.published_at
        if not current.expires_at:
            current.expires_at = previous.expires_at
        if current.expires_at and current.expires_at <= now():
            current.available = False
        return current
