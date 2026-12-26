"""Zero-dependency ISO/IEC 18004 QR Code (Byte mode, ECC-L, Versions 1–6) terminal renderer.

Used by `pockettrip serve` so travelers can scan the LAN URL directly from a terminal
without installing third-party QR libraries. Supports up to 134 UTF-8 bytes (Version 6-L).
"""
from __future__ import annotations

import os

# Version specs for ECC Level L (1-indexed versions 1..6):
# (size, total_data_codewords, ec_per_block, num_blocks, alignment_centers)
_VERSION_SPECS: tuple[tuple[int, int, int, int, tuple[int, ...]], ...] = (
    (21, 19, 7, 1, ()),              # V1-L (max 17 bytes)
    (25, 34, 10, 1, (6, 18)),        # V2-L (max 32 bytes)
    (29, 55, 15, 1, (6, 22)),        # V3-L (max 53 bytes)
    (33, 80, 20, 1, (6, 26)),        # V4-L (max 78 bytes)
    (37, 108, 26, 1, (6, 30)),       # V5-L (max 106 bytes)
    (41, 136, 18, 2, (6, 34)),       # V6-L (max 134 bytes, 2 blocks of 68 data + 18 ec)
)

# GF(256) with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        factor = rem[i]
        if factor != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], factor)
    return rem[len(data) :]


def _format_bits(ecc_bits: int, mask_id: int) -> int:
    data = (ecc_bits << 3) | mask_id
    rem = data << 10
    for shift in range(14, 9, -1):
        if rem & (1 << shift):
            rem ^= 0x537 << (shift - 10)
    return ((data << 10) | rem) ^ 0x5412


def _encode_data_codewords(payload: bytes) -> tuple[int, list[int]]:
    n = len(payload)
    ver_idx = -1
    for idx, (_sz, total_dc, _ec, _blocks, _align) in enumerate(_VERSION_SPECS):
        # Byte mode header = 4-bit mode (0100) + 8-bit length (for V1..V9) = 12 bits
        if 12 + n * 8 <= total_dc * 8:
            ver_idx = idx
            break
    if ver_idx < 0:
        raise ValueError(f"QR payload too long ({n} bytes > 134 bytes max for V6-L)")
    _sz, total_dc, ec_per_block, num_blocks, _align = _VERSION_SPECS[ver_idx]

    bits: list[int] = []
    # Mode 0100 (Byte)
    bits.extend((0, 1, 0, 0))
    # Character count (8 bits for V1-V9)
    for s in range(7, -1, -1):
        bits.append((n >> s) & 1)
    # Data bytes
    for b in payload:
        for s in range(7, -1, -1):
            bits.append((b >> s) & 1)
    # Terminator (up to 4 zero bits)
    cap_bits = total_dc * 8
    bits.extend([0] * min(4, cap_bits - len(bits)))
    # Pad to byte boundary
    while len(bits) % 8:
        bits.append(0)

    data_cw: list[int] = []
    for i in range(0, len(bits), 8):
        v = 0
        for b in bits[i : i + 8]:
            v = (v << 1) | b
        data_cw.append(v)

    pad_bytes = (0xEC, 0x11)
    pi = 0
    while len(data_cw) < total_dc:
        data_cw.append(pad_bytes[pi % 2])
        pi += 1

    # Split into blocks and interleave (all V1..V6-L blocks have equal size)
    blk_size = total_dc // num_blocks
    data_blocks = [data_cw[i * blk_size : (i + 1) * blk_size] for i in range(num_blocks)]
    ec_blocks = [_rs_remainder(blk, ec_per_block) for blk in data_blocks]

    codewords: list[int] = []
    for i in range(blk_size):
        for blk in data_blocks:
            codewords.append(blk[i])
    for i in range(ec_per_block):
        for ec in ec_blocks:
            codewords.append(ec[i])
    return ver_idx + 1, codewords


