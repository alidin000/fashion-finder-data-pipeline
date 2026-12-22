# Fashion Finder

Fashion Finder is a clothing search for Hungarian shops, with a Deals page for shops
of every kind. A product collector gathers current offers from 113 shops, a Django API
serves them, and a Next.js page lets shoppers search clothes by **words** (English or
Hungarian, narrowed with live filters), browse **Deals** (discounts from shops of every
kind, such as IKEA, MediaMarkt or eMAG, filtered by type), search by **photo**
(upload a photo, find similar items) and, locally, **match by look** (describe it).

**Live demo:** <https://fashion-finder-web.onrender.com>. It runs on Render's free
plan: the first visit wakes it (about a minute). On waking, the API restores the
catalogue from the last scheduled run's snapshot ([hosted demo](#hosted-demo)). It has
word search, live filters, Deals and photo search; match by look runs locally, on real
products or on the licence-safe practice catalogue.

This is a working prototype, not a public shopping service. What each shop's products
may show is an owner decision recorded in a source policy; the repository's default
policy publishes nothing. **Policies are currently switched off** for a personal
experiment: `FASHION_FINDER_POLICY_MODE=open` (set in `render.yaml` and `compose.yaml`)
lists every source and ignores the policy file. Remove it to restore the gate.
Politeness is off as well: `FASHION_FINDER_POLITENESS=off` (set in the refresh
workflow) skips robots.txt, TDMRep and opt-out tags and spaces requests 1 s per host.
Vans and NUBU are read from Shopify's `/products.json`, Daalarna from the WooCommerce
Store API.

## The whole picture: business and design in one model

Who Fashion Finder serves, what it gives them, how the app delivers it, what it costs
and how it could earn, in one diagram and one table. Today it is a free personal
prototype with no income: the parts marked *option* are not built.

```mermaid
flowchart LR
  subgraph Supply["Supply: where the offers come from"]
    Shops["81 Hungarian shops<br/>product pages, sitemaps,<br/>Shopify and WooCommerce data"]
    Feeds["Affiliate product feeds<br/>(option: ABOUT YOU, Answear)"]
  end
  subgraph Engine["Engine: free plans, 0 Ft a month"]
    Collector["Collector<br/>GitHub Actions,<br/>08:17 and 20:17 UTC"]
    Catalogue[("Catalogue<br/>offers, price history,<br/>photo index")]
    API["Search API on Render<br/>words, filters, deals,<br/>photo, live price re-check"]
  end
  subgraph Product["Product: the shopper page"]
    Page["Search bar (words or photo)<br/>filter row with counts and Sort<br/>product grid that loads as you scroll<br/>Deals tab"]
  end
  subgraph Demand["Demand: who it serves"]
    Shopper["Shoppers in Hungary<br/>one search, prices in forint"]
  end
  Shops --> Collector
  Feeds -.-> Collector
  Collector --> Catalogue --> API --> Page --> Shopper
  Shopper -- "opens an offer" --> Shops
  Shops -. "commission on a sale (option)" .-> Income["Income (option)"]
```

