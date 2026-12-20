import base64
from functools import lru_cache
from html import escape
import re

import folium
from branca.element import Element, IFrame, MacroElement, Template

from .data_manager import ROOT
from .priority import COLORS
from .routing import coords, fixture, sample_indices

OSM = '<a href="https://www.openstreetmap.org/copyright" target="_blank">© OpenStreetMap contributors</a>'
FIX = '<a href="https://www.openstreetmap.org/fixthemap" target="_blank">Fix the map</a>'
ATTR = f"{OSM} · {FIX}"
ASSETS = ROOT / "assets"


def popup(title, details, height=190):
    attributes = "".join(f"<div><b>{escape(k)}</b> {escape(str(v))}</div>" for k, v in details)
    markup = (f'<div style="font:13px system-ui;color:#183b31;line-height:1.55">'
              f'<div style="font-size:17px;font-weight:750;margin-bottom:7px">{escape(title)}</div>'
              f'{attributes}</div>')
    return folium.Popup(IFrame(markup, width=247, height=height), max_width=280)


def map_view(bins, depot, routes=None, unserved=None, online=False):
    routes = routes or []
    depot_point = coords(depot)
    view = folium.Map(location=depot_point, tiles=None, zoom_start=14, control_scale=True,
                      zoom_control=True, prefer_canvas=True)
    view.get_root().header.add_child(Element("""
      <style>
      .leaflet-container{background:#eaf1eb;font:12px system-ui,sans-serif}
      .leaflet-control-layers,.leaflet-popup-content-wrapper{border-radius:12px}
      .leaflet-tooltip{border:0;border-radius:7px;color:#15382d;font:600 12px system-ui}
      </style>
    """))
    if online:
        folium.TileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                         attr=ATTR, name="OpenStreetMap", overlay=False, max_zoom=19).add_to(view)
    elif sample_indices([depot_point]) is not None:
        backdrop = folium.FeatureGroup(name="Cached street context", control=True)
        for line in fixture()["legs"].values():
            folium.PolyLine(line, color="#91a89b", weight=2, opacity=.28, interactive=False).add_to(backdrop)
        backdrop.add_to(view)
    if not online:
        credits = MacroElement()
        credits.text = ATTR
        credits._template = Template(
            "{% macro script(this, kwargs) %}"
            "{{ this._parent.get_name() }}.attributionControl.addAttribution({{ this.text | tojson }});"
            "{% endmacro %}"
        )
        view.add_child(credits)
    assignments = {}
    for route in routes:
        for stop in route["stops"]:
            assignments[stop["bin_id"]] = (route["vehicle_id"], stop["order"])
        if route["geometry"]:
            group = folium.FeatureGroup(name=route["vehicle_id"])
            folium.PolyLine(route["geometry"], color="#ffffff", opacity=.9, weight=8,
                            interactive=False).add_to(group)
            folium.PolyLine(route["geometry"], color=route["color"], opacity=.94, weight=5,
                            tooltip=route["vehicle_id"]).add_to(group)
            group.add_to(view)
    missed = {row["bin_id"] for row in (unserved or [])}
    for label in COLORS:
        group = folium.FeatureGroup(name=f"{label} bins")
        for row in bins:
            if row["priority"] != label:
                continue
            active = row["active"]
            marker = folium.CircleMarker(
                coords(row), radius=9 if row["bin_id"] in missed else 7,
                weight=3 if row["bin_id"] in missed else 2, color="#612134" if row["bin_id"] in missed else "#fff",
                fill=True, fill_color=COLORS[label] if active else "#75847c", fill_opacity=.98,
                tooltip=f'{label} · {row["fill_percent"]:g}% full',
            )
            assignment = assignments.get(row["bin_id"])
            state = (f"{assignment[0]}, stop {assignment[1]}" if assignment else "Unserved"
                     if row["bin_id"] in missed else "Active" if active else "Inactive")
            marker.add_child(popup(row["bin_id"], [
                ("Location", row["address"] or "—"), ("Fill", f'{row["fill_percent"]:g}%'),
                ("Capacity", f'{row["capacity_kg"]:g} kg'), ("Demand", f'{row["demand_kg"]:g} kg'),
                ("Priority", label), ("Status", state)
            ]))
            marker.add_to(group)
        group.add_to(view)
    folium.Marker(depot_point, tooltip="Collection depot", popup=popup(depot["name"], [
        ("Role", "Route start and return"), ("Coordinates", f"{depot_point[0]:.5f}, {depot_point[1]:.5f}"),
    ], 85), icon=folium.DivIcon(
        icon_size=(32, 32), icon_anchor=(16, 16),
        html='<div style="background:#113f34;border:3px solid white;color:white;border-radius:9px;'
             'width:29px;height:29px;text-align:center;font:bold 16px/23px system-ui;'
             'box-shadow:0 2px 8px #123e3460">D</div>',
    )).add_to(view)
    folium.LayerControl(collapsed=True).add_to(view)
    points = [depot_point, *[coords(row) for row in bins]]
    if len(set(points)) > 1:
        view.fit_bounds(points, padding=(32, 32), max_zoom=15)
    return view


@lru_cache(maxsize=1)
def offline_assets():
    js = (ASSETS / "leaflet.js").read_text(encoding="utf-8")
    js += "\n" + (ASSETS / "jquery.js").read_text(encoding="utf-8")
    js = re.sub(r"//# sourceMappingURL=.*", "", js)
    css = (ASSETS / "leaflet.css").read_text(encoding="utf-8")
    for name in ("layers.png", "layers-2x.png"):
        payload = base64.b64encode((ASSETS / name).read_bytes()).decode("ascii")
        css = css.replace(f"images/{name}", f"data:image/png;base64,{payload}")
    return js, css


def offline_html(view):
    view.default_js = []
    view.default_css = []
    js, css = offline_assets()
    view.get_root().header.add_child(Element(f"<style>{css}</style><script>{js}</script>"), index=0)
    return view.get_root().render()
