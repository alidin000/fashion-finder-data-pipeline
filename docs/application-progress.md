# Application implementation status

## Update, 19 December 2026

- **Sources:** `collect all` reads 78 shops (5 reviewed LPP shops and 73 `auto` shops)
  with sitemap shape learning, a site walk for shops without product sitemaps, prices
  from analytics events, and Chromium for two shops. Source policies and politeness
  are switched off for a personal experiment (`FASHION_FINDER_POLICY_MODE=open`,
  `FASHION_FINDER_POLITENESS=off`). The hosted catalogue held 13,562 offers on 19
  December.
- **Hosted demo:** the free API restores the last run's catalogue snapshot when it
  wakes, so it no longer starts empty. The photo index covers up to 5,000 offers.
- **Search:** the words are read for who an item is for, a size and sport cues; words
  that match nothing are dropped and named. Results have a live filter toolbar with
  counts (For, Size, Shop, Category, Colour, price range, On sale only, Sort), a
  bottom sheet on phones, and size tiers that keep shops without size lists. A kind
  of item in the words keeps out titles that name another kind (no balls or shoe
  polish for "shoes"), Best match ranks the closer match first, size pages of one
  product show as one card, and photo search keeps shops without size lists too.
- **Deals:** a Deals tab and deal badges, from the shop's crossed-out price or our own
  30-day price history. Since 23 December 2026 the
  night runs check every price that is due (`docs/scraper.md`, "The night's refresh");
  prices seen later in the day are re-checked live (after 13 hours, 3 at a time).
- **Look:** the shopper page was redrawn as a calm shop layout: a plain header with
  Search and Deals tabs, one rounded search bar that stays at the top after a search,
  one row of filter dropdowns with Sort beside the heading, and borderless product
  cards, two to a row on phones.
