"""Local Streamlit entry point for the meeting-room thermal risk dashboard."""

import duckdb
import streamlit as st

from dashboard.data import DashboardSourceError, load_dashboard
from dashboard.questions import render_questions
from dashboard.room_detail import render_room_detail
from dashboard.world_map import render_world_map, room_share

WINDOW_LABELS = {
    "daytime": "Daytime · Local 08:00–20:00",
    "all-hours": "All hours · Local 00:00–24:00",
}

DASHBOARD_STYLE = """
<style>
    [data-testid="stHeader"] { border-top: 4px solid #0dfdcf; }
    .stMainBlockContainer { max-width: 1440px; padding-top: 3.75rem; }
    [data-testid="stMetricValue"] { font-size: clamp(1.5rem, 2.8vw, 2.15rem); font-weight: 800; color: #00978a; }
    [data-testid="stMetricLabel"] p { white-space: normal; font-size: .82rem; font-weight: 600; }
    [data-testid="stCaptionContainer"] p { font-size: .85rem; }
    @media (max-width: 900px) {
        .st-key-dashboard-explorer [data-testid="stHorizontalBlock"] {
            display: grid; grid-template-columns: minmax(0, 1fr);
        }
        .st-key-dashboard-explorer [data-testid="stColumn"] { width: 100%; min-width: 0; }
    }
    @media (max-width: 760px) {
        .st-key-dashboard-summary [data-testid="stHorizontalBlock"] {
            display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
        }
        .st-key-dashboard-summary [data-testid="stColumn"] { width: 100%; min-width: 0; }
    }
</style>
"""


def _number(value, decimals=0, unit=""):
    return "—" if value is None else f"{value:,.{decimals}f}{unit}"


def _site_label(row):
    location = " · ".join(dict.fromkeys(value for value in (row["city"], row["region"]) if value))
    return f"{location or row['country']} · Site {row['site_id']}"


def _rate(affected, observed):
    return 100 * affected / observed if observed else None


def _percentage(value):
    decimals = 3 if value is not None and 0 < value < 1 else 1
    return _number(value, decimals, "%")


def _summary(summary, threshold, scope):
    st.subheader(f"{scope} Thermal Risk Summary")
    rooms = summary["observed_rooms"]
    room_days = summary["observed_room_days"]
    affected_rooms = summary["affected_rooms"]
    affected_days = summary["affected_room_days"]
    columns = st.container(key="dashboard-summary").columns(4)
    cards = [column.container(border=True) for column in columns]
    cards[0].metric("Rooms Above Threshold", _percentage(room_share(summary)))
    cards[0].caption(f"{affected_rooms:,} / {rooms:,} observed rooms")
    cards[1].metric("Room-Days Above Threshold", _percentage(_rate(affected_days, room_days)))
    cards[1].caption(f"{affected_days:,} / {room_days:,} observed room-days")
    cards[2].metric("Sites Above Threshold", _number(summary["affected_sites"]))
    cards[2].caption(f"{summary['affected_sites']:,} / {summary['observed_sites']:,} observed sites")
    cards[3].metric("Peak Device Temperature", _number(summary["peak_c"], 1, " °C"))
    cards[3].caption("Highest reading in the selected window")
    with st.expander("Event Duration and Definitions"):
        st.caption(
            f"Longest observed event: {_number(summary['longest_minutes'], 0, ' min')}. "
            f"Counts of room-days with a continuous event above {threshold} °C: "
            f"{summary['room_days_ge_60']:,} at 60+ min and {summary['room_days_ge_120']:,} at 120+ min. "
            "A room-day is one room on one local date."
        )


def _clear_room():
    st.session_state["room_choice"] = None


def _clear_site():
    st.session_state["site_choice"] = None
    _clear_room()


def _choose_country(code):
    if st.session_state.get("country_choice") != code:
        st.session_state["country_choice"] = code
        _clear_site()


def _choose_site(site_id):
    if st.session_state.get("site_choice") != site_id:
        st.session_state["site_choice"] = site_id
        _clear_room()


def _choose_room(room):
    st.session_state["country_choice"] = room["country_code"]
    st.session_state["site_choice"] = room["site_id"]
    st.session_state["room_choice"] = room["room_id"]


