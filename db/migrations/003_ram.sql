-- ============================================================================
-- Migration 003 — memory kits
--
-- Third category through the same extension path as 002: a memory kit is a
-- product in the 'ram' category with a row in ram_specs. products, listings
-- and price_snapshots are untouched again — and this time not even a new
-- listings column was needed (002 added board_partner; RAM needs no
-- equivalent, since a kit is already the exact thing a retailer sells).
--
-- Where GPUs are seeded at chip level and the AIB partner recorded per
-- listing, memory is the opposite: the brand IS the product. "Corsair
-- Vengeance DDR5-6000 CL30 32GB (2x16GB)" is one SKU, and a different CAS
-- latency or module split is a different SKU at a different price. So the kit
-- is the product, and manufacturers now hold module vendors alongside the
-- silicon vendors.
-- ============================================================================

PRAGMA foreign_keys = ON;

CREATE TABLE ram_specs (
    product_id          INTEGER PRIMARY KEY REFERENCES products(id) ON DELETE CASCADE,

    memory_type         TEXT,        -- 'DDR4', 'DDR5'
    form_factor         TEXT,        -- 'DIMM' (desktop UDIMM), 'SO-DIMM'

    -- A kit is bought whole, but the module split matters: 2x16GB and 4x8GB
    -- are the same 32GB at different prices, and only one of them leaves slots
    -- free. All three are stored rather than derived so a kit that is sold as
    -- a single module is representable too.
    kit_capacity_gb     INTEGER,     -- total across the kit
    module_count        INTEGER,
    module_capacity_gb  INTEGER,

    speed_mts           INTEGER,     -- 6000 for DDR5-6000, in MT/s
    cas_latency         INTEGER,     -- CL, first timing
    timings             TEXT,        -- full 'CL-tRCD-tRP-tRAS'
    voltage_v           REAL,        -- at the rated profile, not JEDEC

    ecc                 INTEGER NOT NULL DEFAULT 0 CHECK (ecc IN (0, 1)),
    registered          INTEGER NOT NULL DEFAULT 0 CHECK (registered IN (0, 1)),
    rank_per_module     TEXT,        -- 'single', 'dual'

    -- Rated speed above JEDEC needs a profile the board can read.
    overclock_profile   TEXT,        -- 'XMP 2.0', 'XMP 3.0', 'EXPO', 'XMP 3.0 + EXPO', 'JEDEC'

    heat_spreader       INTEGER NOT NULL DEFAULT 0 CHECK (heat_spreader IN (0, 1)),
    rgb                 INTEGER NOT NULL DEFAULT 0 CHECK (rgb IN (0, 1)),
    height_mm           REAL,        -- clearance under a tower cooler
    color               TEXT
);

CREATE INDEX idx_ram_specs_type     ON ram_specs(memory_type);
CREATE INDEX idx_ram_specs_capacity ON ram_specs(kit_capacity_gb);
CREATE INDEX idx_ram_specs_speed    ON ram_specs(speed_mts);

-- ---------------------------------------------------------------------------
-- Flat memory catalog row, mirroring v_cpu_catalog and v_gpu_catalog.
--
-- Two derived figures, for the same reason bandwidth is derived in
-- v_gpu_catalog — they can never drift out of sync with their inputs:
--
--   bandwidth_gb_s  per channel: MT/s x 8 bytes. A dual-channel board sees
--                   twice this; module_count is not a channel count, so
--                   multiplying here would be wrong for 4-module kits.
--   latency_ns      the number that actually compares kits across speeds:
--                   CL / (MT/s / 2) x 1000. DDR4-3200 CL16 and DDR5-6000 CL30
--                   both land at 10 ns.
-- ---------------------------------------------------------------------------
CREATE VIEW v_ram_catalog AS
SELECT
    p.id, p.slug, p.model, p.full_name, p.series, p.generation,
    p.launch_date, p.msrp_usd_cents, p.discontinued, p.spec_verified,
    m.slug AS manufacturer_slug,
    m.name AS manufacturer_name,
    r.memory_type, r.form_factor,
    r.kit_capacity_gb, r.module_count, r.module_capacity_gb,
    r.speed_mts, r.cas_latency, r.timings, r.voltage_v,
    r.ecc, r.registered, r.rank_per_module, r.overclock_profile,
    r.heat_spreader, r.rgb, r.height_mm, r.color,
    CASE
        WHEN r.speed_mts IS NOT NULL
        THEN ROUND(r.speed_mts * 8 / 1000.0, 1)
    END AS bandwidth_gb_s,
    CASE
        WHEN r.speed_mts IS NOT NULL AND r.cas_latency IS NOT NULL
        THEN ROUND(r.cas_latency * 2000.0 / r.speed_mts, 1)
    END AS latency_ns,
    bp.best_price_cents, bp.currency AS best_price_currency,
    bp.offer_count, bp.last_checked_at
FROM products p
JOIN manufacturers m ON m.id = p.manufacturer_id
JOIN categories   cat ON cat.id = p.category_id
JOIN ram_specs    r ON r.product_id = p.id
LEFT JOIN v_product_best_price bp ON bp.product_id = p.id
WHERE cat.slug = 'ram';
