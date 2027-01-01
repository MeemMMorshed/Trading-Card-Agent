# Trading Card Agent

A single-agent Pokémon card sourcing workspace with a persistent listing pipeline, conservative CAD valuations, independent seller conversations and a simulation environment. Initial asking price filter: **$100 CAD**. Approval mode and a 10 km straight-line radius are the defaults.

## Start locally

1. Copy `.env.example` to `.env`. Set a strong unique dashboard password and PostgreSQL password; update the database URL to match.
2. Run `docker compose up --build -d` (or `docker-compose up --build -d` if using standalone Compose).
3. Open http://localhost:8080 and enter the dashboard username/password when prompted.
4. Select **Load sample listings**, open an eligible listing and start a negotiation. Approve a proposal, simulate a counteroffer or acceptance, and confirm a purchase record.

The dashboard binds to loopback. For remote access use a private VPN or authenticated HTTPS reverse proxy. Never expose the development credentials or an unencrypted HTTP dashboard over the internet. Keep the database and worker networks private. Back up the PostgreSQL volume. Containers restart automatically, and queued jobs are recovered by the scheduled scan.

## Autonomous simulation

In **Settings**, select **Autonomous simulation** and save. With `SIMULATION=true`, Celery checks eligible sample listings every 15 seconds. It starts new conversations and advances one turn per check, using persisted seller events. The sample Charizard seller counters and then accepts. The binder seller declines. Existing operator-managed conversations remain manual. The worker stops at seller acceptance and requires separate confirmation for a simulated purchase record. No live seller is contacted.

Use **Emergency stop** or switch to Approval to suspend automated turns. Sample and real listings use separate spending and reservation totals. The simulation does not need API keys. Approval remains the default for fresh installations. Automated live negotiation requires authorized discovery, verified location and price evidence, and a messaging provider supporting automated sends and incoming seller replies. The current Marketplace connectors do not provide that end-to-end capability.

## Integration status

Simulation works independently of Facebook. Use **Listings → Import a Marketplace alert** to enter the direct item link, title and CAD price from a saved-search alert. Open the imported listing to verify its location. Advanced JSON import is also available. SerpApi discovery and Reduck initial-message delivery connectors are implemented and tested with mocked responses. Live calls remain disabled until provider credentials and documented Meta authorization are configured. See [Marketplace connector setup and free-tier quotas](docs/marketplace-connectors.md). Live proposals can also be copied manually and recorded with manual-send confirmation. Operator-supplied comparable completed sales can be submitted to the authenticated `POST /api/listings/{id}/evidence` endpoint. No payment or pickup action is performed by this application.

See [architecture and external research](docs/architecture.md) for source links, credentials, data restrictions and estimated costs. The live identification service uses an OpenAI-compatible multimodal endpoint and Pokémon TCG catalog verification. The catalog pricing provider retrieves review-only TCGplayer aggregate values and converts USD using Bank of Canada exchange rates. Live negotiation requires operator-supplied verified completed-sale evidence. The simulator provides clearly labeled fictitious comparable sales. PriceCharting, direct TCGplayer and eBay sold-history access require authorized credentials or restricted access and are not enabled.

## eBay Canada

Use **Overview → Search Pokémon cards on eBay Canada** to open a search in your browser. For a listing with local pickup and Best Offer, use **Listings → Import an eBay Canada listing**. Enter the direct item URL, title and asking price in CAD. Verify the location and enter comparable sales to calculate the offer ceiling.

