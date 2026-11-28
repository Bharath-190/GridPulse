#!/usr/bin/env python3
"""Build GridPulse Gold analytics Delta tables from validated Silver.

All source observations remain available in the hourly Gold table. Derived
energy values are explicitly estimates, and data-quality events are not
interpreted as confirmed equipment faults.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession, functions as F

# Reuse the project's Delta-enabled Spark configuration.
# Ensure the sibling scripts directory is importable when this module is loaded
# from pytest/importlib as well as when executed as a script.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from silver_transform import make_spark

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SILVER_ROOT = PROJECT_ROOT / "data" / "silver" / "delta"
GOLD_ROOT = PROJECT_ROOT / "data" / "gold" / "delta"

SILVER_PERFORMANCE = SILVER_ROOT / "silver_site_hourly_performance"

INVERTER_NOMINAL_AC_KW = 50.0
EXPECTED_FIVE_MINUTE_SAMPLES_PER_HOUR = 12

HOURLY_REQUIRED_COLUMNS = {
    "site_id",
    "event_hour_utc",
    "publisher_datetime_local",
    "publisher_hour_present",
    "raw_telemetry_hour_present",
    "publisher_hourly_active_power_kw",
    "publisher_daily_energy_kwh",
    "five_minute_mean_active_power_kw",
    "five_minute_max_active_power_kw",
    "raw_sample_count",
    "active_power_sample_count",
    "raw_coverage_status",
    "daylight_context_flag",
    "weather_ghi_wm2",
    "weather_temp_c",
    "weather_cloud_cover_pct",
    "weather_wind_speed_kmh",
    "weather_capacity_factor",
    "publisher_is_generating",
    "publisher_zero_conflict_with_raw_generation_flag",
    "publisher_operational_fields_missing_flag",
    "publisher_operational_null_count",
    "active_power_comparison_eligible_flag",
    "active_power_mean_abs_delta_kw",
    "publisher_range_violation_count",
    "hour_alignment_status",
}


def require_columns(frame: DataFrame, required: set[str], label: str) -> None:
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{label} is missing required columns: {missing}")


def assert_unique(frame: DataFrame, keys: list[str], label: str) -> None:
    null_condition = None
    for name in keys:
        condition = F.col(name).isNull()
        null_condition = condition if null_condition is None else null_condition | condition

    null_rows = frame.filter(null_condition).limit(1).count()
    if null_rows:
        raise ValueError(f"{label} contains NULL business key values: {keys}")

    duplicate = (
        frame.groupBy(*keys)
        .count()
        .filter(F.col("count") > 1)
        .limit(1)
        .count()
    )
    if duplicate:
        raise ValueError(f"{label} contains duplicate business keys: {keys}")


def _sum_flag(condition: F.Column, alias: str) -> F.Column:
    return F.sum(F.when(condition, F.lit(1)).otherwise(F.lit(0))).cast("long").alias(alias)


def _safe_pct(numerator: str, denominator: str, alias: str) -> F.Column:
    return F.when(
        F.col(denominator) > 0,
        F.round(F.col(numerator) / F.col(denominator) * F.lit(100.0), 2),
    ).otherwise(F.lit(None).cast("double")).alias(alias)


def build_gold_hourly_metrics(performance: DataFrame) -> DataFrame:
    """Add local-calendar, energy-estimate and normalization fields per hour."""
    require_columns(performance, HOURLY_REQUIRED_COLUMNS, "Silver hourly performance")

    # The source local timestamp includes an explicit UTC offset. Extracting
    # its YYYY-MM-DD prefix avoids reinterpreting it in the host timezone.
    result = performance.withColumn(
        "local_date",
        F.to_date(F.substring(F.col("publisher_datetime_local"), 1, 10), "yyyy-MM-dd"),
    ).withColumn(
        "month_start_local",
        F.trunc(F.col("local_date"), "month"),
    )

    # Each publisher active_power_kw value is the average AC power for the
    # complete hour [datetime_utc, datetime_utc + 1h). Multiplying by one hour
    # produces an estimated hourly energy contribution in kWh.
    result = result.withColumn(
        "publisher_hourly_energy_estimate_kwh",
        F.when(
            F.col("publisher_hour_present") & F.col("publisher_hourly_active_power_kw").isNotNull(),
            F.col("publisher_hourly_active_power_kw").cast("double") * F.lit(1.0),
        ).otherwise(F.lit(None).cast("double")),
    )
    result = result.withColumn(
        "publisher_hourly_energy_estimate_excluding_conflicts_kwh",
        F.when(
            F.col("publisher_hour_present")
            & F.col("publisher_hourly_active_power_kw").isNotNull()
            & (~F.coalesce(F.col("publisher_zero_conflict_with_raw_generation_flag"), F.lit(False))),
            F.col("publisher_hourly_active_power_kw").cast("double") * F.lit(1.0),
        ).otherwise(F.lit(None).cast("double")),
    )

    raw_complete = (
        F.col("raw_telemetry_hour_present")
        & (F.col("raw_sample_count") == F.lit(EXPECTED_FIVE_MINUTE_SAMPLES_PER_HOUR))
        & (F.col("active_power_sample_count") == F.lit(EXPECTED_FIVE_MINUTE_SAMPLES_PER_HOUR))
        & F.col("five_minute_mean_active_power_kw").isNotNull()
    )
    result = result.withColumn(
        "raw_complete_hour_energy_estimate_kwh",
        F.when(
            raw_complete,
            F.col("five_minute_mean_active_power_kw").cast("double") * F.lit(1.0),
        ).otherwise(F.lit(None).cast("double")),
    )

    # These are un-clipped power-to-nominal-rating ratios, not the publisher's
    # clipped capacity_factor field. Values above 1.0 are retained transparently.
    result = result.withColumn(
        "publisher_power_ratio_50kw",
        F.when(
            F.col("publisher_hourly_active_power_kw").isNotNull(),
            F.col("publisher_hourly_active_power_kw") / F.lit(INVERTER_NOMINAL_AC_KW),
        ).otherwise(F.lit(None).cast("double")),
    ).withColumn(
        "raw_mean_power_ratio_50kw",
        F.when(
            F.col("five_minute_mean_active_power_kw").isNotNull(),
            F.col("five_minute_mean_active_power_kw") / F.lit(INVERTER_NOMINAL_AC_KW),
        ).otherwise(F.lit(None).cast("double")),
    )

    return result


def build_gold_site_daily_kpis(hourly: DataFrame) -> DataFrame:
    """Aggregate hourly performance to the publisher's local calendar day."""
    require_columns(
        hourly,
        {
            "site_id", "local_date", "month_start_local", "publisher_hour_present",
            "publisher_hourly_active_power_kw", "publisher_hourly_energy_estimate_kwh",
            "publisher_hourly_energy_estimate_excluding_conflicts_kwh",
            "publisher_daily_energy_kwh", "raw_telemetry_hour_present",
            "raw_complete_hour_energy_estimate_kwh", "raw_sample_count",
            "active_power_sample_count", "raw_coverage_status", "daylight_context_flag",
            "weather_ghi_wm2", "weather_temp_c", "weather_cloud_cover_pct",
            "weather_wind_speed_kmh", "weather_capacity_factor", "publisher_is_generating",
            "publisher_zero_conflict_with_raw_generation_flag",
            "publisher_operational_fields_missing_flag",
            "active_power_comparison_eligible_flag", "active_power_mean_abs_delta_kw",
            "publisher_range_violation_count", "five_minute_max_active_power_kw",
        },
        "Gold hourly metrics",
    )

    # Gold's daily business key is based on Europe/Bucharest local date, not UTC.
    daily = (
        hourly.filter(F.col("local_date").isNotNull())
        .groupBy("site_id", "local_date", "month_start_local")
        .agg(
            _sum_flag(F.col("publisher_hour_present"), "publisher_hour_count"),
            _sum_flag(F.col("publisher_hourly_active_power_kw").isNotNull(), "publisher_power_observed_hours"),
            F.sum("publisher_hourly_energy_estimate_kwh").alias("publisher_hourly_energy_estimate_kwh"),
            F.sum("publisher_hourly_energy_estimate_excluding_conflicts_kwh").alias(
                "publisher_hourly_energy_estimate_excluding_conflicts_kwh"
            ),
            F.max("publisher_daily_energy_kwh").alias("publisher_daily_energy_counter_max_kwh"),
            F.count("publisher_daily_energy_kwh").cast("long").alias(
                "publisher_daily_energy_counter_observations"
            ),
            _sum_flag(F.col("raw_telemetry_hour_present"), "raw_telemetry_hour_count"),
            _sum_flag(
                F.col("raw_telemetry_hour_present")
                & (F.col("raw_sample_count") == 12)
                & (F.col("active_power_sample_count") == 12),
                "raw_complete_hour_count",
            ),
            F.sum("raw_complete_hour_energy_estimate_kwh").alias(
                "raw_complete_hour_energy_estimate_kwh"
            ),
            _sum_flag(
                F.col("raw_telemetry_hour_present")
                & (F.col("raw_coverage_status") == "partial"),
                "raw_partial_hour_count",
            ),
            _sum_flag(~F.col("raw_telemetry_hour_present"), "no_raw_telemetry_hour_count"),
            _sum_flag(F.col("daylight_context_flag"), "daylight_hour_buckets"),
            _sum_flag(F.col("publisher_is_generating") == 1.0, "publisher_generating_hour_buckets"),
            _sum_flag(F.col("publisher_hourly_active_power_kw") > 0.0, "publisher_nonzero_power_hours"),
            F.max("publisher_hourly_active_power_kw").alias("peak_publisher_active_power_kw"),
            F.max("five_minute_max_active_power_kw").alias("peak_five_minute_active_power_kw"),
            _sum_flag(F.col("weather_ghi_wm2").isNotNull(), "ghi_observed_hours"),
            (F.sum("weather_ghi_wm2") / F.lit(1000.0)).alias("daily_ghi_integral_estimate_kwh_m2"),
            F.avg("weather_temp_c").alias("mean_ambient_temperature_c"),
            F.max("weather_temp_c").alias("max_ambient_temperature_c"),
            F.avg("weather_cloud_cover_pct").alias("mean_cloud_cover_pct"),
            F.avg("weather_wind_speed_kmh").alias("mean_wind_speed_kmh"),
            F.avg("weather_capacity_factor").alias("mean_publisher_capacity_factor"),
            _sum_flag(F.col("publisher_zero_conflict_with_raw_generation_flag"), "publisher_zero_conflict_hours"),
            _sum_flag(F.col("publisher_operational_fields_missing_flag"), "publisher_daylight_operational_gap_hours"),
            _sum_flag(
                (F.col("raw_sample_count") == 12)
                & (F.col("active_power_sample_count") == 12)
                & F.col("publisher_hourly_active_power_kw").isNull(),
                "complete_raw_hours_missing_publisher_power",
            ),
            _sum_flag(F.col("publisher_range_violation_count") > 0, "publisher_range_violation_hours"),
            _sum_flag(F.col("active_power_comparison_eligible_flag"), "eligible_comparison_hours"),
            F.avg(
                F.when(
                    F.col("active_power_comparison_eligible_flag"),
                    F.col("active_power_mean_abs_delta_kw"),
                )
            ).alias("mean_abs_power_error_kw_eligible_only"),
            F.sqrt(
                F.avg(
                    F.when(
                        F.col("active_power_comparison_eligible_flag"),
                        F.pow(F.col("active_power_mean_abs_delta_kw"), 2),
                    )
                )
            ).alias("rmse_power_error_kw_eligible_only"),
            F.max(
                F.when(
                    F.col("active_power_comparison_eligible_flag"),
                    F.col("active_power_mean_abs_delta_kw"),
                )
            ).alias("max_abs_power_error_kw_eligible_only"),
            F.sum("weather_capacity_factor").alias("publisher_capacity_factor_sum"),
            F.count("weather_capacity_factor").cast("long").alias("publisher_capacity_factor_observed_hours"),
        )
    )

    daily = daily.withColumn(
        "publisher_power_coverage_pct",
        _safe_pct("publisher_power_observed_hours", "publisher_hour_count", "publisher_power_coverage_pct"),
    ).withColumn(
        "raw_complete_hour_coverage_pct",
        _safe_pct("raw_complete_hour_count", "raw_telemetry_hour_count", "raw_complete_hour_coverage_pct"),
    ).withColumn(
        "ghi_hour_coverage_pct",
        _safe_pct("ghi_observed_hours", "publisher_hour_count", "ghi_hour_coverage_pct"),
    ).withColumn(
        "publisher_daily_energy_counter_observed_flag",
        F.col("publisher_daily_energy_counter_observations") > 0,
    )

    return daily


