"""Load data/seed/*.csv into the database. Safe to re-run."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from market_agent.db import DB_PATH, connect, migrate, table_counts  # noqa: E402
from market_agent.seed import SPEC_TABLES, seed_all  # noqa: E402


def main() -> int:
    print(f"Database: {DB_PATH}\n")
    conn = connect()
    try:
        migrate(conn, verbose=False)
        print("Seeding:")
        seed_all(conn)

        print("\nResulting table sizes:")
        for table, count in table_counts(conn).items():
            print(f"  {table:<22} {count:>5} rows")

        print("\nIntegrity:")
        total_orphans = 0
        for category, (spec_table, _) in SPEC_TABLES.items():
            orphans = conn.execute(
                f"SELECT COUNT(*) AS n FROM products p "
                f"JOIN categories c ON c.id = p.category_id "
                f"LEFT JOIN {spec_table} s ON s.product_id = p.id "
                f"WHERE c.slug = ? AND s.product_id IS NULL",
                (category,),
            ).fetchone()["n"]
            total_orphans += orphans
            print(f"  {category}: {orphans} products without a {spec_table} row")
        print(f"  {'OK' if total_orphans == 0 else 'PROBLEM'}")

        print("\nCatalog by category:")
        for row in conn.execute(
            "SELECT c.name AS category, m.name AS brand, COUNT(*) AS n "
            "FROM products p "
            "JOIN categories c ON c.id = p.category_id "
            "JOIN manufacturers m ON m.id = p.manufacturer_id "
            "GROUP BY c.name, m.name ORDER BY c.name, m.name"
        ):
            print(f"  {row['category']:<16} {row['brand']:<8} {row['n']:>4}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
