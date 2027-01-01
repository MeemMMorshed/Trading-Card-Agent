from contextlib import asynccontextmanager
import secrets
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import select
from pydantic import BaseModel, Field, HttpUrl, StringConstraints
from typing import Annotated
from datetime import date, time
from .db import Base, engine, Session, Preferences, Listing, Job, Conversation, Purchase
from .config import config
from .schemas import Settings, ListingInput, SellerEvent, Comparable, now
from .marketplace import listing_id_from_url, usage
from .ebay import canonical_url
from .review import ManualReview
from .db import Audit
from .pipeline import settings, ingest, process, evaluate
from .providers import SimulationProvider
from .negotiation import start, approve, seller_event, purchase, record_sent, revise_offer, check_proposal
from .telegram import conversation_notification


@asynccontextmanager
async def lifespan(app):
    Base.metadata.create_all(engine)
    with Session.begin() as db:
        if not db.get(Preferences,1):
            db.add(Preferences(id=1,data=Settings().model_dump()))
    yield


app = FastAPI(title="Card sourcing", lifespan=lifespan)
basic = HTTPBasic()


def auth(request: Request, credentials: HTTPBasicCredentials = Depends(basic)):
    if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Cross-site write blocked")
    if not (secrets.compare_digest(credentials.username.encode(), config.dashboard_user.encode()) and
            secrets.compare_digest(credentials.password.encode(), config.dashboard_password.encode())):
        raise HTTPException(401, "Invalid credentials", headers={"WWW-Authenticate":"Basic"})


def transact():
    with Session.begin() as db:
        try:
            yield db
        except ValueError as exc:
            raise HTTPException(409, str(exc))


def row(db, cls, id):
    item = db.get(cls,id)
    if item is None:
        raise HTTPException(404,"Not found")
    return item


@app.get("/health")
def health():
    with Session() as db:
        db.execute(select(1))
    return {"status":"ok","simulation":config.simulation, "serpapi_ready":config.serpapi_ready, "reduck_ready":config.reduck_ready}


@app.get("/api/settings", dependencies=[Depends(auth)])
def get_settings(db=Depends(transact)):
    return settings(db)


@app.put("/api/settings", dependencies=[Depends(auth)])
def update_settings(value: Settings, db=Depends(transact)):
    settings(db,lock=True)
    if value.mode=="autonomous" and not config.simulation:
        raise ValueError("Authorized messaging integration required")
    row(db,Preferences,1).data = value.model_dump()
    return value


@app.get("/api/listings", dependencies=[Depends(auth)])
def listings(db=Depends(transact)):
    query = select(Listing).order_by(Listing.discovered_at.desc())
    if not config.simulation:
        query = query.where(Listing.provider != "simulation")
    return db.scalars(query).all()


@app.post("/api/listings", dependencies=[Depends(auth)])
def import_listing(value: ListingInput, db=Depends(transact)):
    if value.provider in {"simulation", "serpapi", "ebay"}:
        raise ValueError("Provider-managed listing; use the appropriate connector")
    listing = ingest(db,value)
    return {"id":listing.id,"status":listing.status}


class MarketplaceAlert(BaseModel):
    url: HttpUrl
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
    asking: float = Field(ge=0, allow_inf_nan=False)
    location_label: str = Field("", max_length=250)
    description: str = Field("", max_length=10000)
    images: list[HttpUrl] = Field(default_factory=list, max_length=10)


@app.post("/api/listings/marketplace-alert", dependencies=[Depends(auth)])
def import_marketplace_alert(alert: MarketplaceAlert, db=Depends(transact)):
    external_id = listing_id_from_url(alert.url)
    if not external_id or len(external_id) > 200:
        raise ValueError("Use the direct Facebook Marketplace item URL")
    settings(db, lock=True)
    existing = db.scalar(select(Listing).where(
        Listing.provider.in_(["serpapi", "notification"]), Listing.external_id == external_id
    ).order_by(Listing.id))
    if existing and existing.provider == "serpapi":
        return {"id":existing.id, "status":existing.status}
    data = alert.model_dump(exclude={"url"})
    data["location_label"] = alert.location_label.strip()
    # A repeated alert often omits optional details already provided by the operator.
    if existing:
        for field in ("location_label", "description", "images"):
            if not data[field]:
                data[field] = existing.data.get(field, data[field])
        data["seller_reference"] = existing.data.get("seller_reference", "")
    listing = ingest(db, ListingInput(
        **data, provider="notification", external_id=external_id,
        url=f"https://www.facebook.com/marketplace/item/{external_id}/",
    ))
    return {"id":listing.id, "status":listing.status}


@app.post("/api/listings/ebay", dependencies=[Depends(auth)])
def import_ebay(alert: MarketplaceAlert, db=Depends(transact)):
    url = canonical_url(alert.url)
    external_id = "v1|" + url.rsplit("/", 1)[-1] + "|0"
    settings(db, lock=True)
    existing = db.scalar(select(Listing).where(Listing.provider == "ebay", Listing.external_id == external_id))
    data = alert.model_dump(exclude={"url"})
    if existing:
        for field in ("location_label", "description", "images"):
            if not data[field]:
                data[field] = existing.data.get(field, data[field])
        for field in ("published_at", "expires_at", "seller_reference", "available"):
            if field in existing.data:
                data[field] = existing.data[field]
    listing = ingest(db, ListingInput(**data, provider="ebay", external_id=external_id, url=url))
    return {"id": listing.id, "status": listing.status}


