# General shopping deals expansion

Status: planning note, 2026-12-22.

## Goal

Expand All deals from a fashion-heavy catalogue into a Hungarian shopping-deals destination covering any product category: furniture, home appliances, phones, computers, electronics, tools, toys, books, beauty, pet supplies, food and other retail categories. Keep Fashion Finder's fashion search and photo matching focused on fashion.

## What exists today

**Update, 22 December 2026 (local branch, before the push):** `collect all` covers 113 shops: 44 clothing shops in the clothes pipeline and 69 in the deals pipeline (electronics 8, home 10, toys 13, books 8, beauty 5, pets 5, food 4, sport 3, marketplaces 13). 26 shops that block the crawler are listed as `blocked`; ten dead sites were removed (see `docs/hungarian-source-candidates.md`). The header has two tabs, Search and Deals (`/deals`). The bullets below are the audit as written before these changes.

- The live API endpoint is `/api/v1/all-deals`; it is already separate from the fashion-only search and Deals views.
- The live API returned 3,981 deals on 2026-12-22. Its type facets were Fashion 3,975, Home & garden 2, Toys & kids 1, Sport & outdoor 1, and Other 2. Electronics, Beauty & health, Books & media, Pets and Food & drink had no current deals in that response.
- The `source_definitions.toml` inventory has 83 source definitions: 76 best-effort auto sources, five reviewed sources, one demo source and one practice source. 78 default to Fashion, three are mixed marketplaces (eMAG, Pepita and Tchibo), and two are Home & garden (IKEA and Praktiker).
- The All deals taxonomy already defines Fashion, Electronics, Home & garden, Beauty & health, Toys & kids, Books & media, Sport & outdoor, Pets, Food & drink and Other.
- Mixed-marketplace offers are classified from the retailer category and product title. This is a useful start, but title keyword matching is not a robust substitute for retailer category mappings and a wider taxonomy.
- Deal detection currently recognizes (1) a retailer-provided crossed-out/original price, or (2) a tracked price drop in our own history. Tracked drops must start within 30 days, be below the previous 30-day observed low, and the previous price must have held for at least 24 hours. Shop-provided discounts are accepted from 1% through 90%; tracked drops from 5% through 90%. The UI currently exposes minimum-discount filters of 20%, 40% and 60%.
- This does not yet cover every kind of promotion: coupon codes, cart-level discounts, multi-buy/bundle offers, gifts, cashback, free delivery, member-only offers or bank-card promotions need separate promotion records and validation rules. Do not label these as a percentage discount unless the saving can be calculated and verified.
- A live `source=newbalance` API request returned 246 deals, so the source filter works at the API level. The page itself initially renders a loading state to a non-browser fetcher; verify it in a real browser before concluding that the frontend has loaded results.


## Expanded Hungarian retailer discovery (22 December 2026)

This is a researched candidate longlist, not a claim that every Hungarian retailer has been found. The official Hungarian storefronts below were located and checked as real retail destinations. **Website verified does not mean scraper/feed verified, permission granted, or that a public product feed exists.** Before enabling a source, inspect its robots rules, terms, product page structure, category pages/sitemaps, and any affiliate programme permissions.

### Already represented in the current source inventory

These are not new additions to configure; use them as existing coverage and audit their department mapping:

| Category | Retailer | Hungarian storefront | Current project note |
|---|---|---|---|
| Marketplace / mixed | eMAG | https://www.emag.hu/ | Already configured as mixed; verify product-level classification for electronics, home, toys and appliances. |
| Marketplace / mixed | Pepita | https://pepita.hu/ | Already configured as mixed; broad categories include electronics, furniture, pets, books, food and DIY. |
| Home & garden | IKEA | https://www.ikea.com/hu/hu/ | Already configured as home. |
| Home & DIY | Praktiker | https://www.praktiker.hu/ | Already configured as home; includes building, garden, lighting, appliances and furniture. |
| Mixed retail | Tchibo | https://www.tchibo.hu/ | Already configured as mixed; audit category mapping across home, clothing, kitchen and other rotating offers. |

The existing source inventory also contains multiple sport/outdoor retailers, including Decathlon, INTERSPORT, Sportisimo, Sportano and Sports Direct. Their storefronts span apparel, footwear, equipment and accessories; audit whether each should be a mixed source rather than assigning every product to Fashion.

### New candidates — electronics, computers and gaming

