"""Load the CSV seed files into the database.

Idempotent: every row upserts on its natural key (slug), so re-running after
editing a CSV updates existing rows instead of duplicating them.

Adding a new component category means adding a SPEC_TABLES entry and a line in
CATALOG_SOURCES — the loading logic itself is category-agnostic.
"""

from __future__ import annotations

import csv
import re
import sqlite3
from pathlib import Path

from .db import SEED_DIR

# (csv filename, manufacturer slug, category slug)
#
# A None manufacturer means the file is multi-vendor and each row names its own
# in a 'manufacturer' column. Silicon splits naturally by vendor; memory does
# not — the useful split there is DDR4 vs DDR5, across every brand.
CATALOG_SOURCES = (
    ("cpus_amd.csv", "amd", "cpu"),
    ("cpus_intel.csv", "intel", "cpu"),
    ("gpus_nvidia.csv", "nvidia", "gpu"),
    ("gpus_amd.csv", "amd", "gpu"),
    ("gpus_intel.csv", "intel", "gpu"),
    ("ram_ddr4.csv", None, "ram"),
    ("ram_ddr5.csv", None, "ram"),
)

CPU_SPEC_COLUMNS = (
    "socket", "codename", "architecture", "process_node",
    "cores", "p_cores", "e_cores", "threads",
    "base_clock_mhz", "boost_clock_mhz",
    "l2_cache_kb", "l3_cache_mb",
    "tdp_w", "max_turbo_power_w",
    "has_igpu", "igpu_model", "x3d", "unlocked", "boxed_cooler",
    "memory_type", "memory_channels", "max_memory_mhz",
    "pcie_version", "pcie_lanes",
)

GPU_SPEC_COLUMNS = (
    "gpu_chip", "architecture", "process_node",
    "shading_units", "compute_units", "rt_cores", "tensor_cores",
    "base_clock_mhz", "boost_clock_mhz",
    "vram_gb", "vram_type", "vram_bus_bits", "vram_speed_gbps",
    "tdp_w", "recommended_psu_w", "power_connectors",
    "pcie_interface", "slot_width", "outputs",
)

RAM_SPEC_COLUMNS = (
    "memory_type", "form_factor",
    "kit_capacity_gb", "module_count", "module_capacity_gb",
    "speed_mts", "cas_latency", "timings", "voltage_v",
    "ecc", "registered", "rank_per_module", "overclock_profile",
    "heat_spreader", "rgb", "height_mm", "color",
)

SPEC_TABLES = {
    "cpu": ("cpu_specs", CPU_SPEC_COLUMNS),
    "gpu": ("gpu_specs", GPU_SPEC_COLUMNS),
    "ram": ("ram_specs", RAM_SPEC_COLUMNS),
}

_INT_COLUMNS = {
    "cores", "p_cores", "e_cores", "threads",
    "base_clock_mhz", "boost_clock_mhz", "l2_cache_kb", "l3_cache_mb",
    "tdp_w", "max_turbo_power_w", "has_igpu", "x3d", "unlocked",
    "boxed_cooler", "memory_channels", "max_memory_mhz", "pcie_lanes",
    "discontinued",
    "shading_units", "compute_units", "rt_cores", "tensor_cores",
    "vram_gb", "vram_bus_bits", "recommended_psu_w",
    "kit_capacity_gb", "module_count", "module_capacity_gb",
    "speed_mts", "cas_latency", "ecc", "registered", "heat_spreader", "rgb",
}

_REAL_COLUMNS = {"vram_speed_gbps", "slot_width", "voltage_v", "height_mm"}

# Brand words that sit between the manufacturer and the part number.
_BRAND_PREFIXES = ("GeForce ", "Radeon ", "Arc ", "Core ")

# Memory kit names: 'DDR5-6000' and the '(2x16GB)' module split.
_RAM_SPEED_RE = re.compile(r"\b(DDR[45])-(\d{4})\b")
_RAM_KIT_RE = re.compile(r"\s*\(\d+x\d+GB\)")


def _read_csv(path: Path) -> list[dict[str, str]]:
    """Read a seed CSV, skipping '#' comment lines before the header."""
    with path.open(encoding="utf-8-sig", newline="") as fh:
        lines = [ln for ln in fh if not ln.lstrip().startswith("#")]
    return list(csv.DictReader(lines))


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _as_int(value: str | None) -> int | None:
    value = _clean(value)
    return int(value) if value is not None else None


def _as_real(value: str | None) -> float | None:
    value = _clean(value)
    return float(value) if value is not None else None


def _convert(column: str, raw: str | None):
    if column in _INT_COLUMNS:
        return _as_int(raw)
    if column in _REAL_COLUMNS:
        return _as_real(raw)
    return _clean(raw)


