"""Durable Reduck delivery. An ambiguous submission is never auto-repeated."""
import logging
from sqlalchemy import select
from .config import config
from .db import Audit, Conversation, Listing, Session
from .marketplace import ReduckProvider, listing_id_from_url, usage
from .negotiation import enforce, record_sent
from .pipeline import settings

logger = logging.getLogger(__name__)


def set_delivery(conversation, status, **details):
    conversation.state = {**conversation.state, "delivery": {
        **conversation.state.get("delivery", {}), "status": status, **details}}
    conversation.status = status


def validate_send(db, conversation):
    pending = conversation.state.get("pending") or {}
    delivery = conversation.state.get("delivery") or {}
    listing = db.get(Listing, conversation.listing_id)
    if (not config.reduck_ready or not pending or pending.get("id") != delivery.get("pending_id")
            or listing.revision != delivery.get("listing_revision")):
        raise ValueError("Credentials, approval or listing changed")
    enforce(db, conversation, pending["offer"] or 0)
    listing_id = listing_id_from_url(listing.data.get("url"))
    if not listing_id:
        raise ValueError("Invalid Marketplace listing URL")
    return listing_id, pending["message"]


def apply_result(db, conversation, run):
    delivery = conversation.state["delivery"]
    run_id = run.get("id") or delivery.get("run_id")
    if not run_id:
        set_delivery(conversation, "delivery_unknown")
        return
    if not run.get("finished_at"):
        set_delivery(conversation, "send_pending", run_id=run_id)
        return
    output = (run.get("result") or {}).get("result") or {}
    listing = db.get(Listing, conversation.listing_id)
    pending = conversation.state["pending"]
    if (run.get("status") == "success" and output.get("sent") is True
            and str(output.get("listingId")) == listing_id_from_url(listing.data.get("url"))
            and output.get("typedMessage") == pending["message"]):
        set_delivery(conversation, "delivered", run_id=run_id)
        record_sent(db, conversation, "reduck_message_sent")
    else:
        set_delivery(conversation, "delivery_unknown", run_id=run_id)


def send_queued(conversation_id):
    # Commit the claim before submitting so a worker crash cannot repeat a send.
    with Session.begin() as db:
        settings(db, lock=True)
        conversation = db.get(Conversation, conversation_id)
        if not conversation or conversation.status != "send_queued":
            return
        unresolved = db.scalar(select(Conversation.id).where(Conversation.status.in_(["sending", "send_pending"])).limit(1))
        if unresolved:
            return
        try:
            validate_send(db, conversation)
            if usage(db, "reduck_submission", monthly=False) >= config.reduck_run_limit:
                raise ValueError("Reduck run limit reached")
        except ValueError:
            set_delivery(conversation, "review", reason="Current policy blocks delivery")
            return
        set_delivery(conversation, "sending")
        db.add(Audit(action="reduck_submission", data={"conversation_id":conversation_id,
            "pending_id":conversation.state["pending"]["id"]}))
    with Session.begin() as db:
        settings(db, lock=True)
        conversation = db.get(Conversation, conversation_id)
        if conversation.status != "sending":
            return
        try:
            listing_id, message = validate_send(db, conversation)
        except ValueError:
            set_delivery(conversation, "review", reason="Current policy blocks delivery")
            return
        try:
            run = ReduckProvider().submit(listing_id, message)
            apply_result(db, conversation, run)
        except Exception:
            # A timeout or provider failure may have occurred after Facebook sent the message.
            logger.warning("Reduck delivery outcome unknown for conversation %s", conversation_id)
            set_delivery(conversation, "delivery_unknown")


def check_pending(conversation_id):
    with Session.begin() as db:
        settings(db, lock=True)
        conversation = db.get(Conversation, conversation_id)
        if not conversation or conversation.status != "send_pending" or not config.reduck_ready:
            return
        try:
            run = ReduckProvider().get_run(conversation.state["delivery"]["run_id"])
            apply_result(db, conversation, run)
        except Exception:
            logger.warning("Unable to retrieve Reduck run for conversation %s", conversation_id)


def scan_deliveries():
    with Session() as db:
        rows = db.execute(select(Conversation.id, Conversation.status).where(
            Conversation.status.in_(["send_queued", "send_pending"]))).all()
    for conversation_id, status in rows:
        if status == "send_queued":
            send_queued(conversation_id)
        else:
            check_pending(conversation_id)
