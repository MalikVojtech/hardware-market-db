"""Catalog reads.

Kept separate from the web layer so future scrapers and CLI tools use the same
queries. Everything reads a v_*_catalog view, which already left-joins
best-price data — so these functions need no change once prices start landing.

Category handling is table-driven: adding a component type means one entry in
CATEGORIES plus its view, not new query functions.
"""

from __future__ import annotations

import sqlite3
from typing import Any


class CategorySpec:
    """Per-category view name, sortable columns and filter columns."""

    def __init__(self, slug: str, label: str, view: str, sortable: dict[str, str]):
        self.slug = slug
        self.label = label
        self.view = view
        self.sortable = sortable


_COMMON_SORTS = {
    "name": "full_name",
    "manufacturer": "manufacturer_name",
    "generation": "generation",
    "launch": "launch_date",
    "msrp": "msrp_usd_cents",
    "price": "best_price_cents",
}

CATEGORIES = {
    "cpu": CategorySpec(
        "cpu", "Processors", "v_cpu_catalog",
        {
            **_COMMON_SORTS,
            "tdp": "tdp_w",
            "socket": "socket",
            "cores": "cores",
            "threads": "threads",
            "boost": "boost_clock_mhz",
            "l3": "l3_cache_mb",
        },
    ),
    "gpu": CategorySpec(
        "gpu", "Graphics Cards", "v_gpu_catalog",
        {
            **_COMMON_SORTS,
            "tdp": "tdp_w",
            "vram": "vram_gb",
            "shaders": "shading_units",
            "boost": "boost_clock_mhz",
            "bandwidth": "bandwidth_gb_s",
            "architecture": "architecture",
        },
    ),
    "ram": CategorySpec(
        "ram", "Memory", "v_ram_catalog",
        {
            **_COMMON_SORTS,
            "capacity": "kit_capacity_gb",
            "modules": "module_count",
            "speed": "speed_mts",
            "cas": "cas_latency",
            "latency": "latency_ns",
            "bandwidth": "bandwidth_gb_s",
            "voltage": "voltage_v",
            "height": "height_mm",
        },
    ),
}

# Filter name -> (SQL column, comparison). Only applied if the category's view
# actually has the column, so one filter dict serves both categories.
_FILTERS = {
    "manufacturer": ("manufacturer_slug", "="),
    "socket": ("socket", "="),
    "generation": ("generation", "="),
    "architecture": ("architecture", "="),
    "vram_type": ("vram_type", "="),
    "min_cores": ("cores", ">="),
    "vram": ("vram_gb", "="),
    "min_vram": ("vram_gb", ">="),
    "max_tdp": ("tdp_w", "<="),
    # memory_type is on both v_cpu_catalog (what the CPU supports) and
    # v_ram_catalog (what the kit is), and means the useful thing on each.
    "memory_type": ("memory_type", "="),
    "capacity": ("kit_capacity_gb", "="),
    "min_capacity": ("kit_capacity_gb", ">="),
    "module_count": ("module_count", "="),
    "speed": ("speed_mts", "="),
    "min_speed": ("speed_mts", ">="),
    "max_cas": ("cas_latency", "<="),
    "overclock_profile": ("overclock_profile", "="),
    "max_height": ("height_mm", "<="),
}