def _usd_to_cents(value: str | None) -> int | None:
    value = _clean(value)
    if value is None:
        return None
    return int(round(float(value) * 100))


def _ram_variants(model: str) -> set[str]:
    """Retailer spellings of a memory kit name.

    Czech shops write the speed as 'DDR5 6000MHz' rather than 'DDR5-6000', and
    half of them drop the module split from the title entirely. Both forms have
    to be matchable, and unlike GPU capacities the split is not load-bearing
    for identity here — the capacity is still in the name either way.
    """
    variants = {_RAM_KIT_RE.sub("", model)}
    for form in (model, *tuple(variants)):
        mhz = _RAM_SPEED_RE.sub(lambda m: f"{m.group(1)} {m.group(2)}MHz", form)
        if mhz != form:
            variants.add(mhz)
    return variants


def generate_aliases(model: str, manufacturer: str) -> list[str]:
    """Name variants a retailer listing is likely to use.

    Matching scraped titles to products is the hard part of this whole system;
    these cover the common shapes so the fuzzy matcher has less to guess at.
    Capacity suffixes are deliberately kept — an 'RTX 4060 Ti 16GB' must not
    collapse onto the 8GB card.
    """
    # The no-space form exists for part numbers ('corei5-13600k'). On a memory
    # kit the module split turns it into '...32gb(2x16gb)', which no retailer
    # title will ever normalise to, so it is dropped from that alias only.
    aliases = {
        model,
        f"{manufacturer} {model}",
        _RAM_KIT_RE.sub("", model).replace(" ", "").lower(),
    }

    # Drop the brand word: 'GeForce RTX 4070' -> 'RTX 4070',
    # 'Radeon RX 7800 XT' -> 'RX 7800 XT', 'Core i5-13600K' -> 'i5-13600K'
    stripped = model
    for prefix in _BRAND_PREFIXES:
        if stripped.startswith(prefix):
            stripped = stripped[len(prefix):]
            aliases.add(stripped)
            break

    # Drop the product-line word too: 'RTX 4070' -> '4070', 'RX 7800 XT' -> '7800 XT'
    line_match = re.match(r"^(RTX|GTX|RX)\s+(.+)$", stripped)
    if line_match:
        aliases.add(line_match.group(2))

    # Intel CPUs: 'i5-13600K' -> '13600K'
    if re.match(r"^i\d-", stripped):
        aliases.add(stripped.split("-", 1)[1])

    # AMD CPU shorthand: 'Ryzen 5 5600X' -> 'R5 5600X'
    ryzen_match = re.match(r"^Ryzen (\d) (.+)$", model)
    if ryzen_match:
        aliases.add(f"R{ryzen_match.group(1)} {ryzen_match.group(2)}")

    # Memory kits: 'DDR5 6000MHz' spelling, and the name without '(2x16GB)'.
    if _RAM_SPEED_RE.search(model):
        for variant in _ram_variants(model):
            aliases.add(variant)
            aliases.add(f"{manufacturer} {variant}")

    # Bare trailing token for parts with no product line, e.g. 'Athlon 200GE',
    # 'Arc B580', 'Radeon VII'. Skipped for anything bracketed or spaced out,
    # which would otherwise turn a memory kit into the alias '(2x16GB)'.
    elif not line_match:
        tail = stripped.rsplit(" ", 1)[-1]
        if re.fullmatch(r"[A-Za-z0-9-]{3,}", tail) and re.search(r"\d", tail):
            aliases.add(tail)

    return sorted(a for a in aliases if a)


def seed_lookup_tables(conn: sqlite3.Connection) -> dict[str, int]:
    counts = {"manufacturers": 0, "categories": 0, "retailers": 0}

    for row in _read_csv(SEED_DIR / "manufacturers.csv"):
        conn.execute(
            "INSERT INTO manufacturers (slug, name) VALUES (?, ?) "
            "ON CONFLICT(slug) DO UPDATE SET name = excluded.name",
            (row["slug"], row["name"]),
        )
        counts["manufacturers"] += 1

    for row in _read_csv(SEED_DIR / "categories.csv"):
        conn.execute(
            "INSERT INTO categories (slug, name) VALUES (?, ?) "
            "ON CONFLICT(slug) DO UPDATE SET name = excluded.name",
            (row["slug"], row["name"]),
        )
        counts["categories"] += 1

    for row in _read_csv(SEED_DIR / "retailers_cz.csv"):
        conn.execute(
            """
            INSERT INTO retailers
                (slug, name, base_url, country_code, currency,
                 prices_include_vat, active, rate_limit_rps, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                name = excluded.name,
                base_url = excluded.base_url,
                country_code = excluded.country_code,
                currency = excluded.currency,
                prices_include_vat = excluded.prices_include_vat,
                rate_limit_rps = excluded.rate_limit_rps,
                notes = excluded.notes
            """,
            (
                row["slug"], row["name"], row["base_url"], row["country_code"],
                row["currency"], int(row["prices_include_vat"]),
                int(row["active"]), float(row["rate_limit_rps"]), row["notes"],
            ),
        )
        counts["retailers"] += 1

    return counts


