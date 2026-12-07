"""Build an offline Apps Script release and its private, range-addressable data."""

import argparse
import base64
import gzip
import json
import shutil
from collections import defaultdict
from contextlib import closing
from itertools import groupby
from pathlib import Path

from dashboard.data import THRESHOLDS, WINDOWS, _source_version, connect_dashboard, load_dashboard
from dashboard.serve import _overview, _questions, _rows
from thermal_query import query_time_sql

HERE = Path(__file__).resolve().parent
OUTPUT = HERE.parent / ".thermal-local" / "company-apps-script"
MINUTE = 60_000_000


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False,
                      default=lambda item: item.isoformat())


class Pack:
    def __init__(self, stream):
        self.stream = stream

    def add(self, value):
        data = gzip.compress(compact(value).encode(), compresslevel=3, mtime=0)
        start = self.stream.tell()
        self.stream.write(data)
        return [start, len(data)]


def room_data(pack, data):
    sites = {row["site_id"]: row for row in data["sites"]}
    room_ids = {}
    for row in data["rooms"]:
        identifier = (row["country_code"], row["room_id"])
        room_ids.setdefault(identifier, len(room_ids))
    lookup = {(row["site_id"], row["room_id"]): (room_ids[row["country_code"], row["room_id"]],
                                              row["room_label"]) for row in data["rooms"]}
    daily = defaultdict(dict)
    group_ranges = defaultdict(dict)
    groups = {}
    zones = {}
    count = 0
    with closing(connect_dashboard()) as db:
        local = query_time_sql(db, "UTC")
        cursor = db.execute(f"""
            WITH readings AS (
              SELECT l.country_code, l.region, l.locality,
                     CASE WHEN l.locality IS NULL THEN l.location_id ELSE 0 END AS fallback,
                     ({local}) AS stamp, l.location_id, r.room_id_hash, r.device_id_hash,
                     r.tz_name, epoch_us(r.timestamp) AS utc, epoch_us(stamp) AS local_time,
                     r.temperature::DOUBLE AS temperature
              FROM raw_temperatures r JOIN locations l USING (address, latitude, longitude)
              WHERE isfinite(r.temperature) AND stamp IS NOT NULL
            )
            SELECT country_code, region, locality, fallback, stamp::DATE, location_id,
                   room_id_hash, device_id_hash, tz_name, utc, local_time, temperature
            FROM readings
            ORDER BY country_code, region, locality, fallback, stamp::DATE, utc, device_id_hash, tz_name, temperature
        """)

        def source_rows():
            while batch := cursor.fetchmany(65_536):
                yield from batch

        device_ranks = {}
        for key, rows in groupby(source_rows(), key=lambda row: row[:5]):
            group_key, day = key[:4], key[4].isoformat()
            group = groups.setdefault(group_key, len(groups))
            block = []
            for _, _, _, _, _, site, room, device, zone, utc, stamp, temperature in rows:
                alias, room_label = lookup[site, room]
                device_key = (alias, device)
                device_id = device_ranks.setdefault(device_key, len(device_ranks))
                zone_id = zones.setdefault(zone, len(zones))
                block.append([site, alias, device_id, zone_id, utc, (stamp - utc) // MINUTE, temperature])
                scoped = 8 <= (stamp // (60 * MINUTE)) % 24 < 20
                record = daily[site, room_label].setdefault(day, [0, None, None, 0, None, None])
                for offset in ((0, 3) if scoped else (0,)):
                    record[offset] += 1
                    if record[offset + 1] is None or temperature > record[offset + 1]:
                        record[offset + 1:offset + 3] = [temperature, utc]
            group_ranges[group][day] = pack.add(block)
            count += len(block)
    index = {}
    for (site_id, _), (alias, label) in lookup.items():
        rows = daily.get((site_id, label))
        if not rows:
            continue
        site = sites[site_id]
        group_key = (site["country_code"], site["region"], site["city"], 0 if site["city"] is not None else site_id)
        index[f"{site_id}/{label}"] = [groups[group_key], alias, *pack.add(sorted(rows.items()))]
    print(f"Packed {count:,} readings across {len(index):,} site/room pairs.", flush=True)
    return index, {group: pack.add(days) for group, days in group_ranges.items()}, list(zones)


def aggregate_data(pack):
    index = {}
    for threshold in THRESHOLDS:
        for window in WINDOWS:
            prefix = f"{threshold}/{window}"
            data = load_dashboard(threshold, window)
            countries = [row["country_code"] for row in data["countries"] if row["observed_rooms"]]
            for country in (None, *countries):
                path = f"{prefix}/{country or ''}"
                overview = _overview(data, country, None)
                if country:
                    site_ids = {site["site_id"] for site in overview["sites"]}
                    overview["rooms"] = _rows(
                        (row for row in data["rooms"] if row["site_id"] in site_ids and row["observed_room_days"]),
                        "site_id", "room_label",
                    )
                index[f"overview/{path}"] = pack.add(overview)
                for question in ("sites", "countries", "recurrence", "duration", "coverage", "regional"):
                    if country and question in ("countries", "regional"):
                        continue
                    index[f"question/{path}//{question}"] = pack.add(
                        _questions(data, threshold, country, None, question))
                for site in overview["sites"]:
                    site_id = site["site_id"]
                    for question in ("sites", "recurrence", "duration", "coverage"):
                        index[f"question/{path}/{site_id}/{question}"] = pack.add(
                            _questions(data, threshold, country, site_id, question))
            print(f"Packed {threshold} °C / {window} summaries.", flush=True)
    return index


def stage_source():
    page = (HERE / "web" / "Index.html").read_text(encoding="utf-8")
    for weight in (400, 700, 800):
        font = base64.b64encode((HERE / "static" / f"poppins-{weight}.woff2").read_bytes()).decode()
        page = page.replace(f"/poppins-{weight}.woff2", f"data:font/woff2;base64,{font}")
    (OUTPUT / "Index.html").write_text(page, encoding="utf-8")
    for name in ("Code.gs", "appsscript.json"):
        shutil.copyfile(HERE / "company" / name, OUTPUT / name)
    (OUTPUT / ".claspignore").write_text(
        "**/*\n!appsscript.json\n!Code.gs\n!Catalogue.gs\n!Config.gs\n!Index.html\n", encoding="utf-8",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-only", action="store_true", help="Refresh source without repacking the data.")
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if not args.source_only:
        version = _source_version()
        partial = OUTPUT / "telemetry.pack.part"
        with partial.open("wb") as stream:
            pack = Pack(stream)
            aggregates = aggregate_data(pack)
            rooms, groups, zones = room_data(pack, load_dashboard(35, "all-hours"))
        if _source_version() != version:
            raise RuntimeError("The local index or export changed while building the release")
        partial.replace(OUTPUT / "telemetry.pack")
        catalogue = {"aggregates": aggregates, "rooms": rooms, "groups": groups, "zones": zones}
        (OUTPUT / "Catalogue.gs").write_text(f"const CATALOGUE = {compact(catalogue)};\n", encoding="utf-8")
    stage_source()
    print(f"Release built at {OUTPUT}", flush=True)


if __name__ == "__main__":
    main()
