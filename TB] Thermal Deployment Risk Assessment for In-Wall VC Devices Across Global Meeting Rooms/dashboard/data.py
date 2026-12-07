"""Local dashboard metrics over the verified, read-only thermal index."""

from contextlib import closing
from functools import lru_cache

import duckdb

from thermal_query import DATABASE, SOURCE, query_time_sql, signature


DAYTIME_SQL = "hour(stamp) BETWEEN 8 AND 19"
WINDOWS = {"daytime": DAYTIME_SQL, "all-hours": ""}
THRESHOLDS = (30, 35)


class DashboardSourceError(RuntimeError):
    """The private source or its location index needs attention."""


def window_params(threshold, window):
    if threshold not in THRESHOLDS or window not in WINDOWS:
        raise ValueError("Choose 30 or 35 °C and the daytime or all-hours window.")
    return WINDOWS[window]


def _source_version():
    if not SOURCE.is_file() or not DATABASE.is_file():
        raise DashboardSourceError(
            "Place temperature_export_with_tz.parquet in the project folder and run thermal_query.py build."
        )
    return signature(), DATABASE.stat().st_mtime_ns


def connect_dashboard():
    expected, _ = _source_version()
    db = duckdb.connect(str(DATABASE), read_only=True)
    try:
        if db.execute("SELECT bytes, mtime_ns FROM source_signature").fetchone() == expected:
            return db
    except duckdb.Error as error:
        db.close()
        raise DashboardSourceError("The local index cannot be verified. Run thermal_query.py build.") from error
    db.close()
    raise DashboardSourceError("The source changed after indexing. Run thermal_query.py build.")


def room_directory_sql():
    """List indexed site/room pairs with stable aliases within a source revision."""
    return """
        WITH sites AS (
            SELECT location_id AS site_id, country_code, country, locality AS city, region,
                   try_cast(latitude AS DOUBLE) AS latitude, try_cast(longitude AS DOUBLE) AS longitude
            FROM locations
        ), rooms AS (
            SELECT DISTINCT country_code, room_id_hash AS room_id
            FROM room_index r JOIN sites s ON r.location_id = s.site_id
            WHERE room_id_hash IS NOT NULL
        ), labels AS (
            SELECT *, country_code || '-R' || printf('%03d', row_number() OVER (
                PARTITION BY country_code ORDER BY room_id)) AS room_label
            FROM rooms
        )
        SELECT s.*, l.room_id, l.room_label
        FROM room_index r JOIN sites s ON r.location_id = s.site_id
        JOIN labels l ON l.room_id = r.room_id_hash AND l.country_code = s.country_code
    """


def episode_sql(readings, hour_clause=""):
    """Return same-device events, cut at the local date, low reads or >15 min gaps."""
    window_filter = f"WHERE {hour_clause}" if hour_clause else ""
    return f"""
        WITH traces AS (
            SELECT site_id, room_id, device_id, zone, day, utc, stamp,
                   max(temperature) AS temperature
            FROM {readings} {window_filter} GROUP BY ALL
        ), adjacent AS (
            SELECT *, lag(utc) OVER trace AS prev_utc, lag(temperature) OVER trace AS prev_temperature
            FROM traces
            WINDOW trace AS (PARTITION BY site_id, room_id, device_id, zone, day ORDER BY utc)
        ), numbered AS (
            SELECT *, sum((prev_temperature IS NULL OR prev_temperature <= $threshold OR
                       utc - prev_utc > INTERVAL 15 MINUTE)::INT) OVER (
                       PARTITION BY site_id, room_id, device_id, zone, day ORDER BY utc) AS event
            FROM adjacent WHERE temperature > $threshold
        )
        SELECT site_id, room_id, device_id, zone, day, event, min(utc) AS start_utc,
               max(utc) AS end_utc, arg_min(stamp, utc) AS first_local, arg_max(stamp, utc) AS last_local,
               count(*) AS above_readings, max(temperature)::DOUBLE AS peak_c,
               epoch(max(utc) - min(utc)) / 60 AS minutes
        FROM numbered GROUP BY ALL
    """


def _records(relation):
    names = [column[0] for column in relation.description]
    return [dict(zip(names, row)) for row in relation.fetchall()]


