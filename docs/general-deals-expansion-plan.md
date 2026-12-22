# General shopping deals expansion

Status: planning note, 2026-12-22.

## Goal

Expand All deals from a fashion-heavy catalogue into a Hungarian shopping-deals destination covering any product category: furniture, home appliances, phones, computers, electronics, tools, toys, books, beauty, pet supplies, food and other retail categories. Keep Fashion Finder's fashion search and photo matching focused on fashion.

## What exists today

- The live API endpoint is `/api/v1/all-deals`; it is already separate from the fashion-only search and Deals views.
- The live API returned 3,981 deals on 2026-12-22. Its type facets were Fashion 3,975, Home & garden 2, Toys & kids 1, Sport & outdoor 1, and Other 2. Electronics, Beauty & health, Books & media, Pets and Food & drink had no current deals in that response.
- The `source_definitions.toml` inventory has 83 source definitions: 76 best-effort auto sources, five reviewed sources, one demo source and one practice source. 78 default to Fashion, three are mixed marketplaces (eMAG, Pepita and Tchibo), and two are Home & garden (IKEA and Praktiker).
- The All deals taxonomy already defines Fashion, Electronics, Home & garden, Beauty & health, Toys & kids, Books & media, Sport & outdoor, Pets, Food & drink and Other.
- Mixed-marketplace offers are classified from the retailer category and product title. This is a useful start, but title keyword matching is not a robust substitute for retailer category mappings and a wider taxonomy.
- Deal detection currently recognizes (1) a retailer-provided crossed-out/original price, or (2) a tracked price drop in our own history. Tracked drops must start within 30 days, be below the previous 30-day observed low, and the previous price must have held for at least 24 hours. Shop-provided discounts are accepted from 1% through 90%; tracked drops from 5% through 90%. The UI currently exposes minimum-discount filters of 20%, 40% and 60%.
- This does not yet cover every kind of promotion: coupon codes, cart-level discounts, multi-buy/bundle offers, gifts, cashback, free delivery, member-only offers or bank-card promotions need separate promotion records and validation rules. Do not label these as a percentage discount unless the saving can be calculated and verified.
- A live `source=newbalance` API request returned 246 deals, so the source filter works at the API level. The page itself initially renders a loading state to a non-browser fetcher; verify it in a real browser before concluding that the frontend has loaded results.

## Existing scheduled pipeline

The existing GitHub Actions workflow `.github/workflows/fashion-finder-refresh.yml` runs at 08:17 and 20:17 Budapest time:

1. Morning: `fashion-finder collect all --all-categories` discovers new product offers across configured sources.
2. Evening: `fashion-finder refresh` revisits known offers that are due for checking.
3. Both runs write through the authenticated ingest API into the same Django catalogue.
4. The workflow then indexes photos and publishes a catalogue snapshot for the free Render API.

The workflow has a 50-minute catalogue crawl budget and a 120-minute job limit. The current schedule is enough to reuse for the first general-deals expansion. Do not create a second copy of the same retailer crawl: it would duplicate requests, compete for the same host limits and API/database capacity, and add maintenance.

A separate scheduled job becomes useful only for a genuinely different workload, such as authorized affiliate-feed downloads, coupon/promotion discovery, or a deliberately different cadence. It should reuse the same normalizer, source policy checks, ingest API, database and reporting—not create a second catalogue.

## Recommended architecture

Keep one shared catalogue and add source adapters by data-access method:

- Retailer site adapters: existing sitemap/category/product collectors, with category-specific configurations.
- Authorized affiliate product feeds: adapters for Awin, Tradedoubler, CJ/VIVnetworks, Dognet and direct merchant feeds where the account and individual advertiser programme permit it.
- Promotion/coupon adapters: separate from product-price scrapers; retain the promotion terms, code, eligibility, start/end time, exclusions and evidence URL.
- Optional discovery/search providers: use only where their terms permit persistent storage and display, and record provenance and checked time.

All adapters should emit the same canonical offer shape and then pass through normalization, validation, deduplication, source-policy checks and the existing ingest API. Keep affiliate tracking URLs separate from canonical retailer product URLs. Treat image display, image processing, caching and retention as separate permissions; feed access alone does not grant image rights.

## Work to do

### P0 — verify current behaviour and data quality
- [ ] Open All deals in a real browser and verify the source, type, discount and price filters, pagination, sorting and URL state.
- [ ] Check the full live type facets and source facets after the next scheduled run; distinguish zero current deals from a missing category implementation.
- [ ] Audit samples from mixed marketplaces (eMAG, Pepita, Tchibo) and verify that phones, laptops, furniture, appliances and other products receive the correct type.
- [ ] Add regression fixtures for Hungarian and English titles/category labels, including ambiguous words, and ensure unknown products stay Other rather than being misclassified.
- [ ] Review the scheduled workflow's current politeness override before scaling collection. Do not bypass robots rules, access controls, CAPTCHAs or explicit blocks.

### P1 — broaden retailer coverage
- [ ] Expand source definitions beyond fashion and sport: electronics retailers/marketplaces, furniture and home stores, DIY/tools, beauty, books, toys, pet supplies and grocery.
- [ ] Prioritize shops with public structured product data, stable sitemaps/category pages, or authorized feeds; verify each shop's terms and access rules before enabling it.
- [ ] Add category-specific listing URLs and source department/category mappings. A marketplace should remain mixed and classify each offer from its own category metadata first.
- [ ] Measure each source by discovered, valid, deduplicated and currently discounted offers—not by the number of configured shops.

### P1 — improve deal coverage
- [ ] Keep current crossed-out-price and tracked-price-drop logic.
- [ ] Add a promotion model for coupons, multi-buy, bundles, gifts, cashback, delivery offers and member promotions. Include eligibility, dates, exclusions, code, source/evidence URL and verification timestamp.
- [ ] Distinguish product-level markdowns from checkout-level promotions; calculate savings only when a reliable baseline and conditions are available.
- [ ] Add promotion filters and labels to All deals without pretending every offer has a comparable percentage discount.

### P2 — authorized feed integrations
- [ ] Continue the existing affiliate-network onboarding work: obtain publisher approval and individual advertiser approval, inspect real sample feeds and terms, and verify Hungarian market coverage.
- [ ] Build each network as a feed adapter, not a new product database or duplicate scraper.
- [ ] Stream large/compressed feeds, filter by market/category and report skipped/invalid rows rather than failing an entire large export.
- [ ] Keep feed credentials, feed URLs and raw exports out of Git.
- [ ] Confirm tracking-link rules, refresh limits, attribution requirements and separate product-image permissions before publishing.

### P2 — scheduling and operations
- [ ] Reuse the current morning discovery and evening refresh schedule for retailer products.
- [ ] If feed or promotion collection needs a different cadence, add a separate workflow/job only for that workload, with its own time budget and run report.
- [ ] Add per-category and per-source coverage dashboards, failure alerts, freshness thresholds and stale-deal expiry.
- [ ] Keep one shared API/database and avoid overlapping crawls of the same retailer.

## Success criteria

- Non-fashion categories have real, verified Hungarian offers—not just taxonomy labels.
- Each deal has a valid product/promotion URL, HUF price where applicable, a clear source, and a recent checked timestamp.
- Discounts are evidence-based and do not overstate savings.
- Coupon and conditional promotions clearly show their eligibility and exclusions.
- One failing source does not stop other sources.
- The existing fashion search and photo matching continue to return fashion only.
