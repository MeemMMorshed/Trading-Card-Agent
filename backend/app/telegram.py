import httpx
from .config import config


def bot_call(method, payload):
    if not config.telegram_token or not config.telegram_chat_id:
        return None
    try:
        response = httpx.post(
            f"https://api.telegram.org/bot{config.telegram_token}/{method}",
            json=payload, timeout=10,
        )
        if response.is_success:
            return response.json().get("result")
    except (httpx.HTTPError, ValueError):
        pass
    return None


def notify(text: str, conversation_id=None, approval=False, pending_id=None):
    payload = {"chat_id": config.telegram_chat_id, "text": text[:4000]}
    if approval and conversation_id is not None and pending_id:
        payload["reply_markup"] = {"inline_keyboard": [[
            {"text":"Approve simulated message","callback_data":f"approve:{conversation_id}:{pending_id}"},
            {"text":"Reject","callback_data":f"reject:{conversation_id}:{pending_id}"}
        ]]}
    bot_call("sendMessage", payload)


def conversation_notification(conversation, listing):
    state = conversation.state
    valuation = listing.result.get("valuation") or {}
    agreement = state.get("agreement") or {}
    econ = agreement.get("economics") or listing.result.get("economics") or {}
    heading = "Price agreed — your turn to arrange pickup" if conversation.status == "deal_accepted" else conversation.status
    text = (
        f"{heading}: {listing.data['title']}\n"
        f"Original asking CAD {state['original_asking']:.2f}\n"
        f"{'Agreed price' if agreement else 'Current offer'} CAD {state.get('current_offer', 0):.2f}\n"
        f"Market value CAD {valuation.get('market_value', 0):.2f}\n"
        f"Maximum CAD {state.get('maximum_offer', 0):.2f}\n"
        f"Estimated profit CAD {econ.get('profit', 0):.2f} | ROI {econ.get('roi', 0):.2f}%\n"
        f"Distance {(listing.result.get('distance') or 0):.2f} km\n"
        f"Risk {listing.result.get('risk', {}).get('score', 0)}\n"
        f"{listing.data.get('url') or ''}\n"
        f"{(state.get('pending') or {}).get('message', '')}"
    )
    notify(text, conversation.id, conversation.status == "proposed" and listing.provider == "simulation", (state.get("pending") or {}).get("id"))


def poll_callbacks():
    from sqlalchemy import select
    from redis import Redis
    from .db import Session, Conversation
    from .pipeline import settings
    from .negotiation import approve
    if not config.telegram_token or not config.telegram_chat_id:
        return
    cache = Redis.from_url(config.redis_url)
    with cache.lock("telegram:poll", timeout=50, blocking_timeout=1):
        offset = int(cache.get("telegram:offset") or 0)
        events = bot_call("getUpdates", {"offset":offset,"timeout":0,"allowed_updates":["callback_query"]}) or []
        for event in events:
            callback = event.get("callback_query", {})
            chat = callback.get("message", {}).get("chat", {})
            result = "Action unavailable"
            if str(chat.get("id")) == config.telegram_chat_id and chat.get("type") == "private":
                try:
                    action, id, pending_id = callback.get("data", "").split(":")
                    with Session.begin() as db:
                        settings(db, lock=True)
                        conversation = db.scalar(select(Conversation).where(Conversation.id==int(id)).with_for_update())
                        if not conversation or conversation.status != "proposed" or (conversation.state.get("pending") or {}).get("id") != pending_id:
                            raise ValueError("Proposal no longer pending")
                        if action=="approve":
                            approve(db,conversation)
                        elif action=="reject":
                            conversation.status="review"
                            conversation.reserved=0
                        else:
                            raise ValueError("Unknown action")
                    result = "Action recorded"
                except (ValueError, TypeError):
                    result = "Action blocked by current policy"
            if callback.get("id"):
                bot_call("answerCallbackQuery", {"callback_query_id":callback["id"],"text":result})
            cache.set("telegram:offset", event["update_id"]+1)
