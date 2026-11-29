"""Zero-dependency pure Python QR Code SVG generator (ISO/IEC 18004, Byte mode, ECC-L, V1-V10)."""

from typing import List, Optional, Tuple

# (data_codewords, ec_codewords_per_block, num_blocks_g1, data_per_g1, num_blocks_g2, data_per_g2)
_VER_SPEC: List[Tuple[int, int, int, int, int, int]] = [
    (0, 0, 0, 0, 0, 0),
    (19, 7, 1, 19, 0, 0),     # V1  (21x21)
    (34, 10, 1, 34, 0, 0),    # V2  (25x25)
    (55, 15, 1, 55, 0, 0),    # V3  (29x29)
    (80, 20, 1, 80, 0, 0),    # V4  (33x33)
    (108, 26, 1, 108, 0, 0),  # V5  (37x37)
    (136, 18, 2, 68, 0, 0),   # V6  (41x41)
    (156, 20, 2, 78, 0, 0),   # V7  (45x45)
    (194, 24, 2, 97, 0, 0),   # V8  (49x49)
    (232, 30, 2, 116, 0, 0),  # V9  (53x53)
    (274, 18, 2, 68, 2, 69),  # V10 (57x57)
]

_ALIGN_POS: List[List[int]] = [
    [], [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34],
    [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50],
]

_VERSION_BITS = {
    7: 0x07C94, 8: 0x085BC, 9: 0x09A99, 10: 0x0A4D3,
}

# Precomputed format info bits for ECC-L (01) and masks 0..7, XORed with 0x5412
_FORMAT_BITS_L = [
    0x77C4, 0x72F3, 0x7DAA, 0x789D, 0x662F, 0x6318, 0x6C41, 0x6976,
]


def _gf_mul(a: int, b: int) -> int:
    res = 0
    for _ in range(8):
        if b & 1:
            res ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1D
        b >>= 1
    return res


def _rs_gen_poly(degree: int) -> List[int]:
    poly = [1]
    root = 1
    for _ in range(degree):
        nxt = [0] * (len(poly) + 1)
        for i, coeff in enumerate(poly):
            nxt[i] ^= coeff
            nxt[i + 1] ^= _gf_mul(coeff, root)
        poly = nxt
        root = _gf_mul(root, 2)
    return poly


def _rs_remainder(data: List[int], ec_len: int) -> List[int]:
    gen = _rs_gen_poly(ec_len)
    rem = [0] * ec_len
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        for i in range(ec_len):
            rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


