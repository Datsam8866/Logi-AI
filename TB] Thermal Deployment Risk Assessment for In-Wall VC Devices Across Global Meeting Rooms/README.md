# Thermal Deployment Risk Assessment for In-Wall VC Devices Across Global Meeting Rooms

This project assesses thermal deployment risk for in-wall videoconferencing (VC) devices across global meeting rooms.

## Current Status

- The local English dashboard uses HTML, CSS, and JavaScript, served on loopback by Python with the existing DuckDB analysis. It uses the reference's Logitech palette, Poppins typography, KPI cards, and progressive disclosure. It supports a clickable map, site and room drilldowns, and engineering questions for incidence, duration, recurrence, coverage, and regional evidence. See **Launch the dashboard** below.
- The company Apps Script web app **Meeting Room Thermal Deployment Risk** runs as v2 under the Logitech Workspace domain. Version 2 enables the Drive API in the Apps Script project and resolves the HTTP 403 seen when reading the company snapshot. Verified the published global summary, threshold and window controls, room trend, and individual temperature readings in the company browser. The local release checks compared the company provider with DuckDB for four filter combinations, six engineering questions, room readings, event duration, and peer coverage.

- A local DuckDB index supports city and room search, temperature ranking, coverage checks, and daily profiles.
- DuckDB queries `temperature_export_with_tz.parquet` directly. The database, raw exports, and locally generated charts are excluded by Git ignore rules when stored in the paths below.
- Use the address, latitude, and longitude from `temperature_export_with_tz.parquet` for location indexing, grouping, and reporting. When these fields differ between exports, the version with `tz_name` takes precedence.
- The data provider confirmed on 2026-12-03 that timestamps are UTC in both exports. For time-based queries, DuckDB converts each observation from UTC using its own IANA `tz_name` before filtering local hours or dates.
- The user confirmed on 2026-12-04 that device temperature readings are in degrees Celsius (°C). The export does not encode the unit in its metadata.
- Recomputed the daytime threshold screening, peak-event continuity, hourly and half-hourly peak-day profiles, country charts, city offset reference, and monthly paired day/night comparison. See the UTC rerun in the local handoff.
- Verified the global daytime exceedance rate by observed room-day and completed local follow-ups for synchronized spikes, peak-day peer comparisons, and recurring high-temperature exposure.
- Completed the private English risk report and verified its duration, same-city comparison, and observation coverage charts.
- Verified global and country room counts against the raw export and summarized daytime device temperatures using equally weighted room averages. Detailed results remain in the private handoff.
- Computed daytime and all-hours exceedance rates by country, deduplicating rooms and room-days within each country. The private country and location tables, room-day durations above 35 °C, and peak cross-check are in `.thermal-local/site-heat/`.
- The private English-language briefing figures in `.thermal-local/site-heat/` cover incidence, duration, the Utrecht peak, and all 30 countries' counts and rates. Regenerate them with `plot-country-story.py` in that folder.
- The English daytime threshold timeline and daily counts are `daytime-threshold-timeline.png` and `daytime-threshold-timeline.csv` in `.thermal-local/site-heat/`. The figure shows both the affected-room share and the observed room-day share. Regenerate it with `plot-daytime-threshold-timeline.py`.
- Verified the private site coverage, room-level hot-day counts, and duration breakdowns in `.thermal-local/site-heat/`. Coverage uses first and last local telemetry dates per site and room, with separate counts for days with no telemetry and days with readings only outside daytime.
- Reviewed the response for overlap across exceedance rates, event durations, coverage, and recurrence. The private handoff records the surrounding-day and same-city peak comparisons.

## Next Action

- Walk the project stakeholders through the internal dashboard using company accounts.
- Request Facilities assistance with collecting additional regional data.
- Check whether daytime coverage affects room rankings and local-season comparisons. Validate room activation dates against deployment records where available.

## Open Issues

