from pathlib import Path
from PIL import Image, ImageDraw


def draw_icon(size: int = 512) -> Image.Image:
    """Render a crisp automotive OBD-II / ELM327 diagnostic icon."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(size * 0.06)
    radius = int(size * 0.20)
    # Dark slate background tile
    draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=radius,
        fill=(26, 37, 48, 255),
        outline=(64, 84, 102, 255),
        width=max(2, size // 64),
    )

    # Subtle inner card highlight
    inner_pad = int(size * 0.11)
    draw.rounded_rectangle(
        (inner_pad, inner_pad, size - inner_pad, size - inner_pad),
        radius=int(radius * 0.72),
        fill=(38, 52, 66, 255),
    )

    # Trapezoidal OBD-II 16-pin connector outline (top-center)
    cx = size // 2
    top_y = int(size * 0.24)
    bot_y = int(size * 0.56)
    top_hw = int(size * 0.30)
    bot_hw = int(size * 0.23)
    connector_poly = [
        (cx - top_hw, top_y),
        (cx + top_hw, top_y),
        (cx + bot_hw, bot_y),
        (cx - bot_hw, bot_y),
    ]
    draw.polygon(
        connector_poly,
        fill=(20, 29, 38, 255),
        outline=(166, 243, 75, 255),
    )
    # Thicker trapezoid border with clean corner joins
    stroke = max(3, size // 32)
    draw.line(
        connector_poly + [connector_poly[0], connector_poly[1]],
        fill=(166, 243, 75, 255),
        width=stroke,
        joint="curve",
    )

    # Center keyway notch inside OBD-II socket
    notch_w = int(size * 0.08)
    notch_h = int(size * 0.045)
    draw.rectangle(
        (cx - notch_w // 2, top_y, cx + notch_w // 2, top_y + notch_h),
        fill=(166, 243, 75, 255),
    )

    # 2 rows of 8 pins inside connector
    pin_r = max(2, int(size * 0.017))
    row1_y = int(size * 0.35)
    row2_y = int(size * 0.45)
    for row_y, span_factor in ((row1_y, 0.22), (row2_y, 0.18)):
        span = int(size * span_factor)
        for i in range(8):
            px = int((cx - span) + (2 * span * i / 7))
            color = (166, 243, 75, 255) if i in (1, 3, 5, 6) else (226, 231, 235, 255)
            draw.ellipse((px - pin_r, row_y - pin_r, px + pin_r, row_y + pin_r), fill=color)

    # Diagnostic pulse / checkmark wave bar at bottom
    bar_y1 = int(size * 0.65)
    bar_y2 = int(size * 0.79)
    draw.rounded_rectangle(
        (int(size * 0.20), bar_y1, int(size * 0.80), bar_y2),
        radius=int(size * 0.05),
        fill=(23, 33, 43, 255),
        outline=(83, 98, 115, 255),
        width=max(2, size // 96),
    )
    mid_y = (bar_y1 + bar_y2) // 2
    pulse_pts = [
        (int(size * 0.25), mid_y),
        (int(size * 0.36), mid_y),
        (int(size * 0.43), bar_y1 + int(size * 0.03)),
        (int(size * 0.50), bar_y2 - int(size * 0.03)),
        (int(size * 0.57), bar_y1 + int(size * 0.04)),
        (int(size * 0.63), mid_y),
        (int(size * 0.75), mid_y),
    ]
    draw.line(pulse_pts, fill=(166, 243, 75, 255), width=max(3, size // 36), joint="curve")

    return img


def main() -> None:
    assets_dir = Path(__file__).resolve().parent.parent / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    master = draw_icon(512)
    png_256 = master.resize((256, 256), Image.Resampling.LANCZOS)
    png_256.save(assets_dir / "elm327_tester.png", format="PNG")

    ico_sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    master.save(assets_dir / "elm327_tester.ico", format="ICO", sizes=ico_sizes)


if __name__ == "__main__":
    main()