@app.post("/api/simulation", dependencies=[Depends(auth)])
def simulate(db=Depends(transact)):
    if not config.simulation:
        raise ValueError("Simulation disabled")
    for data in SimulationProvider().discover():
        ingest(db,data)
    db.flush()
    for job in db.scalars(select(Job).join(Listing, Listing.id == Job.listing_id).where(
            Job.status=="queued", Listing.provider=="simulation")).all():
        process(db,job)
    return {"status":"ok"}


class LocationVerification(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    uncertainty_km: float = Field(ge=0)
    description: str | None = None


@app.post("/api/listings/{id}/verify-location", dependencies=[Depends(auth)])
def verify_location(id: int, value: LocationVerification, db=Depends(transact)):
    settings(db, lock=True)
    listing = row(db, Listing, id)
    if listing.provider not in {"serpapi", "notification", "ebay"}:
        raise ValueError("Location verification applies to imported alerts and SerpApi listings")
    changes = value.model_dump(exclude_none=True)
    data = ListingInput.model_validate({**listing.data, **changes})
    listing.data = data.model_dump(mode="json")
    listing.revision += 1
    listing.status = "queued"
    listing.result = {}
    job = Job(listing_id=listing.id, revision=listing.revision)
    db.add(job)
    if not config.llm_api_key:
        # Without a model this step is local, so the review form can open immediately.
        process(db, job)
    return listing


@app.get("/api/integrations", dependencies=[Depends(auth)])
def integrations(db=Depends(transact)):
    prefs = settings(db)
    last = db.scalar(select(Audit).where(Audit.action == "ebay_scan").order_by(Audit.id.desc()).limit(1))
    return {"ebay": {"ready":config.ebay_ready and bool(prefs.ebay_postal_code),
                     "last_scan": {**last.data, "at":last.created_at} if last else None,
                     "configured":config.ebay_ready, "interval_seconds":prefs.poll_seconds},
            "serpapi": {"ready":config.serpapi_ready,
                        "requests":usage(db,"serpapi_search"),
                        "limit":config.serpapi_monthly_limit,
                        "interval_seconds":max(settings(db).poll_seconds,config.serpapi_poll_seconds)},
            "reduck":{"ready":config.reduck_ready,
                      "runs":usage(db,"reduck_submission",monthly=False),
                      "limit":config.reduck_run_limit}}


@app.post("/api/listings/{id}/manual-review", dependencies=[Depends(auth)])
def manual_review(id: int, value: ManualReview, db=Depends(transact)):
    settings(db, lock=True)
    listing = db.scalar(select(Listing).where(Listing.id == id).with_for_update())
    if not listing:
        raise HTTPException(404, "Listing not found")
    if listing.provider == "simulation" or listing.revision != value.revision:
        raise ValueError("Use a current, non-simulated listing")
    if listing.result.get("geography") != "verified":
        raise ValueError("Verify listing location first")
    identity, sales = value.evidence()
    evaluate(db, listing, sales, manual_identity=identity)
    if not listing.result.get("valuation"):
        raise ValueError("Check location, price and keywords. Three matching sales within 90 days must remain after outlier filtering.")
    listing.revision += 1
    db.add(Audit(action="manual_review", data={"listing_id": id, "revision": listing.revision,
                                                "sources": [str(s.url) for s in sales]}))
    return listing


@app.post("/api/listings/{id}/evidence", dependencies=[Depends(auth)])
def add_evidence(id:int, evidence:list[Comparable], db=Depends(transact)):
    listing = row(db, Listing, id)
    if listing.provider == "simulation":
        raise ValueError("Simulation evidence is fixed")
    if any(sale.source.casefold() == "simulation" for sale in evidence):
        raise ValueError("Simulation evidence is not valid for live listings")
    evaluate(db, listing, evidence)
    return listing


@app.get("/api/conversations", dependencies=[Depends(auth)])
def conversations(db=Depends(transact)):
    query = select(Conversation)
    if not config.simulation:
        query = query.join(Listing, Conversation.listing_id == Listing.id).where(Listing.provider != "simulation")
    return db.scalars(query).all()


@app.post("/api/listings/{id}/negotiate", dependencies=[Depends(auth)])
def negotiate(id:int,db=Depends(transact)):
    listing = row(db,Listing,id)
    conversation = start(db,listing)
    if settings(db).notifications:
        conversation_notification(conversation,listing)
    return conversation


class Approval(BaseModel):
    pending_id: str


@app.post("/api/conversations/{id}/approve", dependencies=[Depends(auth)])
def approve_message(id:int, value:Approval | None = None,db=Depends(transact)):
    conversation = row(db,Conversation,id)
    approve(db,conversation,pending_id=value.pending_id if value else None)
    return conversation


@app.post("/api/conversations/{id}/prepare-message", dependencies=[Depends(auth)])
def prepare_message(id: int, value: Approval, db=Depends(transact)):
    conversation = row(db, Conversation, id)
    listing, pending = check_proposal(db, conversation, value.pending_id)
    if listing.provider == "simulation":
        raise ValueError("Only real listings can be opened in Marketplace")
    if listing.provider == "ebay":
        return {"amount": pending["offer"], "url": canonical_url(listing.data["url"])}
    item_id = listing_id_from_url(listing.data.get("url"))
    url = f"https://www.facebook.com/marketplace/item/{item_id}/" if item_id else None
    return {"message": pending["message"], "url": url}


@app.post("/api/conversations/{id}/ebay-offer-recorded", dependencies=[Depends(auth)])
def record_ebay_offer(id: int, value: Approval, db=Depends(transact)):
    conversation = row(db, Conversation, id)
    listing, pending = check_proposal(db, conversation, value.pending_id)
    if listing.provider != "ebay" or pending["offer"] is None:
        raise ValueError("An eBay price proposal is required")
    record_sent(db, conversation, "ebay_offer_recorded_by_operator")
    return conversation


class OfferEdit(Approval):
    price: float = Field(gt=0, allow_inf_nan=False, multiple_of=.01)


@app.post("/api/conversations/{id}/edit-offer", dependencies=[Depends(auth)])
def edit_offer(id: int, value: OfferEdit, db=Depends(transact)):
    conversation = row(db, Conversation, id)
    revise_offer(db, conversation, value.pending_id, value.price)
    return conversation


@app.post("/api/conversations/{id}/seller", dependencies=[Depends(auth)])
def seller(id:int,event:SellerEvent,db=Depends(transact)):
    conversation = row(db,Conversation,id)
    previous = event.event_id in conversation.state.get("events", [])
    seller_event(db,conversation,event)
    if not previous and settings(db).notifications:
        conversation_notification(conversation,row(db,Listing,conversation.listing_id))
    return conversation


class PickupPlan(BaseModel):
    day: date
    local_time: time
    location: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


@app.put("/api/conversations/{id}/pickup", dependencies=[Depends(auth)])
def plan_pickup(id: int, value: PickupPlan, db=Depends(transact)):
    settings(db, lock=True)
    conversation = row(db, Conversation, id)
    if conversation.status != "deal_accepted":
        raise ValueError("A seller must agree to the price first")
    if row(db, Listing, conversation.listing_id).provider == "simulation":
        raise ValueError("Pickup plans are for real listings only")
    conversation.state = {**conversation.state, "pickup": value.model_dump(mode="json")}
    db.add(Audit(action="pickup_planned", data={"conversation_id": id, "at":now().isoformat()}))
    return conversation


@app.post("/api/conversations/{id}/{action}", dependencies=[Depends(auth)])
def control(id:int,action:str,value:Approval | None = None,db=Depends(transact)):
    settings(db,lock=True)
    conversation = row(db,Conversation,id)
    if conversation.status in {"sending","send_pending","delivery_unknown"}:
        if action == "reconcile-sent" and conversation.status != "send_pending":
            record_sent(db, conversation, "reduck_delivery_manually_confirmed")
            return conversation
        if action == "reconcile-ended" and conversation.status != "send_pending":
            conversation.status = "ended"
            conversation.reserved = 0
            return conversation
        raise ValueError("Delivery needs reconciliation; check the Reduck run and Messenger manually")
    if action=="manual-sent":
        approve(db,conversation,manual_confirmation=True,pending_id=value.pending_id if value else None)
    elif action=="purchase":
        purchase(db,conversation)
    elif action in {"paused","ended","manual","review"}:
        if conversation.status == "deal_accepted" and action != "ended":
            raise ValueError("Price agreed. Record the purchase or end the deal.")
        if conversation.status in {"ended", "purchased"}:
            raise ValueError("Conversation is already closed")
        conversation.status = action
        conversation.state = {**conversation.state, "pending":None}
        conversation.reserved = conversation.state.get("current_offer", 0) if action in {"paused","review"} else 0
    else:
        raise ValueError("Unknown action")
    return conversation


@app.get("/api/inventory", dependencies=[Depends(auth)])
def inventory(db=Depends(transact)):
    query = select(Purchase)
    if not config.simulation:
        query = (query.join(Conversation, Purchase.conversation_id == Conversation.id)
                 .join(Listing, Conversation.listing_id == Listing.id).where(Listing.provider != "simulation"))
    return db.scalars(query).all()

class ResaleUpdate(BaseModel):
    resale: float = Field(ge=0)
    expenses: float = Field(ge=0)


@app.patch("/api/inventory/{id}", dependencies=[Depends(auth)])
def record_resale(id: int, value: ResaleUpdate, db=Depends(transact)):
    item = row(db, Purchase, id)
    item.resale = value.resale
    item.expenses = value.expenses
    return item
