"""Spark contract tests for GridPulse Gold Phase 1."""

import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

pytest.importorskip("pyspark")
from pyspark.sql import SparkSession
from pyspark.sql.types import (
    BooleanType,
    DoubleType,
    IntegerType,
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "gold_transform.py"
sys.path.insert(0, str(SCRIPT.parent))
SPEC = importlib.util.spec_from_file_location("gridpulse_gold_transform", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


@pytest.fixture(scope="module")
def spark():
    session = (
        SparkSession.builder.master("local[1]")
        .appName("GridPulse-Gold-Tests")
        .config("spark.driver.host", "127.0.0.1")
        .config("spark.driver.bindAddress", "127.0.0.1")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.session.timeZone", "UTC")
        .getOrCreate()
    )
    yield session
    session.stop()


def _hourly_frame(spark):
    schema = StructType([
        StructField("site_id", StringType(), False),
        StructField("event_hour_utc", TimestampType(), False),
        StructField("publisher_datetime_local", StringType(), True),
        StructField("publisher_hour_present", BooleanType(), False),
        StructField("raw_telemetry_hour_present", BooleanType(), False),
        StructField("publisher_hourly_active_power_kw", DoubleType(), True),
        StructField("publisher_daily_energy_kwh", DoubleType(), True),
        StructField("five_minute_mean_active_power_kw", DoubleType(), True),
        StructField("five_minute_max_active_power_kw", DoubleType(), True),
        StructField("raw_sample_count", LongType(), False),
        StructField("active_power_sample_count", LongType(), False),
        StructField("raw_coverage_status", StringType(), True),
        StructField("daylight_context_flag", BooleanType(), False),
        StructField("weather_ghi_wm2", DoubleType(), True),
        StructField("weather_temp_c", DoubleType(), True),
        StructField("weather_cloud_cover_pct", DoubleType(), True),
        StructField("weather_wind_speed_kmh", DoubleType(), True),
        StructField("weather_capacity_factor", DoubleType(), True),
        StructField("publisher_is_generating", DoubleType(), True),
        StructField("publisher_zero_conflict_with_raw_generation_flag", BooleanType(), False),
        StructField("publisher_operational_fields_missing_flag", BooleanType(), False),
        StructField("publisher_operational_null_count", IntegerType(), True),
        StructField("active_power_comparison_eligible_flag", BooleanType(), False),
        StructField("active_power_mean_abs_delta_kw", DoubleType(), True),
        StructField("publisher_range_violation_count", IntegerType(), True),
        StructField("hour_alignment_status", StringType(), True),
        StructField("publisher_source_file", StringType(), True),
    ])

    rows = [
        (
            "site_a", datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc),
            "2025-01-01 02:00:00+0200", True, True,
            10.0, 0.0, 9.0, 11.0, 12, 12, "complete_12", True,
            200.0, 18.0, 10.0, 5.0, 0.20, 1.0,
            False, False, 0, True, 1.0, 0, "comparable_complete_hour", "site_a_hourly.csv",
        ),
        (
            "site_a", datetime(2025, 1, 1, 1, 0, tzinfo=timezone.utc),
            "2025-01-01 03:00:00+0200", True, True,
            0.0, 1.0, 5.0, 6.0, 12, 12, "complete_12", True,
            180.0, 19.0, 15.0, 6.0, 0.0, 0.0,
            True, False, 0, False, 5.0, 0, "publisher_zero_conflicts_with_raw_generation", "site_a_hourly.csv",
        ),
        (
            "site_a", datetime(2025, 1, 1, 2, 0, tzinfo=timezone.utc),
            "2025-01-01 04:00:00+0200", True, True,
            None, None, 4.0, 5.0, 5, 5, "partial", True,
            None, 20.0, 20.0, 7.0, None, None,
            False, True, 7, False, None, 0, "partial_raw_hour", "site_a_hourly.csv",
        ),
    ]
    return spark.createDataFrame(rows, schema=schema)


def test_hourly_gold_uses_offset_safe_local_date_and_keeps_both_sources(spark):
    source = _hourly_frame(spark)
    result = MODULE.build_gold_hourly_metrics(source).orderBy("event_hour_utc").collect()

    assert all(row["local_date"].isoformat() == "2025-01-01" for row in result)
    assert result[0]["publisher_hourly_energy_estimate_kwh"] == 10.0
    assert result[0]["raw_complete_hour_energy_estimate_kwh"] == 9.0
    assert result[0]["publisher_power_ratio_50kw"] == 0.2
    assert result[1]["publisher_hourly_active_power_kw"] == 0.0
    assert result[1]["five_minute_mean_active_power_kw"] == 5.0
    assert result[1]["publisher_hourly_energy_estimate_excluding_conflicts_kwh"] is None


def test_daily_kpis_integrate_hourly_power_and_preserve_counter(spark):
    hourly = MODULE.build_gold_hourly_metrics(_hourly_frame(spark))
    result = MODULE.build_gold_site_daily_kpis(hourly).first()

    assert result["publisher_hour_count"] == 3
    assert result["publisher_hourly_energy_estimate_kwh"] == 10.0
    assert result["publisher_hourly_energy_estimate_excluding_conflicts_kwh"] == 10.0
    assert result["publisher_daily_energy_counter_max_kwh"] == 1.0
    assert result["publisher_daily_energy_counter_observations"] == 2
    assert result["raw_complete_hour_count"] == 2
    assert result["raw_complete_hour_energy_estimate_kwh"] == 14.0
    assert result["publisher_zero_conflict_hours"] == 1
    assert result["publisher_daylight_operational_gap_hours"] == 1
    assert result["daily_ghi_integral_estimate_kwh_m2"] == pytest.approx(0.38)
    assert result["publisher_power_coverage_pct"] == pytest.approx(66.67)


def test_monthly_kpis_roll_up_daily_estimates_and_coverage(spark):
    hourly = MODULE.build_gold_hourly_metrics(_hourly_frame(spark))
    daily = MODULE.build_gold_site_daily_kpis(hourly)
    result = MODULE.build_gold_site_monthly_kpis(daily).first()

    assert result["reporting_days"] == 1
    assert result["publisher_hours"] == 3
    assert result["publisher_hourly_energy_estimate_kwh"] == 10.0
    assert result["raw_complete_hour_energy_estimate_kwh"] == 14.0
    assert result["publisher_zero_conflict_hours"] == 1
    assert result["mean_publisher_capacity_factor"] == pytest.approx(0.1)


def test_monthly_reconciliation_excludes_ineligible_conflict_hours(spark):
    hourly = MODULE.build_gold_hourly_metrics(_hourly_frame(spark))
    result = MODULE.build_gold_site_monthly_reconciliation(hourly).first()

    assert result["eligible_comparison_hours"] == 1
    assert result["mean_abs_error_kw_eligible_only"] == 1.0
    assert result["rmse_kw_eligible_only"] == 1.0
    assert result["max_abs_error_kw_eligible_only"] == 1.0
    assert result["publisher_zero_conflict_hours"] == 1
    assert result["publisher_daylight_operational_gap_hours"] == 1


def test_data_quality_events_are_data_issues_not_fault_labels(spark):
    hourly = MODULE.build_gold_hourly_metrics(_hourly_frame(spark))
    events = MODULE.build_gold_data_quality_events(hourly)
    by_type = {row["event_type"]: row["count"] for row in events.groupBy("event_type").count().collect()}

    assert by_type["publisher_zero_vs_raw_generation_conflict"] == 1
    assert by_type["publisher_daylight_operational_fields_missing"] == 1
    assert by_type["partial_raw_hour_coverage"] == 1
    assert "inverter_failure" not in by_type
