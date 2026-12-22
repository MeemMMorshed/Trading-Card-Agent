# Architecture and integration decisions

```mermaid
flowchart TD
    I[Manual import / forwarded notifications / simulator] --> Q[Persistent listing jobs]
    B[Celery scheduler] --> Q
    Q --> G[Geographic and price filters]
    G --> C[Multimodal identification service]
    C --> V[Catalog and pricing providers]
    V --> D[Deterministic risk and deal evaluation]
    D --> N[Single LangGraph negotiation workflow]
    N --> P[Central policy and budget reservation]
    P --> A[Approval dashboard / Telegram / simulator]
    A --> N
    Q --> DB[(PostgreSQL)]
    N --> DB
    B --> R[(Redis)]
```

## Integration research

- [Meta Marketplace Platform](https://developers.facebook.com/docs/marketplace) describes partner distribution, not a general buyer search API. The [partner program](https://en-gb.facebook.com/business/marketplace-partners) distributes partner inventory. [Messenger](https://developers.facebook.com/docs/messenger-platform/send-messages/) requires a Page token and recipient permission. No authorized personal Marketplace buyer search or seller messaging endpoint was verified. Meta's consumer terms page was inaccessible to research. Live browser automation remains disabled until written authorization and applicable terms are verified.
- [TCGplayer](https://docs.tcgplayer.com/docs/getting-started) is closed to new API access. [Pokémon TCG API](https://docs.pokemontcg.io/api-reference/cards/card-object/) supplies card identities and aggregate USD/EUR prices. Aggregate prices are not individual completed sales. The catalog provider exposes review-only aggregate price hints and converts USD using the [Bank of Canada Valet API](https://www.bankofcanada.ca/valet/docs).
- [PriceCharting](https://www.pricecharting.com/api-documentation) requires a paid token and returns current guide values; its license restricts redistribution and requires deletion after cancellation.
- [eBay Marketplace Insights](https://www.developer.ebay.com/api-docs/buy/static/ref-buy-browse-filters.html) is restricted. Use authorized completed-sale evidence supplied by the operator when available.

## Design

A listing has a provider-scoped ID, immutable discovery time, versioned price history, location and evidence. Jobs persist the listing revision and processing status. Conversations are independent per listing and retain offers, events, proposed actions and timestamps. Budget reservations and purchases are stored transactionally; policy enforcement locks the settings row when evaluating shared spending. Negotiation transitions: eligible → proposed → awaiting seller → proposed or deal accepted → purchase confirmed; decline, pause, escalation and emergency stop prevent further outbound actions.

Credentials: dashboard password, PostgreSQL password, LLM API key/base URL/model, optional Pokémon TCG API key, Telegram bot token/chat ID. No Facebook credential is required for simulation/manual intake.

Operator decisions before production: precise search center, actual spending limits, pricing access/license, hosting, notification chat and authorized seller messaging access. Default simulation uses a fictional location around Toronto, approval mode, CAD and minimum asking price $100. Estimated VPS $10–30 CAD/month, model usage variable (e.g. 300 image requests at $0.02–0.10 each = $6–30 CAD/month), plus any paid data plan and taxes. These are planning assumptions, not provider quotes.

## Marketplace connectors

SerpApi and Reduck adapters are optional and default to disabled. The worker reserves quota before discovery and the messaging worker persists a delivery claim before sending. The existing policy layer checks geographic and financial eligibility before each approved delivery. See [connector setup and limitations](marketplace-connectors.md).
