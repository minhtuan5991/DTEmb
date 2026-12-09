"""Small standalone DST binary inspector. Does not import pyembroidery or Qt.

Coordinates are returned in screen mm (x right, y down). This checks binary
structure; it is not a substitute for a target machine sew-out.
"""
from __future__ import annotations

from pathlib import Path


def inspect_dst(path: str | Path, *, include_commands: bool = False) -> dict:
    data = Path(path).read_bytes()
    if len(data) < 515 or not data.startswith(b"LA:"):
        raise ValueError("Tệp không có header DST 512 byte hợp lệ.")
    body = data[512:]
    if len(body) % 3:
        raise ValueError("Khối lệnh DST bị thiếu byte.")
    # Weighted signed ternary components in DST's three-byte records.
    x_weights = ((0, 0, 1), (0, 1, -1), (1, 0, 3), (1, 1, -3),
                 (0, 2, 9), (0, 3, -9), (1, 2, 27), (1, 3, -27), (2, 2, 81), (2, 3, -81))
    y_weights = ((0, 7, 1), (0, 6, -1), (1, 7, 3), (1, 6, -3),
                 (0, 5, 9), (0, 4, -9), (1, 5, 27), (1, 4, -27), (2, 5, 81), (2, 4, -81))
    x = y = 0
    stitches, jumps, colors = 0, 0, 0
    points, commands = [], []
    ended = False
    max_stitch = 0.0
    for offset in range(0, len(body), 3):
        record = body[offset:offset+3]
        if record[2] & 3 != 3:
            raise ValueError(f"Lệnh DST sai tại byte {offset+512}.")
        dx = sum(weight for byte, bit, weight in x_weights if record[byte] & (1 << bit))
        dy = -sum(weight for byte, bit, weight in y_weights if record[byte] & (1 << bit))
        if record[2] & 0xF3 == 0xF3:
            ended = True
            break
        x, y = x + dx, y + dy
        if record[2] & 0xC3 == 0xC3:
            kind = "color"
            colors += 1
        elif record[2] & 0xC3 == 0x83:
            kind = "jump"
            jumps += 1
        elif record[2] & 0x43 == 0x43:
            raise ValueError("Bộ kiểm tra chưa hỗ trợ lệnh sequin.")
        else:
            kind = "stitch"
            stitches += 1
            points.append((x / 10, y / 10))
            max_stitch = max(max_stitch, (dx*dx + dy*dy) ** 0.5 / 10)
        if include_commands:
            commands.append({"x": x / 10, "y": y / 10, "kind": kind})
    if not ended or not points:
        raise ValueError("DST thiếu lệnh kết thúc hoặc không có mũi thêu.")
    xs, ys = zip(*points)
    result = {
        "stitches": stitches, "jumps": jumps, "color_changes": colors,
        "bounds_mm": [min(xs), min(ys), max(xs), max(ys)],
        "width_mm": round(max(xs) - min(xs), 1), "height_mm": round(max(ys) - min(ys), 1),
        "max_stitch_mm": round(max_stitch, 3), "ended": ended,
    }
    if include_commands:
        result["commands"] = commands
    return result

