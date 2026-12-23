# Fashion Finder

One search across Hungarian online shops, priced in forint. A crawler collects offers
from 113 shops twice a day; a website lets anyone search clothing by **words** or by
**photo** and browse **Deals** from shops of every kind.

**Live demo:** <https://fashion-finder-web.onrender.com> (free plan: the first visit
wakes it, about a minute).

A personal prototype, not a public service. Source policies and politeness are
switched off for this experiment: `FASHION_FINDER_POLICY_MODE=open` (in `render.yaml`
and `compose.yaml`) lists every shop, and `FASHION_FINDER_POLITENESS=off` (in the
pipeline workflows) skips robots.txt and opt-out tags and spaces requests 1 s per
host. Without open mode, `config/source-policies.render-listing.json` limits the
site to the five LPP shops. Remove both before going public.

## How it works

**[How Fashion Finder works](docs/how-it-works.pdf)** explains the whole project on one
page: the product, the system, one search, words, photos, deals, the crawler, the data,
hosting, the admin, results, limits and the business model. Source:
[`docs/how-it-works.html`](docs/how-it-works.html).

![Sketch of the two tabs: Search with a search bar, Photo button, filters and product cards; Deals with type and discount chips](docs/images/how-it-works/product.png)

![System diagram: GitHub Actions reads the shops and sends offers to the API on Render; a release file snapshot restores the API after it sleeps; the website reaches the API through a same-origin proxy](docs/images/how-it-works/system.png)

![Sequence of one search from the shopper through the website, API and the catalogue it keeps in memory, with a live re-check of stale prices](docs/images/how-it-works/one-search.png)

![Metro map of the Clothes and Deals pipelines joining one shared queue of steps: find pages, read product, type and deal, API, snapshot](docs/images/how-it-works/crawler.png)

After editing the HTML, print it again to the PDF (headless Chromium, background
graphics on) and refresh these four pictures.

## What it looks like

Screenshots from 19 December 2026, on the [synthetic local demo](docs/local-demo.md).

![The landing page: header with the Search and Deals tabs, headline and one search bar](docs/images/ui-home.jpg)

![Results for "red dress" with Women and size M chosen from the typed words](docs/images/ui-smart-words.jpg)

![The filter row: For, Size, Shop, Category, Colour, a price range, On sale, Clear all, with Sort beside the heading](docs/images/ui-live-filters.jpg)

![The Deals view: type chips with counts, filters and deal cards labelled Beauty, Food, Home, Pets and Sport (synthetic data)](docs/images/ui-all-deals.jpg)

<table>
  <tr>
    <td valign="top" align="center"><img src="docs/images/ui-photo-panel.jpg" alt="The photo panel with an uploaded photo of canvas shoes" width="420"><br><sub>Photo search</sub></td>
    <td valign="top" align="center"><img src="docs/images/ui-photo-results.jpg" alt="Photo search results: the canvas shoes first" width="420"><br><sub>Similar styles</sub></td>
    <td valign="top" align="center"><img src="docs/images/ui-mobile-filters.jpg" alt="The filter sheet on a 390 px phone screen" width="200"><br><sub>Phone filters</sub></td>
  </tr>
</table>

Demo products and prices are invented; its photos are CC0
([credits](docs/demo-image-credits.md)). Real shop photos are never stored in this
repository.

## Run it

**Locally with Docker** (Bash or WSL, Docker Compose):

```bash
cp .env.example .env
python3 -c 'import secrets; print("FASHION_FINDER_SECRET_KEY=" + secrets.token_urlsafe(48))' >> .env
mkdir -p data/feeds
cp config/source-policies.example.json data/source-policies.json
docker compose up --build -d
docker compose ps
curl -fsS http://127.0.0.1:8000/api/v1/health
```

Open <http://localhost:3000>; the API is on <http://127.0.0.1:8000>. The example
policy is **pending**, so a fresh install shows an empty catalogue. More in the
[Docker runbook](docs/local-docker-runbook.md) and the
[Python/Node setup](docs/app-local-setup.md).

