"""Place fixed-size bilingual landmark labels around geographic map pins."""

from dataclasses import dataclass
from functools import lru_cache
from math import cos, hypot, pi, sin
from random import Random


@dataclass(slots=True, frozen=True)
class Candidate:
    rect: tuple
    leader: tuple
    cost: float


def _clip_length(segment, rect):
    """Length of a line segment inside an axis-aligned box."""
    (x, y), (ex, ey) = segment
    left, top, right, bottom = rect
    if (max(x, ex) <= left or min(x, ex) >= right or
            max(y, ey) <= top or min(y, ey) >= bottom):
        return 0.
    lo, hi = 0., 1.
    for origin, delta, lower, upper in ((x, ex - x, left, right), (y, ey - y, top, bottom)):
        if not delta:
            if not lower < origin < upper:
                return 0.
            continue
        u, v = (lower - origin) / delta, (upper - origin) / delta
        lo, hi = max(lo, min(u, v)), min(hi, max(u, v))
        if hi <= lo:
            return 0.
    return (hi - lo) * hypot(ex - x, ey - y)


def _cross(first, second):
    (ax, ay), (bx, by) = first
    (cx, cy), (dx, dy) = second
    if max(min(ax, bx), min(cx, dx)) > min(max(ax, bx), max(cx, dx)) or (
            max(min(ay, by), min(cy, dy)) > min(max(ay, by), max(cy, dy))):
        return False
    a = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    b = (bx - ax) * (dy - ay) - (by - ay) * (dx - ax)
    c = (dx - cx) * (ay - cy) - (dy - cy) * (ax - cx)
    d = (dx - cx) * (by - cy) - (dy - cy) * (bx - cx)
    return a * b < 0 and c * d < 0


def _options(anchor, size, anchors, segments, bounds, reserved):
    w, h = size
    ax, ay = anchor
    left, top, right, bottom = bounds
    positions = set()
    # The first rings serve ordinary pins. The outer rings and extra offsets
    # allow clusters such as the Singapore conservatories to fan out.
    for distance in (14, 26, 43, 65, 91, 126, 168, 221, 283, 365, 460):
        for k in range(24):
            angle = k * pi / 12
            dx, dy = cos(angle), sin(angle)
            radius = distance + min(w / (2 * max(abs(dx), 1e-8)),
                                    h / (2 * max(abs(dy), 1e-8)))
            x = max(left, min(right - w, round(ax + radius * dx - w / 2)))
            y = max(top, min(bottom - h, round(ay + radius * dy - h / 2)))
            positions.add((x, y))
    out = []
    for x, y in sorted(positions):
        rect = (x, y, x + w, y + h)
        endx = max(x, min(x + w, ax))
        endy = max(y, min(y + h, ay))
        leader = (anchor, (endx, endy))
        distance = hypot(ax - endx, ay - endy)
        cost = 1.45 * distance + .012 * distance ** 2
        for l, t, r, b in reserved:
            dx = min(r, rect[2]) - max(l, x) + 4
            dy = min(b, rect[3]) - max(t, y) + 4
            if dx > 0 and dy > 0:
                cost += 180_000 + 30 * dx * dy
            cost += 6 * _clip_length(leader, (l, t, r, b))
        for px, py in anchors:
            ddx = max(x - px, 0., px - rect[2])
            ddy = max(y - py, 0., py - rect[3])
            if ddx < 17 and ddy < 17:
                gap = hypot(ddx, ddy)
                if gap < 17:
                    cost += 68_000 + (17 - gap) ** 2 * 34
        for segment in segments:
            cost += 2.7 * _clip_length(segment, rect)
            if _cross(leader, segment):
                cost += 54
        out.append(Candidate(rect, leader, cost))
    return sorted(out, key=lambda candidate: candidate.cost)


def _conflict(a, b):
    l1, t1, r1, b1 = a.rect
    l2, t2, r2, b2 = b.rect
    # A small gutter preserves the visual distinction of two adjacent labels.
    dx = min(r1, r2) - max(l1, l2) + 4
    dy = min(b1, b2) - max(t1, t2) + 4
    if dx > 0 and dy > 0:
        return 150_000 + 28 * dx * dy
    cost = 0.
    for line, box in ((a.leader, b.rect), (b.leader, a.rect)):
        length = _clip_length(line, box)
        if length:
            cost += 620 + 5 * length
    if _cross(a.leader, b.leader):
        cost += 240
    return cost


def place_labels(items, anchors, segments, bounds, reserved=()):
    """Map item IDs to (left, top), preserving dimensions and input coordinates.

    The viewport's (left, top, right, bottom) rectangle is shared by the pin,
    segment, and label coordinate systems. The packing is deterministic.
    """
    if not items:
        return {}
    items = list(items)
    segments = list(segments)
    ids = [entry[0] for entry in items]
    pins = list(anchors.values())
    left, top, right, bottom = bounds
    pool = []
    density = []
    for idx, width, height in items:
        if width <= 0 or height <= 0 or width > right - left or height > bottom - top:
            raise ValueError(f"站点 {idx} 标注尺寸无法放入地图视区。")
        px, py = anchors[idx]
        pool.append(_options((px, py), (width, height), pins, segments, bounds, reserved))
        density.append(sum(1 / (1 + (hypot(px - x, py - y) / 110) ** 2) for x, y in pins)
                       + width * height / 85_000)

    @lru_cache(maxsize=200_000)
    def pair(i, a, j, b):
        return _conflict(pool[i][a], pool[j][b])

    def clashes(i, a, j, b):
        return pair(i, a, j, b) if i < j else pair(j, b, i, a)

    def choose(index, state):
        best, choice = float("inf"), 0
        for number, candidate in enumerate(pool[index]):
            score = candidate.cost
            if score >= best:
                break
            for other, value in state.items():
                if index == other:
                    continue
                score += clashes(index, number, other, value)
                if score >= best:
                    break
            if score < best:
                best, choice = score, number
        return choice

    def total(state):
        value = sum(pool[i][k].cost for i, k in state.items())
        return value + sum(clashes(i, a, j, b) for i, a in state.items()
                           for j, b in state.items() if i < j)

    indices = list(range(len(items)))
    priority = sorted(indices, key=density.__getitem__, reverse=True)
    rng = Random(73)
    best, result = float("inf"), {}
    for attempt in range(6):
        if attempt == 0:
            order = priority.copy()
        elif attempt == 1:
            order = indices.copy()
        elif attempt == 2:
            order = list(reversed(priority))
        else:
            order = indices.copy()
            rng.shuffle(order)
        state = {}
        for i in order:
            state[i] = choose(i, state)
        # Revisit original choices after the surrounding labels have appeared.
        for _ in range(6):
            changed = False
            for i in reversed(order):
                answer = choose(i, state)
                if answer != state[i]:
                    state[i] = answer
                    changed = True
            if not changed:
                break
            order.reverse()
        score = total(state)
        if score < best:
            best, result = score, state.copy()
        if attempt >= 2 and best < 68_000:
            break
    pair.cache_clear()
    return {idx: pool[i][result[i]].rect[:2] for i, idx in enumerate(ids)}