def build_gold_site_monthly_kpis(daily: DataFrame) -> DataFrame:
    """Roll daily site KPIs up to local calendar months."""
    require_columns(
        daily,
        {
            "site_id", "month_start_local", "local_date",
            "publisher_hourly_energy_estimate_kwh",
            "publisher_hourly_energy_estimate_excluding_conflicts_kwh",
            "publisher_daily_energy_counter_max_kwh", "publisher_hour_count",
            "publisher_power_observed_hours", "raw_telemetry_hour_count",
            "raw_complete_hour_count", "raw_complete_hour_energy_estimate_kwh",
            "daily_ghi_integral_estimate_kwh_m2", "publisher_zero_conflict_hours",
            "publisher_daylight_operational_gap_hours", "eligible_comparison_hours",
            "publisher_capacity_factor_sum", "publisher_capacity_factor_observed_hours",
            "publisher_power_coverage_pct", "raw_complete_hour_coverage_pct",
        },
        "Gold daily KPIs",
    )

    monthly = daily.groupBy("site_id", "month_start_local").agg(
        F.countDistinct("local_date").cast("long").alias("reporting_days"),
        F.sum("publisher_hour_count").cast("long").alias("publisher_hours"),
        F.sum("publisher_power_observed_hours").cast("long").alias("publisher_power_observed_hours"),
        F.sum("publisher_hourly_energy_estimate_kwh").alias("publisher_hourly_energy_estimate_kwh"),
        F.sum("publisher_hourly_energy_estimate_excluding_conflicts_kwh").alias(
            "publisher_hourly_energy_estimate_excluding_conflicts_kwh"
        ),
        F.sum("publisher_daily_energy_counter_max_kwh").alias(
            "sum_of_daily_publisher_energy_counter_maxima_kwh"
        ),
        F.count("publisher_daily_energy_counter_max_kwh").cast("long").alias(
            "days_with_publisher_daily_energy_counter"
        ),
        F.sum("raw_telemetry_hour_count").cast("long").alias("raw_telemetry_hours"),
        F.sum("raw_complete_hour_count").cast("long").alias("raw_complete_hours"),
        F.sum("raw_complete_hour_energy_estimate_kwh").alias(
            "raw_complete_hour_energy_estimate_kwh"
        ),
        F.sum("daily_ghi_integral_estimate_kwh_m2").alias(
            "monthly_ghi_integral_estimate_kwh_m2"
        ),
        F.sum("publisher_zero_conflict_hours").cast("long").alias("publisher_zero_conflict_hours"),
        F.sum("publisher_daylight_operational_gap_hours").cast("long").alias(
            "publisher_daylight_operational_gap_hours"
        ),
        F.sum("eligible_comparison_hours").cast("long").alias("eligible_comparison_hours"),
        F.sum("publisher_capacity_factor_sum").alias("publisher_capacity_factor_sum"),
        F.sum("publisher_capacity_factor_observed_hours").cast("long").alias(
            "publisher_capacity_factor_observed_hours"
        ),
        F.max("peak_publisher_active_power_kw").alias("monthly_peak_publisher_active_power_kw"),
        F.max("peak_five_minute_active_power_kw").alias("monthly_peak_five_minute_active_power_kw"),
        F.avg("mean_ambient_temperature_c").alias("mean_of_daily_mean_ambient_temperature_c"),
        F.avg("mean_cloud_cover_pct").alias("mean_of_daily_mean_cloud_cover_pct"),
    )

    monthly = monthly.withColumn(
        "publisher_power_coverage_pct",
        _safe_pct("publisher_power_observed_hours", "publisher_hours", "publisher_power_coverage_pct"),
    ).withColumn(
        "raw_complete_hour_coverage_pct",
        _safe_pct("raw_complete_hours", "raw_telemetry_hours", "raw_complete_hour_coverage_pct"),
    ).withColumn(
        "publisher_daily_energy_counter_day_coverage_pct",
        _safe_pct(
            "days_with_publisher_daily_energy_counter",
            "reporting_days",
            "publisher_daily_energy_counter_day_coverage_pct",
        ),
    ).withColumn(
        "mean_publisher_capacity_factor",
        F.when(
            F.col("publisher_capacity_factor_observed_hours") > 0,
            F.col("publisher_capacity_factor_sum") / F.col("publisher_capacity_factor_observed_hours"),
        ).otherwise(F.lit(None).cast("double")),
    )

    return monthly


