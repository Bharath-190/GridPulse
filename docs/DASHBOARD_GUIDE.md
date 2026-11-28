# GridPulse Dashboard

The dashboard is a local Streamlit application over the five Gold Delta tables.
It does not rebuild or modify Bronze, Silver, or Gold.

## Features

- Site and local-date filters.
- KPI cards for publisher energy estimates, complete raw-hour estimates,
  publisher power coverage, source conflicts, and quality-event count.
- Daily generation trends using publisher estimates with flagged conflict hours
  excluded, alongside complete five-minute-hour estimates.
- Monthly generation, exploratory irradiance relationships, and average local
  clock-hour power profile.
- Site-to-site comparisons using monthly energy estimates and publisher capacity
  factor.
- Quality-event counts, event details, and monthly source reconciliation.
- CSV exports for daily KPIs, selected quality events, and monthly reconciliation.

## Metric interpretation

- Publisher hourly energy estimate = publisher hourly mean active power (kW) x
  one hour. It is an estimate, not a meter settlement quantity.
- Raw complete-hour energy estimate uses only hours with twelve five-minute
  samples and twelve non-null power values. Partial hours are not scaled up.
- The main publisher energy KPI excludes flagged publisher-zero/raw-generation
  conflict hours. The original source values remain in Gold.
- Capacity factor is the publisher source field. It is shown as a percentage
  without implying that the ratio is weather-normalized.
- The irradiance chart is exploratory and is not a predictive or causal model.
- Quality events indicate source-data, coverage, or measurement concerns. They
  are not confirmed equipment faults or maintenance events.
- Dates use the Europe/Bucharest local calendar. UTC remains the event-time join
  key in the underlying Gold tables.

## Requirements

The existing GridPulse virtual environment should already contain the validated
PySpark and Delta Lake versions from `requirements-spark.txt`. Install only the
additional dashboard packages:

```bash
source .venv/bin/activate
python -m pip install -r requirements-dashboard.txt
```

## Run

From the repository root:

```bash
./scripts/run_dashboard.sh
```

Or:

```bash
source .venv/bin/activate
export JAVA_HOME="$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")"
export PATH="$JAVA_HOME/bin:$PATH"
export SPARK_LOCAL_IP=127.0.0.1
export PYSPARK_PYTHON="$PWD/.venv/bin/python"
streamlit run app.py
```

Streamlit prints a local URL, normally `http://localhost:8501`.

## Data prerequisites

The app expects these folders to exist:

```text
data/gold/delta/
  gold_site_hourly_metrics/
  gold_site_daily_kpis/
  gold_site_monthly_kpis/
  gold_site_monthly_reconciliation/
  gold_site_data_quality_events/
```

If a table is missing, build Gold first:

```bash
python scripts/gold_transform.py
```

Use the sidebar's **Refresh dashboard data** control after a Gold rebuild to
clear the cached Pandas snapshots. The cache otherwise expires after ten
minutes.

## Current deployment boundary

This version is intended for local demonstration and development on the machine
that holds the Gold Delta tables. It is not yet a public multi-user deployment:
its data source is a local filesystem path and it starts a local Spark session.
For hosted deployment, Gold should be published to shared object storage or a
managed Delta platform and the app's data-access layer should be switched to
that shared source. Do not upload raw or Delta folders into a public Git repo.