def _mask_fn(mask_id: int, r: int, c: int) -> bool:
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _penalty(grid: list[list[int]]) -> int:
    n = len(grid)
    score = 0
    # Rule 1: runs of >=5 same color in rows and columns
    for line in grid:
        run = 1
        for i in range(1, n):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(n):
        run = 1
        for r in range(1, n):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    # Rule 2: 2x2 blocks
    for r in range(n - 1):
        for c in range(n - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    # Rule 3: finder-like 1:1:3:1:1 patterns with 4 light modules on either side
    pat_a = (1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0)
    pat_b = (0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1)
    for r in range(n):
        row = grid[r]
        for c in range(n - 10):
            seg = tuple(row[c : c + 11])
            if seg == pat_a or seg == pat_b:
                score += 40
    for c in range(n):
        for r in range(n - 10):
            seg = tuple(grid[r + k][c] for k in range(11))
            if seg == pat_a or seg == pat_b:
                score += 40
    # Rule 4: dark ratio balance (ISO/IEC 18004 §7.8.3.1, symmetric around 50%)
    dark = sum(sum(row) for row in grid)
    pct = (dark * 100.0) / (n * n)
    score += (int(abs(pct - 50.0)) // 5) * 10
    return score


def encode_qr_matrix(text: str) -> list[list[int]]:
    """Encode UTF-8 text into a 2D QR module matrix (1 = dark, 0 = light)."""
    payload = str(text or "").encode("utf-8")
    version, codewords = _encode_data_codewords(payload)
    size, _dc, _ec, _nb, align_centers = _VERSION_SPECS[version - 1]

    grid = [[0] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def _set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            func[r][c] = True

    # Finder patterns + 1px white separators
    for fr, fc in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = fr + dr, fc + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    on = (
                        dr in (0, 6)
                        or dc in (0, 6)
                        or (2 <= dr <= 4 and 2 <= dc <= 4)
                    )
                    _set_func(r, c, 1 if on else 0)
                else:
                    _set_func(r, c, 0)

    # Timing patterns
    for i in range(8, size - 8):
        _set_func(6, i, 1 if i % 2 == 0 else 0)
        _set_func(i, 6, 1 if i % 2 == 0 else 0)

    # Alignment patterns
    for ar in align_centers:
        for ac in align_centers:
            if (ar < 9 and ac < 9) or (ar < 9 and ac > size - 10) or (ar > size - 10 and ac < 9):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    on = max(abs(dr), abs(dc)) != 1
                    _set_func(ar + dr, ac + dc, 1 if on else 0)

    # Reserve format info cells + dark module
    for i in range(9):
        if i != 6:
            func[8][i] = True
            func[i][8] = True
    for i in range(size - 8, size):
        func[8][i] = True
        func[i][8] = True
    _set_func(size - 8, 8, 1)

    # Place data bits in upward/downward 2-column zig-zag
    bit_stream: list[int] = []
    for cw in codewords:
        for s in range(7, -1, -1):
            bit_stream.append((cw >> s) & 1)
    bi = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not func[r][c]:
                    grid[r][c] = bit_stream[bi] if bi < len(bit_stream) else 0
                    bi += 1
        col -= 2
        upward = not upward

    # Pick lowest-penalty mask (0..7)
    best_grid: list[list[int]] | None = None
    best_score = 10**9
    for mask_id in range(8):
        cand = [row[:] for row in grid]
        for r in range(size):
            for c in range(size):
                if not func[r][c] and _mask_fn(mask_id, r, c):
                    cand[r][c] ^= 1
        # Write ECC-L (01) format bits
        fmt = _format_bits(0b01, mask_id)
        for i in range(6):
            bit = (fmt >> i) & 1
            cand[8][size - 1 - i] = bit
            cand[i][8] = bit
        cand[7][8] = (fmt >> 6) & 1
        cand[8][8] = (fmt >> 7) & 1
        cand[8][7] = (fmt >> 8) & 1
        cand[8][size - 7] = (fmt >> 6) & 1
        cand[8][size - 8] = (fmt >> 7) & 1
        cand[size - 7][8] = (fmt >> 8) & 1
        for i in range(9, 15):
            bit = (fmt >> i) & 1
            cand[8][14 - i] = bit
            cand[size - 15 + i][8] = bit
        sc = _penalty(cand)
        if sc < best_score:
            best_score = sc
            best_grid = cand
    assert best_grid is not None
    return best_grid


def render_terminal_qr(text: str, *, quiet: int = 4, invert: bool = False, ansi: bool = False) -> str:
    """Render a scannable compact UTF-8 half-block QR code for terminal display.

    Uses ISO/IEC 18004 standard >=4-module quiet zone. When ``ansi=True`` (and ``NO_COLOR``
    is not set), wraps each row in ANSI black-on-white (``\\x1b[30;47m``) so both dark and
    light terminal themes display true black modules on a white background.
    """
    mat = encode_qr_matrix(text)
    size = len(mat)
    full = size + quiet * 2
    use_ansi = bool(ansi) and not os.environ.get("NO_COLOR")

    def _px(r: int, c: int) -> int:
        if quiet <= r < quiet + size and quiet <= c < quiet + size:
            dark = mat[r - quiet][c - quiet]
        else:
            dark = 0
        if use_ansi:
            # Foreground=black (30), Background=white (47) => drawn block = dark module!
            return (1 - dark) if invert else dark
        # Without ANSI: assume dark terminal background; solid block = light, space = dark
        return (1 - dark) if not invert else dark

    lines: list[str] = []
    for r in range(0, full, 2):
        row_chars: list[str] = []
        for c in range(full):
            top = _px(r, c)
            bot = _px(r + 1, c) if r + 1 < full else _px(-1, -1)
            if top and bot:
                row_chars.append("█")
            elif top and not bot:
                row_chars.append("▀")
            elif not top and bot:
                row_chars.append("▄")
            else:
                row_chars.append(" ")
        line = "".join(row_chars)
        lines.append(f"\x1b[30;47m{line}\x1b[0m" if use_ansi else line)
    return "\n".join(lines)
