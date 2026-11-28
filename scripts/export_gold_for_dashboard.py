#!/usr/bin/env python3
"""Export the five validated Gold Delta tables as portable Parquet snapshots.

The resulting dashboard_data/*.parquet files are intended for the public
Streamlit dashboard. The dashboard can read them without Spark or Delta at
runtime. This script only reads Gold Delta tables and writes export files.
"""

from __future__ import annotations

import json
import logging
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLD_ROOT = ROOT / "data" / "gold" / "delta"
OUTPUT_ROOT = ROOT / "dashboard_data"

TABLES = {
    "gold_site_hourly_metrics": 22_535,
    "gold_site_daily_kpis": 939,
    "gold_site_monthly_kpis": 31,
    "gold_site_monthly_reconciliation": 31,
    "gold_site_data_quality_events": 3_118,
}

sys.path.insert(0, str(Path(__file__).resolve().parent))
from silver_transform import make_spark  # noqa: E402


def export_table(spark, table_name: str, expected_rows: int) -> dict:
    source = GOLD_ROOT / table_name
    if not (source / "_delta_log").is_dir():
        raise FileNotFoundError(f"Gold Delta table not found: {source}")

    target = OUTPUT_ROOT / f"{table_name}.parquet"
    temporary = OUTPUT_ROOT / f".{table_name}.export_tmp"

    if temporary.exists():
        shutil.rmtree(temporary)

    frame = spark.read.format("delta").load(str(source))
    row_count = frame.count()
    if row_count != expected_rows:
        raise ValueError(
            f"{table_name}: expected {expected_rows:,} rows, found {row_count:,}"
        )

    # Coalesce to one portable file per Gold table. Spark writes Parquet
    # directly, avoiding Spark-to-Pandas timestamp conversion entirely.
    frame.coalesce(1).write.mode("overwrite").parquet(str(temporary))
    parts = list(temporary.glob("part-*.parquet"))
    if len(parts) != 1:
        raise RuntimeError(
            f"Expected one Parquet part for {table_name}, found {len(parts)}"
        )

    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    shutil.move(str(parts[0]), str(target))
    shutil.rmtree(temporary)

    return {
        "table": table_name,
        "file": target.name,
        "rows": row_count,
        "size_bytes": target.stat().st_size,
    }


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    spark = make_spark()
    try:
        spark.conf.set("spark.sql.session.timeZone", "UTC")
        records = []
        for table_name, expected_rows in TABLES.items():
            logging.info("Exporting %s", table_name)
            record = export_table(spark, table_name, expected_rows)
            records.append(record)
            logging.info(
                "%s: %s rows, %.2f MiB",
                table_name,
                f"{record['rows']:,}",
                record["size_bytes"] / (1024 * 1024),
            )

        manifest = {
            "project": "GridPulse",
            "format": "Parquet",
            "timestamp_convention": "UTC for timestamp columns; local reporting dates retained",
            "exported_at_utc": datetime.now(timezone.utc).isoformat(),
            "tables": records,
            "total_rows": sum(item["rows"] for item in records),
            "total_size_bytes": sum(item["size_bytes"] for item in records),
        }
        (OUTPUT_ROOT / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n",
            encoding="utf-8",
        )
        logging.info(
            "Export complete: %s rows across %s files (%.2f MiB)",
            f"{manifest['total_rows']:,}",
            len(records),
            manifest["total_size_bytes"] / (1024 * 1024),
        )
        logging.info("Output directory: %s", OUTPUT_ROOT)
        return 0
    except Exception:
        logging.exception("Gold dashboard export failed")
        return 1
    finally:
        spark.stop()


if __name__ == "__main__":
    raise SystemExit(main())
