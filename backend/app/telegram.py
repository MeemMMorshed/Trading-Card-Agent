import httpx
from .config import config


def notify(text: str):
    if not config.telegram_token or not config.telegram_chat_id:
        return
    # Configuration is operator-owned. Never log the token-bearing URL.
    try:
        response = httpx.post(
            f"https://api.telegram.org/bot{config.telegram_token}/sendMessage",
            json={"chat_id": config.telegram_chat_id, "text": text[:4000]},
            timeout=10,
        )
    except httpx.HTTPError:
        return
    if response.is_error:
        return
