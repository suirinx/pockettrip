"""Map exact Paris-Atlas map pins & route strokes to interactive leg hotspots.

Because the vertical long-card poster (1280 x H_auto) pixel-locks the top map at
(MAP_X=32, MAP_Y=116, 1216 x 1020) while expanding detailed itinerary rows cleanly
downward with zero ellipses, all map pin circles and route line strokes remain 1:1
pixel-aligned when the overlay SVG uses viewBox="0 0 {img_width} {img_height}".
"""
from __future__ import annotations

from math import hypot
from typing import Any

from atlas import atlas_svg
from route_legs import build_legs

MAP_X = 32.0
MAP_Y = 116.0


def _poster_shape(kind: str, values: tuple[float, ...]) -> dict[str, Any]:
    if kind == "line":
        x, y, u, v = values
        return {"type": "line", "x1": round(MAP_X + x, 2), "y1": round(MAP_Y + y, 2), "x2": round(MAP_X + u, 2), "y2": round(MAP_Y + v, 2)}
    if kind == "circle":
        x, y, r = values
        return {"type": "circle", "x": round(MAP_X + x, 2), "y": round(MAP_Y + y, 2), "r": round(r, 2)}
    x, y, w, h = values
    return {"type": "rect", "x": round(MAP_X + x, 2), "y": round(MAP_Y + y, 2), "w": round(w, 2), "h": round(h, 2)}


def hotspots_for(day: dict[str, Any], page: dict[str, Any], legs: list[dict[str, Any]] | None = None, *, region: str = "") -> list[dict[str, Any]]:
    if legs is None:
        legs = build_legs(day, page, region=region)
    items = [
        {**{k: leg[k] for k in ("from", "to", "from_page", "to_page", "cross_page") if k in leg}, "shapes": []}
        for leg in legs
    ]
    if not items:
        return []

    outgoing: dict[int, list[dict[str, Any]]] = {}
    incoming: dict[int, list[dict[str, Any]]] = {}
    edges: dict[tuple[int, int], dict[str, Any]] = {}
    for item in items:
        s, e = item["from"], item["to"]
        outgoing.setdefault(s, []).append(item)
        if not item.get("cross_page"):
            incoming.setdefault(e, []).append(item)
            edges[(s, e)] = item

    def record(owner: Any, kind: str, *coords: float) -> None:
        if kind == "line" and hypot(coords[2] - coords[0], coords[3] - coords[1]) < 1:
            return
        targets = [edges[owner]] if isinstance(owner, tuple) and owner in edges else (
            [] if isinstance(owner, tuple) else (outgoing.get(owner) or incoming.get(owner, []))
        )
        shape = _poster_shape(kind, coords)
        for t in targets:
            t["shapes"].append(shape)

    atlas_svg({}, day, page, {"art": lambda p: "art" if p.get("art") else "", "hit": record})
    return items
