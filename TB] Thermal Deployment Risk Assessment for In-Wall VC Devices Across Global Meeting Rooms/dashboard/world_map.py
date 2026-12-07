"""A self-contained SVG choropleth with a Streamlit selection callback."""

import json
from functools import cache
from html import escape
from math import isfinite
from pathlib import Path

import streamlit as st

MAP_SOURCE = Path(__file__).with_name("assets") / "world.json"
NO_DATA = "#d6d3d1"
ZERO = "#008578"
POSITIVE_BANDS = (
    (10, "#fcd34d"),
    (25, "#f59e0b"),
    (50, "#ef7744"),
    (float("inf"), "#b91c1c"),
)

_map_component = st.components.v2.component(
    "thermal_world_map",
    html='<div class="world-map"></div>',
    css="""
        .world-map {font-family: var(--st-font, system-ui, sans-serif);}
        svg {display: block; width: 100%; height: auto; max-height: 440px;
             background: var(--st-secondary-background-color, #fafaf9); border-radius: 12px;}
        .country {stroke: var(--st-secondary-background-color, #fafaf9); stroke-width: .55px; vector-effect: non-scaling-stroke;}
        .map-target {cursor: pointer;}
        .map-target:hover, .map-target:focus-visible, .map-target[aria-pressed='true']
            {stroke: #1c1917; stroke-width: 2px; outline: none;}
        .legend {display: flex; flex-wrap: wrap; gap: 6px 18px; padding: 9px 1px 1px;}
        .legend span {display: inline-flex; align-items: center; gap: 6px; font-size: .82rem;}
        .legend i {width: .8rem; height: .8rem; display: inline-block; border-radius: 3px;}
        .hover-note {min-height: 1.4rem; padding: 5px 1px; font-size: .86rem;
                     color: var(--st-text-color, #1c1917);}
    """,
    js="""
        export default function({parentElement, data, setTriggerValue}) {
            const map = parentElement.querySelector(".world-map");
            map.innerHTML = data;
            const note = map.querySelector(".hover-note");
            const defaultNote = note.textContent;
            for (const target of map.querySelectorAll(".map-target")) {
                const choose = () => {
                    if (target.dataset.country) {
                        setTriggerValue("country_click", target.dataset.country);
                    } else {
                        setTriggerValue("site_click", Number(target.dataset.site));
                    }
                };
                const show = () => { note.textContent = target.getAttribute("aria-label"); };
                const reset = () => { note.textContent = defaultNote; };
                target.addEventListener("click", choose);
                target.addEventListener("keydown", (event) => {
                    if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        choose();
                    }
                });
                target.addEventListener("pointerenter", show);
                target.addEventListener("pointerleave", reset);
                target.addEventListener("focus", show);
                target.addEventListener("blur", reset);
            }
        }
    """,
)


def room_share(row):
    """Percent of observed rooms that exceeded the selected threshold."""
    return 100 * row["affected_rooms"] / row["observed_rooms"] if row["observed_rooms"] else None


@cache
def country_shapes():
    """Build unprojected SVG paths from bundled longitude and latitude rings."""
    shapes = []
    for feature in json.loads(MAP_SOURCE.read_text(encoding="utf-8")):
        path = []
        for polygon in feature["polygons"]:
            for ring in polygon:
                points = " ".join(f"{lon:g},{-lat:g}" for lon, lat in ring)
                path.append(f"M{points}Z")
        shapes.append((feature["code"], feature["name"], " ".join(path)))
    return shapes


def _fill(share):
    if share is None:
        return NO_DATA
    if share == 0:
        return ZERO
    return next(color for upper, color in POSITIVE_BANDS if share < upper)


def _observation_label(name, row):
    if row is None or not row["observed_rooms"]:
        return f"{name} · No observations"
    share = room_share(row)
    decimals = 3 if 0 < share < 1 else 1
    return (
        f"{name} · Rooms above threshold {row['affected_rooms']:,}/{row['observed_rooms']:,} "
        f"({share:.{decimals}f}%) · Room-days above threshold {row['affected_room_days']:,}/{row['observed_room_days']:,}"
    )


def _target_attributes(kind, key, safe_label, share, selected):
    pressed = str(key == selected).lower()
    return (
        f'class="country map-target" fill="{_fill(share)}" data-{kind}="{escape(str(key))}" role="button" '
        f'tabindex="0" aria-label="{safe_label}" aria-pressed="{pressed}"'
    )