| Part of the model | Today | Where it lives |
|---|---|---|
| **Who it serves** | Shoppers in Hungary who want one search across many shops, priced in forint; bargain hunters; anyone with a photo of something they like. | The start page, the **Deals** tab, the **Photo** button |
| **What they get** | One clothing search over 44 clothing shops and the clothing of 13 marketplaces, in Hungarian or English; live filters with counts; deals backed by the shop's crossed-out price or our own 30-day price history, for every kind of shop in Deals and for clothing in the search's On sale filter; similar styles from a photo. | [`page.tsx`](web/app/page.tsx), [`live-filters.tsx`](web/app/_components/live-filters.tsx), [`deals.py`](src/fashion_finder_data/deals.py) |
| **How they reach it** | A website. Every search is a link to share: the address holds the words and filters. No account, no app. | [`search-url.ts`](web/lib/search-url.ts) |
| **Why they can trust it** | The page says what it did: what it read from the words, which words it left out, the box it compared in a photo, "Similar style" (not "same"). Each card says when its price was checked; prices older than 6 hours are re-checked on screen. | [`smart_query.py`](src/fashion_finder_data/smart_query.py), [`live_check.py`](src/fashion_finder_data/live_check.py) |
| **Key work** | Finding product pages (sitemaps, learned URL shapes, a site walk, Chromium for two shops), reading prices, keeping price history, spotting deals, ranking, the photo index. | [`src/fashion_finder_data/`](src/fashion_finder_data/), [scraper guide](docs/scraper.md) |
| **Key assets** | The catalogue (13,562 offers on 19 December 2026), its price history, the photo index (up to 5,000 offers), the shop list. | [`source_definitions.toml`](src/fashion_finder_data/source_definitions.toml), the snapshot release |
| **Partners** | The shops, which supply the offers and make the sale; GitHub Actions and Render free plans for hosting. *Option:* affiliate networks for licensed feeds and tracked links. | [`render.yaml`](render.yaml), [clothes](.github/workflows/fashion-finder-clothes.yml) and [deals](.github/workflows/fashion-finder-deals.yml) pipelines, [affiliate feeds](docs/data-research/affiliate-feeds.md) |
| **Costs** | 0 Ft a month. The price of free: the API sleeps when idle, so the first visit takes about a minute while it wakes and restores the catalogue. | [Hosted demo](#hosted-demo) |
| **Income** | None. *Option:* affiliate commission on sales that start with a click to a shop. The click-out exists; it would carry the shop's tracking link. | [Partner access handoff](docs/partner-access-handoff.md) |
| **Before it can go public** | Each shop's permission or a licensed feed: source policies and politeness are switched off for this personal experiment. Then the 30-task shopper evaluation. | [Important boundaries](#important-boundaries) |

**One search, end to end:** a shopper types `fekete kabát 30000 Ft alatt`. The page
reads the budget; the API reads *black coat* and finds the offers that match; the
filter row shows how many each choice would leave; cards show the price and when it
was checked, and stale ones are re-checked live; a click opens the shop's own page,
where the sale happens.

## What it looks like

Screenshots from 19 December 2026, taken on the [synthetic local demo](docs/local-demo.md).

![The landing page: header with the Search and Deals tabs, headline and one search bar](docs/images/ui-home.jpg)

**The search reads your words.** Typed: `women's red dress M`. The search keeps *red
dress* as the words, turns *women's* and *M* into the **For** and **Size** filters, and
says what it is showing ("Showing: red dress · Women · size M").

![Results for "red dress" with Women and size M chosen from the typed words](docs/images/ui-smart-words.jpg)

**Live filters above the results.** One row of dropdowns changes the results at once.
Each option shows how many offers it would leave, and a chosen filter shows in its own
dropdown.

![The filter row: For, Size, Shop, Category, Colour, a price range, On sale, Clear all, with Sort beside the heading](docs/images/ui-live-filters.jpg)

**Deals.** The Deals tab (`/deals`; old `/all-deals` links redirect there) lists
discounts from shops of every kind: fashion, electronics, home and garden, beauty, toys,
books, sport, pets and food. Type chips with counts, a minimum discount (20, 40 or
60 %), a shop, a price range and words narrow it; more cards load as you scroll, and
the filters live in the address. With Fashion chosen, a link opens the clothing search
with its On sale filter, where size, gender and colour work too.

![The Deals view: type chips with counts, filters and deal cards labelled Beauty, Food, Home, Pets and Sport (synthetic data)](docs/images/ui-all-deals.jpg)

**On sale.** The search's On sale filter (`/?on_sale=1`) lists clothing on sale,
biggest discount first. Each card shows the discount badge and the crossed-out "Was"
price.

![The search with On sale: four offers with -30%, -30%, -24% and -20% badges](docs/images/ui-deals.jpg)

**Photo search.** Upload a photo, crop it if you like, and get similar items, labelled
"Similar style": similar is not identical.

<table>
  <tr>
    <td valign="top" align="center"><img src="docs/images/ui-photo-panel.jpg" alt="The photo panel beside the search panel, with an uploaded photo of canvas shoes" width="420"><br><sub>Photo panel</sub></td>
    <td valign="top" align="center"><img src="docs/images/ui-photo-results.jpg" alt="Photo search results: the canvas shoes first" width="420"><br><sub>Photo results</sub></td>
  </tr>
</table>

**On a phone** the results show two to a row, and the filters open in a sheet with a
"Show N offers" button.

<table>
  <tr>
    <td valign="top" align="center"><img src="docs/images/ui-mobile-results.jpg" alt="Deals on a 390 px phone screen" width="260"><br><sub>Results</sub></td>
    <td valign="top" align="center"><img src="docs/images/ui-mobile-filters.jpg" alt="The filter sheet on a 390 px phone screen" width="260"><br><sub>Filter sheet</sub></td>
  </tr>
</table>

**Match by look, in Hungarian** (local only; October 2026 design, on the
[practice catalogue](docs/practice-catalogue.md)'s ABO products, photos © Amazon.com,
CC BY 4.0). "piros női cipő" is read as *red women's shoes*.

![Look search results with the "Searching for" line](docs/images/design-look-search.jpg)

The demo's products and prices are invented; its five photos and the query photo
([Converse Shoes](https://commons.wikimedia.org/wiki/File:Converse_Shoes.jpg) by
Wilfredor) are CC0 ([credits](docs/demo-image-credits.md)). Real shop photos are never
stored in this repository.

## What a shopper can do

1. **Type what you want**, in Hungarian or English, with or without accents. The
   search reads more than keywords (`smart_query.py`):
   - who it is for (`női`, `men's`, `gyerek`) becomes the **For** filter, judged from
     each offer's title, category, the shop's own category and its URL;
   - a size (`M`, `42`, `41.5`) becomes the **Size** filter;
   - a budget (`fekete kabát 30000 Ft alatt`, `under 15 000 Ft`) sets the price limit
     (read by the page, `web/lib/query.ts`);
   - sport words add their cues: `men's football shoes` also finds boots sold as
     *stoplis* or with stud types such as FG, AG or TF;
   - a kind of item (`shoes`, `kabát`) keeps out offers whose title names another
     kind, so `football shoes` no longer lists the football shop's balls, shin guards
     and goalkeeper gloves, and `shoes` no longer lists shoe polish. Close kinds count
     as one: coat and jacket, shirt and top, trousers and jeans.

   When no offer has every word, the search drops the words that match nothing, then
   the most common one, and says which it left out. It never drops them all.
2. **Narrow the results live** from the filter row above them: For, Size, Shop,
   Category, Colour, a price range and **On sale**, with Sort (best match, lowest or
   highest price, freshest price, biggest discount) beside the heading. Each option shows
   how many offers it would leave. Offers that list your size come first; offers from
   shops that list no sizes follow them instead of disappearing. **For** works the same
   way: offers marked for that person (or unisex) come first, then those whose title
   names nobody, and its counts are the marked offers. Under **Best match** the
   closest match comes first and For and Size only break ties, so a sneaker marked
   for men never jumps above football boots that match the words better. Typing a new
   search starts with no filters. A product that a shop lists as one page per size
   (New Balance, About You) is one card with all its sizes; with a size chosen, its
   link opens that size.
3. **Open Deals** to see discounts from shops of every kind, biggest first. An offer
   counts as on sale when the shop shows a crossed-out regular price, or when our own
   price history saw it drop in the last 30 days below every price of the 30 days
   before (`deals.py`). Each offer has a type: a shop that sells one kind of thing
   gives it (IKEA: home, MediaMarkt: electronics), and a marketplace (eMAG, Pepita,
   Tchibo) types each offer from its category and title (`departments.py`). Clothing
   from a marketplace also shows in the search; the rest shows only in Deals, so a
   search for "kabát" never lists lamps.
4. **Narrow clothing deals** in the search with the **On sale** filter, together with
   size, gender and colour. Deals also show in ordinary results, as a "-N%" badge and
   a "Was" price.
5. **Trust the price on screen.** When a shown offer was last checked more than 6 hours
   ago, the page asks the API to read that product page again and updates the card
   (`live_check.py`). Each card says when its price was checked and what is known about
   stock.
6. **Upload a photo.** The app focuses on the main garment, draws the box it used,
   names what it saw ("Jacket · black") and lets you crop by hand or use the whole
   photo. Colour variants fold into a "+N colours" badge. Results are labelled
   **Similar style**: similar is not identical.
7. **Match by look** (local only): rank product photos by the description itself. The
   page shows how the query was read ("Searching for: black women's coat (from 'fekete
   női kabát')").
8. Open the offer on the shop's Hungarian website to confirm the details.

There is no account, checkout, delivery estimate, stock guarantee or price alert. A
search never starts a crawl; at most it re-checks a few stale offers on screen.

## Design

### Visual design

A calm shop layout, in the spirit of large fashion retailers: a serif display face for
headlines, a warm off-white background, dark ink for the main button, and coral kept
for sale prices and discount badges. A plain header strip stays at the top with the
logo, the **Search** and **Deals** tabs and the fixed "Hungary · HUF"
market label. The
start page shows only the headline, one rounded search bar (words, a **Photo** button
and **Search**) and a few example searches.

After a search the headline folds away and the search bar stays at the top for the
next search. The results sit under one heading ("Results for …", "Deals right now",
"Like your photo") with the count and the Sort menu on the same row. Below it, one row
of dropdowns holds For, Size, Shop, Category and Colour (each option with its count), a
price range, an **On sale** toggle and **Clear all**. On a phone a **Filters** button
opens them in a bottom sheet, and the chosen filters show as removable chips.

Cards have no box: a 3:4 photo with a discount badge in its corner when on sale, then
the shop in small capitals, a two-line title, the HUF price (coral with the crossed-out
"Was" price when on sale) and one quiet line about when the price was checked and what
is known about stock. The whole card opens the shop's page. The grid has five or six
columns on a wide screen and two on a phone, and more results load by themselves as
you scroll; there is no "show more" button. Buttons are pills like the search bar. The
page always says what it did: what it
read from your words, which words it left out, the box it compared in a photo, and
labels for demo or practice items.

### System design

```mermaid
flowchart LR
  subgraph Collect["Collection (local, or GitHub Actions twice a day)"]
    A[collect: clothes and deals pipelines, 113 shops] --> N[Normalise and validate]
    R[refresh: due offers] --> N
    F[Partner feed CSV/XML] --> N
  end
  N --> D[(SQLite: offers, price history, runs, refresh queue)]
  N -->|token-protected ingest API| D
  D --> S[Snapshot release file]
  S -->|restored when the free API starts| D
  D --> I[fetch-images or index-photos]
  I --> X[(Photo index)]
  P[Source policy, now open] --> API
  D --> API[Django /api/v1: search, facets, deals]
  X --> API
  API -->|live re-check of a stale offer| Shop[Shop product page]
  API --> W[Next.js shopper page]
```

- **Collection:** `collect all` covers 113 shops in
  `src/fashion_finder_data/source_definitions.toml`: 5 `reviewed` (the LPP shops) and
  108 `auto` (best effort); 26 shops that block the crawler stay listed as `blocked`.
  The clothes pipeline runs the 44 clothing shops, the deals pipeline the other 69. For an `auto` shop the collector reads its sitemaps, learns
  which URL shapes are product pages from a few test fetches (`shape_learning.py`), or
  walks the site from its home page when the sitemaps list no products. It reads
  prices from schema.org data, embedded JSON, or the shop's own analytics event
  (`page_events.py`). Two shops (Footshop, ABOUT YOU) are read in headless Chromium.
  `refresh` re-checks known offers when they fall due. A blocked shop is skipped and
  reported; the collector never uses proxies, spoofing or CAPTCHA solving. See the
  [scraper guide](docs/scraper.md).
- **Politeness switch:** the refresh workflow sets `FASHION_FINDER_POLITENESS=off`, so
  robots.txt, TDMRep and opt-out tags are not read and requests to one host are spaced
  1 s apart (10 s by default). One request per host at a time, backing off on 429/503
  and stopping on a block stay on.
- **Storage:** raw JSONL is kept, records are normalised, deduplicated by source
  product ID or URL, and every price change and run error is recorded in SQLite. That
  price history is what the tracked deals are computed from.
- **Publication:** a default-deny source policy controls listing, photo display and
  photo processing separately; `FASHION_FINDER_POLICY_MODE=open` switches it off. The
  API hides stale, out-of-stock, non-HUF or foreign-link offers; unknown stock stays
  unknown.
- **Serving:** Django returns bounded, cursor-paged JSON. A first page also returns the
  filter counts (`facets`) and what it read from the words (`understood`). The page
  talks to the API through its own same-origin proxy.

### How photo search works

```mermaid
flowchart LR
  U[Shopper photo] --> B[Browser: apply rotation, drop metadata, max 1024 px, optional crop]
  B --> F[Auto focus: whole photo plus 7 regions, scored against garment and person prompts]
  F --> E[Marqo-FashionSigLIP embedding, INT8 ONNX]
  E --> K[Nearest indexed photos, one matrix product]
  K --> P[Policy, freshness and filters per offer]
  P --> V[Category vote plus zero-shot category and colour]
  V --> C[Fold colour variants]
  C --> O[Results and what was understood]
```

The model is [Marqo-FashionSigLIP](https://huggingface.co/Marqo/marqo-fashionSigLIP)
(Apache-2.0), pinned by SHA-256 and run on CPU with ONNX Runtime; uploads stay in
memory. Auto focus needs the text model too; without it the whole photo is compared.

### How match by look works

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

An optional pinned offline translator (opus-mt-hu-en) handles words the dictionary
does not know. Colour, category and gender boost results; price filters them. A size
rules out only offers whose size list lacks it, as in word search.

### Measured results

On the practice catalogue (3,387 products, held-out queries, INT8 models); details and
commands in [benchmark results](docs/benchmark-results.md).

| Task | Before | Now |
| --- | --- | --- |
| Photo of an item → same category in the top 5 (Hit@5) | 0.937 | 0.953 |
| Garment inside a street photo → that item first (Hit@1) | 0.35 | 0.60 |
| Hungarian phrase, match by look (MRR@10) | 0.876 | 0.958 |
| Same phrases in English (MRR@10) | 0.791 | 0.936 |
| Photo search time, 95th percentile (laptop) | | 1.2 s |

Auto focus costs about two points on clean product photos (exact item in the top 5:
0.702 → 0.685) and wins far more on street photos. The exact-item case for a real
person wearing the product is not measured: no licence-safe test set exists.

### API routes

| Route | Purpose |
| --- | --- |
| `GET /api/v1/health` | Service status, latest catalogue timestamp, photo and look capability, analytics setting, demo mode. |
| `GET /api/v1/search` | Eligible offers. Parameters: `q`, `category`, `colour`, `size`, `source`, `gender` (`women`, `men` or `kids`), `min_price`, `max_price`, `on_sale=1`, `sort` (`price-asc`, `price-desc`, `recent`, `relevance`, `discount`), `limit`, `cursor`. Each offer carries its `deal` (was price, percent, `shop` or `tracked`). A first page adds `facets` (counts per shop, category, size, gender and colour, on-sale count, price range) and `understood` (the words kept, the gender and size read from them, the words dropped). |
| `GET /api/v1/shops` | The shops a search can show offers from now, for the shop filter (clothing only). |
| `GET /api/v1/all-deals` | Deals from every kind of shop. Parameters: `type` (`fashion`, `electronics`, `home`, `beauty`, `toys`, `books`, `sport`, `pets`, `food`, `other`), `q`, `source`, `min_discount` (0–90), `min_price`, `max_price`, `sort` (`discount`, `price-asc`, `price-desc`), `limit` (1–50), `cursor`. Each item is an offer with its `deal`, `type` and `type_label`. A first page adds `facets`: counts per type and shop, counts at 20, 40 and 60 % off, and the `total`. |
| `GET /api/v1/offers/{id}` | One current, permitted offer or 404. |
| `POST /api/v1/offers/{id}/recheck` | Read a shown offer's product page again when its last check is older than 6 hours (`FASHION_FINDER_RECHECK_AFTER_HOURS`); one at a time, a gap per shop, 120 an hour. Off for the demo and with `FASHION_FINDER_LIVE_RECHECK=0`. |
| `GET /api/v1/search/look` | Match by look; returns `interpreted_query` and `interpretation` (language, translation, colour, category, size, price limits). |
| `POST /api/v1/search/image` | Photo search over an enabled photo index (or the five demo samples); returns what it understood in `query`. Uploads: up to 5 MB and 2048×2048 px; the page sends 1024 px. |
| `POST /api/v1/events` | Coarse daily metrics, only when analytics is enabled. |
| `/api/v1/admin/*` | Staff only: sign-in, pipelines, shops and starting a run, for the website's admin. Session login with CSRF; see the [admin guide](docs/admin.md). |
| `GET /api/v1/ingest/due`, `GET /api/v1/ingest/known`, `POST /api/v1/ingest/offers` | Token-only API for a refresh runner (503 unless `FASHION_FINDER_INGEST_TOKEN` is set); never publishes by itself and refuses demo and practice rows. |
| `GET /api/v1/ingest/photos`, `POST /api/v1/ingest/image-index` | Same token. A runner builds the photo index: it asks which permitted photos are missing, then uploads their vectors (never the photos). |
| `GET /api/v1/ingest/snapshot` | Same token. The catalogue and photo index as one archive, with every table outside the catalogue emptied; the refresh workflow publishes it as a release file. |

### Where the code lives

| Path | Responsibility |
| --- | --- |
| `web/app/page.tsx`, `web/app/_components/` | Shopper page, header with the Search and Deals tabs, and the live filter row (`live-filters.tsx`). |
| `web/app/deals/`, `web/lib/all-deals.ts`, `web/lib/sections.ts` | The Deals tab (`/deals`): filters in the address, response checks, type chips; the two header tabs. |
| `web/app/admin/`, `web/lib/admin.ts` | The admin (`/admin`, `/admin/shops`): sign-in, pipeline cards and start buttons, shop list and filters; the Admin header tab after sign-in. |
| `web/lib/` | Filter state and URLs (`filters.ts`, `search-url.ts`), deal and re-check answers (`deals.ts`, `recheck.ts`), budget phrases (`query.ts`), photo crop and upload, look-search display. |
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
| `src/fashion_finder_data/public_catalogue.py`, `api/` | Policy-aware search, filter counts and Django HTTP routes. |
| `src/fashion_finder_data/smart_query.py`, `sizes.py` | Reading gender, size and fillers from the words, dropping words that match nothing; size labels, order and fit. |
| `src/fashion_finder_data/deals.py`, `live_check.py` | Which offers are on sale and by how much; the live re-check of a stale offer. |
| `src/fashion_finder_data/departments.py` | The type of each offer (fashion, electronics, home…) for Deals, and which offers the clothing search shows. |
| `src/fashion_finder_data/snapshot.py` | The public catalogue snapshot the free API restores on start. |
| `src/fashion_finder_data/catalogue/` | Django models, migrations, the read-only staff admin and its Pipelines and Shop health pages, and the admin JSON routes the website uses (`admin_api.py`). |
| `src/fashion_finder_data/github_actions.py`, `shop_checks.py`, `shop_health.py` | Starting the workflows from the admin; one check per shop per run; the Shop health rows. |
| `config/source-policies.*.json` | The example (all pending) and the hosted demo's policy. |
| `tests/`, `web/lib/*.test.ts`, `.github/workflows/` | Tests, CI, and the scheduled refresh. |

## Run it

### Run the app locally with Docker

From the repository root in Bash or WSL, with Docker Compose installed:

```bash
cp .env.example .env
python3 -c 'import secrets; print("FASHION_FINDER_SECRET_KEY=" + secrets.token_urlsafe(48))' >> .env
mkdir -p data/feeds
cp config/source-policies.example.json data/source-policies.json
docker compose up --build -d
docker compose ps
curl -fsS http://127.0.0.1:8000/api/v1/health
```

Open **http://localhost:3000**. The API listens on
**http://127.0.0.1:8000**. Both ports bind to loopback. On Linux or WSL, set
`FASHION_FINDER_UID` and `FASHION_FINDER_GID` in `.env` to `id -u` and `id -g`
if they differ from 1000. Keep `.env` and the source policy private.

The example policy is deliberately **pending**, so a fresh install shows an
empty catalogue. Do not mark a shop approved merely to fill the UI; approving
for local evaluation is a separate, recorded owner decision (next section). Follow the
[local Docker runbook](docs/local-docker-runbook.md) to import a permitted feed,
inspect worker logs, back up SQLite, and check the app. The
[local Python/Node setup](docs/app-local-setup.md) covers development without
Docker.

For a populated **synthetic local demo**, run `bash scripts/start_local_demo.sh`
and open `http://127.0.0.1:3300`. The [demo guide](docs/local-demo.md) explains
its separate database, sample labels, and limits. Demo products never count
toward the real-source release gates.

### Run it on real products (local evaluation)

These are the steps of the 25 October 2026 run, from the repository root in Bash
or WSL. Times are what that run took on a laptop.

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

`GET /api/v1/health` should report `"image_search": "available"` and
`"text_to_image": "available"`. Next.js 16.4.0 may stop once on the first `next dev`
or `next build` to print a security notice; run the command again. `npm audit`
reports critical advisories fixed in 16.4.3, so upgrade before any public
deployment. To keep the data fresh, run `fashion-finder --data-dir data refresh`
(see the [scraper guide](docs/scraper.md)); rerun `fetch-images` and both index
commands afterwards so new offers get photos.

### Practice catalogue (no scraping)

`fashion-finder --data-dir <empty dir> load-practice-catalogue <practice dir>`
loads about 3,600 public-dataset products (ABO, CC BY 4.0; GLAMI-1M, Apache-2.0)
into their own data directory, never next to real data, so every search can be
tried and measured before retailers are approved. Building the practice folder,
loading it and running the page are described in the
[practice catalogue guide](docs/practice-catalogue.md); measured results for
every search option are in [benchmark results](docs/benchmark-results.md).

## Hosted demo

<https://fashion-finder-web.onrender.com> (page) and
<https://fashion-finder-api.onrender.com/api/v1/health> (API) run from `render.yaml`
on Render's free plan, in Frankfurt.

- **What it shows:** every shop the refresh workflow could read, with names, HUF
  prices, links to the shop, and photos loaded straight from each shop's own image
  server. `FASHION_FINDER_POLICY_MODE=open` in `render.yaml` lists every source; with
  it removed, `config/source-policies.render-listing.json` (an owner decision of 25
  October 2026, made without the shops' permission) limits it to the five LPP shops.
  On 19 December 2026 the hosted catalogue held 13,562 offers
  ([scraper guide](docs/scraper.md#hosted-demo-free-render-plan-temporary-database)).
- **Search:** words with live filters, Deals, live re-checks of stale prices, and
  photo search. The free instance (0.1 CPU, 512 MB) cannot build a photo index, so
  the scheduled run builds it: it downloads photos, encodes them with the pinned INT8
  vision model and uploads only the vectors (up to 5,000 photos). A photo search takes
  about 5 seconds there. Match by look is off: its text model does not fit in 512 MB
  beside the vision model.
- **Data:** the catalogue lives in temporary storage, wiped on every deploy and every
  wake-up; the free instance sleeps after 15 minutes without visitors. After each run
  the [clothes](.github/workflows/fashion-finder-clothes.yml) and
  [deals](.github/workflows/fashion-finder-deals.yml) pipelines publish the
  catalogue and photo index as the release file
  [`catalogue-snapshot`](https://github.com/alidin000/fashion-finder-data-pipeline/releases/download/catalogue-snapshot/catalogue-snapshot.tar.gz),
  and the API restores it when it starts (`FASHION_FINDER_SNAPSHOT_URL`). The workflow
  runs at 08:17 (discover new products) and 20:17 (refresh known ones) Budapest time.
  Vectors (never photos) are kept between runs in an `actions/cache` embedding cache.
- **Deploys:** both services deploy on their own when CI passes on `main`
  (`autoDeployTrigger: checksPass`), but only when a changed file matches the
  service's `buildFilter` (`src/**` and a few files for the API, `web/**` for the
  page). If the API stops following `main`, use **Manual Deploy → Deploy latest
  commit** on the `fashion-finder-api` service in the Render dashboard; the page then
  needs the matching API, for example for the Deals sort.
- **Setup once:** copy the generated `FASHION_FINDER_INGEST_TOKEN` from the Render API
  service's **Environment** page into the GitHub repository secret
  `FASHION_FINDER_API_TOKEN`, and set the secret `FASHION_FINDER_API_URL` to
  `https://fashion-finder-api.onrender.com`. Both must be **Repository secrets** under
  **Settings → Secrets and variables → Actions**. Details are under "Hosted demo" in
  the [scraper guide](docs/scraper.md).

## Data coverage and release state

**Hosted catalogue, December 2026.** With policies and politeness off, `collect all`
reads 113 shops; shops that block the runner or publish no readable prices are skipped
and reported. The hosted catalogue held 13,562 offers on 19 December 2026. Many shops
list no sizes, which is why a size filter keeps their offers after the ones that list
the size. Each refresh run's GitHub Actions job summary has one row per shop.

**Local run, 25 October 2026.** `collect all --all-categories --limit 1000`
stored 1,000 current offers from each reviewed shop (Reserved, Sinsay, Mohito,
House, Cropp) with no rejected records: every offer has a HUF price, photo URL,
colour and sizes. Categories covered sweaters, tops, jeans, trousers, jackets,
coats and dresses; 9 % had no mapped category, and the curated lists do not yet
include shirts, skirts, shoes, bags or accessories. Cropp's women's shorts
category answered 404 and was removed from the configuration. The policies for
these shops remain **pending** in the repository:
the local run was approved for local evaluation only.

Earlier checks: Zara and Pull&Bear did not yield usable live product data, and
H&M returned HTTP 403. Most large Hungarian shops block or challenge crawlers,
need JavaScript, or opt out of AI crawling; the
[candidate list](docs/hungarian-source-candidates.md) records each one and why.
ABOUT YOU and Answear advertise affiliate feeds, the better route for them:
publisher access, feed samples, and image-use terms are still needed.

A private beta needs two approved sources with at least 100 current offers in
one category, 30 manually checked offers per source, 30 consented shopping
tasks with at least 24 successful, permitted image relevance evidence, and a
live source-to-browser test. The [application progress](docs/application-progress.md)
tracks the implemented work and open gates. The [release handoff](docs/release-gate-handoff.md)
lists the exact outstanding evidence. The [partner access handoff](docs/partner-access-handoff.md)
and [shopper research handoff](docs/shopper-research-handoff.md) provide the
operator steps. The [task evaluation guide](docs/task-evaluation-guide.md)
describes how to record real-user results and replay text/photo rankings.
Private task inputs stay outside Git; the report excludes queries and photos.

## Collection tools and source status

- **Scrapy:** discovery (`collect`) and refresh (`refresh`) with RFC 9309 robots
  handling, Crawl-delay, per-host pacing and stops on 401/403 or a CAPTCHA (robots
  and opt-outs are skipped while politeness is off). Five LPP shops (Reserved,
  Sinsay, Mohito, House, Cropp) are `reviewed`; 108 more are `auto`, read by the
  generic sitemap, shape-learning and structured-data collector. A shop that
  publishes schema.org product data can be added as configuration.
  `benchmark-extraction` classifies a shop's extraction method and timing.
- **Scheduled pipelines:** two GitHub Actions workflows share the steps in
  `.github/workflows/fashion-finder-pipeline.yml`. The **clothes** pipeline
  (`fashion-finder-clothes.yml`, clothing shops) runs at 08:17 (discover) and 20:17
  (refresh) Budapest time, then `index-photos` (photo vectors only, cached with
  `actions/cache`). The **deals** pipeline (`fashion-finder-deals.yml`, every other
  kind of shop, marketplaces included) runs at 10:47 and 22:47 with a 90-minute crawl
  and no photo step. Each shop runs in exactly one (`--pipeline clothes|deals`). Both
  post to the token-protected ingest API, share one concurrency group so only one
  writes at a time, and publish the catalogue snapshot the API restores after a wipe.
  They skip until the `FASHION_FINDER_API_URL` and `FASHION_FINDER_API_TOKEN` secrets
  exist. See "Hosted demo" in the [scraper guide](docs/scraper.md).
  The same commands run as a Render cron job or on a self-hosted runner.
- **Admin:** the website's `/admin`, in the site's design, has a **Pipelines** page
  that explains each pipeline, shows its next and last runs, and starts it on GitHub
  (**Find new products** or **Update prices**), and a **Shops** page that shows each
  shop's last check (ok, partial, blocked, failed, empty), what changed, and which
  shops the config parks or blocks. After sign-in the header shows an **Admin** tab.
  The API's Django `/admin/` keeps the same two pages. Setup on Render:
  [admin guide](docs/admin.md).
- **Playwright:** Chromium rendering for shops marked `rendering = "browser"`
  (Footshop and ABOUT YOU). It does not guarantee access to a blocked storefront.
- **Crawlee:** compared with Scrapy on a local fixture; it is not required at
  runtime.
- **Feeds:** local CSV imports support all six source keys. ABOUT YOU and
  Answear are feed-only candidates with a dry-run validator and configurable
  local XML-to-CSV conversion; publisher access, the actual field mapping, and
  rights remain pending.

### TODO: Awin product-data integration

- [ ] Register Fashion Finder as an **Awin publisher** (not an advertiser). Use the public Fashion Finder website/demo as the promotional property and describe it accurately as a Hungarian fashion product-discovery and price-comparison platform.
- [ ] Complete Awin publisher verification and wait for account approval.
- [ ] Create an Awin Personal Access Token (PAT) and record the publisher ID. Store credentials only as GitHub Actions secrets or local environment variables; never commit them.
- [ ] Read the [Awin Search Products API documentation](https://help.awin.com/apidocs/search-products) and confirm the current endpoint, authentication, rate limits, eligible account access and response schema.
- [ ] Run a small API experiment using `locale=hu_HU` and queries such as `women jacket`, `sneakers`, `jeans` and `coats`.
- [ ] Measure Hungarian retailer coverage, product counts, HUF price coverage, availability, image URLs and canonical product URLs. Distinguish active affiliate tracking links from `joinUrl` results for advertisers not yet joined.
- [ ] Apply to relevant retailer programmes individually where useful; do not assume publisher registration automatically approves every advertiser.
- [ ] Confirm each advertiser's terms for product-data storage, display, price refresh, image use and affiliate-link requirements before importing or publishing its offers.
- [ ] Implement an Awin adapter that maps approved API results into the existing normalized offer schema, preserving retailer identity, source/provider, source product ID, canonical URL, tracking URL, currency, availability and observed timestamp.
- [ ] Add deduplication, freshness checks, error handling and tests using saved sample responses. Keep Awin collection separate from direct retailer scraping.
- [ ] Add the adapter to scheduled ingestion only after access, permissions and field mapping have been verified.

**Useful starting points:** [Awin publisher registration](https://www.awin.com/gb/publisher) · [Search Products API](https://help.awin.com/apidocs/search-products).

**Cost assumption to verify:** Publisher registration is advertised as free, but API access, advertiser participation, usage limits and data-use rights must be checked against the actual approved account and programme terms. Do not assume every retailer's catalogue is available or that every product image may be reused.

See the [source and licence review](docs/source-review.md),
[live source checks](docs/live-source-status.md), and
[remaining source decisions](docs/remaining-roadmap-decisions.md). The
[data research and plan](docs/data-research/README.md) sizes the working shops,
surveys new Hungarian shops, compares affiliate feed routes and lists licence-safe
test datasets.

## Ingestion pipeline in detail

1. Collect a small batch from one source.
2. Save raw source output to `data/raw/` as JSONL.
3. Normalize to the shared schema.
4. Validate fields and flag missing or malformed data.
5. Deduplicate by source plus source product ID/URL.
6. Upsert offers into local SQLite and append price observations.
7. Export normalized results and a collection-run report.

See the [architecture](docs/architecture.md), [data schema](docs/data-schema.md),
[pipeline roadmap](docs/roadmap.md), and [application implementation plan](docs/application-implementation-plan.md)
for the full contracts and delivery sequence.

## Development stack and checks

- Python 3.12
- Scrapy (robots-aware HTTP collection)
- Playwright for Python (optional Chromium rendering in the collector and diagnostics)
- Pydantic for schema validation
- Django ORM and migrations with SQLite for local persistence, API, and catalogue review
- Next.js and TypeScript for the shopper page
- Optional ONNX Runtime with pinned local Marqo-FashionSigLIP vision and text models
  (INT8 by default), an optional pinned opus-mt-hu-en translator, and a ViT baseline
- Docker Compose, Gunicorn, and WhiteNoise for local deployment
- JSONL for raw snapshots and portable exports
- Pytest, Ruff, ESLint, and TypeScript checks

GitHub Actions runs the Python and web checks and builds both Docker images on
pushes and pull requests. Local Python checks:

```powershell
python -m pytest
python -m ruff check .
python -m ruff format --check .
```

Existing SQLite catalogues are adopted by `fashion-finder migrate`; see the
[local app setup](docs/app-local-setup.md) before starting a development server.

## Windows quick start

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
# Required for --browser collection and browser diagnostics
python -m playwright install chromium
```

From the repository root, try one bounded Reserved sample:

```powershell
fashion-finder sources list
fashion-finder collect reserved --limit 1
fashion-finder collect all --limit 1
fashion-finder collect reserved --limit 3 --url https://www.reserved.com/hu/hu/noi/ruhak
fashion-finder collect sinsay --limit 300
fashion-finder collect cropp --limit 500 --url https://www.cropp.com/hu/hu/ferfi/ruhazat/farmerek
fashion-finder collect zara --browser --limit 3
fashion-finder collect hm --browser --limit 3
fashion-finder collect pullandbear --browser --limit 3
fashion-finder report <run-id>
fashion-finder export data/exports/catalogue.csv
```

`collect all` runs the sources marked `reviewed` or `auto` in `source_definitions.toml` (113 shops today; `--pipeline clothes` or `deals` takes one pipeline's share); `blocked`, `candidate` and `feed-only` sources need an explicit name. It reports each retailer independently and exits nonzero when any source fails. Use `--url https://...` with a single source to test a specific Hungarian category or product URL. Only HTTPS pages on that retailer's Hungarian storefront are accepted. The CLI never logs in, solves CAPTCHAs, or works around HTTP 403. Requests identify themselves as `FashionFinderBot` with a contact URL (`--contact-url` or `FASHION_FINDER_CONTACT_URL`). Discovery (`collect`) and refresh of known offers (`refresh`) are separate commands; see [the scraper guide](docs/scraper.md).

`--browser` renders both category and product pages in Chromium before the existing
parsers run. Scrapy checks `robots.txt` before each top-level navigation. Its
ten-second request delay applies to those navigations; Chromium also loads page
assets such as scripts and images. The per-source product limit, local storage,
and run reports still apply. The collector waits
1.5 seconds for scripts after each navigation; adjust with `--browser-wait-ms 3000`
(0–10000) if a page renders slowly. Run each blocked source separately to see its
own report. Browser mode has not produced verified records for Zara, H&M, or
Pull&Bear; a browser may still receive HTTP 403 or pages without usable prices.

To check whether a normal Chromium browser can see one category without importing data,
run `python scripts/browser_diagnostic.py zara` after installing Chromium with
`python -m playwright install chromium`. Repeat with `hm` or `pullandbear`.
It reports the HTTP status and visible product link/price counts without importing
any records. A browser can render JavaScript, but it cannot guarantee access to
pages that return HTTP 403. The diagnostic uses no stealth settings.

Reserved, Sinsay, Mohito, House and Cropp run on one LPP storefront platform. Their
category pages embed the listed products with price, regular price, images, colour and
per-size stock, so collection stores offers straight from the listing without one
request per product. Listings are cumulative (`?page=N` repeats earlier pages), so the
collector jumps to the page that should cover `--limit`. On 2026-10-13, 300 Sinsay
jackets took three category requests (pages 1, 5 and 6), not 300 product requests. One product listed under alias URLs
(`coat-2-…`) is stored once, under its plain URL. Pages without the embedded listing
fall back to following product links.

Reserved recognizes the public `kabatok`, `ruhak`, and `puloverek` category paths as coats, dresses, and sweaters. For LPP category URLs, a final path word such as `dzsekik` or `farmerek` maps to its category; a path that names two categories, such as `dzsekik-kabatok`, stays unclassified. The H&M adapter can read complete HUF offers from category cards if the page is accessible, but the live Scrapy check here was blocked before parsing.

Every collection writes raw JSONL under `data/raw/<source>/`, a run report under `data/reports/`, offers and price changes in `data/fashion_finder.sqlite`, and refreshed JSONL/CSV exports under `data/exports/`. These local outputs are ignored by Git. Repeat runs update an offer and add a price observation only when its price or currency changes.

Search the stored HUF offers without making another retailer request:

```powershell
fashion-finder search --query dzseki --max-price 30000 --sort price-asc
fashion-finder search --query "fekete kabát" --sort relevance
fashion-finder search --category dresses --source reserved --sort recent --limit 10
```

Text search ignores accents and translates common clothing and colour words both ways,
so `black coat`, `fekete kabát` and `fekete kabat` find the same listings, Hungarian
or English. It matches title, brand, description, category and colour, word by word:
a word of four or more letters may start or end a longer word (`kabát` finds
`kabátok` and `gyapjúkabát`), while a shorter one must be a whole word, so `red` no
longer matches `Redőzött`. `--sort relevance` (the shopper page's **Best match**)
ranks title hits above category or colour hits, and exact words above partial ones.
The web colour filter works the same way (`blue` matches `sötétkék`), and a size
such as `M` matches a combined size like `M/L`. The API's search also reads who an
item is for and a size out of the words, adds English sport and clothing words
(`football`, `hoodie`, `trainers`) to the Hungarian ones, and drops words that match
nothing; see [What a shopper can do](#what-a-shopper-can-do).

Search pages use a keyset cursor: scrolling to the end loads the page after the last
result shown, even if that item has since sold out or changed price.

Search returns JSONL with source links, prices, category, image URLs, and last-seen time. The default currency is HUF; use `--currency` for another stored currency. Budget comparisons and price sorting use exact decimal values within one currency. Results reflect the last collection, so unknown stock remains `unknown`.

Known English and Hungarian category labels map to shared keys such as `coats`, `jackets`, `dresses`, `sweaters`, and `shirts`. The original label is kept as `source_category`. Unknown labels stay unclassified and appear in quality reports instead of being guessed. Opening an older SQLite database adds `source_category` and maps its existing category values once.

Check freshness and field quality by retailer and category:

```powershell
fashion-finder quality --stale-after-days 7
fashion-finder quality --output data/reports/quality-check.json
```

The report counts old observations, missing fields, unmapped categories, malformed stored values, and unknown availability. It does not contact retailers or change offer status. An old observation means the listing needs another check; it does not prove the item was removed or sold out. `--output` creates a new JSON file and refuses to overwrite an existing one.

List offers that need a direct check:

```powershell
fashion-finder recheck --source reserved --stale-after-days 7 --limit 20
```

This command is read-only. It includes a direct URL only when the stored URL still passes
the retailer and Hungarian-market checks. Missing items in a bounded sample and HTTP
errors do not mark offers unavailable. See the [source-specific removal policy](docs/remaining-roadmap-decisions.md#removal-and-stock-policy).

To replay a raw file without network access:

```powershell
fashion-finder ingest reserved data/raw/reserved/<run-id>.jsonl
```

If a retailer provides an authorized product export, import a local CSV:

```powershell
fashion-finder import-feed zara path/to/authorized-products.csv
fashion-finder validate-feed aboutyou path/to/mapped-aboutyou.csv
fashion-finder map-xml-feed aboutyou path/to/download.xml path/to/mapping.json path/to/mapped-aboutyou.csv --observed-at <ISO-8601-download-time>
```

The CSV needs `product_url,name,price,currency` headers. Optional headers are
`sku,brand,category,description,original_price,image_url,colour,size,availability`.
Use one product per row, a full HTTPS URL on that retailer's Hungarian storefront,
and `HUF` prices. The command reads a local file; it does not fetch a feed URL or
grant permission to collect retailer content. Valid rows enter the same raw archive,
database, exports, and run report as web collection. Invalid rows are counted and
reported; a partial import exits nonzero. Scheduled feeds and `validate-feed`
also require `observed_at` with a timezone. The dry-run validator writes no
database or raw archive. No partner feed for the candidate sources has been
provided or verified; see the [onboarding steps](docs/hungarian-source-candidates.md).

LPP sources page through a category until `--limit` is met. Other sources sample the first category page only. Neither covers a full catalogue unless you pass its categories with `--url`. The limit is 1–60,000 product offers per source across all starting URLs; `--max-requests` and `--time-budget-minutes` bound the actual work, and each host keeps at least a 10-second delay (longer when its robots.txt asks for it; 1 second with `FASHION_FINDER_POLITENESS=off`). A JSONL export contains product and image URLs, but this does not grant rights to republish retailer content or images.

## First success criteria

- Source inventory and code-licence decisions are documented.
- Fixture records can pass through normalization and validation.
- A small collector batch produces raw JSONL and normalized output.
- Repeat runs update existing offers rather than creating duplicates.
- Each run records item counts, failures and timestamps.
- Prices, currency and product URLs can be manually verified for a sample.

## Important boundaries

- Software licences cover source code, not retailer content collected through it.
- Public visibility does not itself grant permission to reuse source code.
- Site terms, content rights and source-specific limitations are separate from code licensing.
- Do not design collectors to bypass logins, CAPTCHAs, access controls, or explicit blocks.
- This is a local feasibility experiment; country coverage, freshness and output quality remain unverified until tested.


## General shopping deals expansion

The Deals catalogue is being extended beyond fashion to cover Hungarian offers across electronics, furniture, home, DIY, beauty, books, toys, pets, food and other categories, plus coupon and conditional promotions. The implementation plan, current coverage audit, scheduling recommendation and TODO checklist are in [General shopping deals expansion](docs/general-deals-expansion-plan.md).
