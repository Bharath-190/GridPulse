#!/usr/bin/env python3
"""GridPulse: local solar PV analytics dashboard backed by Gold Delta tables."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
GOLD_ROOT = PROJECT_ROOT / "data" / "gold" / "delta"
sys.path.insert(0, str(SCRIPTS_DIR))

try:
    from silver_transform import make_spark
except Exception as exc:  # pragma: no cover - surfaced in the UI
    make_spark = None  # type: ignore[assignment]
    SPARK_IMPORT_ERROR = exc
else:
    SPARK_IMPORT_ERROR = None

TABLES = {
    "hourly": "gold_site_hourly_metrics",
    "daily": "gold_site_daily_kpis",
    "monthly": "gold_site_monthly_kpis",
    "reconciliation": "gold_site_monthly_reconciliation",
    "events": "gold_site_data_quality_events",
}

st.set_page_config(
    page_title="GridPulse | Solar Intelligence",
    page_icon="☀️",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_resource(show_spinner="Starting local Spark session…")
def get_spark():
    if make_spark is None:
        raise RuntimeError(f"Could not import the project Spark setup: {SPARK_IMPORT_ERROR}")
    spark = make_spark()
    spark.sparkContext.setLogLevel("ERROR")
    return spark


@st.cache_data(ttl=600, show_spinner="Loading Gold Delta tables…")
def load_gold_data(_spark: Any, gold_root: str) -> dict[str, pd.DataFrame]:
    root = Path(gold_root)
    loaded: dict[str, pd.DataFrame] = {}
    missing: list[str] = []

    for key, table_name in TABLES.items():
        table_path = root / table_name
        if not (table_path / "_delta_log").is_dir():
            missing.append(table_name)
            continue
        frame = _spark.read.format("delta").load(str(table_path))
        # Convert Spark timestamps to UTC strings before Pandas conversion.
        import pandas as pd
        from pyspark.sql import functions as SF
        from pyspark.sql.types import TimestampType

        spark.conf.set('spark.sql.session.timeZone', 'UTC')
        timestamp_cols = [
            field.name for field in frame.schema.fields
            if isinstance(field.dataType, TimestampType)
        ]
        safe_frame = frame
        for column in timestamp_cols:
            safe_frame = safe_frame.withColumn(
                column,
                SF.date_format(SF.col(column), 'yyyy-MM-dd HH:mm:ss.SSSSSS')
            )

        pandas_frame = safe_frame.toPandas()
        for column in timestamp_cols:
            pandas_frame[column] = pd.to_datetime(
                pandas_frame[column], errors='coerce', utc=True
            ).dt.tz_convert(None)
        loaded[key] = pandas_frame

    if missing:
        raise FileNotFoundError(
            "Missing Gold Delta tables: " + ", ".join(missing)
            + ". Build them with: python scripts/gold_transform.py"
        )

    for key in ("daily", "hourly", "events"):
        if "local_date" in loaded[key].columns:
            loaded[key]["local_date"] = pd.to_datetime(
                loaded[key]["local_date"], errors="coerce"
            ).dt.date

    for key in ("monthly", "reconciliation"):
        if "month_start_local" in loaded[key].columns:
            loaded[key]["month_start_local"] = pd.to_datetime(
                loaded[key]["month_start_local"], errors="coerce"
            ).dt.date

    if "event_hour_utc" in loaded["hourly"].columns:
        loaded["hourly"]["event_hour_utc"] = pd.to_datetime(
            loaded["hourly"]["event_hour_utc"], errors="coerce", utc=True
        )

    if "event_hour_utc" in loaded["events"].columns:
        loaded["events"]["event_hour_utc"] = pd.to_datetime(
            loaded["events"]["event_hour_utc"], errors="coerce", utc=True
        )

    return loaded


def money(value: Any, decimals: int = 1) -> str:
    if value is None or pd.isna(value):
        return "—"
    return f"{float(value):,.{decimals}f}"


def filtered_frame(
    frame: pd.DataFrame,
    site: str,
    start_date,
    end_date,
    date_column: str = "local_date",
) -> pd.DataFrame:
    result = frame.copy()
    if site != "All sites" and "site_id" in result.columns:
        result = result[result["site_id"] == site]
    if date_column in result.columns:
        dates = pd.to_datetime(result[date_column], errors="coerce").dt.date
        result = result[(dates >= start_date) & (dates <= end_date)]
    return result


def site_label(site_id: str) -> str:
    return {"site_a": "Site A", "site_b": "Site B"}.get(site_id, site_id.replace("_", " ").title())


def site_labels(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    if "site_id" in result.columns:
        result["site"] = result["site_id"].map(site_label)
    return result


def show_empty(message: str) -> None:
    st.info(message)


def plotly_chart(fig, *, height: int = 360) -> None:
    fig.update_layout(
        height=height,
        margin=dict(l=12, r=12, t=42, b=12),
        legend_title_text="",
        hovermode="x unified",
    )
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


def export_button(frame: pd.DataFrame, filename: str, label: str) -> None:
    st.download_button(
        label=label,
        data=frame.to_csv(index=False).encode("utf-8"),
        file_name=filename,
        mime="text/csv",
        use_container_width=False,
    )


st.markdown(
    """
    <style>
    .block-container {padding-top: 1.4rem; padding-bottom: 2.5rem;}
    .gp-eyebrow {color:#6cc7b5; font-size:.78rem; font-weight:700; letter-spacing:.13em; text-transform:uppercase;}
    .gp-subtitle {color:#9caec3; margin-top:-.55rem; margin-bottom:1.2rem;}
    div[data-testid="stMetric"] {background:rgba(108,199,181,.055); border:1px solid rgba(108,199,181,.18); padding:14px 16px; border-radius:12px;}
    div[data-testid="stMetricLabel"] p {font-size:.82rem;}
    [data-testid="stSidebar"] {border-right:1px solid rgba(128,150,175,.18);}
    </style>
    <div class="gp-eyebrow">Renewable energy intelligence</div>
    <h1 style="margin-top:.15rem; margin-bottom:.35rem;">GridPulse</h1>
    <div class="gp-subtitle">Solar PV performance, weather context and data-quality monitoring</div>
    """,
    unsafe_allow_html=True,
)

if make_spark is None:
    st.error(
        "The project Spark helper could not be imported. Check that "
        "scripts/silver_transform.py exists and has no syntax errors."
    )
    st.exception(SPARK_IMPORT_ERROR)
    st.stop()

try:
    spark = get_spark()
    data = load_gold_data(spark, str(GOLD_ROOT))
except Exception as exc:
    st.error("GridPulse could not load the Gold Delta tables.")
    st.exception(exc)
    st.markdown(
        "Check that the Gold tables exist under `data/gold/delta/` and that "
        "you launched the dashboard from the GridPulse project environment."
    )
    st.stop()

# Sidebar filters
st.sidebar.markdown("## Dashboard filters")
site_options = ["All sites"] + sorted(data["daily"]["site_id"].dropna().unique().tolist())
site_choice = st.sidebar.selectbox(
    "Solar site", site_options, format_func=lambda value: site_label(value) if value != "All sites" else value
)
all_dates = pd.to_datetime(data["daily"]["local_date"], errors="coerce").dropna()
min_date = all_dates.min().date()
max_date = all_dates.max().date()
date_choice = st.sidebar.date_input(
    "Local reporting date range",
    value=(min_date, max_date),
    min_value=min_date,
    max_value=max_date,
    help="Dates follow the publisher's Europe/Bucharest local calendar, including 23- and 25-hour DST days.",
)
if isinstance(date_choice, (tuple, list)):
    if len(date_choice) == 2:
        start_date, end_date = date_choice
    elif len(date_choice) == 1:
        start_date = end_date = date_choice[0]
    else:
        start_date, end_date = min_date, max_date
else:
    start_date = end_date = date_choice

if start_date > end_date:
    start_date, end_date = end_date, start_date

if st.sidebar.button("Refresh dashboard data", use_container_width=True):
    load_gold_data.clear()
    st.rerun()

st.sidebar.divider()
st.sidebar.caption("Data source: local Gold Delta tables")
st.sidebar.caption(f"Reporting window: {start_date} to {end_date}")
st.sidebar.caption("All reporting dates use Europe/Bucharest local time.")

# Apply the same site/date scope to each Gold product.
daily = filtered_frame(data["daily"], site_choice, start_date, end_date)
monthly = filtered_frame(data["monthly"], site_choice, start_date, end_date, "month_start_local")
hourly = filtered_frame(data["hourly"], site_choice, start_date, end_date)
recon = filtered_frame(data["reconciliation"], site_choice, start_date, end_date, "month_start_local")
events = filtered_frame(data["events"], site_choice, start_date, end_date)

daily = site_labels(daily)
monthly = site_labels(monthly)
hourly = site_labels(hourly)
recon = site_labels(recon)
events = site_labels(events)

if daily.empty:
    st.warning("No daily KPI rows match the selected site and date range.")
    st.stop()

# Overview KPI calculations. These energy fields are explicitly estimates.
publisher_energy = daily["publisher_hourly_energy_estimate_excluding_conflicts_kwh"].sum(min_count=1)
raw_energy = daily["raw_complete_hour_energy_estimate_kwh"].sum(min_count=1)
observed_publisher_hours = daily["publisher_power_observed_hours"].sum()
total_publisher_hours = daily["publisher_hour_count"].sum()
publisher_coverage = (
    observed_publisher_hours / total_publisher_hours * 100
    if total_publisher_hours and not pd.isna(total_publisher_hours) else None
)
conflicts = int(daily["publisher_zero_conflict_hours"].sum())
quality_event_count = len(events)

k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Publisher energy estimate", f"{money(publisher_energy)} kWh", help="Hourly publisher mean power integrated over one-hour intervals, excluding flagged zero-vs-generation conflicts.")
k2.metric("Raw complete-hour estimate", f"{money(raw_energy)} kWh", help="Five-minute mean power integrated only for complete 12-reading hours.")
k3.metric("Publisher power coverage", f"{money(publisher_coverage, 1)}%")
k4.metric("Source conflict hours", f"{conflicts:,}")
k5.metric("Quality events", f"{quality_event_count:,}")

st.caption(
    f"Showing {len(daily):,} site-days, {len(hourly):,} hourly records and "
    f"{len(events):,} quality events for the selected scope. Energy values marked as estimates are not revenue or meter-settlement figures."
)

tab_overview, tab_generation, tab_sites, tab_quality = st.tabs(
    ["Overview", "Generation & Weather", "Site Comparison", "Data Quality"]
)

with tab_overview:
    left, right = st.columns([1.65, 1])
    with left:
        st.subheader("Daily generation trend")
        trend_columns = [
            "publisher_hourly_energy_estimate_excluding_conflicts_kwh",
            "raw_complete_hour_energy_estimate_kwh",
        ]
        trend = daily.melt(
            id_vars=["local_date", "site", "site_id"],
            value_vars=[column for column in trend_columns if column in daily.columns],
            var_name="source_metric",
            value_name="energy_kwh",
        ).dropna(subset=["energy_kwh"])
        trend["source_metric"] = trend["source_metric"].map(
            {
                "publisher_hourly_energy_estimate_excluding_conflicts_kwh": "Publisher estimate (conflicts excluded)",
                "raw_complete_hour_energy_estimate_kwh": "Raw complete-hour estimate",
            }
        )
        if trend.empty:
            show_empty("No energy estimates are available in this date range.")
        else:
            fig = px.line(
                trend.sort_values("local_date"),
                x="local_date", y="energy_kwh", color="site", line_dash="source_metric",
                markers=False, labels={"local_date": "Local date", "energy_kwh": "Energy estimate (kWh)", "site": "Site", "source_metric": "Metric"},
            )
            plotly_chart(fig, height=390)
    with right:
        st.subheader("Coverage snapshot")
        coverage = pd.DataFrame(
            {
                "Measure": ["Publisher power", "Complete raw hours", "GHI observations"],
                "Observed": [
                    int(daily["publisher_power_observed_hours"].sum()),
                    int(daily["raw_complete_hour_count"].sum()),
                    int(daily["ghi_observed_hours"].sum()),
                ],
                "Available": [
                    int(daily["publisher_hour_count"].sum()),
                    int(daily["raw_telemetry_hour_count"].sum()),
                    int(daily["publisher_hour_count"].sum()),
                ],
            }
        )
        coverage["Coverage %"] = (coverage["Observed"] / coverage["Available"].where(coverage["Available"] > 0) * 100).round(1)
        st.dataframe(coverage, hide_index=True, use_container_width=True)
        st.subheader("Monthly summary")
        if monthly.empty:
            show_empty("No monthly KPI rows match this selection.")
        else:
            display = monthly[[
                "site", "month_start_local", "publisher_hourly_energy_estimate_excluding_conflicts_kwh",
                "mean_publisher_capacity_factor", "publisher_power_coverage_pct",
            ]].copy()
            display = display.rename(columns={
                "site": "Site", "month_start_local": "Month",
                "publisher_hourly_energy_estimate_excluding_conflicts_kwh": "Energy estimate (kWh)",
                "mean_publisher_capacity_factor": "Mean capacity factor",
                "publisher_power_coverage_pct": "Power coverage (%)",
            })
            display["Mean capacity factor"] = (display["Mean capacity factor"] * 100).round(1)
            st.dataframe(display, hide_index=True, use_container_width=True)

    st.subheader("Daily KPI details")
    daily_columns = [
        "site", "local_date", "publisher_hourly_energy_estimate_excluding_conflicts_kwh",
        "raw_complete_hour_energy_estimate_kwh", "peak_publisher_active_power_kw",
        "daily_ghi_integral_estimate_kwh_m2", "publisher_power_coverage_pct",
        "raw_complete_hour_coverage_pct", "publisher_zero_conflict_hours",
        "publisher_daylight_operational_gap_hours",
    ]
    daily_display_columns = [column for column in daily_columns if column in daily.columns]
    daily_view = daily.loc[:, daily_display_columns].copy()
    daily_sort_columns = [column for column in ("local_date", "site") if column in daily_view.columns]
    if daily_sort_columns:
        daily_view = daily_view.sort_values(daily_sort_columns)
    st.dataframe(daily_view, hide_index=True, use_container_width=True)
    export_button(daily_view, "gridpulse_daily_kpis.csv", "Download filtered daily KPIs")

with tab_generation:
    st.subheader("Monthly energy estimates")
    if monthly.empty:
        show_empty("No monthly KPI rows match this selection.")
    else:
        monthly_plot = monthly.copy()
        monthly_plot["month"] = pd.to_datetime(monthly_plot["month_start_local"]).dt.strftime("%b %Y")
        fig = px.bar(
            monthly_plot,
            x="month", y="publisher_hourly_energy_estimate_excluding_conflicts_kwh", color="site",
            barmode="group", labels={"month": "Local month", "publisher_hourly_energy_estimate_excluding_conflicts_kwh": "Energy estimate excluding conflicts (kWh)", "site": "Site"},
        )
        plotly_chart(fig, height=370)

    left, right = st.columns(2)
    with left:
        st.subheader("Irradiance and daily generation")
        scatter = daily.dropna(subset=["daily_ghi_integral_estimate_kwh_m2", "publisher_hourly_energy_estimate_excluding_conflicts_kwh"])
        if scatter.empty:
            show_empty("Not enough matched irradiance and generation values for this range.")
        else:
            fig = px.scatter(
                site_labels(scatter), x="daily_ghi_integral_estimate_kwh_m2",
                y="publisher_hourly_energy_estimate_excluding_conflicts_kwh", color="site",
                hover_data=["local_date", "publisher_power_coverage_pct"],
                labels={"daily_ghi_integral_estimate_kwh_m2": "Daily GHI integral estimate (kWh/m²)", "publisher_hourly_energy_estimate_excluding_conflicts_kwh": "Publisher energy estimate (kWh)"},
            )
            plotly_chart(fig, height=350)
    with right:
        st.subheader("Average power by local hour")
        if not hourly.empty and "publisher_datetime_local" in hourly.columns:
            profile = hourly.copy()
            profile["local_hour"] = pd.to_numeric(profile["publisher_datetime_local"].astype(str).str.slice(11, 13), errors="coerce")
            profile = profile.dropna(subset=["local_hour", "publisher_hourly_active_power_kw"])
            if profile.empty:
                show_empty("No publisher power readings are available for the hourly profile.")
            else:
                profile = profile.groupby(["site", "local_hour"], as_index=False)["publisher_hourly_active_power_kw"].mean()
                fig = px.line(
                    profile, x="local_hour", y="publisher_hourly_active_power_kw", color="site", markers=True,
                    labels={"local_hour": "Local clock hour", "publisher_hourly_active_power_kw": "Mean active power (kW)"},
                )
                fig.update_xaxes(dtick=1)
                plotly_chart(fig, height=350)
        else:
            show_empty("Hourly local-time values are unavailable.")

    st.info("The irradiance chart is an exploratory relationship, not a weather-normalized expected-generation model or a causal claim.")

with tab_sites:
    st.subheader("Compare sites")
    if monthly.empty:
        show_empty("No monthly site comparisons are available for this date range.")
    else:
        comparison = monthly.copy()
        comparison["month"] = pd.to_datetime(comparison["month_start_local"]).dt.strftime("%b %Y")
        left, right = st.columns(2)
        with left:
            fig = px.bar(
                comparison, x="month", y="publisher_hourly_energy_estimate_excluding_conflicts_kwh",
                color="site", barmode="group",
                labels={"month": "Local month", "publisher_hourly_energy_estimate_excluding_conflicts_kwh": "Energy estimate (kWh)"},
            )
            fig.update_layout(title="Monthly energy estimate")
            plotly_chart(fig, height=370)
        with right:
            comparison["capacity_factor_pct"] = comparison["mean_publisher_capacity_factor"] * 100
            fig = px.line(
                comparison, x="month", y="capacity_factor_pct", color="site", markers=True,
                labels={"month": "Local month", "capacity_factor_pct": "Mean publisher capacity factor (%)"},
            )
            fig.update_layout(title="Mean publisher capacity factor")
            plotly_chart(fig, height=370)

        st.subheader("Site KPI comparison")
        cols = [
            "site", "month_start_local", "reporting_days",
            "publisher_hourly_energy_estimate_excluding_conflicts_kwh",
            "raw_complete_hour_energy_estimate_kwh", "mean_publisher_capacity_factor",
            "publisher_power_coverage_pct", "raw_complete_hour_coverage_pct",
        ]
        # Monthly raw complete energy is available in the Gold monthly table.
        view = comparison[[column for column in cols if column in comparison.columns]].copy()
        if "mean_publisher_capacity_factor" in view.columns:
            view["mean_publisher_capacity_factor"] = view["mean_publisher_capacity_factor"] * 100
        st.dataframe(view, hide_index=True, use_container_width=True)

    st.caption("Capacity factor is the source publisher's observed field. The nominal inverter rating is 50 kW; Gold power ratios are available in the hourly table and are not clipped.")

with tab_quality:
    st.subheader("Data-quality event summary")
    if events.empty:
        show_empty("No data-quality events match the selected site and date range.")
    else:
        severity_order = ["high", "warning", "info"]
        severity_counts = events["severity"].value_counts().reindex(severity_order, fill_value=0).reset_index()
        severity_counts.columns = ["severity", "events"]
        event_counts = events.groupby(["event_type", "severity"], as_index=False).size()

        c1, c2 = st.columns([1, 1.5])
        with c1:
            fig = px.pie(severity_counts, names="severity", values="events", hole=0.58, title="Events by severity")
            plotly_chart(fig, height=330)
        with c2:
            fig = px.bar(
                event_counts, x="size", y="event_type", color="severity", orientation="h",
                labels={"size": "Event count", "event_type": "Event type"}, title="Event categories",
            )
            plotly_chart(fig, height=330)

        st.subheader("Event records")
        severity_filter = st.multiselect(
            "Show severities", options=severity_order, default=severity_order
        )
        event_view = events[events["severity"].isin(severity_filter)].copy()
        event_columns = [
            "site", "local_date", "local_datetime", "severity", "event_type", "description",
            "publisher_hourly_active_power_kw", "five_minute_mean_active_power_kw",
            "active_power_mean_abs_delta_kw", "publisher_operational_null_count",
        ]
        event_view = event_view[[column for column in event_columns if column in event_view.columns]]
        event_view = event_view.sort_values(["local_date", "severity"], ascending=[False, True])
        st.dataframe(event_view, hide_index=True, use_container_width=True, height=420)
        export_button(event_view, "gridpulse_data_quality_events.csv", "Download filtered quality events")

    st.subheader("Monthly source reconciliation")
    if recon.empty:
        show_empty("No monthly reconciliation rows match this selection.")
    else:
        recon_columns = [
            "site", "month_start_local", "eligible_comparison_hours",
            "mean_abs_error_kw_eligible_only", "p95_abs_error_kw_eligible_only",
            "rmse_kw_eligible_only", "max_abs_error_kw_eligible_only",
            "publisher_zero_conflict_hours", "publisher_daylight_operational_gap_hours",
            "complete_raw_hours_missing_publisher_power", "partial_raw_hours",
        ]
        recon_view = recon[[column for column in recon_columns if column in recon.columns]].sort_values(["month_start_local", "site"])
        st.dataframe(recon_view, hide_index=True, use_container_width=True)
        export_button(recon_view, "gridpulse_monthly_reconciliation.csv", "Download reconciliation report")

st.divider()
st.caption(
    "GridPulse uses two Romanian solar PV sites. Energy values derived from hourly mean power are estimates. "
    "Quality events describe source and coverage conditions, not confirmed equipment faults. "
    "Dataset: UPB Two-Site Solar PV Inverter & Weather Dataset (CC BY 4.0)."
)