def _prepare_daily(db):
    local_time = query_time_sql(db, "UTC")
    readings = f"""
        SELECT location_id AS site_id, room_id_hash AS room_id, device_id_hash AS device_id,
               tz_name AS zone, timestamp AS utc, {local_time} AS stamp, stamp::DATE AS day, temperature
        FROM raw_temperatures r JOIN locations l USING (address, latitude, longitude)
        WHERE isfinite(temperature) AND room_id_hash IS NOT NULL
    """
    db.execute(f"""
        CREATE TEMP TABLE dashboard_daily AS
        SELECT site_id, room_id, day,
               max(temperature) AS all_peak,
               arg_max(stamp, temperature ORDER BY utc, stamp) AS all_local,
               arg_max(utc, temperature ORDER BY utc, stamp) AS all_utc,
               max(temperature) FILTER (WHERE {DAYTIME_SQL}) AS daytime_peak,
               arg_max(stamp, temperature ORDER BY utc, stamp) FILTER (WHERE {DAYTIME_SQL}) AS daytime_local,
               arg_max(utc, temperature ORDER BY utc, stamp) FILTER (WHERE {DAYTIME_SQL}) AS daytime_utc
        FROM ({readings}) WHERE stamp IS NOT NULL GROUP BY site_id, room_id, day
    """)
    db.execute(f"""
        CREATE TEMP TABLE dashboard_traces AS
        WITH hot AS (SELECT site_id, room_id, day FROM dashboard_daily WHERE all_peak > 30),
        candidate_rooms AS (SELECT DISTINCT room_id FROM hot)
        SELECT r.* FROM ({readings} AND room_id_hash IN (SELECT room_id FROM candidate_rooms)) r
        JOIN hot USING (site_id, room_id, day)
    """)


def _metrics_sql(keys=""):
    return f"""
        WITH deduplicated AS (
            SELECT {keys} room_id, day, max(peak_c) AS peak_c, max(longest_minutes) AS longest_minutes,
                   arg_max(peak_local, peak_c ORDER BY peak_utc, peak_local) AS peak_local,
                   arg_max(peak_utc, peak_c ORDER BY peak_utc, peak_local) AS peak_utc
            FROM dashboard_observed GROUP BY ALL
        )
        SELECT {keys} count(DISTINCT room_id) AS observed_rooms, count(*) AS observed_room_days,
               count(DISTINCT room_id) FILTER (WHERE peak_c > $threshold) AS affected_rooms,
               count(*) FILTER (WHERE peak_c > $threshold) AS affected_room_days,
               count(*) FILTER (WHERE longest_minutes >= 60) AS room_days_ge_60,
               count(*) FILTER (WHERE longest_minutes >= 120) AS room_days_ge_120,
               100.0 * affected_rooms / nullif(observed_rooms, 0) AS affected_room_pct,
               100.0 * affected_room_days / nullif(observed_room_days, 0) AS affected_room_day_pct,
               max(peak_c) AS peak_c, max(longest_minutes) AS longest_minutes,
               arg_max(peak_local, peak_c ORDER BY peak_utc, peak_local) AS peak_local,
               arg_max(peak_utc, peak_c ORDER BY peak_utc, peak_local) AS peak_utc,
               arg_max(day, peak_c ORDER BY peak_utc, peak_local) AS peak_date
        FROM deduplicated {'GROUP BY ALL' if keys else ''}
    """


