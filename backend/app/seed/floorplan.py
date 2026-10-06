"""Floor plan PNG for the demo cafe (walls, coloured zones, tables, entrance)."""

from __future__ import annotations

import io

from cctv_contracts.demo import DEMO_SCENE, TABLE_CENTERS, DemoScene

PX_PER_M = 60


def _rgba(hex_color: str, alpha: int) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha


def render_floor_plan(scene: DemoScene = DEMO_SCENE, px_per_m: int = PX_PER_M) -> tuple[bytes, int, int]:
    from PIL import Image, ImageDraw, ImageFont

    w, h = int(scene.width_m * px_per_m), int(scene.height_m * px_per_m)
    img = Image.new("RGBA", (w, h), (250, 248, 244, 255))
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default()

    def px(pt: tuple[float, float]) -> tuple[float, float]:
        return pt[0] * px_per_m, pt[1] * px_per_m

    # Zones (tables are drawn separately as furniture).
    for zone in scene.zones:
        if zone.is_table:
            continue
        if zone.type.is_line:
            a, b = (px(p) for p in zone.floor_points)
            draw.line([a, b], fill=_rgba(zone.color, 255), width=4)
            draw.text((a[0], a[1] - 14), zone.name, fill=(20, 20, 20, 255), font=font)
            continue
        pts = [px(p) for p in zone.floor_points]
        draw.polygon(pts, fill=_rgba(zone.color, 70), outline=_rgba(zone.color, 220))
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        draw.text((cx - 3 * len(zone.name), cy - 6), zone.name, fill=(30, 30, 30, 255), font=font)

    # Tables with four chairs each.
    for i, (cx, cy) in enumerate(TABLE_CENTERS, start=1):
        x, y = px((cx, cy))
        r = 0.45 * px_per_m
        draw.rectangle([x - r, y - r, x + r, y + r], fill=(181, 136, 99, 255), outline=(120, 85, 60, 255))
        for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
            chair_x, chair_y = x + dx * (r + 10), y + dy * (r + 10)
            draw.ellipse([chair_x - 7, chair_y - 7, chair_x + 7, chair_y + 7], fill=(90, 90, 90, 255))
        draw.text((x - 4, y - 6), str(i), fill=(255, 255, 255, 255), font=font)

    # Bar counter furniture line along the bar/counter front.
    draw.rectangle([0.5 * px_per_m, 1.9 * px_per_m, 8.6 * px_per_m, 2.05 * px_per_m], fill=(60, 60, 60, 255))

    img = Image.alpha_composite(img, overlay)
    walls = ImageDraw.Draw(img)
    wall = (55, 55, 60, 255)
    thick = 6
    door_a, door_b = scene.door_x
    walls.rectangle([0, 0, w - 1, h - 1], outline=wall, width=thick)
    # Door opening on the front wall (y = height).
    walls.rectangle([door_a * px_per_m, h - thick, door_b * px_per_m, h], fill=(250, 248, 244, 255))
    walls.text((door_a * px_per_m + 10, h - thick - 16), "Entrance / Pintu masuk", fill=(14, 116, 144, 255), font=font)
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue(), w, h