- **Speed (22 December 2026):** the API keeps the catalogue in memory and reads only
  changed offers, stores each offer's search words, and answers a repeated question
  from memory for 5 minutes; the website starts a search without waiting for
  `/health` and keeps each tab's last results. On a laptop a search went from 1–2 s
  to about 0.1 s with byte-identical answers
  ([architecture](architecture.md#search-speed)).
- **Memory (23 December 2026):** that release (`82bbf2a`) passed Render's 512 MB together
  with the photo model, and the API crashed in a loop. The catalogue now takes far less
  memory (393 MB at worst for the whole API), and `/health` answers while it loads
  ([architecture](architecture.md#memory-on-512-mb)). Photo uploads no longer read the
  whole photo index at once, which had stopped the API and lost that day's Clothes run.
- **Checks at `e6b33f7` and `93ce29b`:** Python tests, ruff, and the web tests, lint,
  typecheck and build pass in CI.

The release state is unchanged: no source is approved for public use, and the 30-task
shopper evaluation has not been run.

## Update, 25 October 2026

- **Search:** photo search focuses on the garment automatically, reads category and
  colour, offers other garments in the photo and folds colour variants. Look search
  reads Hungarian (476-entry fashion dictionary with suffix and compound handling,
  price and size phrases) and blends photo and product-text similarity. Measured on
  the practice catalogue: Hungarian phrase MRR@10 0.876 → 0.958; photo → category
  Hit@5 0.937 → 0.953; garment inside a street photo Hit@1 0.35 → 0.60 (see
  [benchmark results](benchmark-results.md)).
- **Scraper:** discovery and refresh are separate; a due-queue scheduler (migration
  0004) backs off on failures and needs two 404s six hours apart to remove an offer;
  robots, Crawl-delay and opt-outs are honoured; a token-protected ingest API and a
  scheduled GitHub Actions refresh exist (the workflow skips until its secrets and a
  persistent API are set). See the [scraper guide](scraper.md).
- **Practice catalogue:** about 3,600 licence-safe public-dataset products, loaded only
  into their own data directory ([guide](practice-catalogue.md)).
- **Local real-data run:** 5,000 current offers from Reserved, Sinsay, Mohito, House and
  Cropp (1,000 each, none rejected); 1,500 photos fetched and indexed with the INT8
  FashionSigLIP model; word, look and photo search verified in the API and the browser.
  The shops were approved for local evaluation only; the repository's policies stay
  pending.
- **Checks:** 294 Python tests, ruff, web typecheck, lint, tests and build pass.

The release state below is unchanged: no source is approved for public use, and the
30-task shopper evaluation has not been run.

## Status as of 13 October 2026

Updated 13 October 2026. This tracks the [technical application plan](application-implementation-plan.md). It describes the implementation in this revision, not a public release. Check the Git ref before using it as evidence for another branch.

| Work package | Status | Evidence and next action |
| --- | --- | --- |
| Shopper interviews and category choice | Blocked on research participants | No 8–12 interviews or consented 30-task evaluation set exists. Choose the launch category from that evidence; the [research handoff](shopper-research-handoff.md) is ready for the research owner. |
| Approved Hungarian sources | Feed onboarding ready; access and rights blocked | [ABOUT YOU and Answear Hungary](hungarian-source-candidates.md) are registered as feed-only candidates with Hungarian URL checks, generic local XML-to-CSV conversion, dry-run CSV validation, worker policy gating, and storefront labels. The [partner access handoff](partner-access-handoff.md) provides a request draft and evidence checklist. Actual XML field mapping remains unverified without a partner sample. No publisher access, approved source terms, feed samples, or image display/processing permissions have been supplied. The example policy denies all use. Existing Reserved collection evidence is extraction evidence only. |
| Collector correctness and CI | Included in this revision | Commits `5e141af` and `dc885e0` include limit/price/error fixes, CI, and optional browser diagnostics. Live Zara/H&M/Pull&Bear extraction remains unverified. |
| Public catalogue boundary | Implemented | A policy manifest grants listing/image uses separately; absent approval denies results. The API hides stale, out-of-stock, and foreign-host links. It does not mutate collector data or infer removal from HTTP errors. |
| Read-only API | Implemented for the bounded catalogue | Django routes: health, search, offer detail, and image search. Search supports HUF budget, category, colour, size, source, sort, and cursor pages. The image route validates uploads and searches either the isolated demo index or an explicitly enabled local product-image index; otherwise it returns 503. SQLite filters approved source/market, category, active state, HUF, priced offers, and stock before rows reach Python. Exact Decimal budgets, Unicode text, colour/size, freshness, sorting, and cursor pages still use an in-memory candidate set; benchmark again before catalogue growth. |
| Shopper UI | Implemented | Next.js page with responsive search, explicit and phrase-derived HUF budget, filters, match labels, source links, freshness, local photo preview, and empty/error states. It never inserts demo offers into API results. |
| Schema migrations, variants, embeddings, and identity matches | Django migrations added; richer models pending | The catalogue migration adopts the four existing SQLite tables; a later migration adds daily metric counters. Add variants and image models when approved data is available. Do not claim cross-retailer exact matches from similarity. |
| Visual relevance evaluation | Pretrained local encoder path and replay evaluator implemented; real evidence blocked | `index-images` validates locally supplied files against current offers and explicit image policy, then writes a versioned index offline. It supports the built-in descriptor and an optional checksum-pinned ImageNet-21k ViT encoder through ONNX Runtime. The API checks policy, image URL, and encoder version again at query time. `evaluate-rankings` replays private text and photo tasks against the same local catalogue and compares actual top-five results with independent relevance labels. `evaluate-tasks` remains available for manually recorded results. No real task set, retailer-permitted index, fashion-specific model validation, or relevance report exists. The local CC0 demo is excluded from release gates. |
| Launch-category coverage and manual audit tools | Implemented locally | `fashion-finder readiness` counts current public-eligible offers; `audit-sample` creates a review CSV of up to 30 offers per source; `audit-report` checks completed reviewer verdicts against the current catalogue and freshness policy. The tools cannot verify rights evidence, visit product pages, or evaluate shopper tasks. |
| Local deployment and feed refresh | Implemented for local Docker | `compose.yaml` runs migrations, Django/Gunicorn, Next.js, and an hourly worker. The worker imports changed timestamped, policy-approved CSV files; unchanged files do not refresh observation times. Both published ports bind to loopback. Docker image builds run in CI. See the [runbook](local-docker-runbook.md). |
| Synthetic local demo | Implemented for local testing only | A separate Docker project, database, policy, and ports show 12 invented items in the real API/UI. Five entries use bundled CC0 photos and a coarse colour/layout index for upload matching. Demo cards have no retailer links. The API hides demo rows unless `FASHION_FINDER_DEMO_MODE=1`; release tools exclude them. See the [demo guide](local-demo.md). This supplies no retailer or shopper evidence. |
| Anonymous analytics | Implemented, disabled by default | Optional browser events become daily low-cardinality counters. No query, photo, IP, user agent, or visitor ID is stored in those counters. The worker removes counters older than 30 calendar days. Access logs need separate review before public exposure. |
| Private beta | Blocked on external evidence | No two approved sources, 30 manual reviews per source, 30 consented tasks, permitted image index, live retailer smoke, or beta participants have been supplied. The [release handoff](release-gate-handoff.md) lists the exact evidence and commands. Local Docker deployment is not a public beta. |

## Verification performed locally

- Python: `.venv/bin/python -m pytest -q` — 75 tests passed; `.venv/bin/python -m ruff check .`, `ruff format --check .`, and Django system check passed. Onboarding tests cover both candidate feeds, policy gating, URL boundaries, validation without storage, and safe XML mapping with atomic output. Image-index tests cover permission gating, ranking, filters, stale URL exclusion, atomic rejection of invalid manifests, model checksums, and encoder-version mismatch. Ranking-replay tests cover actual text/photo result IDs, shared filters, source revocation, private output, invalid local photo paths, safe validation errors, and demo exclusion.
- Ranking-replay CLI smoke: an isolated temporary SQLite catalogue contained three synthetic current jackets from two declared sources and one bundled CC0 image. `index-images` then `evaluate-rankings` returned three relevant text top-five and photo top-five results. The single synthetic task correctly did not pass the 30-task gate. This is not shopper relevance evidence or retailer permission evidence.
- API image packaging: `docker build -f Dockerfile.api -t fashion-finder-api:ranking-evaluation .` passed; `docker run --rm --entrypoint fashion-finder fashion-finder-api:ranking-evaluation evaluate-rankings --help` showed the packaged command.
- API packaging: `docker build -f Dockerfile.api -t fashion-finder-api:xml-mapping-check .` passed. `docker run --rm --entrypoint fashion-finder fashion-finder-api:xml-mapping-check map-xml-feed --help` showed the packaged command. This is a local packaging check, not a live partner-feed test.
- Web: `npm run test`, `npm run typecheck`, `npm run lint`, and optimized `npm run build` passed with Node 24.15.0. The Docker web image was rebuilt for the synthetic demo smoke test.
- Local Docker smoke, using an isolated temporary data directory and **synthetic** approved policy: the migration completed, API became healthy, and the worker imported one timestamped Reserved fixture. The API and the web proxy returned the same search result; Django admin CSS returned HTTP 200. Chromium searched the catalogue at 390 px without horizontal overflow and displayed an in-memory photo preview with the unavailable-matching message. A malformed uploaded image returned 422; a valid PNG returned the expected 503. `analytics-report` showed one aggregate text-search counter, and a second worker run reported the feed unchanged. After rebuilding the final API image, the recreated stack again returned HTTP 200 for health and search. A SQLite backup copied to a separate file passed `integrity_check` and contained the synthetic offer.
- Synthetic local demo Docker smoke: `bash scripts/start_local_demo.sh` built both images, seeded 12 invented offers, and started healthy containers. The Next.js proxy reported `demo_mode: true` and `image_search: available` on port 3300. Posting the bundled red dress photo to `/api/v1/search/image` ranked its demo offer first; a dresses/15,000 Ft filter returned only that offer. Its image endpoint returned JPEG 200. Headless Chromium at 390 px uploaded the photo, showed five ranked cards with the red dress first, and had no horizontal overflow. This checks the local app path only.
- Offline product-image index smoke: an isolated local SQLite catalogue contained one synthetic Reserved-formatted offer using a bundled CC0 photo. `.venv/bin/fashion-finder --data-dir /tmp/fashion-finder-index-smoke index-images /tmp/fashion-finder-index-smoke/image-manifest.json --policy /tmp/fashion-finder-index-smoke/source-policies.json` indexed one file. A loopback Gunicorn process on port 8400 returned `image_search: available` and ranked that offer first after an HTTP photo upload. Revoking the synthetic policy immediately changed health to `unavailable` and upload to HTTP 503. This did not verify actual retailer permissions or a live offer.
- Pretrained image HTTP smoke: the checksum-pinned 88.6 MB INT8 ViT model at revision `36a2d12097fcbe6825ad782f885426181a401e5c` indexed two synthetic offers in an isolated catalogue. A loopback Gunicorn process on port 8402 reported image search available; uploading the bundled red CC0 sample ranked the red offer first. The temporary server was stopped after the request. This verifies local model/index/API compatibility, not fashion relevance, retailer rights, or live products.
- Optional-model packaging: `docker build --build-arg FASHION_FINDER_INSTALL_IMAGE_MODEL=1 -f Dockerfile.api -t fashion-finder-api:vit .` passed. Running that image with the pinned model mounted read-only loaded the 768-value encoder and reported its exact model/preprocessing/checksum version. `docker compose config --quiet` passed with the optional build and model settings. The final web Docker image also built successfully.
- Django HTTP smoke on a local loopback server with a temporary SQLite file and **local-only synthetic policy**: `GET /api/v1/health` returned `ok` and `image_search: unavailable`; `GET /api/v1/search?max_price=15000` returned one synthetic 9,995 Ft jacket; `GET /admin/login/` returned HTTP 200. A copied pre-Django `data/fashion_finder.sqlite` migrated successfully and the original file's hash remained unchanged. No retailer source or deep link was live-tested by this fixture.
- SQLite `EXPLAIN QUERY PLAN` on a category search used the source/market unique index and the new `offer_public_filter_idx` for retailer, status, currency, and category. This is a query-plan check, not a live traffic latency measurement.
- Local CLI smoke on a temporary SQLite catalogue and synthetic approved policy: `readiness --category jackets` counted one eligible Reserved offer and correctly failed the two-source threshold; `audit-sample` wrote one eligible review row. No retailer permission or live product page was checked.
- Local CLI smoke on a temporary SQLite catalogue and synthetic completed review: `audit-report` counted one passing row and correctly failed the two-source audit threshold. This did not verify a live retailer page or a real reviewer.
- Dependency review: `npm audit --omit=dev` found zero production dependency vulnerabilities. Full `npm audit` reported five high advisories in the development-only `eslint-config-next` → `fast-glob` → `micromatch` → `braces` chain; npm offered only a breaking downgrade to Next 14 tooling. Recheck when upstream publishes a compatible fix.

**Release state:** local Docker flow is runnable; private beta is not ready. The two-source rights gate, 30-offer audits per source, 30 real shopping tasks, permitted image relevance evaluation, and live approved-source smoke test remain open. Do not substitute the synthetic local smoke test for any of them.