def build_gold_site_monthly_reconciliation(hourly: DataFrame) -> DataFrame:
    """Summarize cross-source power agreement using eligible hours only."""
    reconciliation = hourly.groupBy("site_id", "month_start_local").agg(
        _sum_flag(F.col("active_power_comparison_eligible_flag"), "eligible_comparison_hours"),
        F.avg(
            F.when(
                F.col("active_power_comparison_eligible_flag"),
                F.col("active_power_mean_abs_delta_kw"),
            )
        ).alias("mean_abs_error_kw_eligible_only"),
        F.expr(
            "percentile_approx(CASE WHEN active_power_comparison_eligible_flag "
            "THEN active_power_mean_abs_delta_kw END, 0.95, 10000)"
        ).alias("p95_abs_error_kw_eligible_only"),
        F.sqrt(
            F.avg(
                F.when(
                    F.col("active_power_comparison_eligible_flag"),
                    F.pow(F.col("active_power_mean_abs_delta_kw"), 2),
                )
            )
        ).alias("rmse_kw_eligible_only"),
        F.max(
            F.when(
                F.col("active_power_comparison_eligible_flag"),
                F.col("active_power_mean_abs_delta_kw"),
            )
        ).alias("max_abs_error_kw_eligible_only"),
        _sum_flag(F.col("publisher_zero_conflict_with_raw_generation_flag"), "publisher_zero_conflict_hours"),
        _sum_flag(F.col("publisher_operational_fields_missing_flag"), "publisher_daylight_operational_gap_hours"),
        _sum_flag(
            (F.col("raw_sample_count") == 12)
            & (F.col("active_power_sample_count") == 12)
            & F.col("publisher_hourly_active_power_kw").isNull(),
            "complete_raw_hours_missing_publisher_power",
        ),
        _sum_flag(
            F.col("raw_telemetry_hour_present") & (F.col("raw_coverage_status") == "partial"),
            "partial_raw_hours",
        ),
        _sum_flag(~F.col("raw_telemetry_hour_present"), "publisher_hours_without_raw_telemetry"),
        _sum_flag(F.col("publisher_range_violation_count") > 0, "publisher_range_violation_hours"),
    )
    return reconciliation