def _selection(db, threshold, window, all_hours_room_days):
    args = {"threshold": threshold}
    hour_clause = window_params(threshold, window)
    prefix = "daytime" if window == "daytime" else "all"
    spans = episode_sql("dashboard_traces", hour_clause)
    db.execute(f"""
        CREATE OR REPLACE TEMP TABLE dashboard_observed AS
        WITH longest AS (
            SELECT site_id, room_id, day, max(minutes) AS longest_minutes
            FROM ({spans}) GROUP BY ALL
        )
        SELECT d.site_id, d.room_id, d.day, d.{prefix}_peak::DOUBLE AS peak_c,
               d.{prefix}_local AS peak_local, d.{prefix}_utc AS peak_utc, longest_minutes,
               l.country_code
        FROM dashboard_daily d LEFT JOIN longest USING (site_id, room_id, day)
        JOIN locations l ON d.site_id = l.location_id
        WHERE d.{prefix}_peak IS NOT NULL
    """, args)

    summary = _records(db.execute(_metrics_sql(), args))[0]
    summary["observed_sites"], summary["affected_sites"] = db.execute("""
        SELECT count(DISTINCT site_id), count(DISTINCT site_id) FILTER (WHERE peak_c > $threshold)
        FROM dashboard_observed
    """, args).fetchone()
    countries = _records(db.execute(f"""
        WITH counts AS (
            SELECT l.country_code, any_value(country) AS country,
                   count(DISTINCT site_id) FILTER (WHERE observed.peak_c IS NOT NULL) AS observed_sites,
                   count(DISTINCT site_id) FILTER (WHERE observed.peak_c > $threshold) AS affected_sites
            FROM locations l LEFT JOIN dashboard_observed observed
            ON observed.site_id = l.location_id GROUP BY l.country_code
        )
        SELECT counts.*, m.* EXCLUDE (country_code)
        FROM counts LEFT JOIN ({_metrics_sql('country_code, ')}) m USING (country_code)
        ORDER BY country_code
    """, args))
    sites = _records(db.execute(f"""
        SELECT location_id AS site_id, country_code, country, locality AS city, region,
               try_cast(latitude AS DOUBLE) AS latitude, try_cast(longitude AS DOUBLE) AS longitude,
               m.* EXCLUDE (site_id),
               (coalesce(observed_rooms, 0) > 0)::INT AS observed_sites,
               (coalesce(affected_rooms, 0) > 0)::INT AS affected_sites
        FROM locations l LEFT JOIN ({_metrics_sql('site_id, ')}) m ON l.location_id = m.site_id
        ORDER BY country_code, city, site_id
    """, args))
    rooms = _records(db.execute(f"""
        SELECT r.*, m.* EXCLUDE (site_id, room_id),
               (coalesce(observed_rooms, 0) > 0)::INT AS observed_sites,
               (coalesce(affected_rooms, 0) > 0)::INT AS affected_sites
        FROM dashboard_room_directory r
        LEFT JOIN ({_metrics_sql('site_id, room_id, ')}) m USING (site_id, room_id)
        ORDER BY country_code, city, site_id, room_label
    """, args))
    count_fields = ("observed_rooms", "observed_room_days", "affected_rooms", "affected_room_days",
                    "room_days_ge_60", "room_days_ge_120")
    for row in countries + sites + rooms:
        if row["observed_room_days"] is None:
            row.update(dict.fromkeys(count_fields, 0))

    first_day, last_day = db.execute("SELECT min(day), max(day) FROM dashboard_observed").fetchone()
    return {
        "summary": summary, "countries": countries, "sites": sites, "rooms": rooms,
        "room_days": db.execute("""
            SELECT site_id, room_id, day, peak_c, peak_local, peak_utc, longest_minutes
            FROM dashboard_observed
        """).df(),
        "all_hours_room_days": all_hours_room_days,
        "provenance": {"first_local_date": first_day, "last_local_date": last_day},
    }


def compute_dashboard(db):
    """Compute all four selections from one observation scan and one event scan."""
    _prepare_daily(db)
    db.execute(f"CREATE TEMP TABLE dashboard_room_directory AS {room_directory_sql()}")
    # Match the report's one daytime peak per room and its geographical label order.
    db.execute(f"""
        WITH peak_locations AS (
            SELECT room_id, site_id
            FROM dashboard_traces WHERE temperature > 30 AND {DAYTIME_SQL}
            QUALIFY row_number() OVER (PARTITION BY room_id
                ORDER BY temperature DESC, stamp, site_id, device_id, utc, zone) = 1
        ), reported AS (
            SELECT room_id, country_code || '-' || printf('%02d', row_number() OVER (
                PARTITION BY country_code ORDER BY region, locality, room_id)) AS room_label
            FROM peak_locations p JOIN locations l ON p.site_id = l.location_id
        )
        UPDATE dashboard_room_directory d SET room_label = r.room_label
        FROM reported r WHERE d.room_id = r.room_id
    """)
    all_hours_room_days = db.execute("SELECT site_id, room_id, day FROM dashboard_daily").df()
    return {(threshold, window): _selection(db, threshold, window, all_hours_room_days)
            for threshold in THRESHOLDS for window in WINDOWS}


@lru_cache(maxsize=1)
def _load_snapshot(source_version):
    (source_bytes, source_mtime_ns), _ = source_version
    with closing(connect_dashboard()) as db:
        snapshot = compute_dashboard(db)
    if _source_version() != source_version:
        raise DashboardSourceError("The source or index changed during analysis. Try again after the update.")
    for selection in snapshot.values():
        selection["provenance"].update(source_name=SOURCE.name, source_bytes=source_bytes,
                                       source_mtime_ns=source_mtime_ns)
    return snapshot


def load_dashboard(threshold=35, window="daytime"):
    """Return an in-process snapshot for the selected threshold and local window."""
    window_params(threshold, window)
    return _load_snapshot(_source_version())[(threshold, window)]
