"""Render the selected room's telemetry, exposure and coverage."""

from collections import defaultdict
from datetime import timedelta

import plotly.graph_objects as go
import streamlit as st

from dashboard.detail_data import load_room_detail


TARGET = "#216486"
PEER = "#32776e"
HOT = "#b64e31"
STATUS = {
    "Observed": "所選時段有讀值",
    "No telemetry": "全天無讀值",
    "Outside window only": "僅所選時段外有讀值",
    "Outside observed span": "超出房間觀測範圍",
}


def _temperature(value):
    return f"{value:.1f}" if value is not None else "—"


def _plot(figure, threshold, key, xlabel="當地時間"):
    figure.add_hline(y=threshold, line_dash="dash", line_color=HOT,
                     annotation_text=f"門檻 {threshold:g} °C", annotation_position="top left")
    figure.update_layout(
        xaxis_title=xlabel, yaxis_title="裝置溫度 (°C)", height=340,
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
        device: f"裝置 {i}" for i, device in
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
        x=[peak["local_time"]], y=[peak["temperature"]], name="峰值",
        mode="markers", marker=dict(color=HOT, size=10, symbol="diamond"),
        hovertemplate="%{x|%H:%M:%S} · %{y:.1f} °C<extra>峰值</extra>",
    ))
    _plot(figure, threshold, "room-peak-trace")
    with st.expander("查看所選當地日期與時段的原始讀值"):
        st.dataframe([
            {
                "裝置": devices[row["device_id"]], "時區": row["zone"],
                "當地時間": row["local_time"], "UTC 時間": row["utc"],
                "裝置溫度 (°C)": row["temperature"],
            }
            for row in detail["trace"]
        ], hide_index=True, width="stretch")
    if detail["events"]:
        st.dataframe([
            {
                "裝置": devices[row["device_id"]],
                "時區": row["zone"],
                "當地起點": row["first_local"],
                "當地終點": row["last_local"],
                "起點 UTC": row["start_utc"],
                "終點 UTC": row["end_utc"],
                "持續分鐘": round(row["minutes"], 2),
                "峰值 (°C)": _temperature(row["peak_c"]),
                "超標讀值數": row["above_readings"],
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
        x=x, y=columns["peer_max_c"], mode="lines", name="同城房間中位數範圍",
        line=dict(width=0), fill="tonexty", fillcolor="rgba(50,119,110,0.18)", hoverinfo="skip",
    ))
    figure.add_trace(go.Scatter(
        x=x, y=columns["peer_median_c"], customdata=columns["peer_count"],
        name="同城房間中位數", mode="lines+markers",
        marker=dict(size=3), line=dict(color=PEER, width=1.5),
        hovertemplate="%{x|%m/%d %H:%M} · %{y:.1f} °C<br>其他房間 %{customdata} 間<extra>%{fullData.name}</extra>",
    ))
    figure.add_trace(go.Scatter(
        x=x, y=columns["target_median_c"], mode="lines+markers",
        marker=dict(size=3), line=dict(color=TARGET, width=1.5), name="所選房間中位數",
    ))
    figure.add_trace(go.Scatter(
        x=x, y=columns["target_max_c"], mode="markers",
        marker=dict(color=TARGET, opacity=0.36, size=3), name="所選房間最高值",
    ))
    _plot(figure, threshold, "room-peer-comparison")


def _coverage_chart(detail, threshold):
    figure = go.Figure()
    for label, rows, color in [
        ("未超標日", [row for row in detail["daily"] if row["target_max_c"] is not None
                     and row["target_max_c"] <= threshold], TARGET),
        ("超標日", detail["hot_days"], HOT),
    ]:
        figure.add_trace(go.Scatter(
            x=[row["day"] for row in rows], y=[row["target_max_c"] for row in rows],
            customdata=[row["window_readings"] for row in rows], name=label,
            mode="markers", marker=dict(color=color, size=6),
            hovertemplate="%{x|%Y-%m-%d} · %{y:.1f} °C<br>時段內讀值 %{customdata} 筆<extra>%{fullData.name}</extra>",
        ))
    first_day = detail["coverage"]["first_day"]
    last_day = detail["coverage"]["last_day"]
    figure.update_xaxes(range=[first_day - timedelta(days=1), last_day + timedelta(days=1)])
    _plot(figure, threshold, "room-recurrence", "當地日期")


def render_room_detail(room, threshold, window, room_aliases=None):
    """Load and show one selected site's room, with exact peak trace on demand."""
    day_key = f"room-date-{room['site_id']}-{room['room_label']}-{window}"
    detail = load_room_detail(room["site_id"], room["room_id"], threshold, window,
                              st.session_state.get(day_key), room_aliases=room_aliases)
    cover = detail["coverage"]
    st.subheader(f"房間明細 · {room['room_label']}")
    if not cover["span_days"]:
        st.info("此房間沒有可定位至當地日期的有效溫度讀值。")
        return
    st.markdown("**觀測覆蓋與超標再發**")
    hot, outside, absent = st.columns(3)
    hot.metric("超標日／有時段讀值日", f"{cover['hot_days']} / {cover['observed_days']}")
    outside.metric("僅時段外有讀值", f"{cover['outside_window_days']} 天")
    absent.metric("全天無讀值", f"{cover['no_telemetry_days']} 天")
    st.caption(
        f"當地有效讀值首末日期為 {cover['first_day']} 至 {cover['last_day']}，"
        f"共 {cover['span_days']} 個日曆日。時段內至少有一筆讀值才計入超標率分母。"
    )
    if detail["coverage_gaps"]:
        with st.expander("查看缺資料日期區間"):
            st.dataframe([
                {"當地起日": row["first_day"], "當地迄日": row["last_day"],
                 "連續日數": row["days"], "覆蓋狀態": STATUS[row["status"]]}
                for row in detail["coverage_gaps"]
            ], hide_index=True, width="stretch")
    if detail["peak"] is None:
        st.info("所選時段沒有有效溫度讀值。")
        return
    _coverage_chart(detail, threshold)
    if detail["hot_days"]:
        with st.expander("查看超標日期"):
            st.dataframe([
                {"當地日期": row["day"], "當日最高 (°C)": _temperature(row["target_max_c"]),
                 "所選時段讀值數": row["window_readings"]}
                for row in detail["hot_days"]
            ], hide_index=True, width="stretch")

    st.markdown("**選定日期的溫度與連續超標**")
    peak = detail["peak"]
    historical = [row["day"] for row in reversed(detail["daily"]) if row["window_readings"]]
    hot_dates = {row["day"] for row in detail["hot_days"]}
    st.selectbox("當地日期", historical, index=historical.index(peak["day"]), key=day_key,
                 format_func=lambda day: f"{day} · 超標" if day in hot_dates else str(day))
    core = detail["peak_event"]
    peak_metric, duration_metric = st.columns(2)
    peak_metric.metric("當日所選時段最高裝置溫度", f"{peak['temperature']:.1f} °C")
    duration_metric.metric("當日峰值事件的連續超標時間",
                           f"{round(core['minutes'], 2):g} 分鐘" if core else "—")
    st.caption(f"當地峰值時間 {peak['local_time']}（{peak['zone']}） · {peak['utc']} UTC")
    st.caption(
        "當地同日、同房間、同裝置、同時區的相鄰讀值均須嚴格高於門檻且相隔至多 15 分鐘。"
        "持續時間為首末超標讀值間的實際經過時間，單筆超標為 0 分鐘。"
    )
    _peak_chart(detail, threshold)

    st.markdown("**所選日期前後各 7 天與同城房間**")
    st.caption(
        f"這 15 天內，其他同城房間有時段讀值 {detail['peers_observed']} / {detail['peers_indexed']} 間。"
        f"峰值前後各 30 分鐘有讀值 {detail['peers_near_peak_observed']} 間，"
        f"其中 {detail['peers_near_peak_hot']} 間超標。"
        "同城依國家、區域及城市配對，缺城市資料時使用同站點。"
    )
    _comparison_chart(detail, threshold)
    with st.expander("查看日期與同城房間的讀值覆蓋"):
        st.dataframe([
            {"當地日期": row["day"], "所選房間覆蓋": STATUS[row["status"]],
             "所選房間讀值數": row["target_readings"],
             "所選房間最高 (°C)": _temperature(row["target_max_c"]),
             "其他房間有讀值數": row["peer_count"],
             "其他房間最高 (°C)": _temperature(row["peer_max_c"])}
            for row in detail["comparison_days"]
        ], hide_index=True, width="stretch")
        if detail["peer_summary"]:
            st.dataframe([
                {"房間": row["room_label"], "有時段讀值日": row["observed_days"],
                 "15 天內最高 (°C)": _temperature(row["max_c"]),
                 "峰值前後 30 分鐘內最高 (°C)": _temperature(row["near_peak_max_c"])}
                for row in detail["peer_summary"]
            ], hide_index=True, width="stretch")
