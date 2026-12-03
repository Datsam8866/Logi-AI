# Thermal Deployment Risk Assessment for In-Wall VC Devices Across Global Meeting Rooms

This project assesses thermal deployment risk for in-wall videoconferencing (VC) devices across global meeting rooms.

## Current Status

- A local DuckDB index supports city and room search, temperature ranking, coverage checks, and daily profiles.
- DuckDB queries `temperature_export_with_tz.parquet` directly. The database, raw exports, and locally generated charts are excluded by Git ignore rules when stored in the paths below.
- Use the address, latitude, and longitude from `temperature_export_with_tz.parquet` for location indexing, grouping, and reporting. When these fields differ between exports, the version with `tz_name` takes precedence.
- The data provider confirmed on 2026-12-03 that timestamps are UTC in both exports. For time-based queries, DuckDB converts each observation from UTC using its own IANA `tz_name` before filtering local hours or dates.
- Recomputed the daytime threshold screening, peak-event continuity, hourly and half-hourly peak-day profiles, country charts, city offset reference, and monthly paired day/night comparison. See the UTC rerun in the local handoff.

## Next Action

- Verify the temperature unit, then compare sustained daytime exceedances by local season using documented room and date coverage requirements.

## Open Issues

- The export supplies no temperature unit. The screening threshold is a strict raw reading greater than 30.
- Some indexed address/coordinate combinations have multiple IANA time zone labels. Time-based analyses apply the label on each reading. The search command shows the coordinate-derived reference zone for each indexed location.
- AI Memory is not configured. An approved namespace must be provisioned.

## Last Updated

- 2026-12-03 (Asia/Taipei, UTC+08:00)

## Local queries

From this folder in PowerShell, create a private runtime and build the index:

```powershell
$runtime = Join-Path $env:LOCALAPPDATA 'ThermalDeploymentRisk/venv'
python -m venv $runtime
$python = Join-Path $runtime 'Scripts/python.exe'
& $python -m pip install -r requirements.txt
& $python thermal_query.py build
```

Place `temperature_export_with_tz.parquet` beside `thermal_query.py` and rerun `build` after the Parquet is replaced or updated. Time-based queries interpret timestamps as UTC by default. The default local window includes 08:00 and excludes 20:00. An end date is also exclusive.

```powershell
# Search for a city or an indexed alias, with an optional country filter.
& $python thermal_query.py search --city Lviv --country UA

# Rank cities by the mean of their observed readings. Use sample and room thresholds if needed.
& $python thermal_query.py rank --min-samples 100 --limit 10

# Compare total coverage with readings in the selected local window.
& $python thermal_query.py coverage --city 'Navi Mumbai' --country IN

# Inspect one date or omit --date to find the warmest room and its peak date in the window.
& $python thermal_query.py profile --city Lviv --country UA --plot .thermal-local/lviv.png
```

The commands return CSV, and `profile` can also save a PNG. For sensitivity checks, `--source-tz` accepts `local`, a fixed offset, or an IANA time zone. The selected source clock appears in terminal diagnostics and chart captions. Add verified city aliases to `ALIASES` and rebuild the index.

Keep exports and charts with sensitive data in `.thermal-local/`. If repeated aggregation warrants a cache, key it by source revision, assumed source time zone, and aggregation interval.

## Local handoff

- Current results are in `.thermal-local/over30-daytime-utc/`. `daytime-timeline.xlsx` contains the threshold screening, peak-event continuity, hourly and half-hourly peak-day profiles, and monthly day/night pairs. The source export has no temperature unit.
- `country-charts.pdf`, `country-charts-png.zip`, and `overview.png` contain the peak-day charts. `day-night-peaks-2026.png` shows the paired comparison, and `city-time-differences-2026.xlsx` lists UTC offsets and transition boundaries for the exported site/zone combinations.
- `top10-countries-daytime-peak-profiles.png` compares the peak-day half-hour profiles for the ten highest-ranked countries, with one room per country and peaks strictly greater than 30.
- `daytime-room-peaks-over-30.csv` lists the warmest daytime reading per qualifying room, with its UTC and local timestamp.
- Peak-event spans join consecutive observed readings greater than 30 when no gap exceeds 15 minutes. The monthly comparison pairs each local daytime window with the following overnight window on the same device and time zone. Each segment must contain at least eight distinct observed hours.
- The earlier UTC+08:00 workbooks and charts are retained locally as historical outputs.
