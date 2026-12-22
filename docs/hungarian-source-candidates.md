# Hungarian source candidates for the first private beta

Checked 13 October 2026. Working category: women's jackets, pending shopper
interviews. These are
**candidates**, not approved sources or evidence that their current feeds meet
the 100-offer threshold.

For the wider October 2026 survey of networks (Dognet, Tradedoubler, CJ, Awin) and
of shops selling in Hungary, see [affiliate feeds](data-research/affiliate-feeds.md)
and the [shop survey](data-research/hungarian-shop-survey.md).

**Latest:** where every configured shop stands, and the routes for the blocked ones,
are in [Status on 19 December 2026](#status-on-19-december-2026) at the end.

| Source | Public feed evidence | Access path |
| --- | --- | --- |
| ABOUT YOU Hungary | [VIVnetworks program](https://www.vivnetworks.com/hu/affiliate-katalog/aboutyouhu/) advertises an XML product feed. | Join the ABOUT YOU program through a CJ publisher account. |
| Answear Hungary | [VIVnetworks program](https://www.vivnetworks.com/hu/affiliate-katalog/answearhu/) advertises an XML product feed. | Join the Answear program through a CJ publisher account. |

VIVnetworks' [CJ feed guide](https://www.vivnetworks.com/en/product-feeds-on-cj-com/)
describes creating a product export under **Account > Subscriptions**. It says
CJ HTTP/S feed downloads need account credentials and that the selected website
determines the affiliate links. A public program listing therefore does not
provide a usable feed URL or establish permission to display or process images.

## What is ready locally

The `aboutyou` and `answear` source keys accept canonical Hungarian product URLs
under `https://aboutyou.hu/p/`, `https://www.aboutyou.hu/p/`,
`https://answear.hu/p/`, and `https://www.answear.hu/p/`. They are **feed-only**:
`collect` and browser diagnostics do not crawl them. The scheduled worker can
watch `data/feeds/aboutyou.csv` and `data/feeds/answear.csv`, but it blocks each
file until its source policy is approved with `access_method: "feed-csv"`.
There is no CJ downloader or retailer-specific field map because no account
access or sample feed has been supplied. A generic local XML mapper is now
available; its field paths must be set from the actual authorized export.

## Convert a downloaded XML file

Create a private JSON mapping after inspecting the export. This **synthetic**
example assumes `<product>` records with `<link>`, `<title>`, and `<price>`
children; these are not verified ABOUT YOU or Answear field names:

```json
{
  "record_tag": "product",
  "fields": {
    "product_url": "link",
    "name": "title",
    "price": "price"
  },
  "constants": {"currency": "HUF"}
}
```

Field paths use `/` for nested elements and `@name` for an attribute, for
example `price/@currency`. XML namespace prefixes are ignored. The first
matching child is used for each path; inspect feeds with multiple images,
prices, or variants before choosing a mapping. Keep the raw XML and the real
mapping file outside Git. Unpack compressed downloads before using this tool.

```bash
fashion-finder map-xml-feed aboutyou path/to/download.xml path/to/mapping.json path/to/aboutyou.csv --observed-at <ISO-8601-download-time>
fashion-finder validate-feed aboutyou path/to/aboutyou.csv
```

Use a timezone-aware download timestamp only when the export has no observation
field. If it does, map `observed_at` from the XML and omit `--observed-at`.
Conversion reads local files only, accepts XML up to 20 MB, rejects XML entity
declarations, validates every output row, and never overwrites an existing CSV.
It creates no database or policy approval. Do not place the output in
`data/feeds/` until its fields, source terms, and sampled links have been
reviewed. Treat mapped CSV as untrusted data; do not open it in a spreadsheet.

After obtaining a permitted feed and mapping it to the canonical CSV, check it
without writing data:

```bash
fashion-finder validate-feed aboutyou path/to/aboutyou.csv
fashion-finder validate-feed answear path/to/answear.csv
```

The required columns are `product_url,name,price,currency,observed_at`; the
timestamp must include a timezone and cannot be in the future. Prices must be
valid HUF values. Optional columns are `sku,brand,category,description,
original_price,image_url,colour,size,availability`. The validator reports up
to 20 row errors and exits nonzero if any row fails or the file has no products.
It checks structure and source URLs; it does **not** verify publisher rights,
feed freshness, product availability, or the source's claim that an image may be
used. It does not create a database, archive, or source approval.

## When access is granted

1. Keep the advertiser approval and full program terms in a private evidence
   store. Record the allowed website, attribution, link rules, feed refresh
   interval, and separate image display, processing, and retention permissions.
2. Download a small feed sample using the publisher account. Keep credentials,
   feed URLs, and raw exports outside Git.
3. Inspect its actual fields, currency, market URLs, image links, availability,
   and categories. Write a field mapping for the local XML converter and test it
   against the pipeline's timestamped CSV format. Use the feed's observation
   time only if it is supplied; otherwise
   record the download time as the observation time. `product_url` must be the
   direct Hungarian product page; keep any permitted affiliate tracking link
   separate until the offer model and link rules are reviewed.
4. Run `validate-feed` against the mapped CSV and manually review a sample of
   rows against the partner terms. Keep policies pending until the intended
   listing and image uses are confirmed. Then record the permission evidence
   privately, set the approved policy, and deliver the CSV atomically to
   `data/feeds/<source>.csv` for the worker.
5. Check at least 100 current public-eligible jackets per approved source and
   manually audit 30 offers per source. Run a live import-to-browser smoke test
   and open a real Hungarian product link from the deployed environment.

Thirty consented shopping tasks must still come from real participants. Public
product listings or fashion datasets cannot stand in for participant consent,
usefulness labels, and task-completion evidence. The [evaluation guide](task-evaluation-guide.md)
describes the private, pseudonymous report format.

## Web-collection candidates (2026-10-24)

Configured in `src/fashion_finder_data/source_definitions.toml` with
`status = "candidate"`: they never run in `collect all`, need an explicit command, and
their source policies in `config/source-policies.example.json` stay **pending**. Each
robots.txt was read on 2026-10-24 with the `FashionFinderBot` token (one request per
host). The [shop survey](data-research/hungarian-shop-survey.md) found no
automated-access clause in search excerpts of their terms; the full terms were not read
and must be read before any approval.

| Source | Discovery | Evidence | Still needed |
|---|---|---|---|
| Sportano (`sportano`) | Sitemap from robots.txt: `https://sportano.hu/sitemap/sitemap_hu.xml`, children matching `product` | Survey: Product JSON-LD with HUF offers | Child sitemap names unverified (a run that matches none lists them); terms; benchmark |
| eCipő (`ecipo`) | `--url` with a category page; product links under `/p/` | Survey: `ProductGroup` JSON-LD (now supported), " \| Ecipo.hu" title suffix (stripped by config) | A category URL (none documented, no sitemap in robots.txt); terms; benchmark |
| Modivo (`modivo`) | `--url` with a category page; product links under `/p/` | Survey: `ProductGroup` JSON-LD; priceless category `AggregateOffer` (now ignored on listings) | As eCipő |

### Candidates not added

October 2026 view, kept for the record. ABOUT YOU, Footshop, Sports Direct, CCC,
Deichmann and bonprix have been collected since; see
[Status on 19 December 2026](#status-on-19-december-2026).

| Shop | Reason |
|---|---|
| Answear | Web collection is the owner's decision; stays feed-only (`answear`). |
| ABOUT YOU | Client-rendered product pages; feed only (`aboutyou`). |
| Footshop | No JSON-LD or price meta; use its CJ XML feed with `map-xml-feed`. |
| Sports Direct HU | Its host was not recorded in the research. Localised JSON-LD types (`Termék`, `Ajánlat`) are now understood, so it should be configuration-only once the host, robots.txt and terms are checked. |
| Stradivarius | JSON-LD labels HUF amounts as `EUR`; sister brands block the collector. |
| CCC | No prices or JSON-LD in server HTML; would need browser rendering. |
| Zalando | robots.txt disallows GPTBot, CCBot, ClaudeBot and Google-Extended (an AI-use signal); unverified. |
| Deichmann | Sampled product URL had expired; unverified. |
| Decathlon, Fashion Days, Mango, Bershka, Sportisimo | Blocked or challenged the survey (403, CAPTCHA, 429, Akamai, Cloudflare); Sportisimo also sets `ai-train=no`. |
| bonprix | robots.txt disallows product pages; use its Tradedoubler feed. |
| SHEIN | Terms ban automated access. |
| C&A, Humanic, Tally Weijl, P&C, New Yorker, Orsay, LC Waikiki, KiK, Bibloo, Notino | No Hungarian clothing shop, or out of scope (survey). |
| Zara, H&M, Pull&Bear | Already configured as `status = "blocked"` (HTTP 403 in October 2026); excluded from `collect all`. |

## Status on 19 December 2026

39 of the 78 configured web shops hold offers: 13,753 offers in all, from the live
`/api/v1/shops` at 22:55 UTC. The other 39 were checked on 19 December with one
request each, using the collector's user agent, from the local development network.
The [shop survey re-check](data-research/hungarian-shop-survey.md#re-check-on-2026-12-19)
has the per-shop evidence.

```
78 shops in the config
collecting         ████████████████████ 39  (13,753 offers)
blocked by bots    ██████████ 19  403, challenge or CAPTCHA
not a working shop ███████ 13  dead, redirected or not Hungarian
no answer / TLS    ███ 5   Timberland, M&S, Reebok, …
not fashion        █ 2    eMAG, Temu
```

| Group | Shops | What answered |
|---|---|---|
| Collecting (39) | Largest: CCC 2,528, ABOUT YOU 522, bonprix 196, Sports Direct 184; small: Deichmann 19, Footshop 3 | 200 |
| Blocked by Akamai (7) | Zara, H&M, Pull&Bear, Bershka, Stradivarius, Mango, Zalando | 403; Zalando gives no answer or 403 |
| Blocked by Cloudflare (2) | Decathlon, Sportisimo | 403 challenge page |
| Blocked, other (10) | Answear, Massimo Dutti, Exisport, Levi's, Guess, Lacoste, Lindex, Dorko (403); Fashion Days (Tencent EdgeOne CAPTCHA); SHEIN (CAPTCHA host, no Hungarian path) | 403 or CAPTCHA |
| No answer or TLS refusal (5) | Hunkemöller, The North Face (TLS alert); Timberland, Marks & Spencer, Reebok (nothing within 25 s) | none |
| Not a working Hungarian shop (13) | Daalarna (EUR prices), Sizeer (under construction), Tom Tailor and Unused (another site's certificate), s.Oliver (page refreshes to itself), Puma (`/hu/hu/` 404), Salamander (redirects to astormueller.com), Benetton (redirects to it.benetton.com), Nanushka (site-builder page), Je Suis Belle (no products in its sitemap), Sport Factory (no sitemap), Snipes (`/hu-hu/` 404), Abodi (three history articles) | varies |
| Not fashion, or terms ban robots (2) | eMAG, Temu | not crawled |

### What changed on 19 December

- **Deichmann:** its shared `sitemap.xml` lists 21 countries before Hungary, and a
  run reads only 3 country sitemaps. It now reads
  `https://www.deichmann.com/hu-hu/hu-hu-sitemap-index.xml` (14,796 products). A
  local run collected 20 of 20. Each discovery run adds up to about 200 products,
  the per-shop request cap.
- **Footshop:** 21,292 products in its sitemap; a local browser run collected 10 of
  10. Why the live catalogue holds only 3 is not known yet; it needs the log of a
  Footshop-only discovery run.
- **Zalando:** Akamai Bot Manager answers the bare name `FashionFinderBot/0.1`, but
  not the full user agent with its contact link. That counts as blocked: dropping
  the contact link to get through would hide who we are.
- **Fashion Days** is blocked by Tencent EdgeOne, not Cloudflare. **Stradivarius**
  answers 403 now, so it is no longer "medium" difficulty.

### Routes for the blocked shops

The ways past a bot block (paid home-IP proxy networks, "stealth" browsers that hide
automation, CAPTCHA-solving services) all pretend to be a person, cost money and
break when the shop updates its protection. The collector does not use them: it
identifies itself honestly and does not change its identity, rotate addresses or
solve challenges.

```
our bot ──▶ Akamai / Cloudflare ──"is this a person?"──no──▶ 403
                                        │ yes
                                        ▼
                                   shop page
bypass = fake a "yes"        feed = the shop hands you the data
```

| Route | Free | Shop agrees | Data | Covers |
|---|---|---|---|---|
| Bypass tools | ❌ paid | ❌ | lots, until blocked again | all; not used |
| **Affiliate feeds** (recommended) | ✅ usually | ✅ | full catalogue with prices | about 5 of 19 |
| Ask the shop to allow `FashionFinderBot` | ✅ | ✅ if it says yes | full | any; low odds for big brands |
| Cloudflare [Verified Bot](https://developers.cloudflare.com/bots/concepts/bot/verified-bots/) | ✅ | the shop still decides | full | Decathlon, Sportisimo |
| Manual "save this page" button | ✅ | ⚠️ personal use only | one page per click | all; not built |

- **Affiliate feeds**, from [affiliate feeds](data-research/affiliate-feeds.md):
  Answear (CJ via VIVnetworks, XML feed listed); Decathlon and Exisport (Dognet,
  "XML feed" ticked; Dognet asks for feeds from at least 3 advertisers);
  Stradivarius and Lacoste (Tradedoubler, price comparison allowed, feed not
  stated). Joining is the owner's action; `map-xml-feed` above converts the export.
- **Verified Bot:** Cloudflare lists a checked bot as trusted. It needs signed
  requests ([Web Bot Auth](https://developers.cloudflare.com/bots/concepts/bot/signed-agents/web-bot-auth/))
  or fixed IP addresses, and must follow the
  [Verified Bots Policy](https://developers.cloudflare.com/bots/reference/verified-bots-policy).
  GitHub Actions IP addresses change, so signing would be needed. Each shop still
  chooses whether to let verified bots in.
- **Assessment (inference):** the Akamai shops are unlikely to open without a feed
  or a direct agreement. The five silent shops behave like Zalando's quiet block.
  Order to try: affiliate feeds first, then Verified Bot, then asking shops directly.

## Shops beyond fashion (22 December 2026)

The All deals tab shows discounts from shops of every kind. Each shop below got one
honest request per page (`FashionFinderBot` with its contact URL): robots.txt, then one
or two product pages through the normal reader.

```
added and working ████████████  IKEA, Praktiker, Pepita (+ eMAG, Tchibo already in)
needs a browser   ██████        MediaMarkt, dm (no product data in the HTML)
blocked or gone   ██████████    Alza, Notino, Douglas, LEGO (403); Extreme Digital
                                (no DNS); edigital (now redirects to eMAG)
```

| Shop | Department | Result on 22 December 2026 |
|---|---|---|
| IKEA | home | 10 of 10 saved; 6 with a crossed-out price. Its offers page (`/hu/hu/offers/limited-time-offers/`, linked from the home page) is read first. |
| Praktiker | home | 10 of 10 saved from the product sitemaps; none had a crossed-out price. Its offers page (`/ajanlatok`) loads products by script. |
| Pepita | mixed | 10 of 10 saved from `product-available-group.hu.xml`; none had a crossed-out price. Many sellers: fans, tools, shoes. |
| eMAG | mixed | Already configured; 5 of 5 saved in a local run the same day. The two pages sampled were not on sale; its crossed-out price is read now (below). |
| Tchibo | mixed | Already configured. Its 170 offers have no category, so the title decides: 136 are clothing. |
| MediaMarkt, dm | — | Product pages carry no structured product data without a browser; not added. |
| Notino, OBI, Rossmann, zooplus, JYSK, Bookline, Euronics | — | 403, 404 or no product page found in one try; not added. |

- **Department.** A shop's `department` in `source_definitions.toml` is what it sells:
  `home` for IKEA and Praktiker, `mixed` for marketplaces. A marketplace offer is
  fashion when its category, its shop category or its title names a garment;
  otherwise `departments.py` reads its type from Hungarian and English words.
- **Crossed-out prices, read from 22 December 2026.** The pages above were sampled off
  sale. On sale pages from each shop's own offers, the crossed-out price sits in page
  data that `extraction.regular_price` now reads: Praktiker's `oldPrice` ("Korábbi
  ár") in `__NEXT_DATA__`; eMAG's `lowest_price_30_days` in its `EM.offer` script,
  only when `is_visible`; Pepita's seller `lowestPrice` in `data-structured-data`,
  only when `canShowLowestPrice`. Both flags matter: a page with no discount can carry
  a higher 30-day lowest price that it does not show. eMAG's supplier RRP is never
  read. Other drops still come from our own price history (`tracked` in `deals.py`).

## Clean-up on 22 December 2026

41 of the 76 crawled shops had never saved an offer in the hosted catalogue (snapshot of
22 December, run 50943883527). One home-page request each, with the crawler's user
agent, sorted them:

- **Removed (no working shop):** Sizeer (page says "Fejlesztés folyamatban"), SNIPES
  (`/hu-hu/` 404), Tom Tailor and Unused (certificate for another host), s.Oliver (not
  a shop page), PUMA (`/hu/hu/` 404), Salamander (redirects to astormueller.com),
  Benetton (`/hu` redirects to it.benetton.com, 404), Nanushka (site-builder page),
  Abodi (history articles).
- **Kept as `blocked`, for a later look:** Zara, H&M, Pull&Bear, Zalando, Levi's,
  Lacoste, Lindex, Bershka, Stradivarius, Massimo Dutti (403 "Access Denied"); Decathlon,
  Sportisimo, GUESS (Cloudflare challenge); Mango (429 Vercel checkpoint); Answear (403
  "Site Maintenance"); Temu and SHEIN (terms ban automated access); Hunkemöller and The
  North Face (TLS handshake refused); Timberland, Marks & Spencer and Reebok (no answer
  in 20 s).
- **Still crawled, they answer now:** Fashion Days, Sportfactory, EXIsport, Jesuisbelle
  and Dorko. Home-page sale discovery may give them a way in.
- eMAG, IKEA, Praktiker and Pepita had no offers only because no discover run had
  happened since they were added.
