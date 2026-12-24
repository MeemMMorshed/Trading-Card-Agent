# Marketplace connectors

The application supports SerpApi discovery and Reduck first-message delivery through their published API contracts. The default deployment continues to run in simulation. Integration tests use mock HTTP responses; live requests have not been made.

## Authorization and credentials

Meta says it requires permission for automated access and collection. [Meta's statement](https://www.meta.com/actions/privacy-progress/). Neither provider's documentation establishes authorization for this commercial use. Reduck explicitly discusses Marketplace restrictions. [Reduck Marketplace documentation](https://reduck.ai/use-cases/facebook-marketplace-mcp). A Facebook account or a provider subscription does not establish platform authorization.

Obtain and retain the applicable authorization before enabling either connector. Store API keys in the local ignored `.env` file, using the examples in `.env.example`. Never put Facebook passwords or browser cookies in this repository.

### SerpApi

- Create a free account at [SerpApi](https://serpapi.com/) and obtain your private API key from its dashboard.
- Set `SERPAPI_API_KEY` and `SERPAPI_AUTHORIZATION_REFERENCE` (reference to the documented authorization covering the discovery and data use).
- Set `SIMULATION=false` and configure your actual search coordinates in the dashboard.
- `SERPAPI_MONTHLY_LIMIT=250` conservatively counts all attempted searches per UTC calendar month, including cached or failed requests.
- `SERPAPI_POLL_SECONDS=10800` runs at most one search every three hours; the general monitoring interval can further slow it. The search keyword rotates between configured keywords. One keyword per scan and one page per keyword keep usage within the free budget. Queries allow the provider's cache by default; setting `SERPAPI_NO_CACHE=true` requests fresh results subject to the same cap.
- The worker persists a quota reservation before each request, then imports results, deduplicates on Marketplace listing ID and queues changes for evaluation. Rate limit or provider errors defer work to the next polling interval.
- Results use the documented radius and $100 minimum price. Search results ordinarily have a city label only. The application retains that label and requires independent coordinates and uncertainty verification in the listing detail panel. It rejects non-CAD or ambiguous-currency results and ignores relaxed results. The original 10 km independent geographic check still applies.
- Open the listing details and optionally add a verified description during location verification. A future scan preserves operator-supplied description/coordinates while the seller and reported location remain the same. Location changes invalidate verification.
- Supply reliable comparable completed sales through the existing evidence endpoint if the listing passes identification.

[SerpApi Marketplace API](https://serpapi.com/facebook-marketplace-api) · [SerpApi pricing](https://serpapi.com/pricing)

### Reduck

- Create a [Reduck](https://reduck.ai/) account and generate an API key from [API keys](https://reduck.ai/api-keys).
- Install its Chrome extension and pair the browser to your Reduck account. Sign into Facebook yourself in that browser. Keep the paired browser open for approved actions.
- Set `REDUCK_API_KEY`, `REDUCK_DEVICE_ID` (the paired browser UUID, available through the documented GET /api/devices endpoint), and `REDUCK_AUTHORIZATION_REFERENCE` (reference covering automated seller communication). Set `SIMULATION=false`.
- `REDUCK_RUN_LIMIT=100` is a conservative lifetime count of the application's script submissions. The application does not purchase or renew subscriptions.
- The dashboard shows an approval button for the exact pending proposal. Approval reserves the send in persistent state. A worker revalidates listing revision, geography, available budget, mode and emergency stop before invoking the documented initial-message script with `send:true`.
- No new Reduck send is started while one is in progress. Submission is recorded before the network request. Ambiguous failures are held for human reconciliation instead of repeated. Pending remote runs are polled using their run ID; successful sends require matching message text and listing ID.
- An emergency stop blocks new submissions. A remote script already submitted may continue; Reduck's published API does not document a run-cancellation endpoint. Close the paired browser if needed and check Messenger before reconciling an uncertain result.
- Reduck documents an initial listing message box. Seller replies and subsequent messages remain manual using the dashboard's seller event and manual-send workflows. The integration runs in approval mode. No Facebook password or cookie is sent by this application.

[Reduck SDK/REST API](https://docs.reduck.ai/sdk/) · [OpenAPI specification](https://reduck.ai/api/openapi.json) · [Message seller script](https://reduck.ai/explore/scripts/reduck/facebook.com/message_marketplace_seller) · [Reduck pricing](https://reduck.ai/pricing)

## Free alert intake

Use **Listings → Import a Marketplace alert** while live connector access is pending. Paste the direct Marketplace item URL and enter its title and current CAD asking price. Add the reported city, description and photo URLs when available. Reimporting the same alert updates the existing notification listing and records an asking-price change. Open the listing to independently verify its coordinates and location uncertainty before evaluation can proceed.

Alert intake uses the information you supply and requires no SerpApi or Reduck credentials. Facebook links are stored as references. The app does not fetch Marketplace pages during import.

## Free operation

SerpApi currently advertises 250 monthly free searches. A 31-day month at one query per three hours is 248 attempts, before excluding failures/cache hits. A five-minute scan of a single keyword would require up to 8,928 searches in a 31-day month. Multiple keywords or pagination multiply that cost.

Reduck currently advertises up to 100 free runs and one hour of cloud browser time. This implementation uses the paired browser and counts all submissions toward a lifetime cap of 100 until the operator explicitly adjusts it. Verify the provider account's remaining allowance before enabling. Other calls or billing activity in those accounts are outside the application's local quota counters. Keep automatic paid renewal disabled in the provider dashboards.

The dashboard integration card displays status and quota usage; API keys and authorization references are never returned to the frontend.
