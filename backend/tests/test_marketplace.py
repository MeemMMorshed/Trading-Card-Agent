from uuid import uuid4
import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from app import delivery, marketplace
from app.config import config
from app.db import Base, Preferences, Listing, Conversation, Audit
from app.schemas import Settings
from app.pipeline import ingest, evaluate, settings
from app.negotiation import approve


@pytest.fixture
def session_factory(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as db:
        db.add(Preferences(id=1, data=Settings().model_dump()))
    monkeypatch.setattr(delivery, "Session", factory)
    return factory


@pytest.fixture
def provider_keys(monkeypatch):
    for field, value in {
        "simulation":False, "serpapi_api_key":"test", "serpapi_authorization_reference":"test",
        "serpapi_monthly_limit":250, "reduck_api_key":"test", "reduck_authorization_reference":"test",
        "reduck_device_id":str(uuid4()), "reduck_run_limit":100,
    }.items():
        monkeypatch.setattr(config, field, value)


def result():
    return {"listing_id":"1234","link":"https://www.facebook.com/marketplace/item/1234/",
            "title":"Pokémon cards","price":"$150","extracted_price":150,
            "location":"Toronto, ON","listed_at":"2026-12-21T00:00:00Z",
            "seller":{"id":"seller","name":"Not stored"},
            "thumbnail":"https://example.com/card.jpg"}


def test_search_filters_and_unknown_location(monkeypatch, provider_keys, session_factory):
    def fetch(url, params, timeout):
        assert params["q"]=="pokemon cards"
        assert params["radius"]==10
        assert params["min_price"]==100
        assert params["sort_by"]=="creation_time_descend"
        assert params["no_cache"]=="false"
        return httpx.Response(200, json={"search_metadata":{"status":"Success"},"organic_results":[result()]},
                              request=httpx.Request("GET",url))
    monkeypatch.setattr(marketplace.httpx, "get", fetch)
    listings = marketplace.SerpApiProvider(Settings(), "pokemon cards").discover()
    assert listings[0].latitude is None
    with session_factory.begin() as db:
        item = ingest(db, listings[0])
        evaluate(db, item)
        assert item.status == "review"
        assert item.result["geography"] == "unknown_location"
        item.data = {**item.data, "latitude":43.65,"longitude":-79.38,"uncertainty_km":1}
        reduced = listings[0].model_copy(update={"asking":125})
        updated = ingest(db, reduced)
        assert updated.id == item.id
        assert updated.data["latitude"] == 43.65
        assert [h["asking"] for h in updated.history] == [150, 125]


def test_foreign_currency_and_invalid_url():
    with pytest.raises(ValueError):
        marketplace.normalize_serpapi({**result(),"location":"Buffalo, NY"})
    with pytest.raises(ValueError):
        marketplace.normalize_serpapi({**result(),"link":"https://example.com/marketplace/item/1234/"})


def test_free_quota(monkeypatch, provider_keys, session_factory):
    monkeypatch.setattr(config,"serpapi_monthly_limit",1)
    with session_factory.begin() as db:
        assert marketplace.reserve_scan(db,settings(db,lock=True)) == "pokemon"
    with session_factory.begin() as db:
        assert marketplace.reserve_scan(db,settings(db,lock=True)) is None


def test_provider_requires_authorization(monkeypatch, provider_keys):
    monkeypatch.setattr(config,"serpapi_authorization_reference","")
    monkeypatch.setattr(config,"reduck_authorization_reference","")
    assert not config.serpapi_ready
    assert not config.reduck_ready
    with pytest.raises(ValueError):
        marketplace.SerpApiProvider(Settings(),"pokemon").discover()
    with pytest.raises(ValueError):
        marketplace.ReduckProvider().submit("1234","hello")


def make_conversation(factory):
    with factory.begin() as db:
        data = marketplace.normalize_serpapi(result()).model_copy(update={
            "latitude":43.65,"longitude":-79.38,"uncertainty_km":1})
        listing = ingest(db,data)
        listing.status = "eligible"
        listing.result = {"valuation":{"confidence":.95,"market_value":300},"risk":{"score":.1}}
        conversation = Conversation(listing_id=listing.id,status="proposed",reserved=100,
            state={"pending":{"id":"approval","message":"Offer CAD 100","offer":100},
                   "asking":150,"history":[],"offers":[]})
        db.add(conversation)
    return conversation.id


def test_approved_delivery_once(monkeypatch,provider_keys,session_factory):
    cid = make_conversation(session_factory)
    calls = []
    def submit(self, listing_id, message):
        calls.append((listing_id,message))
        return {"id":str(uuid4()),"finished_at":"now","status":"success","result":{"result":{
            "sent":True,"listingId":listing_id,"typedMessage":message}}}
    monkeypatch.setattr(marketplace.ReduckProvider,"submit",submit)
    with session_factory.begin() as db:
        c = db.get(Conversation,cid)
        with pytest.raises(ValueError):
            approve(db,c,pending_id="wrong")
        approve(db,c,pending_id="approval")
        assert c.status=="send_queued"
    delivery.send_queued(cid)
    delivery.send_queued(cid)
    with session_factory() as db:
        c=db.get(Conversation,cid)
        assert c.status=="awaiting_seller"
        assert c.state["offers"]==[100]
    assert calls==[("1234","Offer CAD 100")]


def test_emergency_stop_after_approval(monkeypatch,provider_keys,session_factory):
    cid=make_conversation(session_factory)
    with session_factory.begin() as db:
        approve(db, db.get(Conversation,cid),pending_id="approval")
    with session_factory.begin() as db:
        db.get(Preferences,1).data=Settings(emergency_stop=True).model_dump()
    monkeypatch.setattr(marketplace.ReduckProvider,"submit",lambda *args:pytest.fail("Unexpected send"))
    delivery.send_queued(cid)
    with session_factory() as db:
        assert db.get(Conversation,cid).status=="review"


def test_ambiguous_delivery_is_not_retried(monkeypatch,provider_keys,session_factory):
    cid=make_conversation(session_factory)
    calls=[]
    def submit(*args):
        calls.append(1)
        raise httpx.ReadTimeout("test")
    monkeypatch.setattr(marketplace.ReduckProvider,"submit",submit)
    with session_factory.begin() as db:
        approve(db,db.get(Conversation,cid),pending_id="approval")
    delivery.send_queued(cid)
    delivery.send_queued(cid)
    with session_factory() as db:
        assert db.get(Conversation,cid).status=="delivery_unknown"
        assert marketplace.usage(db,"reduck_submission",monthly=False)==1
    assert calls==[1]


def test_pending_run_poll_never_resubmits(monkeypatch,provider_keys,session_factory):
    cid=make_conversation(session_factory)
    run_id=str(uuid4())
    monkeypatch.setattr(marketplace.ReduckProvider,"submit",lambda *args:{"id":run_id})
    with session_factory.begin() as db:
        approve(db,db.get(Conversation,cid),pending_id="approval")
    delivery.send_queued(cid)
    monkeypatch.setattr(marketplace.ReduckProvider,"submit",lambda *args:pytest.fail("Unexpected retry"))
    monkeypatch.setattr(marketplace.ReduckProvider,"get_run",lambda *args:{
        "id":run_id,"finished_at":"now","status":"success","result":{"result":{
            "sent":True,"listingId":"1234","typedMessage":"Offer CAD 100"}}})
    delivery.check_pending(cid)
    with session_factory() as db:
        assert db.get(Conversation,cid).status=="awaiting_seller"


def test_alert_reimport_retains_verification_and_updates_price(session_factory):
    from app.api import MarketplaceAlert, LocationVerification, import_marketplace_alert, verify_location

    with session_factory.begin() as db:
        alert = MarketplaceAlert(
            url="https://m.facebook.com/marketplace/item/5432/?ref=notification",
            title="Pokémon cards", asking=150, location_label="Toronto, ON",
        )
        imported = import_marketplace_alert(alert, db)
        item = db.get(Listing, imported["id"])
        assert item.data["url"] == "https://www.facebook.com/marketplace/item/5432/"
        evaluate(db, item)
        assert item.status == "review"
        assert item.result["geography"] == "unknown_location"

        verify_location(item.id, LocationVerification(
            latitude=43.65, longitude=-79.38, uncertainty_km=1, description="Verified description",
        ), db)
        revision = item.revision
        assert import_marketplace_alert(alert, db)["id"] == item.id
        assert item.revision == revision

        price_drop = alert.model_copy(update={"asking":125, "location_label":""})
        import_marketplace_alert(price_drop, db)
        assert item.data["latitude"] == 43.65
        assert item.data["description"] == "Verified description"
        assert [event["asking"] for event in item.history] == [150, 125]

        relocated = alert.model_copy(update={"location_label":"Hamilton, ON"})
        import_marketplace_alert(relocated, db)
        assert item.data["latitude"] is None


def test_alert_requires_direct_marketplace_item_link(session_factory):
    from app.api import MarketplaceAlert, import_marketplace_alert

    with session_factory.begin() as db:
        with pytest.raises(ValueError, match="direct Facebook Marketplace"):
            import_marketplace_alert(MarketplaceAlert(
                url="https://example.com/marketplace/item/5432/",
                title="Pokémon cards", asking=150,
            ), db)


def test_operator_review_without_llm(monkeypatch, session_factory):
    from app.api import manual_review, prepare_message, Approval, PickupPlan, plan_pickup
    from app.review import ManualReview
    from app.negotiation import start, seller_event, purchase
    from app.schemas import now, SellerEvent
    from app.pipeline import process
    from app.db import Job

    monkeypatch.setattr(config, "llm_api_key", "")
    with session_factory.begin() as db:
        data = marketplace.normalize_serpapi(result()).model_copy(update={
            "latitude":43.65, "longitude":-79.38, "uncertainty_km":1})
        listing = ingest(db, data)
        evaluate(db, listing)
        assert listing.status == "review"
        review = ManualReview(
            revision=listing.revision, name="Charizard", catalog_id="base1-4",
            collector_number="4", set_name="Base Set", language="English", edition="Unlimited",
            variant="holo", holo="holo", condition="graded", grading_company="PSA", grade=6,
            confirmed=True, sales=[{"source":"Test auction", "url":f"https://example.com/{i}",
                                    "amount_cad":amount, "sold_on":now().date()}
                                   for i, amount in enumerate([290, 300, 310])])
        manual_review(listing.id, review, db)
        assert listing.status == "eligible"
        assert listing.result["valuation"]["market_value"] == 270
        assert listing.result["maximum_offer"] == 150
        with pytest.raises(ValueError, match="current"):
            manual_review(listing.id, review, db)

        ingest(db, data.model_copy(update={"asking":125}))
        process(db, db.scalar(select(Job).where(Job.revision == listing.revision)))
        assert listing.result["maximum_offer"] == 125
        conversation = start(db, listing)
        assert conversation.state["pending"]["offer"] <= 125
        approval = Approval(pending_id=conversation.state["pending"]["id"])
        draft = prepare_message(conversation.id, approval, db)
        assert draft["url"] == result()["link"]
        assert draft["message"] == conversation.state["pending"]["message"]
        assert conversation.status == "proposed"
        with pytest.raises(ValueError, match="changed"):
            prepare_message(conversation.id, Approval(pending_id="stale"), db)
        with pytest.raises(ValueError, match="manual sending"):
            approve(db, conversation, pending_id=conversation.state["pending"]["id"])
        approve(db, conversation, manual_confirmation=True)
        assert conversation.status == "awaiting_seller"
        seller_event(db, conversation, SellerEvent(event_id="counter", message="Could you do 140?", asking=140))
        assert conversation.status == "proposed"
        assert conversation.state["current_offer"] < conversation.state["pending"]["offer"] <= 125
        assert conversation.reserved == 125
        approve(db, conversation, manual_confirmation=True)
        agreed = conversation.state["current_offer"]
        seller_event(db, conversation, SellerEvent(event_id="yes", message="Accepted", asking=agreed, accepted=True))
        assert conversation.status == "deal_accepted"
        assert conversation.reserved == agreed
        agreement = conversation.state["agreement"]
        assert agreement["price"] == agreed
        assert agreement["economics"]["price"] == agreed
        assert agreement["economics"]["profit"] > listing.result["economics"]["profit"]
        plan = PickupPlan(day=now().date(), local_time="14:00", location="Public library")
        plan_pickup(conversation.id, plan, db)
        assert conversation.state["pickup"]["location"] == "Public library"
        assert conversation.status == "deal_accepted"
        assert conversation.reserved == agreed
        assert "Public library" not in str(conversation.state["history"])
        assert purchase(db, conversation).amount == agreed
        assert conversation.reserved == 0


def test_operator_review_requires_distinct_sales():
    from app.review import ManualReview
    from app.schemas import now
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="distinct source URL"):
        ManualReview(
            revision=1, name="Charizard", catalog_id="base1-4", collector_number="4",
            set_name="Base Set", language="English", edition="Unlimited", variant="holo",
            holo="holo", condition="near mint", confirmed=True,
            sales=[{"source":"Test auction", "url":f"https://example.com/1?ref={i}",
                    "amount_cad":300, "sold_on":now().date()} for i in range(3)])
