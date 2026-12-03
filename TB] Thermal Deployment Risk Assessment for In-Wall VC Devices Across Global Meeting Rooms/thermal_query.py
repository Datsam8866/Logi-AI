"""Query the local temperature export without copying its raw rows."""

import argparse
import csv
from datetime import date, datetime, time
import json
from pathlib import Path
import re
import sys

import duckdb

PROJECT = Path(__file__).resolve().parent
SOURCE = PROJECT / "temperature_export_with_tz.parquet"
LOCAL = PROJECT / ".thermal-local"
DATABASE = LOCAL / "thermal.duckdb"
DEFAULT_SOURCE_TZ = "UTC"
ALIASES = [
    ("UA", "Lviv", "利維夫"), ("IN", "Navi Mumbai", "新孟買"),
    ("NL", "Utrecht", "烏特勒支"), ("US", "Medford", "梅德福"),
]

MATCH_LOCATION = """
    (f.country IS NULL OR l.country_code = f.country)
    AND (f.city IS NULL OR contains(lower(l.locality), lower(f.city))
         OR EXISTS (
             SELECT 1 FROM city_aliases a
             WHERE a.country_code = l.country_code AND a.locality = l.locality
               AND contains(lower(a.alias), lower(f.city))
         ))
"""


def signature():
    stamp = SOURCE.stat()
    return stamp.st_size, stamp.st_mtime_ns


def build_index(db):
    from timezonefinder import TimezoneFinder

    before = signature()
    raw = db.read_parquet(str(SOURCE))
    places = raw.select("address, latitude, longitude").distinct().order(
        "address, latitude, longitude"
    ).fetchall()
    finder = TimezoneFinder()
    locations = []
    for location_id, (address, lat, lng) in enumerate(places, 1):
        place = json.loads(address)
        locality = next(
            (place[key] for key in ("city", "town", "village", "municipality") if place.get(key)),
            None,
        )
        region = place.get("ISO3166-2-lvl4") or place.get("state") or place.get("province")
        zone = finder.timezone_at_land(lat=float(lat), lng=float(lng))
        locations.append((location_id, address, lat, lng, place["country_code"].upper(),
                          place["country"], region, locality, zone))
    db.execute("BEGIN")
    db.execute("""
        CREATE OR REPLACE TABLE locations (
            location_id INTEGER PRIMARY KEY, address VARCHAR, latitude VARCHAR, longitude VARCHAR,
            country_code VARCHAR, country VARCHAR, region VARCHAR, locality VARCHAR, zone VARCHAR
        )
    """)
    db.executemany("INSERT INTO locations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", locations)
    db.execute("CREATE OR REPLACE TABLE city_aliases (country_code VARCHAR, locality VARCHAR, alias VARCHAR)")
    db.executemany("INSERT INTO city_aliases VALUES (?, ?, ?)", ALIASES)
    raw.create_view("raw_temperatures")
    db.execute("""
        CREATE OR REPLACE TABLE room_index AS
        SELECT l.location_id, r.room_id_hash,
               count(*) AS samples, count(DISTINCT device_id_hash) AS devices,
               min(timestamp) AS first_source_time, max(timestamp) AS last_source_time
        FROM raw_temperatures r JOIN locations l USING (address, latitude, longitude)
        GROUP BY l.location_id, r.room_id_hash
    """)
    if signature() != before:
        raise ValueError("The Parquet file changed during the build. Retry after the export is complete.")
    db.execute("CREATE OR REPLACE TABLE source_signature AS SELECT ? AS bytes, ? AS mtime_ns", before)
    db.execute("COMMIT")
    print(f"Indexed {len(locations)} locations and "
          f"{db.execute('SELECT count(DISTINCT room_id_hash) FROM room_index').fetchone()[0]} rooms "
          f"in {DATABASE}")


def choose_locations(db, args):
    db.execute("CREATE TEMP TABLE filters (city VARCHAR, country VARCHAR)")
    db.execute("INSERT INTO filters VALUES (?, ?)", [args.city, args.country])
    db.execute("CREATE TEMP VIEW selected_locations AS "
               "SELECT l.* FROM locations l CROSS JOIN filters f WHERE " + MATCH_LOCATION)


