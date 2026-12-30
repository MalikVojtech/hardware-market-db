-- ============================================================================
-- Migration 002 — graphics cards
--
-- Exercises the extension path designed into 001: products/listings/
-- price_snapshots are untouched. A GPU is a product in the 'gpu' category with
-- a row in gpu_specs. Nothing in the catalog or market half needed reshaping.
--
-- One addition on the market side: listings.board_partner. Retail GPU listings
-- are almost always AIB cards ("ASUS ROG Strix RTX 5070 Ti OC"), so products
-- are seeded at chip level and the partner is recorded per listing. That keeps
-- "cheapest RTX 5070 Ti in CZ" a single query while preserving which card it
-- actually was.
-- ============================================================================

PRAGMA foreign_keys = ON;

CREATE TABLE gpu_specs (
    product_id          INTEGER PRIMARY KEY REFERENCES products(id) ON DELETE CASCADE,

    gpu_chip            TEXT,        -- 'AD102', 'Navi 48', 'BMG-G21'
    architecture        TEXT,        -- 'Ada Lovelace', 'RDNA 4', 'Xe2 Battlemage'
    process_node        TEXT,        -- 'TSMC 4nm'

    -- Vendors count differently: NVIDIA CUDA cores, AMD stream processors,
    -- Intel shading units all land in shading_units. compute_units holds the
    -- vendor's higher-level block count (SM / CU / Xe-core).
    shading_units       INTEGER,
    compute_units       INTEGER,
    rt_cores            INTEGER,     -- NULL on pre-raytracing parts
    tensor_cores        INTEGER,     -- NVIDIA only; Intel XMX counted here too

    base_clock_mhz      INTEGER,
    boost_clock_mhz     INTEGER,

    vram_gb             INTEGER,
    vram_type           TEXT,        -- 'GDDR6', 'GDDR6X', 'GDDR7', 'HBM2'
    vram_bus_bits       INTEGER,
    vram_speed_gbps     REAL,        -- effective per-pin data rate

    tdp_w               INTEGER,     -- NVIDIA TGP / AMD TBP / Intel TBP
    recommended_psu_w   INTEGER,
    power_connectors    TEXT,        -- '1x 8-pin', '1x 16-pin 12V-2x6'

    pcie_interface      TEXT,        -- 'PCIe 4.0 x16'
    slot_width          REAL,        -- reference design; partner cards vary
    outputs             TEXT
);

CREATE INDEX idx_gpu_specs_vram         ON gpu_specs(vram_gb);
CREATE INDEX idx_gpu_specs_architecture ON gpu_specs(architecture);
CREATE INDEX idx_gpu_specs_tdp          ON gpu_specs(tdp_w);

-- Which AIB partner made the physical card behind a listing.
ALTER TABLE listings ADD COLUMN board_partner TEXT;

CREATE INDEX idx_listings_board_partner ON listings(board_partner);

-- ---------------------------------------------------------------------------
-- Flat GPU catalog row, mirroring v_cpu_catalog.
--
-- Memory bandwidth is derived rather than stored, so it can never drift out of
-- sync with the bus width and memory speed it comes from:
--     GB/s = bus_bits / 8 * effective_gbps
-- ---------------------------------------------------------------------------
CREATE VIEW v_gpu_catalog AS
SELECT
    p.id, p.slug, p.model, p.full_name, p.series, p.generation,
    p.launch_date, p.msrp_usd_cents, p.discontinued, p.spec_verified,
    m.slug AS manufacturer_slug,
    m.name AS manufacturer_name,
    g.gpu_chip, g.architecture, g.process_node,
    g.shading_units, g.compute_units, g.rt_cores, g.tensor_cores,
    g.base_clock_mhz, g.boost_clock_mhz,
    g.vram_gb, g.vram_type, g.vram_bus_bits, g.vram_speed_gbps,
    CASE
        WHEN g.vram_bus_bits IS NOT NULL AND g.vram_speed_gbps IS NOT NULL
        THEN ROUND(g.vram_bus_bits / 8.0 * g.vram_speed_gbps, 1)
    END AS bandwidth_gb_s,
    g.tdp_w, g.recommended_psu_w, g.power_connectors,
    g.pcie_interface, g.slot_width, g.outputs,
    bp.best_price_cents, bp.currency AS best_price_currency,
    bp.offer_count, bp.last_checked_at
FROM products p
JOIN manufacturers m ON m.id = p.manufacturer_id
JOIN categories   cat ON cat.id = p.category_id
JOIN gpu_specs    g ON g.product_id = p.id
LEFT JOIN v_product_best_price bp ON bp.product_id = p.id
WHERE cat.slug = 'gpu';
