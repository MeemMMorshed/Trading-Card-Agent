"""Scheduled negotiation turns for simulated sellers."""
import logging

from sqlalchemy import select

from .config import config
from .db import Conversation, Listing, Session
from .negotiation import approve, seller_event, start
from .pipeline import settings
from .schemas import SellerEvent
from .telegram import conversation_notification

logger = logging.getLogger(__name__)


def simulated_reply(listing, conversation):
    state = conversation.state
    sent_id = state["last_sent_id"]
    event = {"event_id": f"simulated:{sent_id}", "reply_to": sent_id}
    if listing.external_id == "demo-1":
        return SellerEvent(**event, declined=True, message="Thanks, but I'm keeping the binder.")
    if len(state["offers"]) == 1:
        return SellerEvent(**event, asking=listing.data["asking"], message="Could you come up a little?")
    return SellerEvent(**event, accepted=True, asking=state["current_offer"], message="I accept that offer.")


def advance(listing_id):
    """Commit at most one seller turn per transaction. Never record a purchase."""
    with Session.begin() as db:
        prefs = settings(db, lock=True)
        if not config.simulation or prefs.mode != "autonomous" or prefs.emergency_stop:
            return
        listing = db.get(Listing, listing_id)
        if not listing or listing.provider != "simulation" or listing.status != "eligible":
            return
        conversation = db.scalar(select(Conversation).where(Conversation.listing_id == listing.id))
        if conversation is None:
            conversation = start(db, listing)
        elif not conversation.state.get("automated_simulation"):
            # Existing operator-managed conversations retain their original approval requirements.
            return
        elif conversation.status == "awaiting_seller":
            seller_event(db, conversation, simulated_reply(listing, conversation))
        else:
            return
        if conversation.status == "proposed":
            conversation.state = {**conversation.state, "automated_simulation": True}
            approve(db, conversation, pending_id=conversation.state["pending"]["id"])
        if prefs.notifications and conversation.status == "deal_accepted":
            return conversation, listing


def run_simulation():
    if not config.simulation:
        return
    with Session() as db:
        prefs = settings(db)
        if prefs.mode != "autonomous" or prefs.emergency_stop:
            return
        ids = db.scalars(select(Listing.id).where(
            Listing.provider == "simulation", Listing.status == "eligible"
        ).order_by(Listing.id.desc())).all()
    for listing_id in ids:
        try:
            accepted = advance(listing_id)
        except ValueError as error:
            logger.info("Simulation paused for listing %s: %s", listing_id, error)
            continue
        if accepted:
            conversation_notification(*accepted)
