# GridPulse — Renewable Energy Intelligence & Data Engineering Platform

GridPulse is an end-to-end solar photovoltaic (PV) data engineering and analytics project. It ingests inverter telemetry and weather-enriched data from two real solar installations in Romania, processes the data through a **Bronze → Silver → Gold** lakehouse pipeline using Apache Spark and Delta Lake, and exposes the resulting metrics through an interactive Streamlit dashboard.

The project focuses on reliable data engineering as well as useful energy analytics: timestamp normalization, daylight-saving-time handling, data quality classification, source reconciliation, and site-level performance reporting.

> **Project status:** Local end-to-end pipeline and Streamlit dashboard implemented. Cloud deployment is not yet part of the current implementation.

---

## What GridPulse does

- Ingests monthly five-minute inverter telemetry and hourly weather-enriched publisher data.
- Preserves source metadata, file hashes, ingestion manifests and timestamp-resolution information.
- Normalizes Europe/Bucharest local timestamps to UTC, including daylight-saving-time cases.
- Builds quality-controlled Silver datasets while preserving missing values and source disagreements.
- Produces hourly, daily and monthly energy and performance metrics in Gold Delta tables.
- Reconciles publisher hourly power against aggregates of five-minute inverter readings.
- Flags incomplete telemetry and source conflicts instead of silently treating them as equipment failures.
- Presents the Gold data in a local Streamlit dashboard with interactive views and filters.

## Dashboard

The Streamlit application reads the local Gold Delta tables and provides four analytical areas:

| Dashboard area | What it covers |
|---|---|
| **Overview** | Key generation and coverage indicators, daily trends and summary metrics |
| **Generation & Weather** | Generation patterns alongside irradiance and weather context |
| **Site Comparison** | Side-by-side comparison of Site A and Site B using available energy and performance measures |
| **Data Quality** | Missing operational fields, source conflicts, coverage and reconciliation indicators |

The dashboard supports site/date filtering and CSV export of displayed data.

### Run the dashboard

After completing the environment setup and building the Gold layer:

```bash
./scripts/run_dashboard.sh
```

Open the local Streamlit URL printed in the terminal (normally `http://localhost:8501`).

---

## Architecture

```mermaid
flowchart TD
    A[Source dataset repository\nMonthly inverter Excel exports] --> B[Bronze ingestion\nPySpark + Delta Lake]
    C[Hourly weather-enriched CSVs] --> B
    B --> B1[(bronze_inverter_telemetry_5m)]
    B --> B2[(bronze_site_hourly_weather)]
    B --> B3[(bronze_ingestion_manifest)]

    B1 --> S[Silver transformations\nStandardization · UTC timestamps · quality flags]
    B2 --> S
    S --> S1[(silver_inverter_telemetry_5m)]
    S --> S2[(silver_site_hourly_conditions)]
    S --> S3[(silver_site_hourly_performance)]

    S1 --> G[Gold analytics\nHourly · daily · monthly · reconciliation]
    S2 --> G
    S3 --> G
    G --> G1[(gold_site_hourly_metrics)]
    G --> G2[(gold_site_daily_kpis)]
    G --> G3[(gold_site_monthly_kpis)]
    G --> G4[(gold_site_monthly_reconciliation)]
    G --> G5[(gold_site_data_quality_events)]

    G1 --> D[Streamlit dashboard]
    G2 --> D
    G3 --> D
    G4 --> D
    G5 --> D
```

### Medallion layers

#### Bronze — source ingestion

Bronze stores the ingested source records with source-file metadata and ingestion lineage.

| Delta table | Contents |
|---|---|
| `bronze_inverter_telemetry_5m` | Five-minute inverter measurements from the monthly Excel exports |
| `bronze_site_hourly_weather` | Hourly publisher data, including power and weather context |
| `bronze_ingestion_manifest` | Processed-file metadata and hashes used for incremental/idempotent ingestion |

#### Silver — standardized and quality-controlled data

Silver standardizes timestamps, preserves nullable measurements, aggregates five-minute readings into UTC hours, and aligns the result with publisher hourly data.

| Delta table | Contents |
|---|---|
| `silver_inverter_telemetry_5m` | Standardized five-minute inverter telemetry and quality fields |
| `silver_site_hourly_conditions` | Hourly weather and publisher conditions |
| `silver_site_hourly_performance` | Hourly full-outer alignment of publisher hours and five-minute telemetry coverage |

#### Gold — analytics-ready tables

| Delta table | Contents |
|---|---|
| `gold_site_hourly_metrics` | Hourly site-level metrics and source-alignment context |
| `gold_site_daily_kpis` | Daily generation and performance indicators |
| `gold_site_monthly_kpis` | Monthly energy, capacity-factor, irradiance and coverage summaries |
| `gold_site_monthly_reconciliation` | Monthly comparison metrics calculated from eligible source-aligned hours |
| `gold_site_data_quality_events` | Structured data-quality events with event type and severity |