def _encode_codewords(payload: bytes) -> Tuple[int, List[int]]:
    n = len(payload)
    ver = 0
    for v in range(1, len(_VER_SPEC)):
        cap = _VER_SPEC[v][0]
        overhead = 2 if v < 10 else 3  # 4-bit mode + 8/16-bit len + 4-bit term
        if n + overhead <= cap:
            ver = v
            break
    if ver == 0:
        raise ValueError("QR payload too long (max 271 bytes)")

    total_data, ec_len, b1, d1, b2, d2 = _VER_SPEC[ver]
    bits: List[int] = []

    def push(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode
    push(n, 8 if ver < 10 else 16)
    for b in payload:
        push(b, 8)
    push(0, min(4, total_data * 8 - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes = [
        int("".join(str(bit) for bit in bits[i : i + 8]), 2)
        for i in range(0, len(bits), 8)
    ]
    pad_seq = (0xEC, 0x11)
    idx = 0
    while len(data_bytes) < total_data:
        data_bytes.append(pad_seq[idx & 1])
        idx += 1

    blocks: List[List[int]] = []
    ecs: List[List[int]] = []
    pos = 0
    for count, size in ((b1, d1), (b2, d2)):
        for _ in range(count):
            blk = data_bytes[pos : pos + size]
            pos += size
            blocks.append(blk)
            ecs.append(_rs_remainder(blk, ec_len))

    out: List[int] = []
    max_d = max(len(b) for b in blocks)
    for i in range(max_d):
        for blk in blocks:
            if i < len(blk):
                out.append(blk[i])
    for i in range(ec_len):
        for ec in ecs:
            out.append(ec[i])
    return ver, out


def _place_function_patterns(ver: int) -> Tuple[List[List[Optional[bool]]], List[List[bool]]]:
    size = ver * 4 + 17
    grid: List[List[Optional[bool]]] = [[None] * size for _ in range(size)]
    func: List[List[bool]] = [[False] * size for _ in range(size)]

    def set_fn(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            func[r][c] = True

    def finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_fn(r, c, in_outer and (on_border or in_center))

    finder(0, 0)
    finder(0, size - 7)
    finder(size - 7, 0)

    for i in range(8, size - 8):
        val = (i % 2) == 0
        set_fn(6, i, val)
        set_fn(i, 6, val)

    align = _ALIGN_POS[ver]
    for r in align:
        for c in align:
            if (r == 6 and c == 6) or (r == 6 and c == size - 7) or (r == size - 7 and c == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    set_fn(r + dr, c + dc, max(abs(dr), abs(dc)) != 1)

    # Reserve format info cells & dark module
    for i in range(9):
        if i != 6:
            func[8][i] = True
            func[i][8] = True
    for i in range(8):
        func[8][size - 1 - i] = True
        func[size - 1 - i][8] = True
    set_fn(size - 8, 8, True)

    if ver >= 7:
        vbits = _VERSION_BITS[ver]
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            a, b = size - 11 + (i % 3), i // 3
            set_fn(a, b, bit)
            set_fn(b, a, bit)
    return grid, func


def _apply_format(grid: List[List[bool]], mask: int) -> None:
    size = len(grid)
    bits = _FORMAT_BITS_L[mask]
    for i in range(6):
        grid[8][i] = bool((bits >> (14 - i)) & 1)
    grid[8][7] = bool((bits >> 8) & 1)
    grid[8][8] = bool((bits >> 7) & 1)
    grid[7][8] = bool((bits >> 6) & 1)
    for i in range(9, 15):
        grid[14 - i][8] = bool((bits >> (14 - i)) & 1)
    for i in range(8):
        grid[8][size - 1 - i] = bool((bits >> i) & 1)
    for i in range(7):
        grid[size - 7 + i][8] = bool((bits >> (14 - i)) & 1)


def _mask_cond(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def build_qr_matrix(text: str) -> List[List[bool]]:
    ver, codewords = _encode_codewords(text.encode("utf-8"))
    base_grid, func = _place_function_patterns(ver)
    size = len(base_grid)

    bitstream: List[bool] = []
    for byte in codewords:
        for shift in range(7, -1, -1):
            bitstream.append(bool((byte >> shift) & 1))

    # Place data bits in zigzag columns
    bi = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for c in (col, col - 1):
                if not func[r][c]:
                    base_grid[r][c] = bitstream[bi] if bi < len(bitstream) else False
                    bi += 1
        col -= 2
        upward = not upward

    # Choose best mask (evaluate simple balance + run penalty)
    best_grid: List[List[bool]] = []
    best_score = 10**9
    for mask in range(8):
        cand = [
            [
                (bool(base_grid[r][c]) ^ _mask_cond(mask, r, c)) if not func[r][c] else bool(base_grid[r][c])
                for c in range(size)
            ]
            for r in range(size)
        ]
        _apply_format(cand, mask)
        dark = sum(1 for row in cand for cell in row if cell)
        score = abs(dark * 100 // (size * size) - 50) * 10
        for r in range(size):
            run = 1
            for c in range(1, size):
                if cand[r][c] == cand[r][c - 1]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        if score < best_score:
            best_score = score
            best_grid = cand
    return best_grid


def render_qr_svg(text: str, quiet_zone: int = 3) -> str:
    matrix = build_qr_matrix(text)
    size = len(matrix)
    total = size + quiet_zone * 2
    rects: List[str] = []
    for r, row in enumerate(matrix):
        for c, cell in enumerate(row):
            if cell:
                rects.append(f'<rect x="{c + quiet_zone}" y="{r + quiet_zone}" width="1" height="1"/>')
    body = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'shape-rendering="crispEdges">'
        f'<rect width="{total}" height="{total}" fill="#ffffff"/>'
        f'<g fill="#0b0f17">{body}</g></svg>'
    )
