"""FastAPI app serving the catalog browser and JSON API."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import queries
from ..db import DB_PATH, connect

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="Market Agent", description="Hardware catalog and price monitor")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

templates = Jinja2Templates(directory=BASE_DIR / "templates")


def get_conn():
    if not DB_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail="Database not initialised. Run scripts/init_db.py then scripts/seed_db.py.",
        )
    return connect(read_only=True)


# --------------------------------------------------------------------------
# Template helpers
# --------------------------------------------------------------------------

def _format_mhz(value: int | None) -> str:
    if not value:
        return "—"
    # 4600 -> '4.6 GHz', 2970 -> '2.97 GHz', 2000 -> '2 GHz'
    return f"{value / 1000:.2f}".rstrip("0").rstrip(".") + " GHz"


def _format_usd(cents: int | None) -> str:
    return f"${cents / 100:,.0f}" if cents else "—"


def _format_czk(cents: int | None) -> str:
    return f"{cents / 100:,.0f} Kč".replace(",", " ") if cents else "—"


def _format_int(value) -> str:
    return f"{value:,}".replace(",", " ") if value not in (None, "") else "—"


def _format_cores(row: dict) -> str:
    """'6P + 8E' for hybrid parts, plain core count otherwise."""
    if row.get("e_cores"):
        return f"{row['p_cores']}P + {row['e_cores']}E"
    return str(row.get("cores") or "—")


def _parse_vram(value: str | None) -> tuple[int | None, int | None]:
    """One dropdown value -> (exact GB, minimum GB).

    '8' means exactly 8 GB, '8+' means 8 GB or more. Cards of the same model
    ship in several capacities, so "4 GB" and "8 GB" have to be askable
    separately — a minimum-only filter can never exclude the bigger sibling.
    """
    if not value:
        return None, None
    minimum = value.endswith("+")
    digits = value.rstrip("+")
    if not digits.isdigit():
        return None, None
    return (None, int(digits)) if minimum else (int(digits), None)


def _make_query_string(filters: dict, sort: str, direction: str):
    """Build a link that keeps the active filters but swaps sort/direction."""
    def query_string(**overrides) -> str:
        params = {k: v for k, v in filters.items() if v not in ("", None, False)}
        params["sort"] = overrides.get("sort", sort)
        params["dir"] = overrides.get("dir", direction)
        return urlencode({k: ("true" if v is True else v) for k, v in params.items()})

    return query_string


templates.env.filters["mhz"] = _format_mhz
templates.env.filters["usd"] = _format_usd
templates.env.filters["czk"] = _format_czk
templates.env.filters["num"] = _format_int
templates.env.globals["format_cores"] = _format_cores


# --------------------------------------------------------------------------
# HTML pages
# --------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def cpu_catalog(
    request: Request,
    q: str | None = None,
    manufacturer: str | None = None,
    socket: str | None = None,
    generation: str | None = None,
    min_cores: int | None = None,
    x3d: bool = False,
    igpu: bool = False,
    available: bool = False,
    sort: str = "launch",
    dir: str = "desc",
):
    conn = get_conn()
    try:
        products = queries.search_products(
            conn, "cpu",
            q=q,
            manufacturer=manufacturer,
            socket=socket,
            generation=generation,
            min_cores=min_cores,
            flags={"x3d": x3d, "has_igpu": igpu},
            hide_discontinued=available,
            sort=sort,
            direction=dir,
        )
        filters = {
            "q": q or "", "manufacturer": manufacturer or "", "socket": socket or "",
            "generation": generation or "", "min_cores": min_cores or "",
            "x3d": x3d, "igpu": igpu, "available": available,
        }
        return templates.TemplateResponse(
            request, "cpus.html",
            {
                "products": products,
                "options": queries.filter_options(conn, "cpu"),
                "stats": queries.catalog_stats(conn),
                "filters": filters,
                "category": "cpu",
                "sort": sort,
                "dir": dir,
                "query_string": _make_query_string(filters, sort, dir),
            },
        )
    finally:
        conn.close()


@app.get("/gpus", response_class=HTMLResponse)
def gpu_catalog(
    request: Request,
    q: str | None = None,
    manufacturer: str | None = None,
    architecture: str | None = None,
    generation: str | None = None,
    vram: str | None = None,
    min_vram: int | None = None,
    vram_type: str | None = None,
    max_tdp: int | None = None,
    available: bool = False,
    sort: str = "launch",
    dir: str = "desc",
):
    conn = get_conn()
    # Older links used min_vram=8; fold them into the single vram parameter.
    if vram is None and min_vram is not None:
        vram = f"{min_vram}+"
    exact_vram, minimum_vram = _parse_vram(vram)
    try:
        products = queries.search_products(
            conn, "gpu",
            q=q,
            manufacturer=manufacturer,
            architecture=architecture,
            generation=generation,
            vram=exact_vram,
            min_vram=minimum_vram,
            vram_type=vram_type,
            max_tdp=max_tdp,
            hide_discontinued=available,
            sort=sort,
            direction=dir,
        )
        filters = {
            "q": q or "", "manufacturer": manufacturer or "",
            "architecture": architecture or "", "generation": generation or "",
            "vram": vram or "", "vram_type": vram_type or "",
            "max_tdp": max_tdp or "", "available": available,
        }
        return templates.TemplateResponse(
            request, "gpus.html",
            {
                "products": products,
                "options": queries.filter_options(conn, "gpu"),
                "stats": queries.catalog_stats(conn),
                "filters": filters,
                "category": "gpu",
                "sort": sort,
                "dir": dir,
                "query_string": _make_query_string(filters, sort, dir),
            },
        )
    finally:
        conn.close()


@app.get("/ram", response_class=HTMLResponse)
def ram_catalog(
    request: Request,
    q: str | None = None,
    manufacturer: str | None = None,
    memory_type: str | None = None,
    capacity: int | None = None,
    module_count: int | None = None,
    min_speed: int | None = None,
    max_cas: int | None = None,
    overclock_profile: str | None = None,
    max_height: float | None = None,
    rgb: bool = False,
    available: bool = False,
    sort: str = "speed",
    dir: str = "desc",
):
    conn = get_conn()
    try:
        products = queries.search_products(
            conn, "ram",
            q=q,
            manufacturer=manufacturer,
            memory_type=memory_type,
            capacity=capacity,
            module_count=module_count,
            min_speed=min_speed,
            max_cas=max_cas,
            overclock_profile=overclock_profile,
            max_height=max_height,
            flags={"rgb": rgb},
            hide_discontinued=available,
            sort=sort,
            direction=dir,
        )
        filters = {
            "q": q or "", "manufacturer": manufacturer or "",
            "memory_type": memory_type or "", "capacity": capacity or "",
            "module_count": module_count or "", "min_speed": min_speed or "",
            "max_cas": max_cas or "", "overclock_profile": overclock_profile or "",
            "max_height": max_height or "", "rgb": rgb, "available": available,
        }
        return templates.TemplateResponse(
            request, "ram.html",
            {
                "products": products,
                "options": queries.filter_options(conn, "ram"),
                "stats": queries.catalog_stats(conn),
                "filters": filters,
                "category": "ram",
                "sort": sort,
                "dir": dir,
                "query_string": _make_query_string(filters, sort, dir),
            },
        )
    finally:
        conn.close()


def _detail(request: Request, slug: str, category: str, template: str):
    conn = get_conn()
    try:
        product = queries.get_product(conn, slug, category)
        if product is None:
            raise HTTPException(status_code=404, detail=f"No {category} with slug {slug!r}")
        return templates.TemplateResponse(
            request, template,
            {
                "p": product,
                "category": category,
                "aliases": queries.get_aliases(conn, product["id"]),
                "identifiers": queries.get_identifiers(conn, product["id"]),
                "offers": queries.get_current_offers(conn, product["id"]),
                "history": queries.get_price_history(conn, product["id"]),
            },
        )
    finally:
        conn.close()


@app.get("/cpu/{slug}", response_class=HTMLResponse)
def cpu_detail(request: Request, slug: str):
    return _detail(request, slug, "cpu", "cpu_detail.html")


@app.get("/gpu/{slug}", response_class=HTMLResponse)
def gpu_detail(request: Request, slug: str):
    return _detail(request, slug, "gpu", "gpu_detail.html")


@app.get("/ram/{slug}", response_class=HTMLResponse)
def ram_detail(request: Request, slug: str):
    return _detail(request, slug, "ram", "ram_detail.html")


# --------------------------------------------------------------------------
# JSON API — the same data, for future scrapers and any other frontend.
# --------------------------------------------------------------------------

@app.get("/api/products")
def api_products(
    category: str = Query(default="cpu", pattern="^(cpu|gpu|ram)$"),
    q: str | None = None,
    manufacturer: str | None = None,
    socket: str | None = None,
    architecture: str | None = None,
    generation: str | None = None,
    min_cores: int | None = None,
    vram: int | None = None,
    min_vram: int | None = None,
    max_tdp: int | None = None,
    memory_type: str | None = None,
    capacity: int | None = None,
    min_capacity: int | None = None,
    module_count: int | None = None,
    speed: int | None = None,
    min_speed: int | None = None,
    max_cas: int | None = None,
    x3d: bool = False,
    rgb: bool = False,
    sort: str = "launch",
    dir: str = "desc",
    limit: int = Query(default=500, le=2000),
):
    conn = get_conn()
    try:
        items = queries.search_products(
            conn, category,
            q=q,
            manufacturer=manufacturer,
            socket=socket,
            architecture=architecture,
            generation=generation,
            min_cores=min_cores,
            vram=vram,
            min_vram=min_vram,
            max_tdp=max_tdp,
            memory_type=memory_type,
            capacity=capacity,
            min_capacity=min_capacity,
            module_count=module_count,
            speed=speed,
            min_speed=min_speed,
            max_cas=max_cas,
            flags={"x3d": x3d, "rgb": rgb},
            sort=sort,
            direction=dir,
            limit=limit,
        )
        return {"category": category, "count": len(items), "items": items}
    finally:
        conn.close()


@app.get("/api/products/{slug}")
def api_product(slug: str):
    conn = get_conn()
    try:
        product = queries.get_product(conn, slug)
        if product is None:
            raise HTTPException(status_code=404, detail=f"No product with slug {slug!r}")
        return {
            **product,
            "aliases": queries.get_aliases(conn, product["id"]),
            "identifiers": queries.get_identifiers(conn, product["id"]),
            "offers": queries.get_current_offers(conn, product["id"]),
            "price_history": queries.get_price_history(conn, product["id"]),
        }
    finally:
        conn.close()


@app.get("/api/stats")
def api_stats():
    conn = get_conn()
    try:
        return queries.catalog_stats(conn)
    finally:
        conn.close()


@app.get("/api/filters")
def api_filters(category: str = Query(default="cpu", pattern="^(cpu|gpu|ram)$")):
    conn = get_conn()
    try:
        return queries.filter_options(conn, category)
    finally:
        conn.close()