def seed_catalog(conn: sqlite3.Connection) -> dict[str, int]:
    categories = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM categories")}
    manufacturers = {
        r["slug"]: (r["id"], r["name"])
        for r in conn.execute("SELECT id, slug, name FROM manufacturers")
    }

    # Spec-table counters come from SPEC_TABLES, so a new category needs no
    # edit here either.
    counts = {"products": 0, "aliases": 0, **{t: 0 for t, _ in SPEC_TABLES.values()}}

    for filename, mfr_slug, category_slug in CATALOG_SOURCES:
        path = SEED_DIR / filename
        if not path.exists():
            print(f"  warning: missing seed file {filename}, skipping")
            continue

        category_id = categories[category_slug]
        spec_table, spec_columns = SPEC_TABLES[category_slug]

        for row in _read_csv(path):
            slug = row["slug"].strip()
            model = row["model"].strip()

            # Single-vendor files name their manufacturer once, in
            # CATALOG_SOURCES; multi-vendor files carry it per row.
            row_mfr = mfr_slug or _clean(row.get("manufacturer"))
            if row_mfr not in manufacturers:
                print(
                    f"  warning: {filename} row {slug!r} has unknown "
                    f"manufacturer {row_mfr!r}, skipping"
                )
                continue
            mfr_id, mfr_name = manufacturers[row_mfr]
            full_name = f"{mfr_name} {model}"

            conn.execute(
                """
                INSERT INTO products
                    (category_id, manufacturer_id, slug, model, full_name,
                     series, generation, launch_date, msrp_usd_cents, discontinued)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    model = excluded.model,
                    full_name = excluded.full_name,
                    series = excluded.series,
                    generation = excluded.generation,
                    launch_date = excluded.launch_date,
                    msrp_usd_cents = excluded.msrp_usd_cents,
                    discontinued = excluded.discontinued,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                """,
                (
                    category_id, mfr_id, slug, model, full_name,
                    _clean(row.get("series")), _clean(row.get("generation")),
                    _clean(row.get("launch_date")), _usd_to_cents(row.get("msrp_usd")),
                    _as_int(row.get("discontinued")) or 0,
                ),
            )
            counts["products"] += 1

            product_id = conn.execute(
                "SELECT id FROM products WHERE slug = ?", (slug,)
            ).fetchone()["id"]

            values = [_convert(col, row.get(col)) for col in spec_columns]
            placeholders = ", ".join("?" for _ in spec_columns)
            updates = ", ".join(f"{c} = excluded.{c}" for c in spec_columns)
            conn.execute(
                f"""
                INSERT INTO {spec_table} (product_id, {', '.join(spec_columns)})
                VALUES (?, {placeholders})
                ON CONFLICT(product_id) DO UPDATE SET {updates}
                """,
                (product_id, *values),
            )
            counts[spec_table] += 1

            for alias in generate_aliases(model, mfr_name):
                conn.execute(
                    "INSERT INTO product_aliases (product_id, alias, source) "
                    "VALUES (?, ?, 'generated') ON CONFLICT(product_id, alias) DO NOTHING",
                    (product_id, alias),
                )
                counts["aliases"] += 1

    return counts


def seed_manual_aliases(conn: sqlite3.Connection) -> int:
    path = SEED_DIR / "aliases.csv"
    if not path.exists():
        return 0

    added = 0
    for row in _read_csv(path):
        product = conn.execute(
            "SELECT id FROM products WHERE slug = ?", (row["product_slug"],)
        ).fetchone()
        if product is None:
            print(f"  warning: aliases.csv references unknown slug {row['product_slug']!r}")
            continue
        conn.execute(
            "INSERT INTO product_aliases (product_id, alias, source) "
            "VALUES (?, ?, ?) ON CONFLICT(product_id, alias) DO NOTHING",
            (product["id"], row["alias"].strip(), row.get("source", "manual")),
        )
        added += 1
    return added


def seed_all(conn: sqlite3.Connection, *, verbose: bool = True) -> dict[str, int]:
    lookups = seed_lookup_tables(conn)
    catalog = seed_catalog(conn)
    manual = seed_manual_aliases(conn)
    conn.commit()

    result = {**lookups, **catalog, "manual_aliases": manual}
    if verbose:
        for key, value in result.items():
            print(f"  {key:<16} {value:>5} rows processed")
    return result