Scheduled discovery uses the [eBay Browse API](https://developer.ebay.com/develop/api/buy/browse_api/item/search). Obtain [production access](https://developer.ebay.com/api-docs/buy/buy-requirements.html) and add the production application ID and certificate ID as `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET` in the ignored local `.env`. Set `SIMULATION=false`, restart the services and save a Canadian pickup postal code in Settings. Use a postal code near the configured search center. The worker sends that code to eBay to filter local pickup and uses your settings for radius, minimum CAD price, keywords and polling interval. By default the worker checks the first 50 newest results per keyword every five minutes. It keeps Canadian CAD listings with Best Offer and skips variants, expired items and foreign prices. The API uses an [application token](https://developer.ebay.com/api-docs/static/oauth-client-credentials-grant.html) and requires no eBay account password.

The dashboard shows the last eBay scan time, result, number of matching items and number of older listings refreshed. Each scan also checks up to ten previously tracked review or eligible listings absent from the newest results, oldest check first. Price changes create a new evaluation job. Expired, unavailable and out-of-stock items are excluded. A missed search result alone does not mark a listing unavailable. The worker limits its Browse requests to 5,000 per rolling 24 hours, including retries. Other apps using the same keys may consume part of your eBay quota.

The pickup filter is a preliminary search. A city or postal label alone cannot independently verify distance. Those results stay in review until verified coordinates and uncertainty are entered. Aggregate pricing alone cannot qualify a listing. The app requires matching completed sales and does not obtain sold-history access through Browse.

Use **Review offer → Check offer limits** to revalidate the proposed amount and open the original listing. The app never sends a Best Offer or counteroffer. [eBay Canada](https://www.ebay.ca/help/buying/buy-now/best-offers?id=4019) explains that acceptance creates a purchase commitment and may trigger payment. Record an offer only after you send it on eBay. Record seller replies manually and arrange pickup yourself.

## Manual card review

For a single raw or graded card, open a geographically verified listing and expand **Verify a single card and enter sales**. Check the catalog ID, edition, finish and condition yourself. Enter at least three distinct completed sales with source URLs, dates and CAD amounts. Confirm that the listing and the sales match. The application uses the existing 90-day sales window, outlier filter, conservative valuation and deal rules. It treats your confirmation as operator evidence. The server checks the submitted fields and does not independently verify the linked sales.

This workflow works without an LLM key. Eligible listings can generate an initial offer at 82% of the permitted maximum when no model is configured. In Negotiations, select **Check and copy offer** to recheck the exact draft against the current listing, distance and budget. Open the original Marketplace listing, paste the draft into Messenger, and select **Confirm manually sent** after you send it. Operator-reviewed listings require manual sending. In Negotiations, record the seller’s response and a numeric counteroffer to draft a capped reply without a model. Edit the amount before copying the draft. An acceptance must match the last sent offer. After acceptance, the agent stops and reserves the agreed amount. In Negotiations, you can save a private pickup date, time and meeting place. Coordinate with the seller yourself and confirm the purchase record separately after buying the card. Ambiguous replies require operator review. The application retains the evidence for price-only changes and checks for stale sales before negotiation.

## Configuration

Adjust coordinates, maximum radius, keyword list, financial limits and mode from Settings. The initial coordinates represent central Toronto for simulation and should be replaced with your actual search center. All amounts are CAD. Set `SIMULATION=false` for manual intake and configured live connectors. Switch to Approval before restarting the services. The dashboard then hides sample listings, conversations and purchases. Optional token and private chat ID enable Telegram opportunity and conversation alerts, with approval and rejection callbacks for simulated messages. The dashboard uses HTTP Basic authentication. MCP exposes read-only database evidence via `python -m app.tools` from the backend environment.

## Development and tests

```sh
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m pytest
uvicorn app.api:app --reload
```

In another terminal, `cd frontend && npm install && npm run dev`. The local backend defaults to SQLite for development; deployed operation uses PostgreSQL and Redis. To apply the initial database migration run `cd backend && alembic upgrade head` with the correct database environment. The API also initializes the initial schema for a fresh local installation.

## Outstanding live functionality

The implementation deliberately blocks live outbound messaging without an authorized integration. Automated notification retrieval, address/postal-code geocoding, production pricing feed adapters, comprehensive risk analysis, automatic purchase fulfillment, and granular LLM-cost tracking require additional work or credentials. The included simulation and deterministic safeguards are a foundation for these integrations. Do not use sample valuations for real purchases.