---

## Dataset

GridPulse uses the **Two-Site Solar PV Inverter & Weather Dataset (Romania)** published by the University Politehnica of Bucharest research group.

- **Source repository:** <https://github.com/upb-nlp/PV-Generation-Dataset>
- **Dataset license:** CC BY 4.0 (attribution required)
- **Installations:** Two anonymized, grid-connected solar PV sites in southwestern Romania
- **Nominal installation rating:** 50 kW per site
- **Raw inverter sampling:** Five-minute records
- **Weather-enriched publisher data:** Hourly CSV files
- **Dataset coverage:** Site A: 2025-01 to 2026-06; Site B: 2025-05 to 2026-05

The collected source files used by the current pipeline comprise **31 monthly Excel exports** and **two hourly CSV files**. The raw Excel exports contain **150,824 five-minute records**; the hourly CSVs contain **22,535 records** in total.

### Source attribution

Linca, N.-R., Rebedea, T.-E., Ruseti, S., and Dascalu, M. (2026). *Two-Site Solar PV Inverter & Weather Dataset (Romania).* <https://github.com/upb-nlp/PV-Generation-Dataset>

The source repository identifies its hourly weather fields as Open-Meteo historical reanalysis estimates. They should not be described as direct on-site weather-sensor measurements. Published site coordinates are rounded for anonymization; GridPulse does not infer or publish more precise coordinates.

---

## Engineering decisions and data-quality handling

A few implementation details are important when interpreting the results:

1. **Timezone correctness:** Excel timestamps are interpreted as Europe/Bucharest local wall-clock time and normalized to UTC. The ingestion retains the original timestamp, suffix and resolution metadata. Spark's session timezone is set explicitly to UTC.
2. **Daylight-saving time:** Ambiguous and nonexistent local timestamps require explicit handling. DST-related missing or repeated hours are not silently converted into zero generation.
3. **Missing versus zero:** NULL measurements remain missing. Legitimate zero-power readings, including nighttime readings, are retained.
4. **Power versus energy:** kW is power. Where hourly energy is estimated from hourly mean power, the result is labelled as an estimate in kWh; it is not presented as a measured energy counter.
5. **Daily energy counters:** Cumulative or daily counter fields are treated according to their semantics and are not blindly summed across hourly rows.
6. **Source reconciliation:** Publisher power and the mean of complete five-minute telemetry hours are both retained. Comparison KPIs use eligible hours and exclude identified source conflicts.
7. **Conflict interpretation:** A publisher zero-power value that conflicts with complete raw telemetry is a data-quality event, not proof of inverter failure. Missing publisher operational fields are also surfaced separately.
8. **Synthetic data separation:** Generated asset or maintenance examples are synthetic and are not represented as observed source measurements.

### Verified data-quality observations

The completed Gold run produced **3,118 data-quality event rows**:

| Event type | Count | Severity |
|---|---:|---|
| Complete raw hour missing publisher power | 207 | Warning |
| Partial raw-hour coverage | 2,696 | Info |
| Publisher daylight operational fields missing | 196 | Warning |
| Publisher zero versus raw generation conflict | 19 | High |

These counts describe records flagged by the implemented rules; they are not counts of confirmed equipment faults.

### Verified eligible-hour reconciliation

The Gold validation reported the following comparison populations and mean absolute errors for eligible complete hours:

| Site | Eligible comparison hours | Mean absolute error |
|---|---:|---:|
| Site A | 6,571 | approximately 0.000024 kW |
| Site B | 4,809 | approximately 0.000407 kW |

The metrics are intentionally calculated only over eligible comparisons. The project keeps excluded or conflicting records visible through the quality-event and reconciliation tables.

---

## Technology stack

| Area | Technology |
|---|---|
| Language | Python 3.11 |
| Distributed processing | Apache Spark / PySpark 4.1.1 |
| Lakehouse storage | Delta Lake 4.3.1 |
| Tabular processing | pandas, NumPy |
| Excel ingestion | openpyxl |
| Dashboard | Streamlit, Plotly |
| Runtime | Java 17 for local Spark |
| Testing | pytest and PySpark-based contract tests |

The dependency pins used for local Spark development are in `requirements-spark.txt`. Separate dependency files are provided for data preparation and the dashboard.

---

## Getting started

### 1. Prerequisites

- Linux, macOS or Windows with a compatible Python environment (the supplied data download scripts include Linux/macOS shell and Windows PowerShell versions).
- Python 3.11 recommended.
- Java 17 for local Spark execution.
- Git.
- Sufficient disk space for the source dataset and local Delta tables.

### 2. Clone the repository

```bash
git clone https://github.com/Bharath-190/GridPulse.git
cd GridPulse
```