def _view_columns(conn: sqlite3.Connection, view: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({view})")}


def _rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
    return [dict(r) for r in cursor.fetchall()]


def search_products(
    conn: sqlite3.Connection,
    category: str = "cpu",
    *,
    q: str | None = None,
    flags: dict[str, bool] | None = None,
    hide_discontinued: bool = False,
    sort: str = "launch",
    direction: str = "desc",
    limit: int | None = None,
    **filters: Any,
) -> list[dict[str, Any]]:
    spec = CATEGORIES[category]
    columns = _view_columns(conn, spec.view)

    where: list[str] = []
    params: list[Any] = []

    if q:
        # Match the model name or any known alias. LIKE rather than FTS because
        # it covers the alias table in the same pass and the catalog is small
        # enough that it stays instant.
        where.append(
            "(full_name LIKE ? OR model LIKE ? OR id IN "
            " (SELECT product_id FROM product_aliases WHERE alias LIKE ?))"
        )
        pattern = f"%{q.strip()}%"
        params += [pattern, pattern, pattern]

    for name, value in filters.items():
        if value in (None, "", False):
            continue
        column, op = _FILTERS.get(name, (None, None))
        if column is None or column not in columns:
            continue
        where.append(f"{column} {op} ?")
        params.append(value)

    # Boolean flags map to "column = 1" and are silently skipped for categories
    # whose view lacks the column.
    for flag, enabled in (flags or {}).items():
        if enabled and flag in columns:
            where.append(f"{flag} = 1")

    if hide_discontinued:
        where.append("discontinued = 0")

    column = spec.sortable.get(sort, "launch_date")
    # A sort key shared across categories can name a column this view lacks
    # (memory has no TDP). Fall back rather than emitting invalid SQL.
    if column not in columns:
        column = "launch_date"
    order = "DESC" if direction.lower() == "desc" else "ASC"
    # NULLs last regardless of direction, so unpriced/undated rows sink.
    sql = (
        f"SELECT * FROM {spec.view}"
        f"{' WHERE ' + ' AND '.join(where) if where else ''} "
        f"ORDER BY ({column} IS NULL), {column} {order}, full_name ASC"
    )
    if limit:
        sql += f" LIMIT {int(limit)}"

    return _rows(conn.execute(sql, params))


def get_product(
    conn: sqlite3.Connection, slug: str, category: str | None = None
) -> dict[str, Any] | None:
    """Look up one product. With no category, tries each view in turn."""
    for key in ([category] if category else list(CATEGORIES)):
        row = conn.execute(
            f"SELECT * FROM {CATEGORIES[key].view} WHERE slug = ?", (slug,)
        ).fetchone()
        if row:
            return {**dict(row), "category": key}
    return None


def get_aliases(conn: sqlite3.Connection, product_id: int) -> list[dict[str, Any]]:
    return _rows(
        conn.execute(
            "SELECT alias, source FROM product_aliases WHERE product_id = ? "
            "ORDER BY source, alias",
            (product_id,),
        )
    )


def get_identifiers(conn: sqlite3.Connection, product_id: int) -> list[dict[str, Any]]:
    return _rows(
        conn.execute(
            "SELECT id_type, value FROM product_identifiers WHERE product_id = ? "
            "ORDER BY id_type",
            (product_id,),
        )
    )


def get_current_offers(conn: sqlite3.Connection, product_id: int) -> list[dict[str, Any]]:
    """Live offers per retailer. Empty until scrapers run."""
    return _rows(
        conn.execute(
            "SELECT * FROM v_current_price WHERE product_id = ? "
            "ORDER BY price_cents ASC",
            (product_id,),
        )
    )


def get_price_history(
    conn: sqlite3.Connection, product_id: int, *, days: int = 180
) -> list[dict[str, Any]]:
    """Daily cheapest price for a product. Empty until scrapers run."""
    return _rows(
        conn.execute(
            """
            SELECT date(ps.scraped_at) AS day,
                   MIN(ps.price_cents) AS price_cents,
                   ps.currency
            FROM price_snapshots ps
            JOIN listings l ON l.id = ps.listing_id
            WHERE l.product_id = ?
              AND ps.scraped_at >= date('now', ?)
            GROUP BY day, ps.currency
            ORDER BY day ASC
            """,
            (product_id, f"-{int(days)} days"),
        )
    )


def filter_options(conn: sqlite3.Connection, category: str = "cpu") -> dict[str, list[Any]]:
    """Distinct values powering the filter dropdowns for a category."""
    spec = CATEGORIES[category]
    columns = _view_columns(conn, spec.view)

    def distinct(column: str) -> list[Any]:
        if column not in columns:
            return []
        return [
            r[0]
            for r in conn.execute(
                f"SELECT DISTINCT {column} FROM {spec.view} "
                f"WHERE {column} IS NOT NULL ORDER BY {column}"
            )
        ]

    return {
        "manufacturers": _rows(
            conn.execute(
                f"SELECT DISTINCT manufacturer_slug AS slug, manufacturer_name AS name "
                f"FROM {spec.view} ORDER BY name"
            )
        ),
        "sockets": distinct("socket"),
        "generations": distinct("generation"),
        "architectures": distinct("architecture"),
        "vram_types": distinct("vram_type"),
        "core_counts": distinct("cores"),
        "vram_sizes": distinct("vram_gb"),
        "memory_types": distinct("memory_type"),
        "capacities": distinct("kit_capacity_gb"),
        "module_counts": distinct("module_count"),
        "speeds": distinct("speed_mts"),
        "cas_latencies": distinct("cas_latency"),
        "overclock_profiles": distinct("overclock_profile"),
    }


def catalog_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    """Totals across every category, plus a per-category breakdown."""
    per_category = {}
    for key, spec in CATEGORIES.items():
        row = conn.execute(
            f"""
            SELECT COUNT(*) AS total,
                   SUM(manufacturer_slug = 'amd')    AS amd,
                   SUM(manufacturer_slug = 'intel')  AS intel,
                   SUM(manufacturer_slug = 'nvidia') AS nvidia,
                   COUNT(DISTINCT manufacturer_slug) AS brands,
                   SUM(spec_verified = 1)            AS verified,
                   SUM(best_price_cents IS NOT NULL) AS with_prices
            FROM {spec.view}
            """
        ).fetchone()
        per_category[key] = {**dict(row), "label": spec.label}

    return {
        "categories": per_category,
        "total": sum(c["total"] for c in per_category.values()),
        "retailers": conn.execute("SELECT COUNT(*) AS n FROM retailers").fetchone()["n"],
        "retailers_active": conn.execute(
            "SELECT COUNT(*) AS n FROM retailers WHERE active = 1"
        ).fetchone()["n"],
        "snapshots": conn.execute(
            "SELECT COUNT(*) AS n FROM price_snapshots"
        ).fetchone()["n"],
    }
