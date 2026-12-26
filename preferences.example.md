# Personal Travel Preferences (Copy to `preferences.md` Locally)

> `preferences.md` is `.gitignore`d by default. It stays strictly on your machine so your AI planner knows how you like to travel without ever pushing personal details to GitHub. (Chinese or bilingual notes work equally well.)

## 1. Travel Style
- **Traveler profile**: Independent / light traveler (single-person itinerary & personal budget, no group expense splitting needed)
- **Luggage preference**: Carry-on only when possible (7 kg budget airline / 10 kg standard cabin bag — flag check-in baggage fees clearly when relevant)
- **Pacing**: Rich, zero-backtracking daily loops with optional stops clearly tagged `optional` so I can slow down or skip stops effortlessly on the road

## 2. Flights & Stays
- **Compare separately**: Always compare flights and lodging independently using honest door-to-door totals (taxes, city fees, baggage rules) — never bundled packages
- **Stay comfort vs value**: Clean, well-located budget hotels, boutique capsules, or quiet hostels — factor in late-night/early-morning transit fees, check-in cutoffs, and real sleepable hours
- **Flexible cancellation**: Highlight free-cancellation deadlines (`free_cancel_until`) clearly

## 3. Food & Take-Home Picks
- **2–4 curated picks per meal**: Right along the route so I can tap *"Pick This"* to hide the rest, or *"Swap"* if there's a long line
- **Souvenirs & shopping**: Add real product packaging photos and approximate item weight (`weight_g`) so it's easy to spot items in-store and stay under carry-on limits

## 4. Handbook & Navigation
- **Handbook language**: `"en"` (set `"lang": "zh"` for Simplified Chinese UI)
- **One portable file**: Deliver `trips/<slug>/final/handbook.html` (portable ASCII layout) or `trips/<slug>/定稿/行程总规划.html` (100% offline single-file HTML)
- **Street-first navigation**: Every primary button routes from **my current location → destination** (`from_me_url`)
- **Offline GPS backup**: Export a lightweight `.kml` pin pack for **Organic Maps**