### 3. Create and activate a virtual environment

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
```

On Windows, activate the environment with:

```powershell
.venv\Scripts\Activate.ps1
```

### 4. Install dependencies

```bash
python -m pip install -r requirements-data.txt
python -m pip install -r requirements-spark.txt
python -m pip install -r requirements-dashboard.txt
python -m pip install pytest
```

### 5. Download the source dataset

From the repository root on Linux/macOS:

```bash
bash scripts/download_primary_dataset.sh
```

On Windows PowerShell:

```powershell
.\scripts\download_primary_dataset.ps1
```

The download scripts retrieve the `site_a/` and `site_b/` source folders into `data/external/PV-Generation-Dataset/`. Source data is not bundled in this Git repository.

### 6. Validate the source data

```bash
python scripts/validate_primary_dataset.py \
  --dataset-dir data/external/PV-Generation-Dataset
```

### 7. Configure local Spark

On Linux, set the Java and Spark environment variables from the repository root:

```bash
export JAVA_HOME="$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")"
export PATH="$JAVA_HOME/bin:$PATH"
export SPARK_LOCAL_IP=127.0.0.1
export PYSPARK_PYTHON="$PWD/.venv/bin/python"
```

### 8. Run the medallion pipeline

Run each layer in order:

```bash
python scripts/bronze_ingest.py
python scripts/silver_transform.py
python scripts/gold_transform.py
```

The Bronze ingestion uses a manifest to identify unchanged source files. On a fresh checkout, download and validate the source data before running the pipeline. Do not manually edit the source files under `data/external/`.

### 9. Verify the outputs

Run the contract tests:

```bash
python -m pytest -q tests/test_bronze_contracts.py
python -m pytest -q tests/test_silver_contracts.py
python -m pytest -q tests/test_gold_contracts.py
```

The validated development run had **10 Bronze, 8 Silver and 5 Gold contract tests passing**.

Verify persisted Silver and Gold tables:

```bash
python scripts/verify_silver.py
python scripts/verify_gold.py
```

### 10. Launch the dashboard

```bash
./scripts/run_dashboard.sh
```

Then visit `http://localhost:8501` in your browser.

---

## Repository structure

```text
GridPulse/
├── app.py                         # Streamlit dashboard
├── config/
│   └── project.yaml               # Project configuration
├── docs/
│   ├── ARCHITECTURE.md
│   ├── BRONZE_DATA_CONTRACTS.md
│   ├── BRONZE_UTC_TIMESTAMP_FIX.md
│   ├── DASHBOARD_GUIDE.md
│   ├── DATA_DICTIONARY.md
│   ├── DATA_SOURCES.md
│   ├── GOLD_DATA_CONTRACTS.md
│   └── SILVER_DATA_CONTRACTS.md
├── requirements-data.txt
├── requirements-spark.txt
├── requirements-dashboard.txt
├── scripts/
│   ├── bronze_ingest.py
│   ├── silver_transform.py
│   ├── gold_transform.py
│   ├── verify_silver.py
│   ├── verify_gold.py
│   ├── validate_primary_dataset.py
│   ├── download_primary_dataset.sh
│   ├── download_primary_dataset.ps1
│   └── run_dashboard.sh
├── tests/
│   ├── test_bronze_contracts.py
│   ├── test_silver_contracts.py
│   └── test_gold_contracts.py
├── reports/                       # Audits and validation reports
└── data/                           # Local data; excluded from Git
    ├── external/
    ├── bronze/
    ├── silver/
    ├── gold/
    └── synthetic/
```

---

## Data, licensing and repository hygiene

- The original dataset is downloaded separately and is not committed to this repository.
- Local Bronze, Silver and Gold Delta tables are generated artifacts and are excluded from Git.
- Virtual environments, Python caches, logs, local backup files and secrets should remain untracked.
- The source dataset is licensed under CC BY 4.0; retain the attribution above when redistributing or presenting its measurements.
- The dataset's license does not automatically determine the license for the GridPulse source code. A separate code license should be added if the project is intended to be open source.

## Current scope and limitations

- The source contains two anonymized PV sites; it is not a representative large-scale fleet dataset.
- Weather context is based on historical reanalysis estimates in the publisher dataset, not direct site weather-station observations.
- The dashboard and Spark pipeline currently run locally. A cloud deployment, managed orchestration, production alerting and multi-customer hosting are future work, not current capabilities.
- Anomaly indicators and data-quality events identify patterns requiring investigation; they should not be interpreted as confirmed hardware faults without additional evidence.
- Forecasting and predictive maintenance are not claimed as implemented features in the current release.

## Future improvements

- Capture and add dashboard screenshots to the repository.
- Add automated CI for contract tests and lightweight code checks.
- Package the dashboard and data pipeline for reproducible deployment.
- Evaluate a public hosting architecture and remote storage for the Gold data.
- Extend analytics only where the available data supports defensible evaluation.

---

## Acknowledgements

Thanks to the authors of the Two-Site Solar PV Inverter & Weather Dataset (Romania) for making the source measurements and weather-enriched data available for research and engineering projects.
