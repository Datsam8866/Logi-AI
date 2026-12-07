"""On-demand room drilldown from the local read-only DuckDB index."""

from datetime import datetime, time, timedelta

from dashboard.data import DAYTIME_SQL, connect_dashboard, episode_sql, room_directory_sql
from thermal_query import query_time_sql


def _rows(cursor):
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def load_room_detail(site_id, room_id, threshold, window, selected_day=None, *, room_aliases=None):
    with connect_dashboard() as db:
        return query_room_detail(db, site_id, room_id, threshold, window, selected_day,
                                 room_aliases=room_aliases)


def _coverage_gaps(daily, first_day, span_days):
    gaps = []
    for offset in range(span_days):
        day = first_day + timedelta(days=offset)
        row = daily.get(day)
        if row and row["window_readings"]:
            continue
        status = "Outside window only" if row else "No telemetry"
        if gaps and gaps[-1]["status"] == status and day - gaps[-1]["last_day"] == timedelta(days=1):
            gaps[-1]["last_day"] = day
            gaps[-1]["days"] += 1
        else:
            gaps.append({"first_day": day, "last_day": day, "days": 1, "status": status})
    return gaps


def query_room_detail(db, site_id, room_id, threshold, window, selected_day=None, *, room_aliases=None):
    """Return full room coverage and the selected date's peak-centered detail."""
    scoped = {"daytime": DAYTIME_SQL, "all-hours": "TRUE"}[window]
    local_time = query_time_sql(db, "UTC")
    normalized = f"""
        SELECT l.location_id AS site_id, r.room_id_hash AS room_id,
               r.device_id_hash AS device_id, r.tz_name AS zone, r.timestamp AS utc,
               {local_time} AS stamp, stamp::DATE AS day, r.temperature::DOUBLE AS temperature
        FROM raw_temperatures r JOIN locations l USING (address, latitude, longitude)
        WHERE isfinite(r.temperature) AND stamp IS NOT NULL
    """
    db.execute(
        f"CREATE OR REPLACE TEMP TABLE detail_target AS {normalized}"
        " AND l.location_id = ? AND r.room_id_hash = ?",
        [site_id, room_id],
    )
    daily_rows = _rows(db.execute(f"""
        SELECT day, count(*) AS readings,
               count(*) FILTER (WHERE {scoped}) AS window_readings,
               max(temperature) FILTER (WHERE {scoped}) AS target_max_c
        FROM detail_target GROUP BY day ORDER BY day
    """))
    daily = {row["day"]: row for row in daily_rows}
    hot_days = [row for row in daily_rows
                if row["target_max_c"] is not None and row["target_max_c"] > threshold]
    first_day = daily_rows[0]["day"] if daily_rows else None
    last_day = daily_rows[-1]["day"] if daily_rows else None
    span_days = (last_day - first_day).days + 1 if first_day is not None else 0
    observed_days = sum(row["window_readings"] > 0 for row in daily_rows)
    result = {
        "coverage": {
            "first_day": first_day,
            "last_day": last_day,
            "span_days": span_days,
            "observed_days": observed_days,
            "hot_days": len(hot_days),
            "no_telemetry_days": span_days - len(daily_rows),
            "outside_window_days": len(daily_rows) - observed_days,
        },
        "coverage_gaps": _coverage_gaps(daily, first_day, span_days),
        "daily": daily_rows,
        "hot_days": hot_days,
        "peak": None,
    }
    if not observed_days:
        return result

    if selected_day not in daily or not daily[selected_day]["window_readings"]:
        selected_day = None
    peak = _rows(db.execute(f"""
        SELECT day, utc, stamp AS local_time, zone, device_id, temperature
        FROM detail_target WHERE {scoped}
          AND (?::DATE IS NULL OR day = ?::DATE)
        ORDER BY temperature DESC, utc, device_id, zone LIMIT 1
    """, [selected_day, selected_day]))[0]
    db.execute("""
        CREATE OR REPLACE TEMP TABLE detail_peak_day AS
        SELECT * FROM detail_target WHERE day = ?
    """, [peak["day"]])
    trace = _rows(db.execute(f"""
        SELECT utc, stamp AS local_time, zone, device_id, temperature
        FROM detail_peak_day WHERE {scoped}
        ORDER BY utc, device_id, zone, temperature
    """))
    events = []
    if peak["temperature"] > threshold:
        event_query = episode_sql("detail_peak_day", DAYTIME_SQL if window == "daytime" else "")
        events = _rows(db.execute(
            f"SELECT * FROM ({event_query}) ORDER BY start_utc, end_utc, device_id, zone",
            {"threshold": threshold},
        ))
    peak_event = next((event for event in events if
                       (event["device_id"], event["zone"]) == (peak["device_id"], peak["zone"])
                       and event["start_utc"] <= peak["utc"] <= event["end_utc"]), None)

    first_comparison = peak["day"] - timedelta(days=7)
    end_comparison = peak["day"] + timedelta(days=8)
    utc_start = datetime.combine(first_comparison - timedelta(days=1), time.min)
    utc_end = datetime.combine(end_comparison + timedelta(days=1), time.min)
    peer_sites = """
        SELECT peer.location_id
        FROM locations target JOIN locations peer
          ON target.country_code = peer.country_code
          AND target.region IS NOT DISTINCT FROM peer.region
          AND ((target.locality IS NOT NULL AND target.locality = peer.locality)
               OR target.location_id = peer.location_id)
        WHERE target.location_id = ?
    """
    peers = _rows(db.execute(f"""
        SELECT DISTINCT country_code, room_id, room_label
        FROM ({room_directory_sql()}) directory
        WHERE site_id IN ({peer_sites}) AND room_id <> ?
        ORDER BY room_label
    """, [site_id, room_id]))
    db.execute(f"""
        CREATE OR REPLACE TEMP TABLE detail_peers AS
        {normalized}
          AND l.location_id IN ({peer_sites}) AND r.room_id_hash <> ?
          AND r.timestamp >= ? AND r.timestamp < ?
          AND day >= ? AND day < ? AND {scoped}
    """, [site_id, room_id, utc_start, utc_end, first_comparison, end_comparison])
    peer_stats = _rows(db.execute("""
        SELECT room_id, count(DISTINCT day) AS observed_days,
               max(temperature) AS max_c,
               max(temperature) FILTER (
                 WHERE utc BETWEEN ?::TIMESTAMP - INTERVAL 30 MINUTE
                               AND ?::TIMESTAMP + INTERVAL 30 MINUTE
               ) AS near_peak_max_c
        FROM detail_peers GROUP BY room_id
    """, [peak["utc"], peak["utc"]]))
    peer_stats_by_room = {row["room_id"]: row for row in peer_stats}
    aliases = room_aliases or {}
    peer_summary = []
    for peer in peers:
        stats = peer_stats_by_room.get(peer["room_id"], {})
        peer_summary.append({
            "room_label": aliases.get((peer["country_code"], peer["room_id"]), peer["room_label"]),
            "observed_days": stats.get("observed_days", 0),
            "max_c": stats.get("max_c"),
            "near_peak_max_c": stats.get("near_peak_max_c"),
        })
    peer_summary.sort(key=lambda peer: peer["room_label"])
    peer_daily = {row["day"]: row for row in _rows(db.execute("""
        SELECT day, count(DISTINCT room_id) AS peer_count, max(temperature) AS peer_max_c
        FROM detail_peers GROUP BY day
    """))}

    start_hour, end_hour = (8, 20) if window == "daytime" else (0, 24)
    bin_rows = _rows(db.execute(f"""
        WITH panel AS (
            SELECT * FROM detail_target
            WHERE day >= $start_date AND day < $end_date AND {scoped}
            UNION ALL BY NAME SELECT * FROM detail_peers
        ), per_room AS (
            SELECT room_id, time_bucket(INTERVAL 15 MINUTE, stamp) AS bin_start,
                   median(temperature) AS median_c, max(temperature) AS max_c
            FROM panel GROUP BY ALL
        )
        SELECT bin_start,
               max(median_c) FILTER (WHERE room_id = $room) AS target_median_c,
               max(max_c) FILTER (WHERE room_id = $room) AS target_max_c,
               median(median_c) FILTER (WHERE room_id <> $room) AS peer_median_c,
               min(median_c) FILTER (WHERE room_id <> $room) AS peer_min_c,
               max(median_c) FILTER (WHERE room_id <> $room) AS peer_max_c,
               count(*) FILTER (WHERE room_id <> $room) AS peer_count
        FROM per_room GROUP BY bin_start
    """, {
        "room": room_id, "start_date": first_comparison, "end_date": end_comparison,
    }))
    bins_by_start = {row["bin_start"]: row for row in bin_rows}
    days = []
    bins = []
    for offset in range(-7, 8):
        day = peak["day"] + timedelta(days=offset)
        target = daily.get(day)
        if target is None:
            status = "Outside observed span" if day < first_day or day > last_day else "No telemetry"
        else:
            status = "Observed" if target["window_readings"] else "Outside window only"
        days.append({
            "day": day,
            "status": status,
            "target_readings": target["window_readings"] if target else 0,
            "target_max_c": target["target_max_c"] if target else None,
            **peer_daily.get(day, {"peer_count": 0, "peer_max_c": None}),
        })
        for quarter in range(start_hour * 4, end_hour * 4):
            stamp = datetime.combine(day, time(quarter // 4, quarter % 4 * 15))
            bins.append({
                "bin_start": stamp,
                **bins_by_start.get(stamp, {
                    "target_median_c": None, "target_max_c": None,
                    "peer_median_c": None, "peer_min_c": None, "peer_max_c": None, "peer_count": 0,
                }),
            })
    result.update(
        peak=peak, peak_event=peak_event, trace=trace, events=events,
        comparison_days=days, comparison_bins=bins, peer_summary=peer_summary,
        peers_indexed=len(peers),
        peers_observed=len(peer_stats),
        peers_near_peak_observed=sum(row["near_peak_max_c"] is not None for row in peer_stats),
        peers_near_peak_hot=sum(row["near_peak_max_c"] is not None and
                                row["near_peak_max_c"] > threshold for row in peer_stats),
    )
    return result
