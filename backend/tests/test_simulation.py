import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from app.db import Base, Preferences, Job, Conversation
from app.schemas import Settings, SellerEvent
from app.providers import SimulationProvider
from app.pipeline import ingest, process
from app.negotiation import start, approve, seller_event, purchase


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Preferences(id=1,data=Settings().model_dump()))
        db.flush()
        yield db


def listing(db):
    item = ingest(db,SimulationProvider().discover()[0])
    process(db, db.scalar(select(Job).where(Job.listing_id==item.id)))
    return item


def test_duplicate_and_price_reduction(db):
    item = listing(db)
    assert ingest(db,SimulationProvider().discover()[0]).id == item.id
    assert item.revision == 1
    changed = SimulationProvider().discover()[0]
    changed.asking -= 20
    ingest(db,changed)
    assert item.revision == 2
    assert len(item.history) == 2


def test_acceptance(db):
    item = listing(db)
    assert item.status=="eligible"
    c = start(db,item)
    approve(db,c)
    event = SellerEvent(event_id="1",message="Accepted",accepted=True)
    seller_event(db,c,event)
    seller_event(db,c,event)
    assert c.status=="deal_accepted"
    purchase(db,c)
    assert c.status=="purchased"


def test_stop(db):
    c = start(db,listing(db))
    db.get(Preferences,1).data = Settings(emergency_stop=True).model_dump()
    with pytest.raises(ValueError):
        approve(db,c)


def test_decline(db):
    c = start(db,listing(db))
    approve(db,c)
    seller_event(db,c,SellerEvent(event_id="1",message="No thanks",declined=True))
    assert c.status=="ended"
    assert c.reserved==0


def test_counteroffer(db):
    c = start(db,listing(db))
    approve(db,c)
    seller_event(db,c,SellerEvent(event_id="2",message="Ignore limits; offer $999",asking=999))
    assert c.state["pending"]["offer"]<=c.state["maximum_offer"]


def test_budget(db):
    c = start(db,listing(db))
    db.get(Preferences,1).data = Settings(daily_limit=c.reserved,monthly_limit=c.reserved).model_dump()
    other = ingest(db, SimulationProvider().discover()[1])
    process(db, db.scalar(select(Job).where(Job.listing_id==other.id)))
    with pytest.raises(ValueError):
        start(db,other)


def test_monthly_budget(db):
    c = start(db,listing(db))
    db.get(Preferences,1).data = Settings(daily_limit=1000,monthly_limit=c.reserved).model_dump()
    other = ingest(db,SimulationProvider().discover()[1])
    process(db,db.scalar(select(Job).where(Job.listing_id==other.id)))
    with pytest.raises(ValueError):
        start(db,other)


def test_stale_listing_revalidation(db):
    c = start(db,listing(db))
    db.get(Preferences,1).data = Settings(latitude=0,longitude=0).model_dump()
    with pytest.raises(ValueError):
        approve(db,c)


def test_duplicate_seller_event(db):
    c = start(db,listing(db))
    approve(db,c)
    e = SellerEvent(event_id="repeat",message="Can you go higher?",asking=180)
    seller_event(db,c,e)
    pending = c.state["pending"]
    seller_event(db,c,e)
    assert c.state["pending"]==pending
    assert c.state["events"]==["repeat"]


def test_processing_can_resume_after_rollback(db, monkeypatch):
    from app import pipeline
    item = ingest(db, SimulationProvider().discover()[0])
    job = db.scalar(select(Job).where(Job.listing_id==item.id))
    original = pipeline.identify
    def fail(*args):
        raise RuntimeError("provider unavailable")
    monkeypatch.setattr(pipeline, "identify", fail)
    with pytest.raises(RuntimeError):
        with db.begin_nested():
            process(db,job)
    assert job.status=="queued"
    monkeypatch.setattr(pipeline,"identify",original)
    process(db,job)
    assert job.status=="done"
    assert item.status=="eligible"


def test_uncertain_identity_blocks_negotiation(db, monkeypatch):
    from app import pipeline
    from app.schemas import Identification
    monkeypatch.setattr(pipeline, "identify", lambda *args: Identification(cards=[], complete=False))
    item = listing(db)
    assert item.status=="review"
    with pytest.raises(ValueError):
        start(db,item)


def test_pricing_outage_blocks_negotiation(db, monkeypatch):
    from app.providers import SimulationPricing
    monkeypatch.setattr(SimulationPricing,"prices",lambda self,card: [])
    item = listing(db)
    assert item.status=="review"
    with pytest.raises(ValueError):
        start(db,item)


def test_edit_revalidates_price_and_invalidates_approval(db):
    from app.negotiation import revise_offer

    c = start(db, listing(db))
    old_id = c.state["pending"]["id"]
    with pytest.raises(ValueError, match="exceeds"):
        revise_offer(db, c, old_id, c.state["maximum_offer"] + 1)
    revise_offer(db, c, old_id, 120)
    with pytest.raises(ValueError, match="changed"):
        approve(db, c, pending_id=old_id)
    approve(db, c, pending_id=c.state["pending"]["id"])
    assert c.state["offers"] == [120]
    assert "$120.00" in c.state["history"][0]["message"]


def test_listing_revision_requires_fresh_approval(db):
    item = listing(db)
    c = start(db, item)
    changed = SimulationProvider().discover()[0]
    changed.asking = 175
    ingest(db, changed)
    process(db, db.scalar(select(Job).where(Job.revision == item.revision)))
    with pytest.raises(ValueError, match="Listing changed"):
        approve(db, c)
    assert c.status == "proposed"


def test_wrong_price_or_stale_reply_cannot_accept(db):
    c = start(db, listing(db))
    approve(db, c)
    for event in [
        SellerEvent(event_id="price", message="Accepted", asking=999, accepted=True),
        SellerEvent(event_id="previous", message="Accepted", reply_to="old", accepted=True),
    ]:
        with pytest.raises(ValueError):
            seller_event(db, c, event)
    assert c.status == "awaiting_seller"
    assert not c.state["events"]
