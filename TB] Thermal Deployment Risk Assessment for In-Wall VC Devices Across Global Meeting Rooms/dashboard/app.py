"""Local Streamlit entry point for the meeting-room thermal risk dashboard."""

import duckdb
import streamlit as st

from dashboard.data import DashboardSourceError, load_dashboard
from dashboard.questions import render_questions
from dashboard.room_detail import render_room_detail
from dashboard.world_map import render_world_map, room_share

WINDOW_LABELS = {
    "daytime": "日間 · 當地 08:00–20:00",
    "all-hours": "全時段 · 當地 00:00–24:00",
}


def _number(value, decimals=0, unit=""):
    return "—" if value is None else f"{value:,.{decimals}f}{unit}"


def _site_label(row):
    location = " · ".join(dict.fromkeys(value for value in (row["city"], row["region"]) if value))
    return f"{location or row['country']} · 場址 {row['site_id']}"


def _rate(affected, observed):
    return 100 * affected / observed if observed else None


def _percentage(value):
    decimals = 3 if value is not None and 0 < value < 1 else 1
    return _number(value, decimals, "%")


def _summary(summary, threshold, scope):
    st.subheader(f"{scope}熱風險摘要")
    rooms = summary["observed_rooms"]
    room_days = summary["observed_room_days"]
    affected_rooms = summary["affected_rooms"]
    affected_days = summary["affected_room_days"]
    cards = st.columns(4)
    cards[0].metric("超標房間比例", _percentage(room_share(summary)))
    cards[0].caption(f"{affected_rooms:,} / {rooms:,} 間有觀測的房間")
    cards[1].metric("超標房間日比例", _percentage(_rate(affected_days, room_days)))
    cards[1].caption(f"{affected_days:,} / {room_days:,} 個有觀測的房間日")
    cards[2].metric("超標場址", _number(summary["affected_sites"], unit=" 處"))
    cards[2].caption(f"{summary['affected_sites']:,} / {summary['observed_sites']:,} 處有觀測的場址")
    cards[3].metric("裝置溫度峰值", _number(summary["peak_c"], 1, " °C"))
    cards[3].caption("所選時段的最高單筆讀值")
    st.caption(
        f"範圍內最長單次超標事件 {_number(summary['longest_minutes'], 0, ' 分鐘')}。"
        f"房間日以房間與當地日期計。至少一次連續 >{threshold} °C 達 60 分鐘的房間日有 "
        f"{summary['room_days_ge_60']:,} 個，達 120 分鐘的有 {summary['room_days_ge_120']:,} 個。"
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
    peak_shortcut, recurrence_shortcut = st.columns(2)
    with peak_shortcut:
        st.button("查看全球最高溫房間", on_click=_choose_room, args=(peak_room,), width="stretch")
        st.caption(
            f"{peak_room['city']} · {peak_room['room_label']} · "
            f"{_number(peak_room['peak_c'], 1, ' °C')} · {peak_room['peak_date']}"
        )
    with recurrence_shortcut:
        st.button(
            "查看全球最常超標房間", on_click=_choose_room, args=(recurring_room,),
            disabled=recurring_room is None, width="stretch",
        )
        if recurring_room is None:
            st.caption("所選條件下沒有超標房間。")
        else:
            st.caption(
                f"{recurring_room['city']} · {recurring_room['room_label']} · "
                f"{recurring_room['affected_room_days']:,} / {recurring_room['observed_room_days']:,} 個房間日"
            )


def _rankings(rows, level, *, room_scope=None):
    if not rows:
        return
    counts = {"affected_room_days": "超標房間日", "longest_minutes": "最長超標事件"}
    if level != "room":
        counts = {"affected_rooms": "超標房間數", **counts}
    sorts = {**counts, "peak_c": "裝置溫度峰值"}
    sort_key = st.selectbox("排列依據", list(sorts), format_func=sorts.__getitem__, key=f"sort_{level}")
    ranked = sorted(rows, key=lambda row: (row[sort_key] is not None, row[sort_key] or 0), reverse=True)
    table = []
    for row in ranked:
        if level == "room":
            display = {"房間": row["room_label"]}
        else:
            name = (
                f"{row['country']} ({row['country_code']})" if level == "country" else _site_label(row)
            )
            display = {
                "國家／地區" if level == "country" else "場址": name,
                "超標房間": row["affected_rooms"],
                "觀測房間": row["observed_rooms"],
                "超標房間 (%)": room_share(row),
            }
        display.update({
            "超標房間日": row["affected_room_days"],
            "觀測房間日": row["observed_room_days"],
            "≥60 分鐘房間日": row["room_days_ge_60"],
            "≥120 分鐘房間日": row["room_days_ge_120"],
            "最長超標 (分鐘)": row["longest_minutes"],
            "峰值 (°C)": row["peak_c"],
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

        st.caption("可直接選取房間表格中的一列來開啟明細。")
        selection = {"key": table_key, "selection_mode": "single-row", "on_select": select_room_row}

    st.dataframe(
        table,
        hide_index=True,
        width="stretch",
        column_config={
            "超標房間 (%)": st.column_config.NumberColumn(format="%.3f"),
            "最長超標 (分鐘)": st.column_config.NumberColumn(format="%.0f"),
            "峰值 (°C)": st.column_config.NumberColumn(format="%.1f"),
        },
        **selection,
    )


def _browse(data, threshold, window):
    countries = {row["country_code"]: row for row in data["countries"] if row["observed_rooms"]}
    sites = data["sites"]
    rooms = data["rooms"]
    if st.session_state.get("country_choice") not in countries:
        _choose_country(None)

    current_country = st.session_state.get("country_choice")
    if current_country is None:
        st.subheader("各國超標房間比例")
    else:
        heading, reset = st.columns([3, 1])
        heading.subheader(f"{countries[current_country]['country']} · 場址熱風險")
        reset.button("返回全球地圖", on_click=_choose_country, args=(None,), width="stretch")
    render_world_map(
        list(countries.values()), sites, current_country, st.session_state.get("site_choice"),
        _choose_country, _choose_site,
    )
    st.caption("底圖來源為 Natural Earth。")

    st.subheader("查看場址與房間")
    _shortcuts(rooms)
    country_column, site_column, room_column = st.columns(3)
    with country_column:
        country = st.selectbox(
            "國家／地區",
            sorted(countries, key=lambda code: countries[code]["country"]),
            index=None,
            placeholder="全球",
            key="country_choice",
            format_func=lambda code: f"{countries[code]['country']} ({code})",
            on_change=_clear_site,
        )

    country_sites = {row["site_id"]: row for row in sites if row["country_code"] == country}
    if st.session_state.get("site_choice") not in country_sites:
        _clear_site()
    with site_column:
        site_id = st.selectbox(
            "場址",
            sorted(country_sites, key=lambda site_id: _site_label(country_sites[site_id])),
            index=None,
            placeholder="請先選擇國家" if country is None else "國家內所有場址",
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
    with room_column:
        room_id = st.selectbox(
            "房間",
            sorted(site_rooms, key=lambda room_id: site_rooms[room_id]["room_label"]),
            index=None,
            placeholder="請先選擇場址" if site_id is None else "場址內所有房間",
            disabled=site_id is None,
            key="room_choice",
            format_func=lambda value: site_rooms[value]["room_label"],
        )

    if site_id is not None:
        st.markdown("**場址內房間排名**")
        if site_rooms:
            chosen = site_rooms.get(room_id)
            _rankings(
                site_rooms.values(), "room",
                room_scope=(site_id, window, threshold, chosen["room_label"] if chosen else None),
            )
        else:
            st.info("這個場址在所選時段沒有房間讀值。")
    elif country is not None:
        st.markdown("**國家內場址排名**")
        _rankings(country_sites.values(), "site")
    else:
        st.markdown("**全球國家／地區排名**")
        _rankings(countries.values(), "country")
    return countries.get(country), country_sites.get(site_id), site_rooms.get(room_id)


def main():
    st.set_page_config(page_title="會議室設備熱風險", layout="wide")
    st.title("會議室設備熱風險")
    st.caption(
        "涵蓋 Logitech 與外部場址的嵌牆式視訊設備。溫度為裝置遙測讀值，環境溫度須另行量測。"
    )
    with st.sidebar:
        st.header("篩選條件")
        threshold = st.radio("溫度門檻", (35, 30), format_func=lambda value: f">{value} °C")
        window = st.radio("觀測時段", tuple(WINDOW_LABELS), format_func=WINDOW_LABELS.__getitem__)
        st.caption("日間包含 08:00，至 20:00 前。時間依每筆讀值的當地時區換算。")
    try:
        data = load_dashboard(threshold, window)
    except DashboardSourceError as error:
        st.error(str(error))
        st.info("請在專案資料夾執行 `python thermal_query.py build` 建立或更新本機索引。")
        return
    except (duckdb.Error, OSError):
        st.error("無法讀取本機溫度資料。請確認索引及原始匯出檔可用後重新整理。")
        return

    provenance = data["provenance"]
    st.caption(
        f"此時段有觀測的當地日期 {provenance['first_local_date']} 至 {provenance['last_local_date']}"
        f"  ·  {WINDOW_LABELS[window]}  ·  裝置溫度 >{threshold} °C"
    )
    if not data["summary"]["observed_rooms"]:
        st.info("這個時段沒有觀測資料。")
        return
    summary_area = st.container()
    country, site, room = _browse(data, threshold, window)
    with summary_area:
        if site is not None:
            _summary(site, threshold, f"{_site_label(site)} · ")
        elif country is not None:
            _summary(country, threshold, f"{country['country']} · ")
        else:
            _summary(data["summary"], threshold, "全球")
    with st.expander("Mike 問題"):
        render_questions(
            data, threshold, window, country["country_code"] if country else None,
            site["site_id"] if site else None,
        )
    if room is not None:
        room_aliases = {(row["country_code"], row["room_id"]): row["room_label"] for row in data["rooms"]}
        render_room_detail(room, threshold, window, room_aliases=room_aliases)


if __name__ == "__main__":
    main()