def _located(sites):
    return [
        site for site in sites
        if site["longitude"] is not None and isfinite(site["longitude"])
        and site["latitude"] is not None and isfinite(site["latitude"])
    ]


def _focus_view(sites):
    if not sites:
        return None
    xs = [site["longitude"] for site in sites]
    ys = [-site["latitude"] for site in sites]
    width = min(362, max(11, (max(xs) - min(xs)) * 1.28, (max(ys) - min(ys)) * 2.25))
    height = max(5, width * 0.45)
    left = (min(xs) + max(xs) - width) / 2
    top = (min(ys) + max(ys) - height) / 2
    return left, top, width, height


def map_markup(countries, sites, selected, selected_site=None):
    """Render country polygons globally and clickable site markers after drill-down."""
    rows = {row["country_code"]: row for row in countries}
    shapes = country_shapes()
    known = {code for code, _, _ in shapes}
    names = {code: name for code, name, _ in shapes if code != "-99"}
    located = _located(sites)
    focus_sites = [site for site in located if site["country_code"] == selected]
    focus = _focus_view(focus_sites)
    layers = []
    for code, name, path in shapes:
        row = rows.get(code)
        share = room_share(row) if row else None
        tooltip = escape(_observation_label(f"{name} ({code})" if row else name, row))
        attrs = f'class="country" fill="{_fill(share)}"'
        if share is not None and not focus:
            attrs = _target_attributes("country", code, tooltip, share, selected)
        layers.append(f'<path {attrs} fill-rule="evenodd" d="{path}"><title>{tooltip}</title></path>')

    if focus:
        # Draw the active site last so its border remains visible when sites overlap.
        for site in sorted(focus_sites, key=lambda row: row["site_id"] == selected_site):
            site_id = site["site_id"]
            tooltip = escape(_observation_label(f"{site['city'] or site['country']} · Site {site_id}", site))
            attrs = _target_attributes("site", site_id, tooltip, room_share(site), selected_site)
            layers.append(
                f'<circle {attrs} cx="{site["longitude"]:g}" cy="{-site["latitude"]:g}" r="{focus[2] / 140:g}">'
                f"<title>{tooltip}</title></circle>"
            )
        viewbox = " ".join(f"{value:g}" for value in focus)
    else:
        for code, row in rows.items():
            if code in known or not row["observed_rooms"]:
                continue
            # At 1:110m, some territories are smaller than the map source can show.
            site = next((site for site in located if site["country_code"] == code and site["observed_rooms"]), None)
            if site:
                tooltip = escape(_observation_label(f"{row['country']} ({code})", row))
                attrs = _target_attributes("country", code, tooltip, room_share(row), selected)
                layers.append(
                    f'<circle {attrs} cx="{site["longitude"]:g}" cy="{-site["latitude"]:g}" r="1.5">'
                    f"<title>{tooltip}</title></circle>"
                )
        viewbox = "-181 -85 362 143"

    colors = (NO_DATA, ZERO, *(color for _, color in POSITIVE_BANDS))
    legend = "".join(
        f'<span><i style="background:{color}"></i>{escape(label)}</span>'
        for color, label in zip(colors, ("No observations", "0%", ">0–<10%", "10–<25%", "25–<50%", "≥50%"))
    )
    if selected in rows:
        country = rows[selected]
        title = names.get(selected, country["country"])
        note = _observation_label(f"{title} ({selected})", country)
        if focus:
            note += ". Select a site on the map to explore its rooms."
    else:
        title = "Rooms Above Threshold by Country"
        note = "Select a country or region with observations to explore its sites and rooms."
    return (
        f'<svg viewBox="{viewbox}" role="group" aria-label="{escape(title)}">'
        + "".join(layers)
        + f'</svg><div class="legend">{legend}</div><div class="hover-note" aria-live="polite">{escape(note)}</div>'
    )


def render_world_map(countries, sites, country, site_id, on_country_select, on_site_select):
    def handle_country():
        code = st.session_state.get("world_map", {}).get("country_click")
        if code in {row["country_code"] for row in countries if row["observed_rooms"]}:
            on_country_select(code)

    def handle_site():
        selected_site = st.session_state.get("world_map", {}).get("site_click")
        if selected_site in {row["site_id"] for row in sites if row["country_code"] == country}:
            on_site_select(selected_site)

    _map_component(
        data=map_markup(countries, sites, country, site_id),
        key="world_map",
        on_country_click_change=handle_country,
        on_site_click_change=handle_site,
    )
