# GridPulse Gold Data Contracts — Phase 1

## Purpose

Gold is the business-facing analytics layer built from the validated Silver
hourly performance table. Phase 1 provides auditable hourly metrics, local-day
and local-month KPIs, eligible-only cross-source reconciliation, and a
normalized data-quality event table.

All five Gold tables are deterministic full-refresh Delta materializations.
Gold does not alter Silver or Bronze.

## Source facts and metric semantics

The primary dataset documentation describes each hourly `active_power_kw` as
the average AC power over the interval `[datetime_utc, datetime_utc + 1 h)`.
It describes `daily_energy_kwh` as a cumulative daily counter that resets at
midnight, and `cumulative_energy_kwh` as lifetime yield. The hourly weather
radiation values are hourly averages. Both inverter systems have a nominal
50 kW AC rating. See the upstream dataset README:
https://github.com/upb-nlp/PV-Generation-Dataset

GridPulse uses the publisher's local timestamp string (including its UTC
offset) to derive local calendar dates and months. UTC remains the join and
hourly event-time basis. The offset-bearing timestamp is not reparsed into the
host's local timezone to assign business dates.

## Output tables

### `gold_site_hourly_metrics`

Grain: one row per `(site_id, event_hour_utc)` from
`silver_site_hourly_performance`.

Retains the Silver measurements and quality flags, then adds:

- `local_date`, `month_start_local`: local calendar dimensions derived from
'the first ten characters of `publisher_datetime_local`.
- `publisher_hourly_energy_estimate_kwh`: publisher hourly mean AC power
  multiplied by 1 hour. Units are kWh; it is an estimate derived from the
  hourly mean, not a separately measured interval-energy field.
- `publisher_hourly_energy_estimate_excluding_conflicts_kwh`: same estimate,
  but NULL for rows flagged as a publisher-zero/raw-generation conflict.
- `raw_complete_hour_energy_estimate_kwh`: five-minute mean AC power multiplied
  by 1 hour only when there are exactly 12 distinct timestamps and 12 non-NULL
  active-power samples in that hour.
- `publisher_power_ratio_50kw`, `raw_mean_power_ratio_50kw`: measured kW
  divided by the 50 kW nominal AC rating. These ratios are deliberately not
  clipped at 1.0 and are not a replacement for the source's clipped
  `weather_capacity_factor` field.

The publisher and raw source measurements are retained side-by-side. No value
is selected as ground truth when the sources conflict.

### `gold_site_daily_kpis`

Grain: one row per `(site_id, local_date)`.

Daily outputs include:

- publisher-hourly integrated energy estimate, and a second version excluding
  explicit zero-vs-generation conflict hours;
- raw five-minute-derived energy estimate from complete 12-reading hours;
- `publisher_daily_energy_counter_max_kwh`, the maximum observed non-NULL
  daily cumulative counter value for that local date, plus the number of
  observations supporting it;
- publisher power, raw telemetry, complete-hour, GHI, and data-quality counts;
- estimated daily GHI integral in kWh/m², calculated as the sum of hourly mean
  GHI values divided by 1000, plus GHI coverage;
- weather summaries, peak power, mean source capacity factor, and eligible-only
  power reconciliation errors.

A local calendar day can contain 23 or 25 hourly buckets during daylight-saving
transitions. Coverage percentages use the actual observed publisher-hour count
for that local date; they do not assume every day has 24 rows.

### `gold_site_monthly_kpis`

Grain: one row per `(site_id, month_start_local)`.

Monthly metrics roll up the daily estimates and counts. The monthly field
`sum_of_daily_publisher_energy_counter_maxima_kwh` is the sum of observed daily
counter maxima, not the sum of repeated hourly counter readings. Missing daily
counter observations remain visible through the observed-day count and
coverage percentage.

### `gold_site_monthly_reconciliation`

Grain: one row per `(site_id, month_start_local)`.

Mean absolute error, P95 absolute error, RMSE and maximum absolute error are
calculated only where
`active_power_comparison_eligible_flag = true`. Excluded publisher-zero/raw-
generation conflicts, daylight operational gaps, missing publisher power,
partial raw hours, no-raw hours, and publisher range-violation hours are
reported as separate counts.

### `gold_site_data_quality_events`

Grain: one row per `(site_id, event_hour_utc, event_type)`.

Events represent observed data-quality conditions only:

- publisher zero versus raw-generation conflict;
- publisher daylight operational fields missing;
- complete raw hour missing publisher active power;
- publisher measurement range violation;
- partial raw-hour coverage.

These are not confirmed inverter faults, outages, or maintenance events.
The dataset contains two sites and does not provide a ground-truth
maintenance/event log for this project phase.

## Formula and caveats

1. **Hourly energy estimate:** hourly mean power (kW) × 1 hour. The publisher
   hourly file documents that each power value is an average over the hour.
2. **Raw complete-hour energy estimate:** mean of 12 five-minute power readings
   (kW) × 1 hour. Partial hours are excluded from this estimate rather than
   scaled up.
3. **Daily counter:** the source describes `daily_energy_kwh` as cumulative
   since local midnight. Gold reports the maximum observed value per local day
   and the number of source observations; it does not sum the repeated hourly
   counter values.
4. **GHI integral estimate:** hourly mean GHI (W/m²) summed over observed
   hourly rows and divided by 1000, yielding an estimate in kWh/m². Weather is
   Open-Meteo reanalysis, not a site pyranometer measurement.
5. **Capacity normalization:** nominal inverter rating is 50 kW. Gold's power
   ratios are un-clipped. The source `capacity_factor` field is already clipped
   to [0, 1]; Gold retains it without rewriting.
6. **Reconciliation:** only explicitly eligible Silver rows contribute to
   agreement statistics. Conflict hours are excluded from those statistics but
   remain present in the hourly table and event table.
7. **Missing values:** NULL remains NULL. Zero remains a valid observation.
8. **No fault diagnosis:** this phase does not infer equipment failure from
   weather/power patterns or from data-quality conflicts.

## Refresh and paths

The transform performs a deterministic full refresh of each Gold table from
`silver_site_hourly_performance`.

Outputs are written under `data/gold/delta/`:

- `gold_site_hourly_metrics/`
- `gold_site_daily_kpis/`
- `gold_site_monthly_kpis/`
- `gold_site_monthly_reconciliation/`
- `gold_site_data_quality_events/`

Back up the Gold Delta directory before a production refresh if retaining an
older snapshot is required. Do not commit Delta data to Git.

## Dataset attribution

Linca, N.-R., Rebedea, T.-E., Ruseti, S., and Dascalu, M. (2026). *Two-Site
Solar PV Inverter & Weather Dataset (Romania).* GitHub repository,
CC BY 4.0: https://github.com/upb-nlp/PV-Generation-Dataset
