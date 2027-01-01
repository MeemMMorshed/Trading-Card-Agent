from datetime import timedelta
import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import ebay
from app.api import Approval, MarketplaceAlert, import_ebay, prepare_message, record_ebay_offer
from app.config import config
from app.db import Base, Listing, Preferences, Job
from app.negotiation import approve, start
from app.pipeline import ingest, process
from app.schemas import Settings, now


def item():
    return {
        "itemId": "v1|123456789012|0",
        "title": "Pokémon cards",
        "itemWebUrl": "https://www.ebay.ca/itm/123456789012?tracking=example",
        "price": {"value": "150.00", "currency": "CAD"},
        "itemLocation": {"country": "CA", "city": "Toronto", "stateOrProvince": "ON"},
        "buyingOptions": ["BEST_OFFER", "FIXED_PRICE"],
        "itemEndDate": (now() + timedelta(days=2)).isoformat(),
    }


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Preferences(id=1, data=Settings().model_dump()))
        db.flush()
        yield db


def test_browse_filters_and_token_cache(monkeypatch):
    monkeypatch.setattr(config, "simulation", False)
    monkeypatch.setattr(config, "ebay_client_id", "test")
    monkeypatch.setattr(config, "ebay_client_secret", "secret")
    monkeypatch.setattr(ebay, "_token", None)
    calls = []

    def token(url, **args):
        calls.append(url)
        assert args["data"]["grant_type"] == "client_credentials"
        return httpx.Response(200, json={"access_token": "test-token", "expires_in": 7200},
                              request=httpx.Request("POST", url))

    def search(url, **args):
        assert args["headers"]["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_CA"
        assert args["headers"]["Authorization"] == "Bearer test-token"
        assert args["params"]["q"] == "pokemon cards"
        filters = args["params"]["filter"]
        for field in ("pickupCountry:CA", "pickupPostalCode:M5V1A1", "pickupRadius:10",
                      "pickupRadiusUnit:km", "deliveryOptions:{SELLER_ARRANGED_LOCAL_PICKUP}",
                      "price:[100..]", "priceCurrency:CAD"):
            assert field in filters
        records = [item(), {**item(), "price":{"currency":"USD","value":"150"}},
                   {**item(), "buyingOptions":["FIXED_PRICE"]},
                   {**item(), "price":{"currency":"CAD","value":"99"}}]
        return httpx.Response(200, json={"itemSummaries":records}, request=httpx.Request("GET",url))

    monkeypatch.setattr(ebay.httpx, "post", token)
    monkeypatch.setattr(ebay.httpx, "get", search)
    provider = ebay.EbayProvider(Settings(ebay_postal_code="m5v 1a1"))
    for _ in range(2):
        listings = provider.search("pokemon cards")
        assert len(listings) == 1
        assert str(listings[0].url) == "https://www.ebay.ca/itm/123456789012"
    assert len(calls) == 1


def test_ebay_review_and_price_changes(db):
    data = ebay.normalize(item())
    listing = ingest(db, data)
    process(db, db.scalar(select(Job)))
    assert listing.status == "review"
    assert listing.result["geography"] == "unknown_location"
    assert ingest(db, data).revision == 1
    ingest(db, data.model_copy(update={"asking": 110}))
    assert listing.revision == 2
    assert [row["asking"] for row in listing.history] == [150, 110]


def test_manual_offer_is_only_recorded_after_operator_action(db):
    alert = MarketplaceAlert(url=item()["itemWebUrl"], title="Pokémon cards", asking=150)
    listing = db.get(Listing, import_ebay(alert, db)["id"])
    listing.data = {**listing.data, "latitude":43.65, "longitude":-79.38, "uncertainty_km":1}
    listing.status = "eligible"
    listing.result = {"valuation":{"confidence":.95,"market_value":300},"risk":{"score":.1}}
    conversation = start(db, listing)
    approval = Approval(pending_id=conversation.state["pending"]["id"])
    draft = prepare_message(conversation.id, approval, db)
    assert draft["url"] == "https://www.ebay.ca/itm/123456789012"
    assert draft["amount"] <= 150
    assert conversation.status == "proposed"
    with pytest.raises(ValueError, match="approval on eBay"):
        approve(db, conversation, pending_id=approval.pending_id)
    record_ebay_offer(conversation.id, approval, db)
    assert conversation.status == "awaiting_seller"
    with pytest.raises(ValueError, match="No pending"):
        record_ebay_offer(conversation.id, approval, db)


def test_invalid_ebay_links_and_expired_listings(db):
    with pytest.raises(ValueError):
        ebay.canonical_url("https://example.com/itm/123456789012")
    listing = ingest(db, ebay.normalize({**item(), "itemEndDate":now().isoformat()}))
    process(db, db.scalar(select(Job)))
    assert listing.status == "rejected"
    assert listing.result["reason"] == "Listing ended"


def test_worker_refreshes_older_items_and_reports_scan(monkeypatch):
    from app import worker
    from app.api import integrations
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(worker, "Session", factory)
    monkeypatch.setattr(worker.scan, "delay", lambda: None)
    monkeypatch.setattr(config, "simulation", False)
    monkeypatch.setattr(config, "ebay_client_id", "test")
    monkeypatch.setattr(config, "ebay_client_secret", "secret")
    with factory.begin() as db:
        prefs = Settings(ebay_postal_code="M5V1A1", keywords=["pokemon cards"])
        db.add(Preferences(id=1, data=prefs.model_dump()))
        listing = ingest(db, ebay.normalize(item()))
        process(db, db.scalar(select(Job)))

    def request(self, path, params=None):
        if path == "item_summary/search":
            return {"itemSummaries":[]}
        assert path == "item/v1%7C123456789012%7C0"
        return {**item(), "price":{"value":"120", "currency":"CAD"}}

    monkeypatch.setattr(ebay.EbayProvider, "request", request)
    worker.ebay_scan.run()
    with factory.begin() as db:
        listing = db.get(Listing, listing.id)
        assert listing.data["asking"] == 120
        assert listing.revision == 2
        assert listing.status == "queued"
        report = integrations(db)["ebay"]["last_scan"]
        assert report["status"] == "success"
        assert report["matches"] == 0
        assert report["refreshed"] == 1


def test_refresh_flags_unavailable_items(monkeypatch, db):
    provider = ebay.EbayProvider(Settings())
    data = ebay.normalize(item())
    monkeypatch.setattr(provider, "request", lambda path: {
        **item(), "estimatedAvailabilities": [{"estimatedAvailabilityStatus":"OUT_OF_STOCK"}],
    })
    listing = ingest(db, provider.refresh(data))
    process(db, db.scalar(select(Job)))
    assert listing.status == "rejected"
    assert listing.result["reason"] == "Listing unavailable"
