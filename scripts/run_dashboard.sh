#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  echo "GridPulse virtual environment not found at $ROOT/.venv" >&2
  exit 1
fi

source "$ROOT/.venv/bin/activate"

if ! command -v java >/dev/null 2>&1; then
  echo "Java is required for local Spark + Delta reads." >&2
  exit 1
fi

export JAVA_HOME="$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")"
export PATH="$JAVA_HOME/bin:$PATH"
export SPARK_LOCAL_IP="${SPARK_LOCAL_IP:-127.0.0.1}"
export PYSPARK_PYTHON="$ROOT/.venv/bin/python"

exec streamlit run "$ROOT/app.py" "$@"
