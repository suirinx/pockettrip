# Third-Party Notices

PocketTrip bundles the following open-source and public-domain assets under `.agents/skills/travel-planner/assets/` so that generated single-file travel handbooks (`行程总规划.html`) operate 100% offline with zero external CDN dependencies. Full license texts for all bundled libraries and fonts are included in [`licenses/`](licenses/):

| Component | Version / Provenance | Bundled Path | License | Full License Text | Upstream |
|---|---|---|---|---|---|
| **Leaflet** | `1.9.4` | `.agents/skills/travel-planner/assets/vendor/leaflet/` | BSD-2-Clause | [`licenses/Leaflet-BSD-2-Clause.txt`](licenses/Leaflet-BSD-2-Clause.txt) | https://leafletjs.com/ |
| **Figtree** | `2.002` (Latin + Latin-Ext WOFF2 subsets) | `.agents/skills/travel-planner/assets/fonts/figtree-*.woff2` | SIL Open Font License 1.1 | [`licenses/Figtree-OFL-1.1.txt`](licenses/Figtree-OFL-1.1.txt) | https://github.com/erikdkennedy/figtree |
| **JetBrains Mono** | `2.211` (Latin + Latin-Ext WOFF2 subsets) | `.agents/skills/travel-planner/assets/fonts/jetbrains-mono-*.woff2` | SIL Open Font License 1.1 | [`licenses/JetBrains-Mono-OFL-1.1.txt`](licenses/JetBrains-Mono-OFL-1.1.txt) | https://github.com/JetBrains/JetBrainsMono |
| **Natural Earth** simplified coastline geometry | Derived from Natural Earth 110m/50m land polygons (`world-land.json`, SHA-256 `ff8a45c531e9ba47685b4fb8063b1a042a8d0ec4fb72a11bb2428e8978920cde`) | `.agents/skills/travel-planner/assets/world-land.json` | Public Domain | N/A (Public Domain) | https://www.naturalearthdata.com/ |
| **OurAirports & IANA Time Zone Database** | Condensed commercial airport IATA/coord/TZ catalog (`airports.min.json`, 346 airports) | `.agents/skills/travel-planner/assets/airports.min.json` | Public Domain (CC0 / Public Domain) | N/A (Public Domain) | https://ourairports.com/data/ · https://www.iana.org/time-zones |

Runtime dependencies declared in `pyproject.toml` and `package.json` (`pillow`, `mapbox-vector-tile`, `tzdata`, `openpyxl`, `playwright-core`) are installed from PyPI / npm under their respective open-source licenses.

> **Synthetic Test Data Notice:** All PNR codes, booking references, e-ticket numbers, order IDs, passport strings, and sample itineraries appearing in `tests/` and `trips/demo-tokyo-yokohama-4d/` are 100% fictional synthetic fixtures created solely for automated privacy-sanitization and workflow regression testing.
