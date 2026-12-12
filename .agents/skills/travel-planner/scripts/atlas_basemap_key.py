"""Identify the footprint of a city map independently of labels and station order."""

import hashlib
import json


def footprint_key(points):
    locations = sorted({(float(p["lon"]), float(p["lat"])) for p in points
                        if not p.get("inset") and p.get("lon") is not None and p.get("lat") is not None})
    coords = json.dumps(locations, separators=(",", ":"))
    return hashlib.sha256(coords.encode("ascii")).hexdigest()[:20]
