"""Generate the SpeedPulse icon set from the vector icon in the package.

The drawing itself lives with the app (``speedpulse.ui.app_icon``) because
the GNOME panel-text indicator sends the same icon over D-Bus at runtime.
Outputs into packaging/icons/: PNGs at tray/installer sizes plus a
multi-resolution .ico (ICO writing needs Pillow; PNGs come from Qt).
Run from anywhere: ``python packaging/make_icons.py``
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from speedpulse.ui.app_icon import draw_app_icon  # noqa: E402

OUT = ROOT / "packaging" / "icons"
PNG_SIZES = [16, 22, 24, 32, 48, 64, 128, 256]
ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for size in PNG_SIZES:
        target = OUT / f"speedpulse_{size}.png"
        if not draw_app_icon(size).save(str(target), "PNG"):
            print(f"failed to write {target}", file=sys.stderr)
            return 1
        print(f"wrote {target}")

    from PIL import Image

    base = Image.open(OUT / "speedpulse_256.png")
    ico_target = OUT / "speedpulse.ico"
    base.save(str(ico_target), format="ICO", sizes=[(s, s) for s in ICO_SIZES])
    print(f"wrote {ico_target}")

    icns_target = OUT / "speedpulse.icns"
    base.save(str(icns_target), format="ICNS", sizes=[(s, s) for s in ICO_SIZES])
    print(f"wrote {icns_target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
