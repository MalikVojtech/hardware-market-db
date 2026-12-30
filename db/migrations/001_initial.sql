-- ============================================================================
-- Market Agent — initial schema (migration 001)
--
-- Two halves:
--   CATALOG — canonical product data, seeded from data/seed/*.csv
--   MARKET  — retailers, listings, price time series. Created empty; filled
--             later by scrapers.
--
-- Conventions:
--   * All money is INTEGER minor units (haléře / cents). Never floats.
--   * All timestamps are ISO-8601 UTC strings ('2026-07-27T18:48:00Z').
--   * Portable SQL where practical, so a later move to Postgres is mechanical.
--     SQLite-specific bits (FTS5, AUTOINCREMENT-free INTEGER PRIMARY KEY) are
--     marked below.
-- ============================================================================

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------------
-- Migration bookkeeping
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    applied_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- ===========================================================================
-- CATALOG
-- ===========================================================================

CREATE TABLE manufacturers (
    id    INTEGER PRIMARY KEY,
    slug  TEXT NOT NULL UNIQUE,          -- 'amd', 'intel'
    name  TEXT NOT NULL                  -- 'AMD', 'Intel'
);

-- Component categories. Only 'cpu' is populated now; adding GPUs later means
-- one row here plus a gpu_specs table — nothing else changes.
CREATE TABLE categories (
    id    INTEGER PRIMARY KEY,
    slug  TEXT NOT NULL UNIQUE,          -- 'cpu', 'gpu', 'ram', 'motherboard'
    name  TEXT NOT NULL
);

-- Category-generic product identity. Anything true of every component type
-- lives here; type-specific attributes live in a *_specs table keyed by
-- product_id.
CREATE TABLE products (
    id               INTEGER PRIMARY KEY,
    category_id      INTEGER NOT NULL REFERENCES categories(id),
    manufacturer_id  INTEGER NOT NULL REFERENCES manufacturers(id),

    slug             TEXT NOT NULL UNIQUE,   -- 'amd-ryzen-5-5600x' (seed upsert key)
    model            TEXT NOT NULL,          -- 'Ryzen 5 5600X'
    full_name        TEXT NOT NULL,          -- 'AMD Ryzen 5 5600X'

    series           TEXT,                   -- 'Ryzen 5000', 'Core 14th Gen'
    generation       TEXT,                   -- 'Zen 3', 'Raptor Lake Refresh'

    launch_date      TEXT,                   -- 'YYYY-MM-DD', day precision may be approximate
    msrp_usd_cents   INTEGER,                -- launch MSRP, USD minor units

    discontinued     INTEGER NOT NULL DEFAULT 0 CHECK (discontinued IN (0, 1)),

    -- 0 = specs authored from general knowledge, not yet checked against a
    -- primary source (Intel ARK / amd.com). Flip to 1 only after verification.
    spec_verified    INTEGER NOT NULL DEFAULT 0 CHECK (spec_verified IN (0, 1)),

    notes            TEXT,
    created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX idx_products_category_mfr ON products(category_id, manufacturer_id);
CREATE INDEX idx_products_generation   ON products(generation);
CREATE INDEX idx_products_series       ON products(series);

-- CPU-specific attributes. 1:1 with products where category = 'cpu'.
CREATE TABLE cpu_specs (
    product_id          INTEGER PRIMARY KEY REFERENCES products(id) ON DELETE CASCADE,

    socket              TEXT,            -- 'AM4', 'AM5', 'LGA1700', 'LGA1851'
    codename            TEXT,            -- 'Vermeer', 'Raptor Lake'
    architecture        TEXT,            -- 'Zen 3', 'Golden Cove + Gracemont'
    process_node        TEXT,            -- 'TSMC 7nm', 'Intel 7'

    -- For Intel hybrid parts cores = p_cores + e_cores.
    -- For homogeneous parts p_cores/e_cores are NULL and cores stands alone.
    cores               INTEGER,
    p_cores             INTEGER,
    e_cores             INTEGER,
    threads             INTEGER,

    base_clock_mhz      INTEGER,         -- P-core base on hybrid parts
    boost_clock_mhz     INTEGER,         -- max single-core boost

    l2_cache_kb         INTEGER,         -- total L2 across all cores
    l3_cache_mb         INTEGER,

    tdp_w               INTEGER,         -- AMD TDP / Intel base power
    max_turbo_power_w   INTEGER,         -- AMD PPT / Intel max turbo power

    has_igpu            INTEGER NOT NULL DEFAULT 0 CHECK (has_igpu IN (0, 1)),
    igpu_model          TEXT,            -- 'Radeon Graphics', 'UHD 770'

    x3d                 INTEGER NOT NULL DEFAULT 0 CHECK (x3d IN (0, 1)),
    unlocked            INTEGER NOT NULL DEFAULT 0 CHECK (unlocked IN (0, 1)),
    boxed_cooler        INTEGER NOT NULL DEFAULT 0 CHECK (boxed_cooler IN (0, 1)),

    memory_type         TEXT,            -- 'DDR4', 'DDR5', 'DDR4/DDR5'
    memory_channels     INTEGER,
    max_memory_mhz      INTEGER,         -- officially supported speed

    pcie_version        TEXT,            -- '4.0', '5.0'
    pcie_lanes          INTEGER
);

CREATE INDEX idx_cpu_specs_socket ON cpu_specs(socket);
CREATE INDEX idx_cpu_specs_cores  ON cpu_specs(cores);
CREATE INDEX idx_cpu_specs_x3d    ON cpu_specs(x3d);

-- Hard identifiers. These are what make scraped listings matchable with
-- certainty rather than string similarity.
CREATE TABLE product_identifiers (
    id          INTEGER PRIMARY KEY,
    product_id  INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    id_type     TEXT    NOT NULL CHECK (id_type IN ('ean', 'upc', 'mpn', 'part_number', 'asin')),
    value       TEXT    NOT NULL,
    UNIQUE (id_type, value)
);

CREATE INDEX idx_identifiers_product ON product_identifiers(product_id);
CREATE INDEX idx_identifiers_value   ON product_identifiers(value);

-- Soft identifiers: name variants seen in the wild. Retailer titles rarely
-- match the canonical model string, so fuzzy matching needs these.
CREATE TABLE product_aliases (
    id          INTEGER PRIMARY KEY,
    product_id  INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    alias       TEXT    NOT NULL,
    source      TEXT,                    -- 'seed', 'alza', 'manual'
    UNIQUE (product_id, alias)
);

CREATE INDEX idx_aliases_alias ON product_aliases(alias);

-- ===========================================================================
-- MARKET  (created now, populated by scrapers in a later phase)
-- ===========================================================================

CREATE TABLE retailers (
    id             INTEGER PRIMARY KEY,
    slug           TEXT NOT NULL UNIQUE,
    name           TEXT NOT NULL,
    base_url       TEXT,
    country_code   TEXT NOT NULL DEFAULT 'CZ',
    currency       TEXT NOT NULL DEFAULT 'CZK',
    prices_include_vat INTEGER NOT NULL DEFAULT 1 CHECK (prices_include_vat IN (0, 1)),

    -- Dotted path to the adapter module implementing this retailer's scraper.
    -- NULL until that phase; `active` gates the scheduler.
    scrape_adapter TEXT,
    active         INTEGER NOT NULL DEFAULT 0 CHECK (active IN (0, 1)),
    rate_limit_rps REAL NOT NULL DEFAULT 0.5,

    notes          TEXT
);

-- A listing is a stable retailer page for one product. It persists across
-- scrapes; each observation of its price becomes a price_snapshots row.
CREATE TABLE listings (
    id               INTEGER PRIMARY KEY,
    retailer_id      INTEGER NOT NULL REFERENCES retailers(id) ON DELETE CASCADE,
    product_id       INTEGER REFERENCES products(id) ON DELETE SET NULL,  -- NULL = unmatched

    retailer_sku     TEXT,
    url              TEXT NOT NULL UNIQUE,
    raw_title        TEXT,                -- title as scraped, for re-matching later

    condition        TEXT NOT NULL DEFAULT 'new'
                        CHECK (condition IN ('new', 'used', 'refurbished', 'open_box')),

    -- How product_id was decided, so bad matches can be found and redone.
    match_method     TEXT CHECK (match_method IN ('ean', 'mpn', 'alias', 'fuzzy', 'manual')),
    match_confidence REAL,                -- 0.0 - 1.0

    first_seen_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    last_seen_at     TEXT,
    active           INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),

    UNIQUE (retailer_id, retailer_sku)
);

CREATE INDEX idx_listings_product  ON listings(product_id);
CREATE INDEX idx_listings_retailer ON listings(retailer_id, active);
CREATE INDEX idx_listings_unmatched ON listings(product_id) WHERE product_id IS NULL;

-- The time series. One row per observation. Append-only.
CREATE TABLE price_snapshots (
    id              INTEGER PRIMARY KEY,
    listing_id      INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
    scraped_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),

    price_cents     INTEGER NOT NULL,     -- haléře when currency = 'CZK'
    currency        TEXT    NOT NULL DEFAULT 'CZK',
    vat_included    INTEGER NOT NULL DEFAULT 1 CHECK (vat_included IN (0, 1)),

    shipping_cents  INTEGER,
    availability    TEXT CHECK (availability IN
                        ('in_stock', 'out_of_stock', 'preorder', 'on_order', 'discontinued', 'unknown')),
    stock_qty       INTEGER,

    scrape_run_id   INTEGER REFERENCES scrape_runs(id) ON DELETE SET NULL
);

-- The workhorse index: "latest price for this listing" and "this listing's
-- history over a date range" both use it.
CREATE INDEX idx_snapshots_listing_time ON price_snapshots(listing_id, scraped_at DESC);
CREATE INDEX idx_snapshots_time         ON price_snapshots(scraped_at);

-- ---------------------------------------------------------------------------
-- Scrape observability
-- ---------------------------------------------------------------------------
CREATE TABLE scrape_runs (
    id            INTEGER PRIMARY KEY,
    retailer_id   INTEGER REFERENCES retailers(id) ON DELETE CASCADE,
    started_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    finished_at   TEXT,
    status        TEXT NOT NULL DEFAULT 'running'
                     CHECK (status IN ('running', 'success', 'partial', 'failed')),
    items_found   INTEGER NOT NULL DEFAULT 0,
    items_new     INTEGER NOT NULL DEFAULT 0,
    items_failed  INTEGER NOT NULL DEFAULT 0,
    notes         TEXT
);

CREATE INDEX idx_runs_retailer_time ON scrape_runs(retailer_id, started_at DESC);

CREATE TABLE scrape_errors (
    id           INTEGER PRIMARY KEY,
    run_id       INTEGER REFERENCES scrape_runs(id) ON DELETE CASCADE,
    url          TEXT,
    error_type   TEXT,
    message      TEXT,
    occurred_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX idx_errors_run ON scrape_errors(run_id);

-- ===========================================================================
-- Full-text search  (SQLite-specific: FTS5)
--
-- External-content table over products, kept in sync by triggers. Searches
-- model names; aliases are searched separately by queries.py via LIKE, since
-- they live in their own table.
-- ===========================================================================
CREATE VIRTUAL TABLE products_fts USING fts5(
    full_name,
    model,
    series,
    generation,
    content = 'products',
    content_rowid = 'id',
    tokenize = 'unicode61'
);

CREATE TRIGGER products_fts_ai AFTER INSERT ON products BEGIN
    INSERT INTO products_fts(rowid, full_name, model, series, generation)
    VALUES (new.id, new.full_name, new.model, new.series, new.generation);
END;

CREATE TRIGGER products_fts_ad AFTER DELETE ON products BEGIN
    INSERT INTO products_fts(products_fts, rowid, full_name, model, series, generation)
    VALUES ('delete', old.id, old.full_name, old.model, old.series, old.generation);
END;

CREATE TRIGGER products_fts_au AFTER UPDATE ON products BEGIN
    INSERT INTO products_fts(products_fts, rowid, full_name, model, series, generation)
    VALUES ('delete', old.id, old.full_name, old.model, old.series, old.generation);
    INSERT INTO products_fts(rowid, full_name, model, series, generation)
    VALUES (new.id, new.full_name, new.model, new.series, new.generation);
END;

-- ===========================================================================
-- Views — the GUI reads these, so it needs no changes once prices arrive.
-- ===========================================================================

-- Most recent snapshot per listing.
CREATE VIEW v_current_price AS
SELECT
    l.id                AS listing_id,
    l.product_id        AS product_id,
    l.retailer_id       AS retailer_id,
    r.name              AS retailer_name,
    l.url               AS url,
    l.condition         AS condition,
    ps.price_cents      AS price_cents,
    ps.currency         AS currency,
    ps.availability     AS availability,
    ps.scraped_at       AS scraped_at
FROM listings l
JOIN retailers r ON r.id = l.retailer_id
JOIN price_snapshots ps ON ps.id = (
    SELECT id FROM price_snapshots
    WHERE listing_id = l.id
    ORDER BY scraped_at DESC, id DESC
    LIMIT 1
)
WHERE l.active = 1;

-- Cheapest currently-available new listing per product.
CREATE VIEW v_product_best_price AS
SELECT
    product_id,
    MIN(price_cents) AS best_price_cents,
    currency,
    COUNT(*)         AS offer_count,
    MAX(scraped_at)  AS last_checked_at
FROM v_current_price
WHERE product_id IS NOT NULL
  AND condition = 'new'
  AND availability = 'in_stock'
GROUP BY product_id, currency;

-- Flat catalog row used by the product table in the GUI and by /api/products.
CREATE VIEW v_cpu_catalog AS
SELECT
    p.id, p.slug, p.model, p.full_name, p.series, p.generation,
    p.launch_date, p.msrp_usd_cents, p.discontinued, p.spec_verified,
    m.slug AS manufacturer_slug,
    m.name AS manufacturer_name,
    c.socket, c.codename, c.architecture, c.process_node,
    c.cores, c.p_cores, c.e_cores, c.threads,
    c.base_clock_mhz, c.boost_clock_mhz,
    c.l2_cache_kb, c.l3_cache_mb,
    c.tdp_w, c.max_turbo_power_w,
    c.has_igpu, c.igpu_model, c.x3d, c.unlocked, c.boxed_cooler,
    c.memory_type, c.memory_channels, c.max_memory_mhz,
    c.pcie_version, c.pcie_lanes,
    bp.best_price_cents, bp.currency AS best_price_currency,
    bp.offer_count, bp.last_checked_at
FROM products p
JOIN manufacturers m ON m.id = p.manufacturer_id
JOIN categories    cat ON cat.id = p.category_id
JOIN cpu_specs     c ON c.product_id = p.id
LEFT JOIN v_product_best_price bp ON bp.product_id = p.id
WHERE cat.slug = 'cpu';