def query_time_sql(db, source_zone):
    if source_zone.lower() == "local":
        return "r.timestamp"
    fixed = re.fullmatch(r"UTC([+-])(0[0-9]|1[0-4])(?::([0-5][0-9]))?", source_zone.upper())
    if fixed:
        sign, hours, minutes = fixed.groups()
        offset = int(hours) * 60 + int(minutes or 0)
        if offset > 14 * 60:
            raise ValueError("Fixed UTC offsets must be between UTC-14:00 and UTC+14:00.")
        offset *= -1 if sign == "-" else 1
        return f"timezone(r.tz_name, timezone('UTC', r.timestamp - to_minutes({offset})))"
    if not db.execute(
        "SELECT EXISTS (SELECT 1 FROM pg_timezone_names() WHERE name = ?)", [source_zone]
    ).fetchone()[0]:
        raise ValueError("Use local, UTC, UTC+08:00, or an IANA zone such as America/Los_Angeles.")
    escaped = source_zone.replace("'", "''")
    return f"timezone(r.tz_name, timezone('{escaped}', r.timestamp))"


def prepare_readings(db, args):
    local_time = query_time_sql(db, args.source_tz)
    db.execute(f"""
        CREATE TEMP VIEW readings AS
        SELECT l.country_code, l.country, l.region, l.locality, r.tz_name AS zone,
               r.room_id_hash, r.device_id_hash, r.temperature, r.timestamp AS source_time,
               {local_time} AS local_time
        FROM raw_temperatures r
        JOIN selected_locations l USING (address, latitude, longitude)
    """)
    print(f"Source timestamp assumption: {args.source_tz} | Local window: "
          f"{args.start_hour:02d}:00-{args.end_hour:02d}:00 (end exclusive)", file=sys.stderr)


WINDOW = "hour(local_time) >= $start_hour AND hour(local_time) < $end_hour"


def date_filters(args):
    return dict(start_hour=args.start_hour, end_hour=args.end_hour, start_date=args.start_date,
                end_date=args.end_date)


DATES = """
    ($start_date::DATE IS NULL OR local_time >= $start_date::DATE)
    AND ($end_date::DATE IS NULL OR local_time < $end_date::DATE)
"""


def ranking(db, args):
    return db.execute(f"""
        SELECT country_code, country, region, locality, avg(temperature) AS mean_temperature,
               max(temperature) AS peak_temperature, count(*) AS samples,
               count(DISTINCT room_id_hash) AS rooms, count(DISTINCT device_id_hash) AS devices,
               count(DISTINCT local_time::DATE) AS days
        FROM readings
        WHERE locality IS NOT NULL AND {WINDOW} AND {DATES}
        GROUP BY country_code, country, region, locality
        HAVING count(*) >= $min_samples AND count(DISTINCT room_id_hash) >= $min_rooms
        ORDER BY mean_temperature DESC, samples DESC, country_code, region, locality
        LIMIT $limit
    """, dict(date_filters(args), min_samples=args.min_samples, min_rooms=args.min_rooms,
              limit=args.limit))


def coverage(db, args):
    return db.execute(f"""
        SELECT country_code, country, region, locality, count(*) AS samples,
               count(*) FILTER (WHERE {WINDOW}) AS window_samples,
               count(DISTINCT room_id_hash) AS rooms,
               count(DISTINCT room_id_hash) FILTER (WHERE {WINDOW}) AS window_rooms,
               count(DISTINCT local_time::DATE) FILTER (WHERE {WINDOW}) AS window_days,
               count(*) FILTER (WHERE local_time IS NULL) AS unresolved_time_samples,
               min(local_time) AS first_local_time, max(local_time) AS last_local_time
        FROM readings WHERE {DATES}
        GROUP BY country_code, country, region, locality
        ORDER BY samples DESC, country_code, region, locality
        LIMIT $limit
    """, dict(date_filters(args), limit=args.limit))


def profile(db, args):
    start = datetime.combine(args.date, time()) if args.date else None
    params = dict(start_hour=args.start_hour, end_hour=args.end_hour, day=start, room=args.room)
    return db.execute(f"""
        WITH points AS MATERIALIZED (
            SELECT * FROM readings
            WHERE {WINDOW} AND ($day::DATE IS NULL OR local_time::DATE = $day::DATE)
              AND ($room IS NULL OR room_id_hash = $room)
        ), peak AS (
            SELECT room_id_hash, local_time::DATE AS local_date FROM points
            ORDER BY temperature DESC, local_time, room_id_hash LIMIT 1
        )
        SELECT country_code, locality, zone, room_id_hash, device_id_hash,
               local_time, source_time, temperature
        FROM points JOIN peak USING (room_id_hash)
        WHERE local_time::DATE = local_date
        ORDER BY local_time, device_id_hash
    """, params)


