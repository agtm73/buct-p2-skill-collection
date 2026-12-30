#!/usr/bin/env python3
"""Create the local synthetic SQLite fixture; refuses to overwrite it."""
import argparse
import csv
import sqlite3
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="synthetic_conditions.csv")
    parser.add_argument("--output", required=True, help="new synthetic.sqlite path")
    args = parser.parse_args()
    source, output = Path(args.input), Path(args.output)
    if output.exists():
        parser.error("refusing to overwrite existing SQLite fixture")
    output.parent.mkdir(parents=True, exist_ok=True)
    with source.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    connection = sqlite3.connect(output)
    try:
        connection.execute("CREATE TABLE conditions (sample_id TEXT PRIMARY KEY, temperature_c REAL NOT NULL)")
        connection.executemany("INSERT INTO conditions VALUES (?, ?)", [(row["sample_id"], float(row["temperature_c"])) for row in rows])
        connection.commit()
    finally:
        connection.close()
    print(f"Created synthetic SQLite fixture with {len(rows)} rows: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
