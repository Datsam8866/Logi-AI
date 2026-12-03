# Thermal Deployment Risk Assessment for In-Wall VC Devices Across Global Meeting Rooms

This project assesses thermal deployment risk for in-wall videoconferencing (VC) devices across global meeting rooms.

## Current Status

- A local DuckDB index supports city and room search, temperature ranking, coverage checks, and daily profiles.
- DuckDB queries the original `temperature_export.parquet` directly. The database, raw export, and locally generated charts are excluded by Git ignore rules when stored in the paths below.
- The working source time zone is fixed UTC+08:00. Queries convert each observation into the site's IANA time zone before filtering local hours or dates.
- Completed the daytime threshold screening, peak-event continuity check, city time-zone workbook, and country-specific peak-day profiles. The detailed handoff is in the project work note, and the analysis outputs remain in the ignored local folder.

## Next Action

- Verify the source timestamp and temperature unit against a source-system event, then compare sustained daytime exceedances by local season using documented room and date coverage requirements.

## Open Issues

- The export does not identify its source time zone or temperature unit. UTC+08:00 is the working assumption selected for this project.
- Site time zones are inferred from the supplied coordinates. Coverage reports expose readings without a resolvable local timestamp within the selected date scope.
- AI Memory is not configured. An approved namespace must be provisioned.

## Last Updated

- 2026-12-03 20:03 (Asia/Taipei, UTC+08:00)

## Local queries

From this folder in PowerShell, create a private runtime and build the index:

```powershell
$runtime = Join-Path $env:LOCALAPPDATA 'ThermalDeploymentRisk/venv'
python -m venv $runtime
$python = Join-Path $runtime 'Scripts/python.exe'
& $python -m pip install -r requirements.txt
& $python thermal_query.py build
```

Rerun `build` after the Parquet is replaced or updated. Time-based queries assume UTC+08:00 unless overridden. The default local window includes 08:00 and excludes 20:00. An end date is also exclusive.

```powershell
# Search for a city or an indexed alias, with an optional country filter.
& $python thermal_query.py search --city Lviv --country UA

# Rank cities by the mean of their observed readings. Use sample and room thresholds if needed.
& $python thermal_query.py rank --min-samples 100 --limit 10

# Compare total coverage with readings in the selected local window.
& $python thermal_query.py coverage --city 'Navi Mumbai' --country IN

# Inspect one date or omit --date to find the warmest room and its peak date in the window.
& $python thermal_query.py profile --city Lviv --country UA --date 2026-05-25 --plot .thermal-local/lviv.png
```

The commands return CSV, and `profile` can also save a PNG. Override the working basis with `--source-tz local`, `--source-tz UTC`, another fixed offset, or an IANA time zone such as `America/Los_Angeles`. Source assumptions appear in terminal diagnostics and chart captions. Add verified city aliases to `ALIASES` and rebuild the index. The local `.thermal-local/city-time-differences-2026.xlsx` workbook lists 2026 offsets and transition times on the original UTC+08:00 clock.

Keep exports and charts with sensitive data in `.thermal-local/`. If repeated aggregation warrants a cache, key it by source revision, assumed source time zone, and aggregation interval.

## Local handoff

- `.thermal-local/city-time-differences-2026.xlsx` lists city offsets and daylight-saving boundaries.
- `.thermal-local/over30-daytime/` contains the peak-day overview, country profiles, and the hourly and half-hourly timeline workbook. The `by-country/` folder and the PNG archive contain individual country charts.