def build_gold_data_quality_events(hourly: DataFrame) -> DataFrame:
    """Create a normalized event table for observed data-quality conditions.

    Events are data-quality indicators, not confirmed inverter faults or
    maintenance events. Multiple event types may be emitted for one hour.
    """
    event_specs = [
        (
            F.coalesce(F.col("publisher_zero_conflict_with_raw_generation_flag"), F.lit(False)),
            "publisher_zero_vs_raw_generation_conflict",
            "high",
            "source_reconciliation",
            "Publisher active power is zero while complete raw telemetry shows generation in daylight; neither source is selected as ground truth.",
        ),
        (
            F.coalesce(F.col("publisher_operational_fields_missing_flag"), F.lit(False)),
            "publisher_daylight_operational_fields_missing",
            "warning",
            "publisher_data_completeness",
            "Multiple publisher inverter-operational fields are missing during daylight context.",
        ),
        (
            F.col("hour_alignment_status") == "complete_raw_hour_missing_publisher_power",
            "complete_raw_hour_missing_publisher_power",
            "warning",
            "publisher_data_completeness",
            "A complete five-minute raw hour has no publisher hourly active-power value.",
        ),
        (
            F.col("publisher_range_violation_count") > 0,
            "publisher_measurement_range_violation",
            "warning",
            "measurement_quality",
            "One or more publisher measurements violated configured non-destructive range checks.",
        ),
        (
            F.col("raw_telemetry_hour_present") & (F.col("raw_coverage_status") == "partial"),
            "partial_raw_hour_coverage",
            "info",
            "raw_source_coverage",
            "Fewer than twelve distinct five-minute timestamps were observed in this UTC hour.",
        ),
    ]

    frames = []
    for condition, event_type, severity, category, description in event_specs:
        selected = hourly.filter(condition).select(
            F.sha2(
                F.concat_ws(
                    "||",
                    F.col("site_id"),
                    F.col("event_hour_utc").cast("string"),
                    F.lit(event_type),
                ),
                256,
            ).alias("event_id"),
            F.col("site_id"),
            F.col("event_hour_utc"),
            F.col("publisher_datetime_local").alias("local_datetime"),
            F.col("local_date"),
            F.col("month_start_local"),
            F.lit(event_type).alias("event_type"),
            F.lit(severity).alias("severity"),
            F.lit(category).alias("category"),
            F.lit(description).alias("description"),
            F.col("hour_alignment_status"),
            F.col("raw_coverage_status"),
            F.col("publisher_hourly_active_power_kw"),
            F.col("five_minute_mean_active_power_kw"),
            F.col("active_power_mean_abs_delta_kw"),
            F.col("publisher_operational_null_count"),
            F.col("publisher_range_violation_count"),
            F.col("publisher_source_file"),
        )
        frames.append(selected)

    result = frames[0]
    for frame in frames[1:]:
        result = result.unionByName(frame)
    return result


