from contextlib import asynccontextmanager
import secrets
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import select
from pydantic import BaseModel, Field
from .db import Base, engine, Session, Preferences, Listing, Job, Conversation, Purchase
from .config import config
from .schemas import Settings, ListingInput, SellerEvent, Comparable
from .pipeline import settings, ingest, process, evaluate
from .providers import SimulationProvider
from .negotiation import start, approve, seller_event, purchase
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
    return {"status":"ok","simulation":config.simulation}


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
    return db.scalars(select(Listing).order_by(Listing.discovered_at.desc())).all()


@app.post("/api/listings", dependencies=[Depends(auth)])
def import_listing(value: ListingInput, db=Depends(transact)):
    if value.provider=="simulation":
        raise ValueError("Use the simulation endpoint")
    listing = ingest(db,value)
    return {"id":listing.id,"status":listing.status}


@app.post("/api/simulation", dependencies=[Depends(auth)])
def simulate(db=Depends(transact)):
    if not config.simulation:
        raise ValueError("Simulation disabled")
    for data in SimulationProvider().discover():
        ingest(db,data)
    db.flush()
    for job in db.scalars(select(Job).where(Job.status=="queued")).all():
        process(db,job)
    return {"status":"ok"}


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
    return db.scalars(select(Conversation)).all()


@app.post("/api/listings/{id}/negotiate", dependencies=[Depends(auth)])
def negotiate(id:int,db=Depends(transact)):
    listing = row(db,Listing,id)
    conversation = start(db,listing)
    if settings(db).notifications:
        conversation_notification(conversation,listing)
    return conversation


@app.post("/api/conversations/{id}/approve", dependencies=[Depends(auth)])
def approve_message(id:int,db=Depends(transact)):
    conversation = row(db,Conversation,id)
    approve(db,conversation)
    return conversation


@app.post("/api/conversations/{id}/seller", dependencies=[Depends(auth)])
def seller(id:int,event:SellerEvent,db=Depends(transact)):
    conversation = row(db,Conversation,id)
    seller_event(db,conversation,event)
    if settings(db).notifications:
        conversation_notification(conversation,row(db,Listing,conversation.listing_id))
    return conversation


@app.post("/api/conversations/{id}/{action}", dependencies=[Depends(auth)])
def control(id:int,action:str,db=Depends(transact)):
    settings(db,lock=True)
    conversation = row(db,Conversation,id)
    if action=="manual-sent":
        approve(db,conversation,manual_confirmation=True)
    elif action=="purchase":
        purchase(db,conversation)
    elif action in {"paused","ended","manual","review"}:
        conversation.status = action
        conversation.reserved = 0
    else:
        raise ValueError("Unknown action")
    return conversation


@app.get("/api/inventory", dependencies=[Depends(auth)])
def inventory(db=Depends(transact)):
    return db.scalars(select(Purchase)).all()

class ResaleUpdate(BaseModel):
    resale: float = Field(ge=0)
    expenses: float = Field(ge=0)


@app.patch("/api/inventory/{id}", dependencies=[Depends(auth)])
def record_resale(id: int, value: ResaleUpdate, db=Depends(transact)):
    item = row(db, Purchase, id)
    item.resale = value.resale
    item.expenses = value.expenses
    return item
