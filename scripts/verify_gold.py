#!/usr/bin/env python3
"""Read-only persistence and key-integrity checks for GridPulse Gold."""

from __future__ import annotations

import logging
from pathlib import Path

from pyspark.sql import functions as F

from silver_transform import make_spark

PROJECT_ROOT = Path(__file__).resolve().parents[1]
GOLD_ROOT = PROJECT_ROOT / "data" / "gold" / "delta"
SILVER_PERFORMANCE = PROJECT_ROOT / "data" / "silver" / "delta" / "silver_site_hourly_performance"

TABLES = {
    "gold_site_hourly_metrics": ["site_id", "event_hour_utc"],
    "gold_site_daily_kpis": ["site_id", "local_date"],
    "gold_site_monthly_kpis": ["site_id", "month_start_local"],
    "gold_site_monthly_reconciliation": ["site_id", "month_start_local"],
    "gold_site_data_quality_events": ["event_id"],
}


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    spark = make_spark()
    failures: list[str] = []

    try:
        print("\n=== GOLD TABLE COUNTS ===")
        frames = {}
        for name in TABLES:
            path = GOLD_ROOT / name
            if not (path / "_delta_log").is_dir():
                failures.append(f"Missing Gold Delta table: {name}")
                continue
            frame = spark.read.format("delta").load(str(path))
            frames[name] = frame
            print(f"{name}: {frame.count():,} rows")

        if len(frames) != len(TABLES):
            raise RuntimeError("One or more Gold tables are missing; cannot complete verification.")

        print("\n=== BUSINESS KEY INTEGRITY ===")
        for name, keys in TABLES.items():
            frame = frames[name]
            null_condition = None
            for key in keys:
                condition = F.col(key).isNull()
                null_condition = condition if null_condition is None else null_condition | condition
            null_count = frame.filter(null_condition).count()
            duplicate_count = (
                frame.groupBy(*keys)
                .count()
                .filter(F.col("count") > 1)
                .count()
            )
            print(f"{name}: NULL-key rows={null_count}, duplicate key groups={duplicate_count}")
            if null_count:
                failures.append(f"{name} contains {null_count} NULL-key rows")
            if duplicate_count:
                failures.append(f"{name} contains {duplicate_count} duplicate key groups")

        hourly = frames["gold_site_hourly_metrics"]
        daily = frames["gold_site_daily_kpis"]
        monthly = frames["gold_site_monthly_kpis"]
        reconciliation = frames["gold_site_monthly_reconciliation"]
        events = frames["gold_site_data_quality_events"]

        silver_count = spark.read.format("delta").load(str(SILVER_PERFORMANCE)).count()
        hourly_count = hourly.count()
        print("\n=== SOURCE ROW RECONCILIATION ===")
        print(f"Silver hourly performance rows: {silver_count:,}")
        print(f"Gold hourly metrics rows:       {hourly_count:,}")
        if silver_count != hourly_count:
            failures.append("Gold hourly metrics row count differs from Silver hourly performance")

        print("\n=== DAILY KPI COVERAGE ===")
        daily.select(
            F.sum("publisher_hour_count").alias("publisher_hours"),
            F.sum("publisher_power_observed_hours").alias("publisher_power_hours"),
            F.sum("raw_telemetry_hour_count").alias("raw_hours"),
            F.sum("raw_complete_hour_count").alias("raw_complete_hours"),
            F.sum("publisher_zero_conflict_hours").alias("zero_conflict_hours"),
            F.sum("publisher_daylight_operational_gap_hours").alias("daylight_operational_gap_hours"),
        ).show(truncate=False)

        print("\n=== MONTHLY RECONCILIATION ===")
        reconciliation.orderBy("site_id", "month_start_local").show(100, truncate=False)

        print("\n=== DATA QUALITY EVENT TYPES ===")
        events.groupBy("event_type", "severity").count().orderBy("event_type").show(truncate=False)

        print("\n=== MONTHLY KPI SAMPLE ===")
        monthly.orderBy("site_id", "month_start_local").show(20, truncate=False)

        if failures:
            print("\nVALIDATION FAILED:")
            for failure in failures:
                print(f" - {failure}")
            return 1

        print("\nALL GOLD PERSISTENCE CHECKS PASSED.")
        return 0
    finally:
        spark.stop()


if __name__ == "__main__":
    raise SystemExit(main())
