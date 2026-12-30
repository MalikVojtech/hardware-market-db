"""Create db/market.db and apply all pending migrations."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from market_agent.db import DB_PATH, connect, migrate, table_counts  # noqa: E402


def main() -> int:
    print(f"Database: {DB_PATH}")
    conn = connect()
    try:
        migrate(conn)
        print("\nTables:")
        for table, count in table_counts(conn).items():
            print(f"  {table:<22} {count:>5} rows")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
