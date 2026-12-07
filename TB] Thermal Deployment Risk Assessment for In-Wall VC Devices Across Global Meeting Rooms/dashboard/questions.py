"""Supplementary tables for the questions behind the executive summary."""

import pandas as pd
import streamlit as st


def coverage_by_site(all_days, selected_days, sites):
    """Count days within each room/site's first and last local observations."""
    keys = ["site_id", "room_id"]
    entries = all_days.loc[all_days.site_id.isin(sites)]
    spans = entries.groupby(keys).day.agg(["min", "max", "count"])
    spans["span"] = (pd.to_datetime(spans["max"]) - pd.to_datetime(spans["min"])).dt.days + 1
    spans["before"] = (pd.to_datetime(spans["min"]) - pd.Timestamp(all_days.day.min())).dt.days
    spans["after"] = (pd.Timestamp(all_days.day.max()) - pd.to_datetime(spans["max"])).dt.days
    spans["missing"] = spans["span"] - spans["count"]
    spans["observed"] = selected_days.groupby(keys).size().reindex(spans.index, fill_value=0)
    spans["outside"] = spans["count"] - spans["observed"]
    cols = ["before", "after", "span", "missing", "outside", "observed"]
    return spans.groupby(level="site_id")[cols].sum()


def show_rates(rows, geography):
    columns = {
        "observed_rooms": "觀測房間", "affected_rooms": "超標房間",
        "affected_room_pct": "超標房間 (%)", "observed_room_days": "觀測房間日",
        "affected_room_days": "超標房間日", "affected_room_day_pct": "超標房間日 (%)",
        "room_days_ge_60": "持續 ≥1 小時的房間日", "room_days_ge_120": "持續 ≥2 小時的房間日",
        "longest_minutes": "最長事件 (分鐘)",
    }
    fields = geography | columns
    table = pd.DataFrame(rows).reindex(columns=fields).rename(columns=fields)
    st.dataframe(table, hide_index=True, width="stretch")


def render_questions(data, threshold, window, country, site_id):
    choices = ["各站點的超標率", "各國的超標率", "每間房反覆熱了幾天", "一次超標持續多久",
               "每個站點有多少資料缺口", "印度、台灣與馬來西亞的資料足夠嗎"]
    question = st.selectbox("選擇想回答的問題", choices, key="mike_question")
    sites = [s for s in data["sites"] if (not country or s["country_code"] == country)
             and (site_id is None or s["site_id"] == site_id)]
    site_ids = {s["site_id"] for s in sites}
    site_names = {s["site_id"]: f'{s["country_code"]} · {s["city"] or "—"} · S{s["site_id"]:03d}' for s in sites}
    if question == choices[0]:
        show_rates(sites, {"country_code": "國別", "city": "城市", "site_id": "站點編號"})
    elif question == choices[1]:
        st.caption("全球所有有觀測的國家，沿用目前門檻與時段。")
        show_rates(data["countries"], {"country_code": "國別", "country": "國家"})
    elif question == choices[5]:
        st.caption("區域比較固定顯示三地，沿用目前門檻與時段。")
        countries = {r["country_code"]: r for r in data["countries"]}
        rows = []
        for code, name in [("IN", "印度"), ("TW", "台灣"), ("MY", "馬來西亞")]:
            row = countries.get(code, {})
            rows.append({"地區": name, "觀測房間": row.get("observed_rooms", 0),
                         "觀測房間日": row.get("observed_room_days", 0),
                         "超標房間日": row.get("affected_room_days"),
                         "超標房間日 (%)": row.get("affected_room_day_pct")})
        st.dataframe(rows, hide_index=True, width="stretch")
        st.write("目前資料只記錄設備溫度。判斷空調故障時的室溫與持續時間，需要同地點、同時段的室溫量測與空調運轉或故障紀錄。優先向台灣 Facilities 蒐集資料。")
    else:
        days = data["room_days"]
        selected = days.loc[days.site_id.isin(site_ids)]
        if question == choices[4]:
            coverage = coverage_by_site(data["all_hours_room_days"], selected, site_ids).reset_index()
            coverage["site_id"] = coverage["site_id"].map(site_names)
            st.caption("以匯出資料的完整當地日曆範圍為基準。每房依首末讀值界定觀測期，各站點加總房間日。實際啟用日期須查部署紀錄。")
            st.dataframe(coverage.rename(columns={"site_id": "站點", "before": "首筆前", "after": "末筆後",
                "span": "觀測期內", "missing": "期內無遙測", "outside": "僅有時段外讀值",
                "observed": "時段內有觀測"}), hide_index=True, width="stretch")
            return
        unique = selected.groupby(["room_id", "day"], as_index=False).agg(
            peak_c=("peak_c", "max"), longest_minutes=("longest_minutes", "max"))
        hot = unique.loc[unique.peak_c > threshold]
        if question == choices[3]:
            if hot.empty:
                st.info("目前選取範圍沒有觀測到超標事件。")
                return
            longest = hot.longest_minutes
            st.write(f"每個超標房間日取最長的單次事件，中位數為 **{longest.median():g} 分鐘**。")
            minutes = [0, 15, 30, 60, 120, 180, 240, 360, 480, 600]
            counts = [int(longest.ge(value).sum()) for value in minutes]
            st.dataframe(pd.DataFrame({"至少持續 (分鐘)": minutes, "房間日": counts,
                "占超標房間日 (%)": [round(n * 100 / len(hot), 2) for n in counts]}),
                hide_index=True, width="stretch")
            st.caption("各列為累計門檻。同一事件的相鄰超標讀值最多相隔 15 分鐘，孤立讀值的可觀測持續時間為 0 分鐘。")
            return
        labels = {r["room_id"]: r["room_label"] for r in data["rooms"] if r["site_id"] in site_ids}
        observed = unique.groupby("room_id").size().rename("觀測天數")
        counts = hot.groupby("room_id").size().reindex(observed.index, fill_value=0).rename("超標天數")
        bins = counts.value_counts().sort_index().rename_axis("超標天數").rename("房間數")
        hot_counts = counts[counts > 0]
        if not hot_counts.empty:
            share = hot_counts.nlargest(3).sum() * 100 / hot_counts.sum()
            st.write(f"受影響房間的超標天數中位數為 **{hot_counts.median():g} 天**。"
                     f"超標天數最多的 {min(3, len(hot_counts))} 間占超標房間日 **{share:.1f}%**。")
        st.dataframe(bins.reset_index(), hide_index=True, width="stretch")
        table = pd.concat([observed, counts], axis=1).sort_values("超標天數", ascending=False)
        table.insert(0, "房間", table.index.map(labels))
        st.dataframe(table.reset_index(drop=True), hide_index=True, width="stretch")
