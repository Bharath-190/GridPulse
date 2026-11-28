#!/usr/bin/env python3
"""Switch GridPulse app.py from local Spark/Delta reads to Parquet snapshots.

Run from the repository root. The script keeps all dashboard visuals and
analytics while removing Spark as a dashboard runtime dependency.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"


def replace_once(text: str, pattern: str, replacement: str, label: str, flags=0) -> str:
    updated, count = re.subn(pattern, replacement, text, count=1, flags=flags)
    if count != 1:
        raise RuntimeError(f"Could not safely patch {label}: found {count} matches")
    return updated


def main() -> int:
    if not APP.is_file():
        raise FileNotFoundError(f"Dashboard app not found: {APP}")

    content = APP.read_text(encoding="utf-8")
    original = content

    # Remove the Spark bootstrap block and point the dashboard to committed snapshots.
    content = replace_once(
        content,
        r'SCRIPTS_DIR = PROJECT_ROOT / "scripts"\nGOLD_ROOT = PROJECT_ROOT / "data" / "gold" / "delta"\nsys\.path\.insert\(0, str\(SCRIPTS_DIR\)\)\n\ntry:\n    from silver_transform import make_spark\nexcept Exception as exc:  # pragma: no cover - surfaced in the UI\n    make_spark = None  # type: ignore\[assignment\]\n    SPARK_IMPORT_ERROR = exc\nelse:\n    SPARK_IMPORT_ERROR = None',
        'DASHBOARD_DATA_ROOT = PROJECT_ROOT / "dashboard_data"',
        "Spark bootstrap block",
    )
    content = content.replace("import sys\n", "", 1)
    content = content.replace(
        '"""GridPulse: local solar PV analytics dashboard backed by Gold Delta tables."""',
        '"""GridPulse: solar PV analytics dashboard backed by Gold Parquet snapshots."""',
        1,
    )

    loader = '''@st.cache_data(ttl=600, show_spinner="Loading Gold Parquet snapshots…")
def load_gold_data(snapshot_root: str) -> dict[str, pd.DataFrame]:
    root = Path(snapshot_root)
    loaded: dict[str, pd.DataFrame] = {}
    missing: list[str] = []

    for key, table_name in TABLES.items():
        snapshot_path = root / f"{table_name}.parquet"
        if not snapshot_path.is_file():
            missing.append(snapshot_path.name)
            continue
        loaded[key] = pd.read_parquet(snapshot_path)

    if missing:
        raise FileNotFoundError(
            "Missing Gold Parquet snapshots: " + ", ".join(missing)
            + ". Run: python scripts/export_gold_for_dashboard.py"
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


'''
    content = replace_once(
        content,
        r'@st\.cache_resource\(show_spinner=.*?\)\ndef get_spark\(\):.*?\n\ndef money',
        loader + "def money",
        "Spark loader functions",
        flags=re.DOTALL,
    )

    content = replace_once(
        content,
        r'if make_spark is None:.*?\n    st\.stop\(\)\n\n# Sidebar filters',
        '''try:
    data = load_gold_data(str(DASHBOARD_DATA_ROOT))
except Exception as exc:
    st.error("GridPulse could not load its Gold Parquet snapshots.")
    st.exception(exc)
    st.markdown(
        "Place the exported files under `dashboard_data/`. For local export, run "
        "`python scripts/export_gold_for_dashboard.py`."
    )
    st.stop()

# Sidebar filters''',
        "dashboard data loading block",
        flags=re.DOTALL,
    )

    content = content.replace(
        "st.sidebar.caption(\"Data source: local Gold Delta tables\")",
        "st.sidebar.caption(\"Data source: Gold Parquet snapshots\")",
        1,
    )

    if content == original:
        raise RuntimeError("No changes were made; app.py did not match the expected version")

    # Ensure critical deployment behavior is present before writing.
    if "toPandas(" in content or "make_spark" in content or "GOLD_ROOT" in content:
        raise RuntimeError("Spark/Delta runtime references remain in app.py; refusing to write")
    if "pd.read_parquet(snapshot_path)" not in content:
        raise RuntimeError("Parquet snapshot loader was not installed; refusing to write")

    backup = APP.with_suffix(".py.pre_streamlit_cloud.bak")
    if not backup.exists():
        backup.write_text(original, encoding="utf-8")
    APP.write_text(content, encoding="utf-8")
    print(f"Updated {APP}")
    print(f"Original app backed up to {backup}")
    print("The dashboard now reads dashboard_data/*.parquet and does not require Spark at runtime.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