**Synthetic demo:** `bash scripts/start_local_demo.sh`, then <http://127.0.0.1:3300>
([demo guide](docs/local-demo.md)). **Practice catalogue** (public datasets, no
scraping): [practice catalogue guide](docs/practice-catalogue.md).

**On real products** (the 25 October 2026 local run; times are from a laptop):

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev,image-model]'
.venv/bin/fashion-finder --data-dir data migrate

# 1. Collect (about 7 minutes: 137 requests, at least 10 s apart per shop)
.venv/bin/fashion-finder --data-dir data collect all --all-categories \
  --limit 1000 --max-requests 40 --time-budget-minutes 30
```

**2. Decide what may be shown.** Copy `config/source-policies.example.json` to
`data/source-policies.json`. For each shop you choose to show, set
`approval_status` to `approved`, the three `allow_*` flags to `true`, and an
`evidence_ref` that records the decision honestly, for example `"local evaluation
only: owner decision 2026-10-25; not for public deployment"`. Collecting data is
not permission to publish it: never deploy a policy approved this way. A public
deployment needs real permission or an affiliate feed per shop.

```bash
# 3. Photos: one per offer, shops taken in turn. Most image hosts ask for
#    10 s between requests, so 1,500 photos took about 50 minutes.
.venv/bin/fashion-finder --data-dir data fetch-images \
  --policy data/source-policies.json --limit 1500 --per-offer 1

# 4. Models: the pinned INT8 Marqo-FashionSigLIP files (links and SHA-256 values
#    in docs/local-image-index.md) saved as:
#    data/models/fashion-siglip-vision-int8.onnx, data/models/fashion-siglip-text-int8.onnx,
#    data/models/fashion-siglip-tokenizer.json

# 5. Indexes (about 9 minutes for 1,500 photos, then about 1 minute)
M=data/models
.venv/bin/fashion-finder --data-dir data index-images data/images/manifest.json \
  --policy data/source-policies.json --model-path $M/fashion-siglip-vision-int8.onnx
.venv/bin/fashion-finder --data-dir data index-product-text \
  --policy data/source-policies.json --model-path $M/fashion-siglip-vision-int8.onnx \
  --text-model-path $M/fashion-siglip-text-int8.onnx \
  --tokenizer-path $M/fashion-siglip-tokenizer.json

# 6. API on 127.0.0.1:8000
FASHION_FINDER_SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))') \
FASHION_FINDER_DB=$PWD/data/fashion_finder.sqlite \
FASHION_FINDER_SOURCE_POLICIES=$PWD/data/source-policies.json \
FASHION_FINDER_IMAGE_SEARCH_EXPERIMENT=1 \
FASHION_FINDER_IMAGE_MODEL_PATH=$PWD/$M/fashion-siglip-vision-int8.onnx \
FASHION_FINDER_TEXT_MODEL_PATH=$PWD/$M/fashion-siglip-text-int8.onnx \
FASHION_FINDER_TOKENIZER_PATH=$PWD/$M/fashion-siglip-tokenizer.json \
.venv/bin/python manage.py runserver 127.0.0.1:8000

# 7. Shopper page on http://localhost:3000 (second terminal, Node 22 or newer)
cd web && npm ci
FASHION_FINDER_API_INTERNAL_URL=http://127.0.0.1:8000 npx next dev -p 3000 -H 127.0.0.1
```

`GET /api/v1/health` should then report `"image_search": "available"` and
`"text_to_image": "available"`. The [command-line guide](docs/cli.md) covers
collecting, searching, quality checks and feed imports.

## Hosting

