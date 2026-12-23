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
GitHub Actions: clothes pipeline 08:17 and 22:17, deals pipeline 10:47 and 00:47
  collect / refresh, 44 + 69 shops ──► POST /api/v1/ingest/offers ──► SQLite
  index-photos, clothes only    ──► POST /api/v1/ingest/image-index
  snapshot job ◄── GET /api/v1/ingest/snapshot ──► release file
                                                        │
Render free API (wiped on sleep) ◄── restore on start ──┘
  catalogue kept in memory, kept current from the offer_change log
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
- **Search:** every page of a search matches the catalogue kept in memory; the first
  page also returns the filter counts, and later pages continue from a keyset cursor
  bound to the filters. See [Search speed](#search-speed).
- **Policies and politeness** are both switched off for now
  (`FASHION_FINDER_POLICY_MODE=open`, `FASHION_FINDER_POLITENESS=off`); the sections
  below describe the design with them on.

## Search speed

```text
API start ──► read every offer once ──► catalogue in memory
search ──► newest offer_change seq moved? ──yes──► re-read those offers only
   │ no
   ▼
same question within 5 min? ──yes──► answer from memory
   │ no
   ▼
match in memory (each word checked once against the vocabulary)
```

- **Catalogue in memory (`prepared.py`):** each API process keeps what a search reads
  from each offer: words, sizes, price, gender and type. A thread reads them at start
  (`FASHION_FINDER_WARM_CATALOGUE`, default `1`). See [Memory](#memory-on-512-mb) for
  how it stays small.
- **Change log:** SQLite triggers (migration 0006) write an offer's id to
  `offer_change` when it is added, deleted or changed in a field search reads, when it
  gets a new price, and when its shop's key changes. Before each search the API reads
  the newest `seq`. When it moved, the API re-reads only those offers. It reads
  everything again after more than 8,000 changes, a pruned log or a replaced database
  file. Without the triggers, every search reads the whole catalogue and the log says
  so.
- **Stored words (`search_facts.py`, table `offer_search`):** the words, gender and type
  that search reads from an offer's text, stored per offer with a hash of the rule files
  (`rules`). A text change deletes the row (trigger `offer_search_stale`). The ingest API
  fills missing rows after each batch (up to 1,000), and for up to 60 s before it builds
  the snapshot, which keeps the table. A row with an old `rules` hash is worked out again
  in memory, so the first start after a rule change is slow until the next crawl.
- **Answers from memory (`api/answers.py`):** `/search`, `/all-deals` and `/shops` keep
  up to 256 answers (at most 1 MB each, 8 MB in all) for 5 minutes. The key is the whole question,
  the catalogue version, the policy file and the policy and demo modes. The response
  header `X-Answer-Cache` says `hit` or `miss`.
- **Website:** a search in the address starts at once, without waiting for `/health`;
  a "match by look" link still waits for it. Search and Deals keep their last results
  for 15 minutes in the browser tab (`web/lib/tab-memory.ts`), and the header tabs
  return to them.
- **While it loads:** a full read can take over a minute on Render's 0.1 CPU. Two
  requests may wait for it (`prepared.MAX_WAITING`); others get a 503 that says the shop
  data is still loading. gunicorn runs four threads, so `/health` always answers. Without
  this, two visitors at start left `/health` unanswered for 115 s, and
  [Render restarts an instance after 60 s](https://render.com/docs/health-checks).
- **Measured** on 23 December 2026 with the real snapshot (39,044 active offers), old code
  (`058b495`) against new. "Render size" is a container limited to 0.1 CPU and 512 MB,
  with the photo model:

| Step | Laptop, before | Laptop, after | Render size, before | Render size, after |
| --- | --- | --- | --- | --- |
| First search after start | 4.5 s | 1.6 s | 59 s | 20 s |
| The same, before a crawl has stored the words | – | 8–10 s | – | 82–102 s |
| Another sort of the same offers | 1.9 s | 0.1 s | 17 s | 1.6 s |
| A new word | 2–7 s | 0.05–0.3 s | 32–52 s | 5–8 s |
| A size filter | – | – | 25–69 s | 2–6 s |
| Deals, first page | – | – | 13 s | 0.5 s |
| Snapshot build | – | – | 101 s | 61 s |

  36 test questions (2,258 results) and the shop list gave identical answers with the old
  and the new code.

### Memory on 512 MB

Render's free instance stops the API above 512 MB. The photo model and photo index take
about 160 MB of that as soon as `/health` first runs. The first in-memory catalogue
(`82bbf2a`) added over 200 MB, and the API crashed in a loop on 23 December 2026. Now:

- **Only what search reads is kept.** Photo lists and product codes are read from SQLite
  for the offers on the page (`display_fields`).
- **One copy of each repeated value:** words, prices, size lists, shops and categories.
- **One catalogue at a time.** A full read drops the old one first and reads 2,000 offers
  per query.
- **Text caches are emptied** after reading or storing many offers.
- **The photo model** runs without ONNX Runtime's memory arena, one photo at a time.
- **The photo index** is read, merged and written one photo at a time, and only one
  thread loads a new version; health checks answer from the loaded one meanwhile.
- **`MALLOC_ARENA_MAX=2`** in the start script limits memory held by threads.

The worst case measured 393 MB: a crawl's uploads, live searches, a burst of 4 photo and
8 text searches, and two snapshot builds. Figures:
[benchmark results](benchmark-results.md#memory-on-renders-free-plan-512-mb).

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