def write_delta_full_refresh(frame: DataFrame, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    (
        frame.write.format("delta")
        .mode("overwrite")
        .option("overwriteSchema", "true")
        .save(str(path))
    )
    return frame.count()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logger = logging.getLogger("gridpulse.gold")
    spark: SparkSession = make_spark()

    outputs = {
        "gold_site_hourly_metrics": GOLD_ROOT / "gold_site_hourly_metrics",
        "gold_site_daily_kpis": GOLD_ROOT / "gold_site_daily_kpis",
        "gold_site_monthly_kpis": GOLD_ROOT / "gold_site_monthly_kpis",
        "gold_site_monthly_reconciliation": GOLD_ROOT / "gold_site_monthly_reconciliation",
        "gold_site_data_quality_events": GOLD_ROOT / "gold_site_data_quality_events",
    }

    try:
        if not (SILVER_PERFORMANCE / "_delta_log").is_dir():
            raise FileNotFoundError(f"Silver table not found: {SILVER_PERFORMANCE}")

        logger.info("Reading validated Silver hourly performance")
        silver = spark.read.format("delta").load(str(SILVER_PERFORMANCE))
        hourly = build_gold_hourly_metrics(silver)

        invalid_local_dates = hourly.filter(
            F.col("publisher_hour_present") & F.col("local_date").isNull()
        ).limit(1).count()
        if invalid_local_dates:
            raise ValueError(
                "Publisher rows exist with an unparseable publisher_datetime_local value. "
                "Gold local-calendar KPIs cannot safely group these rows."
            )

        daily = build_gold_site_daily_kpis(hourly)
        monthly = build_gold_site_monthly_kpis(daily)
        monthly_reconciliation = build_gold_site_monthly_reconciliation(hourly)
        quality_events = build_gold_data_quality_events(hourly)

        keyed_outputs = [
            ("gold_site_hourly_metrics", hourly, ["site_id", "event_hour_utc"]),
            ("gold_site_daily_kpis", daily, ["site_id", "local_date"]),
            ("gold_site_monthly_kpis", monthly, ["site_id", "month_start_local"]),
            ("gold_site_monthly_reconciliation", monthly_reconciliation, ["site_id", "month_start_local"]),
            ("gold_site_data_quality_events", quality_events, ["event_id"]),
        ]

        logger.info("Validating Gold business keys before writes")
        for name, frame, keys in keyed_outputs:
            assert_unique(frame, keys, name)

        logger.info("Writing Gold Delta tables (deterministic full refresh)")
        for name, frame, _ in keyed_outputs:
            count = write_delta_full_refresh(frame, outputs[name])
            logger.info("%s: %s rows", name, f"{count:,}")

        logger.info("Gold transformation completed successfully")
        return 0
    except Exception:
        logger.exception("Gold transformation failed")
        return 1
    finally:
        spark.stop()


if __name__ == "__main__":
    raise SystemExit(main())