def _shortcuts(rooms):
    observed = [room for room in rooms if room["peak_c"] is not None]
    if not observed:
        return
    affected = [room for room in rooms if room["affected_room_days"]]
    peak_room = max(observed, key=lambda row: (row["peak_c"], row["affected_room_days"]))
    recurring_room = max(
        affected,
        key=lambda row: (row["affected_room_days"], row["longest_minutes"] or 0, row["peak_c"]),
        default=None,
    )
    st.button("View Hottest Room Globally", on_click=_choose_room, args=(peak_room,), width="stretch")
    st.caption(
        f"{peak_room['city']} · {peak_room['room_label']} · "
        f"{_number(peak_room['peak_c'], 1, ' °C')} · {peak_room['peak_date']}"
    )
    st.button(
        "View Most Frequently Above Threshold", on_click=_choose_room, args=(recurring_room,),
        disabled=recurring_room is None, width="stretch",
    )
    if recurring_room is None:
        st.caption("No rooms exceeded the threshold for these filters.")
    else:
        st.caption(
            f"{recurring_room['city']} · {recurring_room['room_label']} · "
            f"{recurring_room['affected_room_days']:,} / {recurring_room['observed_room_days']:,} room-days"
        )


def _rankings(rows, level, *, room_scope=None):
    if not rows:
        return
    counts = {"affected_room_days": "Room-Days Above Threshold", "longest_minutes": "Longest Event"}
    if level != "room":
        counts = {"affected_rooms": "Rooms Above Threshold", **counts}
    sorts = {**counts, "peak_c": "Peak Device Temperature"}
    sort_key = st.selectbox("Sort by", list(sorts), format_func=sorts.__getitem__, key=f"sort_{level}")
    ranked = sorted(rows, key=lambda row: (row[sort_key] is not None, row[sort_key] or 0), reverse=True)
    table = []
    for row in ranked:
        if level == "room":
            display = {"Room": row["room_label"]}
        else:
            name = (
                f"{row['country']} ({row['country_code']})" if level == "country" else _site_label(row)
            )
            display = {
                "Country / Region" if level == "country" else "Site": name,
                "Rooms Above Threshold": row["affected_rooms"],
                "Observed Rooms": row["observed_rooms"],
                "Rooms Above Threshold (%)": room_share(row),
            }
        display.update({
            "Room-Days Above Threshold": row["affected_room_days"],
            "Observed Room-Days": row["observed_room_days"],
            "Room-Days with Events ≥60 Min": row["room_days_ge_60"],
            "Room-Days with Events ≥120 Min": row["room_days_ge_120"],
            "Longest Event (min)": row["longest_minutes"],
            "Peak (°C)": row["peak_c"],
        })
        table.append(display)
    selection = {}
    if room_scope is not None:
        site_id, window, threshold, selected = room_scope
        table_key = f"room-ranking-{site_id}-{window}-{threshold}-{sort_key}-{selected or 'all'}"

        def select_room_row():
            selected_rows = st.session_state[table_key]["selection"]["rows"]
            if selected_rows:
                _choose_room(ranked[selected_rows[0]])

        st.caption("Select a row to open room details.")
        selection = {"key": table_key, "selection_mode": "single-row", "on_select": select_room_row}

    st.dataframe(
        table,
        hide_index=True,
        width="stretch",
        column_config={
            "Rooms Above Threshold (%)": st.column_config.NumberColumn(format="%.3f"),
            "Longest Event (min)": st.column_config.NumberColumn(format="%.0f"),
            "Peak (°C)": st.column_config.NumberColumn(format="%.1f"),
        },
        **selection,
    )