- Some indexed address/coordinate combinations have multiple IANA time zone labels. Time-based analyses apply the label on each reading. The search command shows the coordinate-derived reference zone for each indexed location.
- Daytime coverage varies by room and date. The current screening considers a room-day observed if it has at least one reading from 08:00 to before 20:00 local time.
- The field export records device temperature. Qualification uses room ambient temperature. Independent ambient verification is pending for selected high readings.
- A separate office-only input is pending. The current results cover the combined export.
- AI Memory is not configured. An approved namespace must be provisioned.

## Last Updated

- 2026-12-07 (Asia/Taipei, UTC+08:00)

## Local queries

### Launch the dashboard

From this directory, set up the Python environment and build the DuckDB index using the commands in the next section. If the environment already exists, install the updated requirements once. Start the local server with:

```powershell
$python = Join-Path $env:LOCALAPPDATA 'ThermalDeploymentRisk/venv/Scripts/python.exe'
& $python -m pip install -r requirements.txt
& $python -m dashboard.serve
```

Open [the local dashboard](http://127.0.0.1:8503). Select a country on the map, then a site and room. The summary defaults to local daytime and a device temperature strictly above 35 °C. Switch to 30 °C or all hours to recalculate the selected view. Expand **Engineering Questions** for breakdowns and denominators. Use the header button to switch between light and dark. The first visit builds in-memory aggregates from the indexed export. Subsequent selections reuse the snapshot. The basemap and font are bundled for offline use.

`dashboard/web/Index.html` is the shared front end. Local preview uses JSON over loopback. The company version serves the same page through Apps Script HTML Service and calls `getDashboardData` through `google.script.run`. The company Drive snapshot is readable by its owner. The web app reads requested ranges as the deployer and limits web access to the Logitech domain. The snapshot contains displayed room and device aliases.

Build the company release with `python -m dashboard.build_company` from the local project directory. Use `--source-only` when the snapshot is unchanged. The output, company project binding, and verified deployment URL are in the Git-ignored `.thermal-local/company-apps-script/` folder. `dashboard/company/upload.mjs` uploads the built snapshot with the authenticated company clasp account, verifies its checksum and access, and generates the private configuration for Apps Script.

The source covers Logitech and external sites. Room ambient temperature, HVAC failures and confirmed activation dates require separate evidence. Run the dashboard only on an authorized device or internal service. The local command listens on loopback.

### Build the index and run queries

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

- The private English and Traditional Chinese reports are `thermal-deployment-risk-report.md` and `thermal-deployment-risk-report-zh-TW.md` in `.thermal-local/room-temperature-risk/`. Both link the same figures and 15-minute summaries.

- Current results are in `.thermal-local/over30-daytime-utc/`. `daytime-timeline.xlsx` contains the threshold screening, peak-event continuity, hourly and half-hourly peak-day profiles, and monthly day/night pairs.
- `country-charts.pdf`, `country-charts-png.zip`, and `overview.png` contain the peak-day charts. `day-night-peaks-2026.png` shows the paired comparison, and `city-time-differences-2026.xlsx` lists UTC offsets and transition boundaries for the exported site/zone combinations.
- `top10-countries-daytime-peak-profiles.png` compares the peak-day half-hour profiles for the ten highest-ranked countries, with one room per country and peaks strictly greater than 30.
- `daytime-room-peaks-over-30.csv` lists the warmest daytime reading per qualifying room, with its UTC and local timestamp.
- `.thermal-local/session-handoff-2026-12-04.md` records the verified room-day counts, coverage gaps, and filenames for the new timelines and daily summary.
- `.thermal-local/session-handoff-2026-12-07.md` records the response review, analysis outputs, and Facilities follow-up.
- Peak-event spans join consecutive observed readings greater than 30 when no gap exceeds 15 minutes. The monthly comparison pairs each local daytime window with the following overnight window on the same device and time zone. Each segment must contain at least eight distinct observed hours.
- The earlier UTC+08:00 workbooks and charts are retained locally as historical outputs.
