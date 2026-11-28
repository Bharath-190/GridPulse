# GridPulse — Streamlit Community Cloud deployment

The local engineering pipeline continues to use PySpark and Delta Lake. The public dashboard uses small Parquet snapshots exported from the five validated Gold Delta tables, so Spark and Java are not needed by the hosted Streamlit app.

## Prepare a deployment snapshot locally

From the GridPulse repository root, with the project virtual environment active and the five Gold Delta tables already built:

```bash
python scripts/export_gold_for_dashboard.py
```

This writes one Parquet file per Gold table plus `dashboard_data/manifest.json`. The exporter checks the validated row counts before writing. It reads Delta with Spark and writes Parquet directly; it does not call `toPandas()`.

Expected snapshot files:

```text
dashboard_data/
├── gold_site_hourly_metrics.parquet
├── gold_site_daily_kpis.parquet
├── gold_site_monthly_kpis.parquet
├── gold_site_monthly_reconciliation.parquet
├── gold_site_data_quality_events.parquet
└── manifest.json
```

Review the export size before committing:

```bash
du -sh dashboard_data
cat dashboard_data/manifest.json
```

These snapshots are derived from the CC BY 4.0 source dataset. Keep the attribution in the project README. Do not put credentials or secrets in the snapshot directory.

## Switch the app to snapshot mode

Run:

```bash
python scripts/prepare_streamlit_cloud.py
python -m py_compile app.py
```

The patcher backs up the original dashboard as `app.py.pre_streamlit_cloud.bak`, removes Spark startup and changes the loader to `pandas.read_parquet`. All dashboard charts, filters, tables and CSV exports remain in place.

Local dashboard launch remains:

```bash
./scripts/run_dashboard.sh
```

The local machine still needs the Spark environment to create or refresh the snapshots, but the dashboard itself reads only the exported Parquet files.

## Deploy on Streamlit Community Cloud

1. Push `app.py`, `requirements.txt`, `scripts/export_gold_for_dashboard.py`, and the complete `dashboard_data/` directory to the public GitHub repository.
2. Open <https://share.streamlit.io/> and sign in with GitHub.
3. Create an app and choose repository `Bharath-190/GridPulse`, the branch containing the snapshot files (usually `main`), and `app.py` as the entrypoint.
4. In Advanced settings, select Python 3.11 to match the local development environment.
5. Deploy. The app should install only the lightweight dashboard dependencies from the root `requirements.txt`.

Community Cloud deploys apps from GitHub and uses `requirements.txt` for dependency installation. The hosted app does not run the Spark ingestion pipeline and does not need the source Excel/CSV files or local Delta directories.

## Updating the public dashboard

Whenever Gold tables are rebuilt locally:

```bash
python scripts/export_gold_for_dashboard.py
git add dashboard_data/
git commit -m "Refresh dashboard Gold snapshots"
git push
```

Community Cloud detects the GitHub update and rebuilds the app.
