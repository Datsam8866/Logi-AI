"""Render the selected room's telemetry, exposure and coverage."""

from collections import defaultdict
from datetime import timedelta

import plotly.graph_objects as go
import streamlit as st

from dashboard.detail_data import load_room_detail


TARGET = "#007a6e"
PEER = "#456981"
HOT = "#d63e3e"
STATUS = {
    "Observed": "Readings in selected window",
    "No telemetry": "No Telemetry",
    "Outside window only": "Readings outside selected window only",
    "Outside observed span": "Outside room's observed span",
}


def _temperature(value):
    return f"{value:.1f}" if value is not None else "—"


def _plot(figure, threshold, key, xlabel="Local Time"):
    figure.add_hline(y=threshold, line_dash="dash", line_color=HOT,
                     annotation_text=f"Threshold {threshold:g} °C", annotation_position="top left")
    figure.update_layout(
        xaxis_title=xlabel, yaxis_title="Device Temperature (°C)", height=340,
        legend=dict(orientation="h", y=1.12),
        margin=dict(l=16, r=18, t=42, b=16),
    )
    st.plotly_chart(figure, width="stretch", key=key)


def _peak_chart(detail, threshold):
    peak = detail["peak"]
    traces = defaultdict(list)
    for row in detail["trace"]:
        traces[(row["device_id"], row["zone"])].append(row)
    devices = {
        device: f"Device {i}" for i, device in
        enumerate(dict.fromkeys(device for device, _ in traces), start=1)
    }
    figure = go.Figure()
    for (device, zone), rows in traces.items():
        local_times, temperatures, utc, zones = [], [], [], []
        previous = None
        for row in rows:
            if previous is not None and row["utc"] - previous > timedelta(minutes=15):
                local_times.append(None)
                temperatures.append(None)
                utc.append(None)
                zones.append(None)
            local_times.append(row["local_time"])
            temperatures.append(row["temperature"])
            utc.append(str(row["utc"]))
            zones.append(zone)
            previous = row["utc"]
        figure.add_trace(go.Scatter(
            x=local_times, y=temperatures, customdata=list(zip(utc, zones)),
            name=f"{devices[device]} · {zone}",
            mode="lines+markers", marker=dict(size=4), connectgaps=False,
            hovertemplate=("%{x|%H:%M:%S} · %{y:.1f} °C"
                           "<br>UTC %{customdata[0]}<br>%{customdata[1]}<extra>%{fullData.name}</extra>"),
        ))
    figure.add_trace(go.Scatter(
        x=[peak["local_time"]], y=[peak["temperature"]], name="Peak",
        mode="markers", marker=dict(color=HOT, size=10, symbol="diamond"),
        hovertemplate="%{x|%H:%M:%S} · %{y:.1f} °C<extra>Peak</extra>",
    ))
    _plot(figure, threshold, "room-peak-trace")
    with st.expander("Raw Readings for Selected Date and Window"):
        st.dataframe([
            {
                "Device": devices[row["device_id"]], "Time Zone": row["zone"],
                "Local Time": row["local_time"], "Time (UTC)": row["utc"],
                "Device Temperature (°C)": row["temperature"],
            }
            for row in detail["trace"]
        ], hide_index=True, width="stretch")
    if detail["events"]:
        st.dataframe([
            {
                "Device": devices[row["device_id"]],
                "Time Zone": row["zone"],
                "Local Start": row["first_local"],
                "Local End": row["last_local"],
                "Start (UTC)": row["start_utc"],
                "End (UTC)": row["end_utc"],
                "Duration (min)": round(row["minutes"], 2),
                "Peak (°C)": _temperature(row["peak_c"]),
                "Readings Above Threshold": row["above_readings"],
            }
            for row in detail["events"]
        ], hide_index=True, width="stretch")


def _comparison_chart(detail, threshold):
    bins = detail["comparison_bins"]
    figure = go.Figure()
    # Explicit separators prevent a line from spanning the night in daytime mode.
    x = []
    columns = defaultdict(list)
    previous = None
    keys = ("peer_min_c", "peer_max_c", "peer_median_c", "target_median_c", "target_max_c", "peer_count")
    for row in bins:
        stamp = row["bin_start"]
        if previous is not None and stamp - previous > timedelta(minutes=15):
            x.append(previous + timedelta(minutes=15))
            for key in keys:
                columns[key].append(None)
        x.append(stamp)
        for key in keys:
            columns[key].append(row[key])
        previous = stamp
    figure.add_trace(go.Scatter(
        x=x, y=columns["peer_min_c"], mode="lines",
        line=dict(width=0), showlegend=False, hoverinfo="skip",
    ))
    figure.add_trace(go.Scatter(
        x=x, y=columns["peer_max_c"], mode="lines", name="Range of Peer Room Medians",
        line=dict(width=0), fill="tonexty", fillcolor="rgba(69,105,129,0.18)", hoverinfo="skip",
    ))
    figure.add_trace(go.Scatter(
        x=x, y=columns["peer_median_c"], customdata=columns["peer_count"],
        name="Median Across Peer Rooms", mode="lines+markers",
        marker=dict(size=3), line=dict(color=PEER, width=1.5),
        hovertemplate="%{x|%m/%d %H:%M} · %{y:.1f} °C<br>Peer rooms: %{customdata}<extra>%{fullData.name}</extra>",
    ))
    figure.add_trace(go.Scatter(
        x=x, y=columns["target_median_c"], mode="lines+markers",
        marker=dict(size=3), line=dict(color=TARGET, width=1.5), name="Selected Room Median",
    ))
    figure.add_trace(go.Scatter(
        x=x, y=columns["target_max_c"], mode="markers",
        marker=dict(color=TARGET, opacity=0.36, size=3), name="Selected Room Peak",
    ))
    _plot(figure, threshold, "room-peer-comparison")