def plot_profile(path, fields, rows, args):
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MultipleLocator, FuncFormatter

    times = fields.index("local_time")
    temperatures = fields.index("temperature")
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.set_xlim(args.start_hour, args.end_hour)
    ax.set_xlabel("Local time")
    ax.set_ylabel("Temperature reading (source unit unspecified)")
    ax.xaxis.set_major_locator(MultipleLocator(1))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda hour, _: f"{int(hour):02d}:00"))
    ax.grid(alpha=0.25)
    if rows:
        stamps = [r[times] for r in rows]
        ax.scatter([t.hour + t.minute / 60 + t.second / 3600 for t in stamps],
                   [r[temperatures] for r in rows], s=18)
        ax.set_title(f"{rows[0][fields.index('locality')]} | {stamps[0]:%Y-%m-%d} | {len(rows)} readings")
    else:
        ax.text(0.5, 0.5, "No readings in the selected window", ha="center", transform=ax.transAxes)
        ax.set_title("Meeting room temperature")
    fig.text(0.12, 0.012, f"Source timestamp assumption: {args.source_tz}", fontsize=9)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path, dpi=160)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build", help="Build or refresh the local city and room index")
    for name in ("search", "rank", "coverage", "profile"):
        command = commands.add_parser(name)
        command.add_argument("--city", required=name == "profile", help="City or indexed alias")
        command.add_argument("--country", type=str.upper, help="Two-letter country code")
        if name != "profile":
            command.add_argument("--limit", type=int, default=10)
        if name == "search":
            continue
        command.add_argument("--source-tz", default=DEFAULT_SOURCE_TZ,
                             help="Override the source assumption (default: %(default)s)")
        command.add_argument("--start-hour", type=int, default=8)
        command.add_argument("--end-hour", type=int, default=20)
        if name == "profile":
            command.add_argument("--date", type=date.fromisoformat)
            command.add_argument("--room", help="Exact room ID from search")
            command.add_argument("--plot", type=Path, help="Optional output PNG path")
        else:
            command.add_argument("--start-date", type=date.fromisoformat)
            command.add_argument("--end-date", type=date.fromisoformat, help="Exclusive local date")
        if name == "rank":
            command.add_argument("--min-samples", type=int, default=1)
            command.add_argument("--min-rooms", type=int, default=1)
    args = parser.parse_args()
    if args.command not in ("build", "search") and not 0 <= args.start_hour < args.end_hour <= 24:
        parser.error("The hour window must satisfy 0 <= start-hour < end-hour <= 24.")
    if args.command in ("rank", "coverage") and args.start_date and args.end_date and args.start_date >= args.end_date:
        parser.error("The exclusive end date must be later than the start date.")
    if any(getattr(args, name, 1) < 1 for name in ("limit", "min_samples", "min_rooms")):
        parser.error("Limits and minimum counts must be positive.")
    try:
        if args.command == "build":
            LOCAL.mkdir(exist_ok=True)
            with duckdb.connect(str(DATABASE)) as db:
                build_index(db)
            return
        if not DATABASE.is_file():
            raise ValueError("Run the build command first.")
        with duckdb.connect(str(DATABASE), read_only=True) as db:
            if db.execute("SELECT * FROM source_signature").fetchone() != signature():
                raise ValueError("The source changed. Rebuild the index before querying.")
            choose_locations(db, args)
            if args.command == "search":
                result = db.execute("""
                    SELECT l.country_code, l.country, l.region, l.locality, l.zone,
                           r.room_id_hash, r.samples, r.devices, r.first_source_time, r.last_source_time
                    FROM room_index r JOIN selected_locations l USING (location_id)
                    ORDER BY r.samples DESC, r.room_id_hash, r.location_id LIMIT ?
                """, [args.limit])
            else:
                prepare_readings(db, args)
                result = {"rank": ranking, "coverage": coverage, "profile": profile}[args.command](db, args)
            fields = [column[0] for column in result.description]
            rows = result.fetchall()
        sys.stdout.reconfigure(encoding="utf-8")
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)
        if args.command == "profile" and args.plot:
            plot_profile(args.plot, fields, rows, args)
    except (duckdb.Error, OSError, ValueError) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
