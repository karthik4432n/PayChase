"""CLI command to initialize and seed the PayChase SQLite database."""

import argparse
from pathlib import Path

from app.db import DEFAULT_SEED_CSV, seed_from_csv


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed PayChase SQLite DB from CSV.")
    parser.add_argument(
        "--csv",
        type=Path,
        default=DEFAULT_SEED_CSV,
        help="Path to invoices CSV (default: data/sample_invoices.csv)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Path to SQLite DB (default: paychase.db)",
    )
    args = parser.parse_args()
    result = seed_from_csv(csv_path=args.csv, db_path=args.db)
    print(
        f"Seed complete: {result['customers_added']} customers added, "
        f"{result['invoices_added']} invoices added."
    )


if __name__ == "__main__":
    main()