def _coverage_chart(detail, threshold):
    figure = go.Figure()
    for label, rows, color in [
        ("Days at or Below Threshold", [row for row in detail["daily"] if row["target_max_c"] is not None
                     and row["target_max_c"] <= threshold], TARGET),
        ("Days Above Threshold", detail["hot_days"], HOT),
    ]:
        figure.add_trace(go.Scatter(
            x=[row["day"] for row in rows], y=[row["target_max_c"] for row in rows],
            customdata=[row["window_readings"] for row in rows], name=label,
            mode="markers", marker=dict(color=color, size=6),
            hovertemplate="%{x|%Y-%m-%d} · %{y:.1f} °C<br>Readings in window: %{customdata}<extra>%{fullData.name}</extra>",
        ))
    first_day = detail["coverage"]["first_day"]
    last_day = detail["coverage"]["last_day"]
    figure.update_xaxes(range=[first_day - timedelta(days=1), last_day + timedelta(days=1)])
    _plot(figure, threshold, "room-recurrence", "Local Date")


def render_room_detail(room, threshold, window, room_aliases=None):
    """Load and show one selected site's room, with exact peak trace on demand."""
    day_key = f"room-date-{room['site_id']}-{room['room_label']}-{window}"
    detail = load_room_detail(room["site_id"], room["room_id"], threshold, window,
                              st.session_state.get(day_key), room_aliases=room_aliases)
    cover = detail["coverage"]
    st.subheader(f"Room Details · {room['room_label']}")
    if not cover["span_days"]:
        st.info("This room has no valid temperature readings with a local date.")
        return
    st.markdown("**Coverage and Recurrence**")
    hot, outside, absent = st.columns(3)
    hot.metric("Days Above Threshold / Observed Days", f"{cover['hot_days']} / {cover['observed_days']}")
    outside.metric("Outside Window Only", f"{cover['outside_window_days']} days")
    absent.metric("No Telemetry", f"{cover['no_telemetry_days']} days")
    st.caption(
        f"Valid readings span {cover['first_day']} to {cover['last_day']} local time "
        f"({cover['span_days']} calendar days). Rates include only days with at least one reading in the selected window."
    )
    if detail["coverage_gaps"]:
        with st.expander("Coverage Gaps"):
            st.dataframe([
                {"First Local Date": row["first_day"], "Last Local Date": row["last_day"],
                 "Consecutive Days": row["days"], "Coverage Status": STATUS[row["status"]]}
                for row in detail["coverage_gaps"]
            ], hide_index=True, width="stretch")
    if detail["peak"] is None:
        st.info("No valid temperature readings in the selected window.")
        return
    _coverage_chart(detail, threshold)
    if detail["hot_days"]:
        with st.expander("Dates Above Threshold"):
            st.dataframe([
                {"Local Date": row["day"], "Daily Peak (°C)": _temperature(row["target_max_c"]),
                 "Readings in Window": row["window_readings"]}
                for row in detail["hot_days"]
            ], hide_index=True, width="stretch")

    st.markdown("**Selected Date Temperature Trend**")
    peak = detail["peak"]
    historical = [row["day"] for row in reversed(detail["daily"]) if row["window_readings"]]
    hot_dates = {row["day"] for row in detail["hot_days"]}
    st.selectbox("Local Date", historical, index=historical.index(peak["day"]), key=day_key,
                 format_func=lambda day: f"{day} · Above Threshold" if day in hot_dates else str(day))
    core = detail["peak_event"]
    peak_metric, duration_metric = st.columns(2)
    peak_metric.metric("Peak Device Temperature on Selected Date", f"{peak['temperature']:.1f} °C")
    duration_metric.metric("Peak Event Duration",
                           f"{round(core['minutes'], 2):g} min" if core else "—")
    st.caption(f"Local peak: {peak['local_time']} ({peak['zone']}) · {peak['utc']} UTC")
    st.caption(
        "An event groups consecutive above-threshold readings on the same local date, in the same room, device, and time zone, with gaps of at most 15 minutes. "
        "Duration is elapsed time between the first and last above-threshold readings. One reading has a duration of 0 minutes."
    )
    _peak_chart(detail, threshold)

    st.markdown("**Peer Room Comparison · Seven Days Either Side**")
    st.caption(
        f"Over these 15 days, {detail['peers_observed']} of {detail['peers_indexed']} peer rooms had readings in the selected window. "
        f"Within 30 minutes on either side of the peak, {detail['peers_near_peak_observed']} peer rooms had readings "
        f"and {detail['peers_near_peak_hot']} exceeded the threshold. "
        "Peer rooms are matched by country, region, and city, or by site when the city is missing."
    )
    _comparison_chart(detail, threshold)
    with st.expander("Daily and Peer Room Coverage"):
        st.dataframe([
            {"Local Date": row["day"], "Selected Room Coverage": STATUS[row["status"]],
             "Selected Room Readings": row["target_readings"],
             "Selected Room Peak (°C)": _temperature(row["target_max_c"]),
             "Peer Rooms with Readings": row["peer_count"],
             "Peer Room Peak (°C)": _temperature(row["peer_max_c"])}
            for row in detail["comparison_days"]
        ], hide_index=True, width="stretch")
        if detail["peer_summary"]:
            st.dataframe([
                {"Room": row["room_label"], "Observed Days in Window": row["observed_days"],
                 "15-Day Peak (°C)": _temperature(row["max_c"]),
                 "Peak Within ±30 Min (°C)": _temperature(row["near_peak_max_c"])}
                for row in detail["peer_summary"]
            ], hide_index=True, width="stretch")
