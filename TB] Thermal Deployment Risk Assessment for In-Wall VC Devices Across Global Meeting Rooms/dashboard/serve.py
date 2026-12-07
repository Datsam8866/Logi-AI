"""Serve the Apps Script-compatible dashboard and private data on loopback."""

import argparse
import json
import logging
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import duckdb

from dashboard.data import DashboardSourceError, load_dashboard
from dashboard.detail_data import load_room_detail
from dashboard.questions import coverage_by_site
from dashboard.world_map import map_markup

HERE = Path(__file__).resolve().parent
METRICS = (
    "observed_rooms", "affected_rooms", "affected_room_pct",
    "observed_room_days", "affected_room_days", "affected_room_day_pct",
    "observed_sites", "affected_sites", "peak_c", "peak_date", "longest_minutes",
    "room_days_ge_60", "room_days_ge_120",
)


def _rows(records, *fields):
    return [{field: row[field] for field in fields + METRICS if field in row} for row in records]


def _overview(data, country, site_id):
    countries = [row for row in data["countries"] if row["observed_rooms"]]
    sites = [row for row in data["sites"] if row["country_code"] == country]
    rooms = [row for row in data["rooms"] if row["observed_room_days"]]
    selected_country = next((row for row in countries if row["country_code"] == country), None)
    selected_site = next((row for row in sites if row["site_id"] == site_id), None)
    hottest = max(rooms, key=lambda row: (row["peak_c"], row["affected_room_days"]), default=None)
    recurring = max(
        (row for row in rooms if row["affected_room_days"]),
        key=lambda row: (row["affected_room_days"], row["longest_minutes"] or 0, row["peak_c"]),
        default=None,
    )
    return {
        "summary": _rows([selected_site or selected_country or data["summary"]])[0],
        "countries": _rows(countries, "country_code", "country"),
        "sites": _rows(sites, "site_id", "city", "region"),
        "rooms": _rows([row for row in rooms if row["site_id"] == site_id], "room_label"),
        "shortcuts": [
            _rows([row], "site_id", "city", "country_code", "room_label")[0] if row else None
            for row in (hottest, recurring)
        ],
        "dates": {key: data["provenance"][key] for key in ("first_local_date", "last_local_date")},
        "map": map_markup(countries, data["sites"], country, site_id),
    }


def _room(data, threshold, window, site_id, room_label, day):
    selected = next(
        (row for row in data["rooms"] if row["site_id"] == site_id and row["room_label"] == room_label),
        None,
    )
    if selected is None:
        raise ValueError("Select a room at the current site.")
    aliases = {(row["country_code"], row["room_id"]): row["room_label"] for row in data["rooms"]}
    detail = load_room_detail(site_id, selected["room_id"], threshold, window, day, room_aliases=aliases)
    device_labels = {}
    def public_row(row):
        public = {key: value for key, value in row.items() if key not in ("device_id", "room_id")}
        if "device_id" in row:
            public["device"] = device_labels.setdefault(row["device_id"], f"Device {len(device_labels) + 1}")
        return public

    if detail["peak"] is not None:
        for key in ("trace", "events"):
            detail[key] = [public_row(row) for row in detail[key]]
        for key in ("peak", "peak_event"):
            if detail[key] is not None:
                detail[key] = public_row(detail[key])
    return detail


def _questions(data, threshold, country, site_id, question):
    sites = [
        row for row in data["sites"]
        if (not country or row["country_code"] == country) and (site_id is None or row["site_id"] == site_id)
    ]
    if question == "sites":
        return _rows(sites, "country_code", "city", "site_id")
    if question == "countries":
        return _rows(data["countries"], "country_code", "country")
    if question == "regional":
        countries = {row["country_code"]: row for row in data["countries"]}
        return [_rows([countries.get(code, {})])[0] | {"country": name}
                for code, name in (("IN", "India"), ("TW", "Taiwan"), ("MY", "Malaysia"))]
    site_ids = {row["site_id"] for row in sites}
    days = data["room_days"]
    selected = days.loc[days.site_id.isin(site_ids)]
    if question == "coverage":
        result = coverage_by_site(data["all_hours_room_days"], selected, site_ids).reset_index()
        return result.to_dict(orient="records")
    unique = selected.groupby(["room_id", "day"], as_index=False).agg(
        peak_c=("peak_c", "max"), longest_minutes=("longest_minutes", "max"),
    )
    hot = unique.loc[unique.peak_c > threshold]
    if question == "duration":
        return [
            {"at_least_min": minutes, "affected_room_days": int(hot.longest_minutes.ge(minutes).sum()),
             "affected_room_day_pct": float(hot.longest_minutes.ge(minutes).mean() * 100) if len(hot) else None}
            for minutes in (0, 15, 30, 60, 120, 180, 240, 360, 480, 600)
        ]
    if question == "recurrence":
        labels = {row["room_id"]: row["room_label"] for row in data["rooms"] if row["site_id"] in site_ids}
        observed = unique.groupby("room_id").size()
        affected = hot.groupby("room_id").size().reindex(observed.index, fill_value=0)
        return [
            {"room_label": labels[room_id], "observed_days": int(observed[room_id]), "affected_days": int(count)}
            for room_id, count in affected.sort_values(ascending=False).items()
        ]
    raise ValueError("Unknown engineering question.")


def _api(action, params):
    def value(name, default=None):
        return params.get(name, [default])[0]

    threshold = int(value("threshold", "35"))
    window = value("window", "daytime")
    country = value("country")
    site_id = int(value("site")) if value("site") else None
    data = load_dashboard(threshold, window)
    if action == "overview":
        return _overview(data, country, site_id)
    if action == "room":
        day = date.fromisoformat(value("day")) if value("day") else None
        return _room(data, threshold, window, site_id, value("room"), day)
    return _questions(data, threshold, country, site_id, value("question"))


class DashboardHandler(BaseHTTPRequestHandler):
    def _reply(self, status, content, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status, data):
        content = json.dumps(data, default=lambda item: item.isoformat(), allow_nan=False).encode("utf-8")
        self._reply(status, content, "application/json; charset=utf-8")

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/":
            self._reply(200, (HERE / "web" / "Index.html").read_bytes(), "text/html; charset=utf-8")
        elif url.path in ("/poppins-400.woff2", "/poppins-700.woff2", "/poppins-800.woff2"):
            self._reply(200, (HERE / "static" / url.path[1:]).read_bytes(), "font/woff2")
        elif url.path in ("/api/overview", "/api/room", "/api/questions"):
            try:
                self._json(200, _api(url.path.removeprefix("/api/"), parse_qs(url.query)))
            except ValueError as error:
                self._json(400, {"error": str(error)})
            except (DashboardSourceError, duckdb.Error, OSError):
                logging.exception("Dashboard data request failed")
                self._json(503, {"error": "Local data unavailable. Check the export and DuckDB index."})
        else:
            self.send_error(404)

    def log_request(self, code="-", size="-"):
        self.log_message("%s %s", self.command, code)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8503)
    args = parser.parse_args()
    with HTTPServer(("127.0.0.1", args.port), DashboardHandler) as server:
        print(f"Meeting Room Thermal Deployment Risk: http://127.0.0.1:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
