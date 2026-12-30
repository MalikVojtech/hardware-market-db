# Hardware Market DB

A relational database and web catalogue of 453 desktop processors, graphics cards and memory kits, designed to track their prices on the Czech market.

![Graphics card catalogue](docs/screenshot.png)

**What it shows:** SQL schema design, versioned migrations, repeatable data loading with integrity checks, and a small FastAPI web app with a JSON API.

**Status:** the database, catalogue and web app work. **Price scraping is not built yet**, so price columns are empty. Product specifications have not been checked against manufacturer data, and the app marks them with a `?`.

**Built with:** Python, SQLite, FastAPI, Jinja2

## How to run it

You need Python 3.10 or newer.

```powershell
git clone https://github.com/Spajly/hardware-market-db.git
cd hardware-market-db
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

python scripts/init_db.py       # create the database
python scripts/seed_db.py       # load the 453 products (safe to re-run)
python run_web.py               # open http://127.0.0.1:8000
```

API documentation is at http://127.0.0.1:8000/docs.

## How it was made

I defined the goal and requirements, directed the design and tested the result. The code was written with AI-assisted coding (Claude Code).

## What's in the catalog

**453 products across three categories.**

### Processors — 256

| Brand | Count | Coverage |
|---|---|---|
| AMD | 88 | Ryzen 1000 → 9000 (Zen 1 – Zen 5), all X3D parts, G-series APUs, Athlon. AM4 + AM5. |
| Intel | 168 | 6th Gen Skylake → 14th Gen Raptor Lake Refresh, plus Core Ultra 200S. LGA1151 → LGA1851. Pentium/Celeron and the Processor 300 that replaced them. |

Known gap: the 35W **T-series** parts are only sparsely covered (two Skylake
entries). They are tray/OEM SKUs that rarely reach Czech retail. HEDT
(Threadripper, Core X) is out of scope entirely.

### Graphics cards — 119

| Brand | Count | Coverage |
|---|---|---|
| NVIDIA | 63 | GT 1030 / GTX 900 → RTX 50 (Maxwell – Blackwell), including GTX 16 and all SUPER/Ti variants. |
| AMD | 48 | RX 400 → RX 9000 (GCN 4 – RDNA 4), plus Vega and Radeon VII. |
| Intel | 8 | Arc A-Series (Alchemist) and B-Series (Battlemage) — the complete desktop lineup. |

Covers everything that realistically appears at Czech retail, new or used.
Deliberately excluded: laptop/mobile parts, workstation and datacenter cards
(Quadro/RTX Pro, Arc Pro, Instinct), and OEM-only variants never sold
standalone.

**Memory variants are separate products.** A 4GB RX 580 and an 8GB RX 580 are
different cards at different prices, so each capacity is its own row with its
own specs and its own price history — as are memory-*type* variants where the
bandwidth differs (GTX 1650 GDDR5/GDDR6, RTX 3060 Ti GDDR6/GDDR6X). The model
name carries the capacity whenever siblings exist, and `/gpus` can filter on an
exact size as well as a minimum.

Where one capacity dominates the used market, `data/seed/aliases.csv` points
the bare name at it, so a listing titled just `"RX 580"` still matches the 8GB
card. Genuinely ambiguous pairs (RTX 4060 Ti, RX 9060 XT, Arc A770) are left
unmapped on purpose.

Also excluded: China-only SKUs (RX 6750 GRE 10/12GB, RTX 4090 D).

### Memory — 78

| Type | Count | Coverage |
|---|---|---|
| DDR4 | 37 | 2666 – 4400 MT/s, 8 – 64 GB kits, JEDEC value sticks through Trident Z / Dominator. |
| DDR5 | 41 | 4800 – 8000 MT/s, 16 – 96 GB kits, XMP 3.0 and EXPO. |

Seven module vendors: Corsair, G.Skill, Kingston, Crucial, ADATA, TeamGroup,
Patriot. Desktop unbuffered DIMMs only — no SO-DIMM, RDIMM or server ECC.

Memory inverts the GPU model. A graphics card is seeded at chip level because
the retail item is a partner card; a memory kit *is* the retail item, so the
kit is the product. Same speed, different CAS latency or module split means a
different SKU at a different price, and each is its own row.

`launch_date` and `msrp_usd` are empty for every kit, by design. Memory SKUs
trickle out continuously and are street-priced from day one — there is no
launch MSRP to record, and inventing one would be worse than a blank. Prices
come from the scrapers.

GPUs are seeded at **chip level** — `GeForce RTX 5070 Ti`, not
`ASUS ROG Strix RTX 5070 Ti OC`. Retail listings are almost always AIB partner
cards, so `listings.board_partner` records which card a given offer was. That
keeps "cheapest RTX 5070 Ti in CZ" a single query while preserving the detail.

### On spec accuracy

Every row starts with `spec_verified = 0`. These specifications were authored
from general knowledge rather than scraped from Intel ARK, amd.com or
nvidia.com. Mainstream parts are reliable; obscure OEM chips are where errors
would hide. The GUI marks unverified rows with a `?` badge so the data never
looks more authoritative than it is. A later verification pass can flip the
flag per row.

Figures that follow from other figures are **derived, not stored**, so they can
never drift out of sync with what they come from:

| View | Derived | Formula |
|---|---|---|
| `v_gpu_catalog` | `bandwidth_gb_s` | `bus_bits / 8 × effective_Gbps` |
| `v_ram_catalog` | `bandwidth_gb_s` | `MT/s × 8` — per channel, not per kit |
| `v_ram_catalog` | `latency_ns` | `CL / (MT/s / 2) × 1000` |

`latency_ns` is the number that actually compares memory across generations:
DDR4-3200 CL16 and DDR5-6000 CL30 are both 10 ns, and the DDR5 kit simply
moves twice as much per transfer.

## Schema

Migrations in `db/migrations/`, applied in order and recorded in
`schema_migrations`.

**Catalog** — `manufacturers`, `categories`, `products`, `cpu_specs`,
`gpu_specs`, `ram_specs`, `product_identifiers`, `product_aliases`.

`products` is category-generic; type-specific columns live in a `*_specs` table
keyed by `product_id`. Migrations `002_gpus.sql` and `003_ram.sql` both
exercised exactly this path: neither touched `products`, `listings` or
`price_snapshots`. 002 added one column (`listings.board_partner`); 003 needed
nothing at all on the market side, since a memory kit is already the exact
thing a retailer sells.

`manufacturers` now holds module vendors (Corsair, G.Skill…) alongside the
silicon vendors, and the seed loader takes the manufacturer per row for
multi-vendor files rather than per file.

`product_aliases` is the one that matters for scraping. Turning
`"AMD Ryzen 5 5600X 3.7GHz Socket AM4 BOX"` into a product ID is the hardest
part of retail scraping, so the seeder generates ~6 name variants per product
(2584 total) — bare part number, no-space form, `R5 5600X` / `RTX 4070` /
`7800 XT` shorthands, and for memory the `DDR5 6000MHz` spelling Czech shops
use plus the name without its `(2x16GB)` split. `data/seed/aliases.csv` holds
manual additions.

> Note: bare-number aliases are ambiguous *across* categories — `7600` matches
> Radeon RX 7600, Ryzen 5 7600 and Core i5-7600. The future matcher must scope
> alias lookups by category (join `products.category_id`), which it always can,
> since scrapers know which category page they are on.

**Market** — `retailers`, `listings`, `price_snapshots`, `scrape_runs`,
`scrape_errors`.

The `listings` / `price_snapshots` split is the core design decision: a listing
is a stable retailer page, a snapshot is one observation of its price. That
gives a clean time series per retailer per product, and makes "cheapest now"
and "price three months ago" both single queries.

**Conventions**
- Money is `INTEGER` minor units (haléře) plus a `currency` column. Never floats.
- Timestamps are ISO-8601 UTC strings.
- Portable SQL, so moving to Postgres later is mechanical.

**Views** — `v_current_price`, `v_product_best_price`, `v_cpu_catalog`,
`v_gpu_catalog`. The GUI reads these exclusively, so it needs no changes once
prices start arriving.

## Web GUI

- `/` — processor catalog: sortable, filterable (brand, socket, generation, cores, X3D, iGPU, current-only)
- `/gpus` — graphics card catalog: filterable by brand, generation, VRAM (exact size or minimum), memory type, power
- `/ram` — memory catalog: filterable by brand, DDR4/DDR5, kit capacity, module count, speed, CAS, XMP/EXPO profile, height, RGB
- `/cpu/{slug}`, `/gpu/{slug}`, `/ram/{slug}` — full specs, aliases, identifiers, and price panels that fill in automatically once scraping runs
- `/api/products?category=cpu|gpu|ram`, `/api/products/{slug}`, `/api/stats`, `/api/filters` — JSON
- `/docs` — auto-generated OpenAPI docs

Server-rendered Jinja2, no build step, no JS framework. Dark and light themes
follow the OS setting.

## Layout

```
db/migrations/001_initial.sql   catalog + market schema
db/migrations/002_gpus.sql      gpu_specs, v_gpu_catalog, listings.board_partner
db/migrations/003_ram.sql       ram_specs, v_ram_catalog
data/seed/*.csv                 catalog data — editable in Excel
                                cpus_*/gpus_* split by vendor, ram_* by DDR generation
scripts/init_db.py              apply migrations
scripts/seed_db.py              load seeds (idempotent upsert by slug)
src/market_agent/db.py          connection + migration runner
src/market_agent/seed.py        CSV loader + alias generator (category-agnostic)
src/market_agent/queries.py     catalog reads, shared by web and future scrapers
src/market_agent/web/           FastAPI app, templates, CSS
run_web.py                      start the server
```

## Room for future updates

- **Migrations** — schema changes are new numbered `.sql` files. Adding GPUs, then memory, proved the path works on a live database.
- **Adding a category** — one row in `categories.csv`, one `*_specs` table, one entry each in `seed.SPEC_TABLES`, `seed.CATALOG_SOURCES` and `queries.CATEGORIES`, then a list and detail template. Memory was the second category through this path and needed no changes to the market half; motherboards, storage and PSUs follow the same steps.
- **`retailers` is data, not code** — adding a shop is one CSV row plus one adapter module. Six Czech retailers are seeded with `active = 0` and no adapter.
- **`condition` on `listings`** — used-market sources like Bazoš fit with no migration.
- **CSV seeds** — the catalog is editable without touching code; re-run `seed_db.py` to apply.

## Next phase

Retailer adapters writing into `listings` + `price_snapshots`, a scheduler, and
price-drop alerting. The schema is already shaped for all three.
