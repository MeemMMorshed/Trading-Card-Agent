import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import automation
from app.config import config
from app.db import Base, Conversation, Job, Listing, Preferences, Purchase
from app.negotiation import budget, start
from app.pipeline import ingest, process, settings
from app.providers import SimulationProvider
from app.schemas import Settings


@pytest.fixture
def factory(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(config, "simulation", True)
    monkeypatch.setattr(automation, "Session", session)
    with session.begin() as db:
        db.add(Preferences(id=1, data=Settings(mode="autonomous", notifications=False).model_dump()))
        for sample in SimulationProvider().discover():
            ingest(db, sample)
        for job in db.scalars(select(Job)):
            process(db, job)
    return session


def test_unattended_turns_are_persistent_and_stop_before_purchase(factory):
    for _ in range(5):
        automation.run_simulation()
    with factory() as db:
        rows = db.scalars(select(Conversation).order_by(Conversation.listing_id)).all()
        assert [row.status for row in rows] == ["deal_accepted", "ended"]
        accepted, declined = rows
        assert len(accepted.state["offers"]) == 2
        assert len(accepted.state["events"]) == 2
        assert accepted.reserved == accepted.state["current_offer"]
        assert declined.reserved == 0
        assert not db.scalars(select(Purchase)).all()
        assert budget(db, settings(db)) == 500
        assert budget(db, settings(db), simulation=True) == 500 - accepted.reserved


def test_stop_and_mode_changes_suspend_autonomy(factory):
    automation.run_simulation()
    with factory.begin() as db:
        db.get(Preferences, 1).data = Settings(mode="autonomous", emergency_stop=True).model_dump()
    automation.run_simulation()
    with factory.begin() as db:
        assert all(len(row.state["history"]) == 1 for row in db.scalars(select(Conversation)))
        db.get(Preferences, 1).data = Settings(mode="approval").model_dump()
    automation.run_simulation()
    with factory() as db:
        assert all(len(row.state["history"]) == 1 for row in db.scalars(select(Conversation)))


def test_existing_manual_proposal_is_never_auto_approved(factory):
    with factory.begin() as db:
        item = db.scalar(select(Listing).where(Listing.external_id == "demo-0"))
        start(db, item)
    automation.run_simulation()
    with factory() as db:
        row = db.scalar(select(Conversation).where(Conversation.listing_id == item.id))
        assert row.status == "proposed"
        assert row.state["history"] == []


def test_budget_and_source_isolation(factory):
    with factory.begin() as db:
        db.get(Preferences, 1).data = Settings(mode="autonomous", daily_limit=120).model_dump()
        item = db.scalar(select(Listing).where(Listing.external_id == "demo-0"))
        db.add(Listing(provider="manual", external_id="real", data={**item.data, "provider":"manual"},
                       status="eligible", result=item.result))
    automation.run_simulation()
    with factory() as db:
        rows = db.scalars(select(Conversation)).all()
        assert len(rows) == 1
        assert rows[0].reserved == 120
        assert db.get(Listing, rows[0].listing_id).provider == "simulation"


def test_real_workspace_hides_sample_records(factory, monkeypatch):
    from app.api import listings, conversations, inventory
    from app.negotiation import purchase

    for _ in range(3):
        automation.run_simulation()
    with factory.begin() as db:
        accepted = db.scalar(select(Conversation).where(Conversation.status == "deal_accepted"))
        purchase(db, accepted)
        db.add(Listing(provider="manual", external_id="real", data={}, status="review"))
        db.flush()
        monkeypatch.setattr(config, "simulation", False)
        assert [row.external_id for row in listings(db)] == ["real"]
        assert not conversations(db)
        assert not inventory(db)