| Retailer | Official Hungarian storefront | Relevant range / reason to investigate |
|---|---|---|
| Alza | https://www.alza.hu/ | Phones, laptops, components, appliances, tools, office and home products. |
| MediaMarkt | https://www.mediamarkt.hu/ | Consumer electronics, phones, computing, gaming, appliances and home technology. |
| Euronics | https://euronics.hu/ | Large appliances, phones, tablets, computing, gaming, home, beauty and garden. |
| PCX | https://www.pcx.hu/ | Computers, components, peripherals, laptops and phones. |
| Aqua | https://www.aqua.hu/ | Computers, laptops, components, consumer and home electronics. |
| Notebook.hu | https://www.notebook.hu/ | Laptops, computers and accessories. |
| Konzolvilág | https://www.konzolvilag.hu/ | Consoles, games and gaming accessories. |
| Muziker | https://www.muziker.hu/ | Musical instruments, audio, DJ, studio, video and related technology. |
| HangszerPláza | https://hangszerplaza.hu/ | New and used instruments, sound/light equipment, studio and multimedia products. |

### New candidates — furniture, home, garden and DIY

| Retailer | Official Hungarian storefront | Relevant range / reason to investigate |
|---|---|---|
| JYSK | https://jysk.hu/ | Beds, mattresses, bedroom, living room, garden and home textiles. |
| XXXLutz | https://www.xxxlutz.hu/ | Furniture, lighting, kitchen, bathroom, textiles and home accessories. |
| mömax | https://www.moemax.hu/ | Furniture, office, lighting, kitchen, garden and decor. |
| Möbelix | https://www.moebelix.hu/ | Furniture, textiles, household and kitchen products. |
| OBI | https://www.obi.hu/ | DIY, building materials, garden, lighting, bathroom and technical products. |
| BAUHAUS | https://www.bauhaus.hu/ | DIY, tools, building, garden, home and workshop supplies. |
| Oázis Kertészet | https://oazis.hu/ | Plants, gardening and garden-related products; verify online catalogue completeness. |

### New candidates — beauty, drugstores and pharmacy retail

| Retailer | Official Hungarian storefront | Relevant range / reason to investigate |
|---|---|---|
| Notino | https://www.notino.hu/ | Perfume, cosmetics, skincare, haircare and personal care. |
| dm | https://www.dm.hu/ | Drugstore, beauty, personal care, household, baby and selected grocery products. |
| Rossmann | https://shop.rossmann.hu/ | Beauty, personal care, household, baby, health, food and pet categories. |
| BENU | https://benu.hu/ | Pharmacy retail, baby-mother, beauty, health and wellness products. |
| Patika24 | https://www.patika24.hu/ | Pharmacy webshop and consumer health categories. |

For pharmacy sources, define a specific compliance boundary before collection or promotion: do not treat prescription-only medicines as ordinary shopping deals. Check the rules that apply to each product class and advertiser; start with non-medicinal personal care, cosmetics, baby and general wellness products where appropriate.

### New candidates — pets

| Retailer | Official Hungarian storefront | Relevant range / reason to investigate |
|---|---|---|
| zooplus | https://www.zooplus.hu/ | Pet food and supplies for dogs, cats, small animals, birds, aquatics and horses. |
| Fressnapf | https://www.fressnapf.hu/ | Pet food, toys, bedding and animal accessories. |
| Petissimo | https://www.petissimo.hu/ | Pet food, accessories and animal-care products. |

### New candidates — books, toys and baby products

| Category | Retailer | Official Hungarian storefront |
|---|---|---|
| Books / media | Libri | https://www.libri.hu/ |
| Books / media | Bookline | https://bookline.hu/ |
| Toys | REGIO JÁTÉK | https://www.regiojatek.hu/ |
| Toys | JátékNet | https://www.jateknet.hu/ |
| Baby / children | Babaszafari | https://babaszafari.hu/ |
| Baby / children | Mini-Manó Babacentrum | https://www.minimano.hu/ |
| Baby / household | Pelenka.hu | https://www.pelenka.hu/ |

### New candidates — groceries and everyday essentials

| Retailer | Official Hungarian storefront | Relevant range / reason to investigate |
|---|---|---|
| Kifli.hu | https://www.kifli.hu/ | Grocery, bakery, fresh food, drinks, baby, home care, beauty, flowers and pets. |
| Tesco Online | https://bevasarlas.tesco.hu/shop/hu-hu/ | Grocery, household, baby, seasonal and selected non-food products. |
| Auchan Online | https://www.auchan.hu/ | Grocery, household, technical goods and general hypermarket assortment. |