def _browse(data, threshold, window):
    countries = {row["country_code"]: row for row in data["countries"] if row["observed_rooms"]}
    sites = data["sites"]
    rooms = data["rooms"]
    if st.session_state.get("country_choice") not in countries:
        _choose_country(None)

    map_column, controls_column = st.container(key="dashboard-explorer").columns([1.75, 1], gap="medium")
    with map_column.container(border=True):
        current_country = st.session_state.get("country_choice")
        if current_country is None:
            st.subheader("Rooms Above Threshold by Country")
        else:
            st.subheader(f"{countries[current_country]['country']} · Site Thermal Risk")
            st.button("Back to Global Map", on_click=_choose_country, args=(None,))
        render_world_map(
            list(countries.values()), sites, current_country, st.session_state.get("site_choice"),
            _choose_country, _choose_site,
        )
        st.caption("Basemap by Natural Earth.")

    with controls_column.container(border=True):
        st.subheader("Explore Sites and Rooms")
        country = st.selectbox(
            "Country / Region",
            sorted(countries, key=lambda code: countries[code]["country"]),
            index=None,
            placeholder="Global",
            key="country_choice",
            format_func=lambda code: f"{countries[code]['country']} ({code})",
            on_change=_clear_site,
        )

        country_sites = {row["site_id"]: row for row in sites if row["country_code"] == country}
        if st.session_state.get("site_choice") not in country_sites:
            _clear_site()
        site_id = st.selectbox(
            "Site",
            sorted(country_sites, key=lambda site_id: _site_label(country_sites[site_id])),
            index=None,
            placeholder="Select a country first" if country is None else "All sites in country",
            disabled=country is None,
            key="site_choice",
            format_func=lambda value: _site_label(country_sites[value]),
            on_change=_clear_room,
        )

        site_rooms = {
            row["room_id"]: row for row in rooms if row["site_id"] == site_id and row["observed_room_days"]
        }
        if st.session_state.get("room_choice") not in site_rooms:
            _clear_room()
        room_id = st.selectbox(
            "Room",
            sorted(site_rooms, key=lambda room_id: site_rooms[room_id]["room_label"]),
            index=None,
            placeholder="Select a site first" if site_id is None else "All rooms at site",
            disabled=site_id is None,
            key="room_choice",
            format_func=lambda value: site_rooms[value]["room_label"],
        )
        _shortcuts(rooms)

    if site_id is not None:
        with st.expander("Room Rankings"):
            if site_rooms:
                chosen = site_rooms.get(room_id)
                _rankings(
                    site_rooms.values(), "room",
                    room_scope=(site_id, window, threshold, chosen["room_label"] if chosen else None),
                )
            else:
                st.info("No room readings at this site in the selected window.")
    elif country is not None:
        with st.expander("Site Rankings"):
            _rankings(country_sites.values(), "site")
    else:
        with st.expander("Country and Region Rankings"):
            _rankings(countries.values(), "country")
    return countries.get(country), country_sites.get(site_id), site_rooms.get(room_id)


def main():
    st.set_page_config(page_title="Meeting Room Thermal Deployment Risk", layout="wide",
                       initial_sidebar_state="expanded")
    st.html(DASHBOARD_STYLE)
    st.title("Meeting Room Thermal Deployment Risk")
    st.caption(
        "Historical device temperatures for in-wall video conferencing systems at Logitech and external sites. "
        "Room ambient temperature requires separate measurements."
    )
    with st.sidebar:
        st.header("Filters")
        threshold = st.radio("Temperature Threshold", (35, 30), format_func=lambda value: f">{value} °C")
        window = st.radio("Observation Window", tuple(WINDOW_LABELS), format_func=WINDOW_LABELS.__getitem__)
        st.caption("Daytime includes 08:00 and ends before 20:00. Each reading uses its recorded local time zone.")
    try:
        data = load_dashboard(threshold, window)
    except DashboardSourceError as error:
        st.error(str(error))
        st.info("Run `python thermal_query.py build` from the project folder to create or update the local index.")
        return
    except (duckdb.Error, OSError):
        st.error("Unable to read local temperature data. Check the index and source export, then refresh.")
        return

    provenance = data["provenance"]
    st.caption(
        f"Observed local dates: {provenance['first_local_date']} to {provenance['last_local_date']}"
        f"  ·  {WINDOW_LABELS[window]}  ·  Device temperature >{threshold} °C"
    )
    if not data["summary"]["observed_rooms"]:
        st.info("No observations in the selected window.")
        return
    summary_area = st.container()
    country, site, room = _browse(data, threshold, window)
    with summary_area:
        if site is not None:
            _summary(site, threshold, f"{_site_label(site)} ·")
        elif country is not None:
            _summary(country, threshold, f"{country['country']} ·")
        else:
            _summary(data["summary"], threshold, "Global")
    if room is not None:
        room_aliases = {(row["country_code"], row["room_id"]): row["room_label"] for row in data["rooms"]}
        render_room_detail(room, threshold, window, room_aliases=room_aliases)
    with st.expander("Engineering Questions"):
        render_questions(
            data, threshold, window, country["country_code"] if country else None,
            site["site_id"] if site else None,
        )


if __name__ == "__main__":
    main()
