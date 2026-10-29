"""Draws News Lite's app icons (a white serif N on the hub's navy) into lite/static/ as PNGs."""
import os
from playwright.sync_api import sync_playwright

OUT = os.path.join(os.path.dirname(__file__), "..", "lite", "static")
os.makedirs(OUT, exist_ok=True)
NAVY, RULE = "#2f3b52", "#8fa6cf"


def svg(maskable):
    # A maskable icon fills the square (Android crops it to its own shape) and keeps the N inside the central
    # safe circle; the plain one is a rounded square with transparent corners.
    size, cap = (250, 0.70) if maskable else (340, 0.70)
    base = 256 + size * cap / 2 - (14 if not maskable else 10)
    rule_y = base + (26 if not maskable else 20)
    rule_w = size * (0.62 if not maskable else 0.62)
    bg = (f'<rect width="512" height="512" fill="{NAVY}"/>' if maskable else
          f'<rect width="512" height="512" rx="112" fill="{NAVY}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="100%" height="100%">{bg}'
            f'<text x="256" y="{base:.0f}" text-anchor="middle" font-family="Georgia, \'Times New Roman\', serif" '
            f'font-weight="700" font-size="{size}" fill="#fff">N</text>'
            f'<rect x="{256 - rule_w / 2:.0f}" y="{rule_y:.0f}" width="{rule_w:.0f}" height="{size * 0.045:.0f}" '
            f'rx="{size * 0.0225:.0f}" fill="{RULE}"/></svg>')


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    for name, px, maskable in (("icon-192.png", 192, False), ("icon-512.png", 512, False),
                               ("icon-maskable-512.png", 512, True)):
        pg = b.new_page(viewport={"width": px, "height": px})
        pg.set_content(f'<html style="background:transparent"><body style="margin:0;background:transparent">'
                       f'<div style="width:{px}px;height:{px}px">{svg(maskable)}</div></body></html>')
        pg.screenshot(path=os.path.join(OUT, name), omit_background=True)
        pg.close()
    b.close()
print(sorted(os.listdir(OUT)))