Two free Render services in Frankfurt, from `render.yaml`: the
[page](https://fashion-finder-web.onrender.com) and the
[API](https://fashion-finder-api.onrender.com/api/v1/health). On 22 December 2026 the
catalogue held 19,264 offers from 39 shops.

- **Pipelines:** [clothes](.github/workflows/fashion-finder-clothes.yml) (08:17
  discover, 22:17 refresh, then the photo index) and
  [deals](.github/workflows/fashion-finder-deals.yml) (10:47 and 00:47), Budapest
  time. The night refresh checks every price that is due and saves while it crawls. Both
  use the shared steps in `fashion-finder-pipeline.yml`, take turns in one
  queue and post to the token-protected ingest API.
- **Data:** the API's SQLite lives in temporary storage, wiped on every deploy and
  every wake-up. Each run publishes the
  [`catalogue-snapshot`](https://github.com/alidin000/fashion-finder-data-pipeline/releases/download/catalogue-snapshot/catalogue-snapshot.tar.gz)
  release file, which the API restores on start (`FASHION_FINDER_SNAPSHOT_URL`).
- **Photo search:** the free instance (0.1 CPU, 512 MB) can't build the index, so the
  clothes pipeline uploads vectors for up to 5,000 offers. A search takes about 5 s.
- **Speed:** the API reads the catalogue into memory once, at start
  (`FASHION_FINDER_WARM_CATALOGUE=0` turns that off), and after that reads only the
  offers that changed. At Render's size a new word takes 5–8 s instead of 32–52 s. A
  question asked again within 5 minutes, with nothing changed, is answered from memory
  (`X-Answer-Cache: hit`). Details: [architecture](docs/architecture.md#search-speed).
- **Memory:** the API stays under 400 MB of the free 512 MB, with the photo model loaded
  ([how](docs/architecture.md#memory-on-512-mb)).
- **After a change to the search rules**, the first start takes over a minute to load the
  shop data. Run a pipeline once; its snapshot makes later starts quick.
- **Deploys:** each service deploys when CI passes on `main` and a changed file
  matches its `buildFilter` (`src/**` and a few files for the API, `web/**` for the
  page). Otherwise use **Manual Deploy** in the Render dashboard.
- **Setup once:** copy the API's generated `FASHION_FINDER_INGEST_TOKEN` into the
  GitHub secret `FASHION_FINDER_API_TOKEN`, and set `FASHION_FINDER_API_URL` to
  `https://fashion-finder-api.onrender.com` ([scraper guide](docs/scraper.md)).
- **Admin:** `/admin` on the website (and `/admin/` on the API) starts the pipelines
  and shows each shop's last check. Setup: [admin guide](docs/admin.md).

## Shops

Every shop is one entry in
[`source_definitions.toml`](src/fashion_finder_data/source_definitions.toml); a shop
that publishes schema.org product data needs only configuration. Footshop and ABOUT
YOU are rendered in Chromium. Blocked shops and why are in the
[candidate list](docs/hungarian-source-candidates.md) and
[live source checks](docs/live-source-status.md). Affiliate feeds (ABOUT YOU, Answear,
Awin) are the route for shops that block crawlers:
[affiliate feeds](docs/data-research/affiliate-feeds.md). How the crawler works:
[scraper guide](docs/scraper.md).

## Match by look (local only)

Describe an item in words and rank product photos by that description. Its text model
doesn't fit in the free API's 512 MB, so it runs only locally.

```mermaid
flowchart LR
  Q[Hungarian or English words] --> H[Read the query: 476-entry dictionary, suffixes, compounds, price, size, colour, gender]
  H --> T["English text: 'a photo of red women's shoes'"]
  T --> E[FashionSigLIP text embedding]
  E --> S1[Similarity to product photos]
  E --> S2[Similarity to the product-text index]
  S1 --> B[Blend]
  S2 --> B
  B --> R[Fuse with word matches, reciprocal rank fusion]
  R --> O[Results and 'Searching for ...']
```

## API routes

| Route | Purpose |
| --- | --- |
| `GET /api/v1/health` | Service status, latest catalogue timestamp, photo and look capability, analytics setting, demo mode. |
| `GET /api/v1/search` | Eligible offers. Parameters: `q`, `category`, `colour`, `size`, `source`, `gender` (`women`, `men` or `kids`), `min_price`, `max_price`, `on_sale=1`, `sort` (`price-asc`, `price-desc`, `recent`, `relevance`, `discount`), `limit`, `cursor`. Each offer carries its `deal` (was price, percent, `shop` or `tracked`). A first page adds `facets` (counts per shop, category, size, gender and colour, on-sale count, price range) and `understood` (the words kept, the gender and size read from them, the words dropped). |
| `GET /api/v1/shops` | The shops a search can show offers from now, for the shop filter (clothing only). |
| `GET /api/v1/all-deals` | Deals from every kind of shop. Parameters: `type` (`fashion`, `electronics`, `home`, `beauty`, `toys`, `books`, `sport`, `pets`, `food`, `other`), `q`, `source`, `min_discount` (0–90), `min_price`, `max_price`, `sort` (`discount`, `price-asc`, `price-desc`), `limit` (1–50), `cursor`. Each item is an offer with its `deal`, `type` and `type_label`. A first page adds `facets`: counts per type and shop, counts at 20, 40 and 60 % off, and the `total`. |
| `GET /api/v1/offers/{id}` | One current, permitted offer or 404. |
| `POST /api/v1/offers/{id}/recheck` | Read a shown offer's product page again when its last check is older than 13 hours (`FASHION_FINDER_RECHECK_AFTER_HOURS`); the page asks for at most 3 at a time; one read at a time, a gap per shop, 120 an hour. Off for the demo and with `FASHION_FINDER_LIVE_RECHECK=0`. |
| `GET /api/v1/search/look` | Match by look; returns `interpreted_query` and `interpretation` (language, translation, colour, category, size, price limits). |
| `POST /api/v1/search/image` | Photo search over an enabled photo index (or the five demo samples); returns what it understood in `query`. Uploads: up to 5 MB and 2048×2048 px; the page sends 1024 px. |
| `POST /api/v1/events` | Coarse daily metrics, only when analytics is enabled. |
| `/api/v1/admin/*` | Staff only: sign-in, pipelines, shops and starting a run, for the website's admin. Session login with CSRF; see the [admin guide](docs/admin.md). |
| `GET /api/v1/ingest/due`, `GET /api/v1/ingest/known`, `POST /api/v1/ingest/offers` | Token-only API for a refresh runner (503 unless `FASHION_FINDER_INGEST_TOKEN` is set); never publishes by itself and refuses demo and practice rows. |
| `GET /api/v1/ingest/photos`, `POST /api/v1/ingest/image-index` | Same token. A runner builds the photo index: it asks which permitted photos are missing, then uploads their vectors (never the photos). |
| `GET /api/v1/ingest/snapshot` | Same token. The catalogue and photo index as one archive, with every table outside the catalogue emptied; the refresh workflow publishes it as a release file. |

## Where the code lives

| Path | Responsibility |
| --- | --- |
| `web/app/page.tsx`, `web/app/_components/` | Shopper page, header with the Search and Deals tabs, and the live filter row (`live-filters.tsx`). |
| `web/app/deals/`, `web/lib/all-deals.ts`, `web/lib/sections.ts` | The Deals tab (`/deals`): filters in the address, response checks, type chips; the two header tabs. |
| `web/app/admin/`, `web/lib/admin.ts` | The admin (`/admin`, `/admin/shops`): sign-in, pipeline cards and start buttons, shop list and filters; the Admin header tab after sign-in. |
| `web/lib/` | Filter state and URLs (`filters.ts`, `search-url.ts`), deal and re-check answers (`deals.ts`, `recheck.ts`), each tab's last results (`tab-memory.ts`), budget phrases (`query.ts`), photo crop and upload, look-search display. |
| `src/fashion_finder_data/collectors.py`, `discovery.py`, `structured_data.py`, `politeness.py` | Discovery crawls, schema.org and embedded-JSON extraction, robots and pacing. |
| `src/fashion_finder_data/shape_learning.py`, `page_events.py` | Product-page shapes learned from a sitemap or a site walk; prices read from a shop's analytics event. |
| `src/fashion_finder_data/source_definitions.toml`, `sources.py` | Every shop as validated configuration (hosts, start pages, sitemaps, status). |
| `src/fashion_finder_data/scheduler.py`, `runner.py`, `api/ingest.py` | Refresh queue, backoff, removal rules and the API-mode runner. |
| `src/fashion_finder_data/image_fetch.py`, `image_index.py`, `query_understanding.py`, `visual_encoder.py` | Photo download, photo index, auto focus, zero-shot reading and the pinned models. |
| `src/fashion_finder_data/photo_runner.py`, `hosted_index.py` | `index-photos`: a runner encodes permitted photos and uploads vectors; the API checks and merges them into the photo index. |
| `src/fashion_finder_data/text_match.py`, `hungarian.py`, `look_query.py`, `look_search.py`, `product_text.py` | Hungarian word handling, query reading and look-search ranking. |
| `src/fashion_finder_data/practice/` | Licence-safe practice catalogue and the search benchmark. |
| `src/fashion_finder_data/feed.py`, `refresh.py` | Partner feed import and the feed worker. |
| `src/fashion_finder_data/schema.py`, `pipeline.py`, `storage.py` | Validation, normalisation, raw archive and SQLite writes. |
| `src/fashion_finder_data/public_catalogue.py`, `api/` | Policy-aware search, filter counts and Django HTTP routes; repeated answers from memory (`api/answers.py`). |
| `src/fashion_finder_data/prepared.py` | The catalogue kept in memory, and the change log that keeps it current. |
| `src/fashion_finder_data/search_facts.py` | What each offer's text says (words, gender, type), read once and stored. |
| `src/fashion_finder_data/smart_query.py`, `sizes.py` | Reading gender, size and fillers from the words, dropping words that match nothing; size labels, order and fit. |
| `src/fashion_finder_data/deals.py`, `live_check.py` | Which offers are on sale and by how much; the live re-check of a stale offer. |
| `src/fashion_finder_data/departments.py` | The type of each offer (fashion, electronics, home…) for Deals, and which offers the clothing search shows. |
| `src/fashion_finder_data/snapshot.py` | The public catalogue snapshot the free API restores on start. |
| `src/fashion_finder_data/catalogue/` | Django models, migrations, the read-only staff admin and its Pipelines and Shop health pages, and the admin JSON routes the website uses (`admin_api.py`). |
| `src/fashion_finder_data/github_actions.py`, `shop_checks.py`, `shop_health.py` | Starting the workflows from the admin; one check per shop per run; the Shop health rows. |
| `config/source-policies.*.json` | The example (all pending) and the hosted demo's policy. |
| `tests/`, `web/lib/*.test.ts`, `.github/workflows/` | Tests, CI, and the scheduled refresh. |

## Development

GitHub Actions runs the Python and web checks and builds both Docker images on every
push and pull request. Locally:

```bash
python -m pytest
python -m ruff check .
python -m ruff format --check .
cd web && npm run typecheck && npm run lint && npm test
```

## Boundaries

- Software licences cover source code, not retailer content collected through it.
- Site terms and content rights are separate from code licensing.
- Collectors never bypass logins, CAPTCHAs, access controls or explicit blocks.
- Going public needs each shop's permission or a licensed feed; the release gates are
  in the [release handoff](docs/release-gate-handoff.md).

## More docs

[Architecture](docs/architecture.md) · [data schema](docs/data-schema.md) ·
[command line](docs/cli.md) · [Windows setup](docs/local-setup-windows.md) ·
[image index](docs/local-image-index.md) ·
[benchmark results](docs/benchmark-results.md) ·
[application progress](docs/application-progress.md) ·
[deals expansion plan](docs/general-deals-expansion-plan.md) ·
[roadmap](docs/roadmap.md)
