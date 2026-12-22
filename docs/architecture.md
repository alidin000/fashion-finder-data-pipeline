# Architecture

## Objective

Keep source-specific extraction separate from normalization and persistence. This makes a collector replaceable when its page structure changes or a better feed becomes available.

```text
Retailer / feed / search-results source
                |
                v
       Source adapter (one per source)
                |
                v
        Raw JSONL snapshot archive
                |
                v
       Normalize + validate (Pydantic)
                |
                v
        Deduplicate / upsert records
                |
                v
   Django ORM: SQLite offers + price observations + run log
                |
                v
       Django JSON API + JSONL / CSV export
```

## How it runs today (December 2026)

```text
GitHub Actions: clothes pipeline 08:17 and 20:17, deals pipeline 10:47 and 22:47
  collect / refresh, 44 + 69 shops ──► POST /api/v1/ingest/offers ──► SQLite
  index-photos, clothes only    ──► POST /api/v1/ingest/image-index
  snapshot job ◄── GET /api/v1/ingest/snapshot ──► release file
                                                        │
Render free API (wiped on sleep) ◄── restore on start ──┘
  /api/v1/search: words read by smart_query, filter counts, deals
  /api/v1/all-deals: deals from every kind of shop, by type
  /api/v1/offers/{id}/recheck ──► one stale offer's shop page
                │
Next.js page: Search and Deals tabs, search bar, live filter toolbar, photo panel
```

- **Shops:** `source_definitions.toml` lists 113 shops for `collect all`: 5 `reviewed`
  LPP shops with their own listing parser, and 108 `auto` shops read by the generic
  collector (sitemaps, learned URL shapes or a site walk; schema.org, embedded JSON or
  analytics events; Chromium for the two marked `rendering = "browser"`).
- **Prices over time:** every price change is a `price_observation` row. `deals.py`
  reads the shop's crossed-out price, or a drop in that history, as a deal.
- **Types:** each shop has a `department` (default `fashion`; IKEA `home`,
  MediaMarkt `electronics`; eMAG, Pepita and Tchibo `mixed`). `departments.py` types a
  marketplace offer from its category and title. The clothing search, its shop list
  and photo search show fashion only; the Deals tab (`/api/v1/all-deals`) shows every
  type.
- **Pipelines:** `--pipeline clothes` runs the shops whose department is `fashion`,
  `--pipeline deals` every other shop, marketplaces included; each shop is in one.
- **Search:** the first page of a search reads every eligible row once and returns
  the results plus filter counts; later pages narrow in SQL and continue from a keyset
  cursor bound to the filters.
- **Policies and politeness** are both switched off for now
  (`FASHION_FINDER_POLICY_MODE=open`, `FASHION_FINDER_POLITENESS=off`); the sections
  below describe the design with them on.

## Responsibilities

### 1. Source adapter
- Accept bounded input such as market, category, start URL and maximum item count.
- Retrieve source records.
- Return source-native fields without silently inventing missing values.
- Record source URL, observed time and adapter version.
- Use finite timeouts and conservative request pacing.

### 2. Raw archive
- Store each run under `data/raw/<source>/<run-id>.jsonl`.
- Preserve the original extracted record plus collection metadata.
- Avoid storing credentials, session cookies or unnecessary personal data.
- Keep fixtures small; raw live catalogues belong in locally ignored data folders.

### 3. Normalization
- Convert fields into a common schema.
- Normalize numeric prices and ISO currency codes.
- Map known category labels to shared keys and preserve the original label.
- Preserve source-native product IDs.
- Represent unknown availability as `unknown`, not `in_stock`.
- Preserve original product and image URLs as source fields; the URL itself does not grant image reuse rights.

### 4. Persistence
Use SQLite initially. Logical tables:
- `retailer`
- `retailer_offer`
- `price_observation`
- `collection_run`

A listing is an offer, not necessarily a globally unique garment. Do not merge similar listings across retailers until there is a separate matching strategy.
The collector CLI and shopper API share Django models and versioned migrations.
The Django admin gives staff read-only access to offers, observations, retailers,
and collection runs. Source publication policy remains an explicit reviewed file.

### 5. Reporting
Each run should produce:
- source name and market
- start/completion timestamps
- records discovered, parsed, valid, rejected and deduplicated
- errors grouped by type
- completeness rate for price, currency, image URL and product URL
- a small export for manual verification

## Framework decision

- **Scrapy:** default orchestrator for HTTP crawling, extraction and pagination.
- **Playwright:** use selectively for pages that require JavaScript-rendered state.
- **Crawlee for Python:** benchmark as an alternative; do not operate Scrapy and Crawlee as two overlapping schedulers initially.
- **Django:** catalogue models, migrations, read-only API, and staff review admin.

## Failure handling

One source failing must not stop the entire run. Record the exception and continue other sources. A failed product check should not immediately delete an offer; mark it for recheck or only update availability after a defined repeated-failure policy.
