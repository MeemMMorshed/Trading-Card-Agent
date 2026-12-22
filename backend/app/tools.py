"""Read-only MCP tools. Outbound actions remain behind the authenticated API."""
from mcp.server.fastmcp import FastMCP
from .db import Session, Listing, Conversation
from .pipeline import settings
from .negotiation import budget
from .policy import economics

mcp = FastMCP("CardScout evidence")


@mcp.tool()
def get_listing_details(listing_id: int) -> dict:
    with Session() as db:
        listing = db.get(Listing, listing_id)
        return listing.data if listing else {}


@mcp.tool()
def get_card_identification(listing_id: int) -> dict:
    with Session() as db:
        listing = db.get(Listing, listing_id)
        return listing.result.get("identification", {}) if listing else {}


@mcp.tool()
def get_market_valuation(listing_id: int) -> dict:
    with Session() as db:
        listing = db.get(Listing, listing_id)
        return listing.result.get("valuation") or {} if listing else {}


@mcp.tool()
def calculate_maximum_offer(listing_id: int) -> float:
    with Session() as db:
        listing = db.get(Listing, listing_id)
        return listing.result.get("maximum_offer", 0) if listing else 0


@mcp.tool()
def calculate_profit(listing_id: int, proposed_price: float) -> dict:
    with Session() as db:
        listing = db.get(Listing, listing_id)
        if not listing or not listing.result.get("valuation") or proposed_price < 0:
            return {}
        return economics(listing.result["valuation"]["market_value"], proposed_price,
                         listing.result["distance"], settings(db))


@mcp.tool()
def check_available_budget() -> float:
    with Session() as db:
        return budget(db, settings(db))


@mcp.tool()
def check_listing_distance(listing_id: int) -> dict:
    with Session() as db:
        listing = db.get(Listing, listing_id)
        return {k: listing.result.get(k) for k in ("distance", "geography")} if listing else {}


@mcp.tool()
def get_conversation_history(conversation_id: int) -> list:
    with Session() as db:
        conversation = db.get(Conversation, conversation_id)
        return conversation.state.get("history", []) if conversation else []


if __name__ == "__main__":
    mcp.run()