**SPAR note:** do not list the old SPAR Online Shop as an independent web collector target. SPAR Hungary states that from 21 March 2025 its online shop moved to the Wolt platform and orders are placed there. Treat it as a potential Wolt/partner integration only after checking available merchant data access and terms.

### New candidates — automotive and office supplies

| Category | Retailer | Official Hungarian storefront |
|---|---|---|
| Automotive parts / accessories | Bárdi Autó | https://www.bardiauto.hu/webshop/ |
| Automotive parts / accessories | UNIX Autó | https://www.unixauto.hu/ |
| Office supplies / stationery | OfficeMarket | https://www.officemarket.hu/ |

### Separate marketplace / second-hand investigation

| Marketplace | Official Hungarian storefront | Handling recommendation |
|---|---|---|
| Jófogás | https://www.jofogas.hu/ | Classified listings include private sellers and used goods; keep separate from verified retailer markdowns and label condition/seller clearly. |
| Vinted | https://www.vinted.hu/ | Already represented in the source inventory; second-hand marketplace, not a conventional retailer price feed. |

### Further gaps found in a second research pass

A useful cross-check is PwC Hungary's 2025 e-commerce ranking. It highlights several important domestic merchants not yet present in the candidate longlist, including iPon, BestByte, BioTechUSA, HOMELUX, netkazán, 220volt and Brendon. The same report explicitly says OTP's fizz.hu marketplace has since closed; do **not** add fizz as an active retailer. Sources: [PwC 2025 eToplista (PDF)](https://www.pwc.com/hu/hu/kiadvanyok/assets/pdf/e-toplista_2025.pdf), [fizz.hu closure notice](https://www.fizz.hu/).

| Missing candidate | Official Hungarian storefront | Category | Why add it |
|---|---|---|---|
| iPon | https://ipon.hu/ | Computers / electronics | Major Hungarian IT retailer; computers, components, monitors and peripherals. |
| BestByte | https://www.bestbyte.hu/ | Electronics / appliances | Broad electronics and household technology retailer. |
| 220volt | https://www.220volt.hu/ | Cameras / photo / electronics | Photo, video, optics and consumer electronics. |
| Speedshop | https://speedshop.hu/ | Phones / mobile accessories | Mobile devices, accessories and related electronics. |
| FirstPhone | https://firstphone.hu/ | Phones / mobile accessories | Phones and mobile accessories; check current online catalogue and data access. |
| Samsung Hungary | https://www.samsung.com/hu/ | Brand-direct electronics | Phones, TVs, appliances, monitors and accessories; manufacturer-direct promotions can differ from retailer markdowns. |
| HOMELUX by Leziter | https://www.homelux.hu/ | Furniture / home | Furniture and home furnishings; useful gap between general marketplaces and furniture chains. |
| netkazán | https://netkazan.hu/ | Heating / plumbing / HVAC | Boilers, heating equipment, plumbing and installation-related products. |
| BioTechUSA | https://shop.biotechusa.hu/ | Sports nutrition / supplements | Large brand-direct catalogue; apply product-category and health-claim restrictions. |
| Brendon | https://www.brendon.hu/ | Baby / children | Baby equipment, strollers, car seats, nursery and children’s products. |

The PwC ranking is a useful prioritization signal, not proof of feed access or scraping permission. The storefront URLs above should be individually rechecked during source onboarding.

### Additional categories still underrepresented

The longlist is much better, but 'everything' also includes specialist retail that broad marketplaces may not classify or cover reliably:

- **Jewellery and watches:** dedicated watch, jewellery and accessories shops.
- **Optics:** glasses, sunglasses, contact lenses and optical accessories.
- **Musical instruments and pro audio:** instruments, studio gear, DJ and stage equipment.
- **Hobby, craft and collectibles:** art supplies, sewing, model kits, board games, collectibles and DIY craft.
- **3D printing and maker equipment:** printers, filament, CNC/laser accessories and components.
- **Industrial and professional supplies:** tools, workplace safety, electrical components, restaurant/hospitality supplies and B2B consumables.
- **Mobility:** bicycles, e-bikes, scooters, parts and accessories.
- **Auto parts and tyres:** expand beyond general accessories into vehicle-specific parts, tyres and service supplies.
- **Software and digital subscriptions:** only if the product model can represent digital licences, renewals, region restrictions and non-physical fulfilment.
- **Services and experiences:** tickets, travel, delivery and subscriptions should not be mixed into physical product offers; treat them as a separate deal type if added.

For these specialist categories, use the Árukereső merchant directory as a discovery source and validate each candidate's current storefront independently: https://www.arukereso.hu/stores/. It lists a broad range of Hungarian merchants across niche categories, but directory presence alone does not establish that a shop is active, has a useful product catalogue, or permits collection.

### Category coverage audit — avoid assuming the taxonomy is complete

Before calling the platform 'all shopping deals', compare the category taxonomy against actual offers and source coverage. Recommended additional canonical types to consider:

- jewellery_watches
- optics
- musical_instruments
- hobby_crafts
- office_business
- industrial_supplies
- automotive
- mobility
- software_digital
- services_experiences

Do not create a new top-level type for every niche if it makes the interface unwieldy. Keep a manageable set of shopper-facing categories and store finer-grained subcategories separately. Preserve Other as a fallback and add a report for unclassified items so the taxonomy can improve from real examples.

### Research sources and caveats

- [PwC Hungary — 2025 eToplista](https://www.pwc.com/hu/hu/kiadvanyok/assets/pdf/e-toplista_2025.pdf): domestic e-commerce merchant shortlist and category context.
- [Árukereső — merchant directory](https://www.arukereso.hu/stores/): broad candidate discovery across specialist Hungarian webshops.
- [Alza category catalogue](https://www.alza.hu/EN/catalog): illustrates how one broad retailer can cover electronics, appliances, home, tools, toys, office, pets, sport and more.
- [Pepita marketplace](https://pepita.hu/): confirms broad marketplace categories including electronics, construction, furniture, vehicles, office, food, books, toys and beauty.
- [Fizz closure notice](https://www.fizz.hu/): confirms the platform has ceased trading and should be excluded from active source onboarding.

### First-wave implementation shortlist

Start with sources that have a broad assortment and a strong chance of returning offers across several non-fashion types:

1. **Electronics:** Alza, MediaMarkt, Euronics, PCX and Aqua.
2. **Furniture / home:** JYSK, XXXLutz, mömax and Möbelix.
3. **DIY / garden:** OBI and BAUHAUS.
4. **Drugstore / beauty:** dm, Rossmann and Notino.
5. **Pets:** zooplus, Fressnapf and Petissimo.
6. **Books / toys / baby:** Bookline, Libri, REGIO JÁTÉK, JátékNet and Babaszafari.
7. **Groceries:** Kifli, Tesco and Auchan.

This shortlist is about category coverage and business relevance, not confirmed crawler compatibility. Prefer a permitted affiliate/product feed where available; otherwise perform a small, compliant live feasibility test before adding the shop to `collect all`. Track each retailer with separate statuses for `website_verified`, `terms_reviewed`, `robots_checked`, `feed_available`, `collector_tested`, `policy_approved` and `public`. Do not collapse these into one generic "supported" flag.

## Existing scheduled pipeline

**Update, 23 December 2026:** the refresh runs moved to the night, 22:17 for clothes and 00:47 for deals, and check every due offer (`docs/scraper.md`).

**Update, 22 December 2026:** the one workflow is now two pipelines that share their steps (`.github/workflows/fashion-finder-pipeline.yml`). The clothes pipeline (`fashion-finder-clothes.yml`) crawls clothing shops at 08:17 and 20:17 Budapest time and builds the photo index. The deals pipeline (`fashion-finder-deals.yml`) crawls every other kind of shop, marketplaces included, at 10:47 and 22:47, with a 90-minute crawl and no photo step. Each shop runs in exactly one of them, so no retailer is crawled twice. Both write to the same API and share one concurrency group. The text below describes the single workflow as it was before.

The existing GitHub Actions workflow `.github/workflows/fashion-finder-refresh.yml` ran at 08:17 and 20:17 Budapest time:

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
- [ ] Work through the expanded retailer longlist above; start with the first-wave implementation shortlist and record separate discovery, terms, robots, feed, collector and publication statuses for every shop.
- [ ] Reclassify multi-category sources such as sport retailers as `mixed` where appropriate; otherwise their non-fashion products may be forced into Fashion by the current source-level department setting.
- [ ] Add source-specific category mappings before enabling each source; do not infer a product's type from the shop name alone.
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
