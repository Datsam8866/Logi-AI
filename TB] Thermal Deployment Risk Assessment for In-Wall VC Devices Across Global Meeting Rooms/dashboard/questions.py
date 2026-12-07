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
        "observed_rooms": "Observed Rooms", "affected_rooms": "Rooms Above Threshold",
        "affected_room_pct": "Rooms Above Threshold (%)", "observed_room_days": "Observed Room-Days",
        "affected_room_days": "Room-Days Above Threshold", "affected_room_day_pct": "Room-Days Above Threshold (%)",
        "room_days_ge_60": "Room-Days with Events ≥1 Hr", "room_days_ge_120": "Room-Days with Events ≥2 Hr",
        "longest_minutes": "Longest Event (min)",
    }
    fields = geography | columns
    table = pd.DataFrame(rows).reindex(columns=fields).rename(columns=fields)
    st.dataframe(table, hide_index=True, width="stretch")


def render_questions(data, threshold, window, country, site_id):
    choices = ["How often did sites exceed the threshold?", "How often did countries exceed the threshold?", "How many days did each room exceed the threshold?", "How long did exceedance events last?",
               "How much telemetry is missing at each site?", "How much data is available for India, Taiwan, and Malaysia?"]
    question = st.selectbox("Choose a Question", choices, key="mike_question")
    sites = [s for s in data["sites"] if (not country or s["country_code"] == country)
             and (site_id is None or s["site_id"] == site_id)]
    site_ids = {s["site_id"] for s in sites}
    site_names = {s["site_id"]: f'{s["country_code"]} · {s["city"] or "—"} · S{s["site_id"]:03d}' for s in sites}
    if question == choices[0]:
        show_rates(sites, {"country_code": "Country Code", "city": "City", "site_id": "Site ID"})
    elif question == choices[1]:
        st.caption("Includes every country with observations in the selected window.")
        show_rates(data["countries"], {"country_code": "Country Code", "country": "Country"})
    elif question == choices[5]:
        st.caption("The regional comparison uses the selected threshold and window.")
        countries = {r["country_code"]: r for r in data["countries"]}
        rows = []
        for code, name in [("IN", "India"), ("TW", "Taiwan"), ("MY", "Malaysia")]:
            row = countries.get(code, {})
            rows.append({"Region": name, "Observed Rooms": row.get("observed_rooms", 0),
                         "Observed Room-Days": row.get("observed_room_days", 0),
                         "Room-Days Above Threshold": row.get("affected_room_days"),
                         "Room-Days Above Threshold (%)": row.get("affected_room_day_pct")})
        st.dataframe(rows, hide_index=True, width="stretch")
        st.write("The export measures device temperature. Assessing room temperature during an HVAC outage requires matching ambient measurements and HVAC logs. Taiwan Facilities is the first contact for additional data.")
    else:
        days = data["room_days"]
        selected = days.loc[days.site_id.isin(site_ids)]
        if question == choices[4]:
            coverage = coverage_by_site(data["all_hours_room_days"], selected, site_ids).reset_index()
            coverage["site_id"] = coverage["site_id"].map(site_names)
            st.caption("Coverage uses the local calendar range of the export. Each room's first and last readings define its observed span. Site counts sum room-days. Use deployment records to verify activation dates.")
            st.dataframe(coverage.rename(columns={"site_id": "Site", "before": "Before First Reading", "after": "After Last Reading",
                "span": "Within Observed Span", "missing": "No Telemetry Within Span", "outside": "Outside Window Only",
                "observed": "Observed in Window"}), hide_index=True, width="stretch")
            return
        unique = selected.groupby(["room_id", "day"], as_index=False).agg(
            peak_c=("peak_c", "max"), longest_minutes=("longest_minutes", "max"))
        hot = unique.loc[unique.peak_c > threshold]
        if question == choices[3]:
            if hot.empty:
                st.info("No exceedance events were observed in the selected scope.")
                return
            longest = hot.longest_minutes
            st.write(f"The median of the longest event on each affected room-day was **{longest.median():g} min**.")
            minutes = [0, 15, 30, 60, 120, 180, 240, 360, 480, 600]
            counts = [int(longest.ge(value).sum()) for value in minutes]
            st.dataframe(pd.DataFrame({"Duration at Least (min)": minutes, "Room-Days": counts,
                "Share of Affected Room-Days (%)": [round(n * 100 / len(hot), 2) for n in counts]}),
                hide_index=True, width="stretch")
            st.caption("Counts are cumulative. Readings in the same event are at most 15 minutes apart. An isolated reading has an observed duration of 0 minutes.")
            return
        labels = {r["room_id"]: r["room_label"] for r in data["rooms"] if r["site_id"] in site_ids}
        observed = unique.groupby("room_id").size().rename("Observed Days")
        counts = hot.groupby("room_id").size().reindex(observed.index, fill_value=0).rename("Days Above Threshold")
        bins = counts.value_counts().sort_index().rename_axis("Days Above Threshold").rename("Room Count")
        hot_counts = counts[counts > 0]
        if not hot_counts.empty:
            share = hot_counts.nlargest(3).sum() * 100 / hot_counts.sum()
            st.write(f"Among affected rooms, the median was **{hot_counts.median():g} days** above the threshold. "
                     f"The top {min(3, len(hot_counts))} rooms accounted for **{share:.1f}%** of affected room-days.")
        st.dataframe(bins.reset_index(), hide_index=True, width="stretch")
        table = pd.concat([observed, counts], axis=1).sort_values("Days Above Threshold", ascending=False)
        table.insert(0, "Room", table.index.map(labels))
        st.dataframe(table.reset_index(drop=True), hide_index=True, width="stretch")
