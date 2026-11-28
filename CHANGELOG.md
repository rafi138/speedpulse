# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.3] - 2026-11-28

### Fixed

- **The Linux `.deb` did not start on Ubuntu 24.04 or 25.x, nor on Debian 13.**
  Every release so far was built on GitHub's `ubuntu-latest` image, which
  had moved on to Ubuntu 26.04. Libraries bundled from there (glib, lcms2)
  required glibc 2.43, while Ubuntu 24.04 has 2.39 — and because the package
  only declared `libc6 (>= 2.38)`, it installed cleanly and then failed at
  launch. The build is now pinned to Ubuntu 24.04, the oldest supported
  release; a new check refuses to release a bundle that needs a newer glibc;
  and the `.deb` declares the glibc version its contents really need.

## [0.1.2] - 2026-11-28

### Added

- **GNOME panel text**: on GNOME Shell (Ubuntu's default desktop) the rates
  are now drawn by the panel itself next to the icon, in the system font —
  the same size as the battery percentage, following the system text-size
  setting. The panel gives every tray icon a fixed 16x16 px square, which no
  icon layout can fill with legible text, so SpeedPulse now serves its own
  StatusNotifierItem (text label, icon and menu) over D-Bus instead of
  Qt's icon-only one. Settings → *Show rates as panel text* switches back to
  an icon without text.
- New dependency on Linux only: `jeepney` (pure Python, MIT) for that D-Bus
  service. `SPEEDPULSE_TRAY=qt` forces Qt's generic tray icon in case the
  indicator ever misbehaves.

### Changed

- Tray labels are fitted to their drawn glyphs rather than to the font's
  line boxes, in both layouts, so the digits are markedly larger in the
  same space. The two-line layout shows the bare numbers — download in
  green over upload in blue, the colours of the app icon's arrows.
- On GNOME the icon-only style is rendered at the tray slot's true pixel
  size, which keeps it crisp on fractional display scales.
- The app reports the released version in `--version` and the About box
  (it said 0.1.0).

### Fixed

- Tray text overflowed its icon at 2x text size on HiDPI displays: the fit
  loop stepped down one pixel at a time and gave up before finding a size
  that fit.

## [0.1.1] - 2026-11-15

### Fixed

- The bundled Qt xcb platform plugin requires the xcb-util library family
  at runtime; PyInstaller does not bundle them and the deb did not declare
  them all, so the app could fail to start on X11 sessions on minimal
  systems. The deb now declares the complete set, CI bundles it, and a new
  X11 boot smoke test guards it.
- macOS bundle ships the SpeedPulse icon (.icns) and version metadata.

## [0.1.0] - 2026-11-15

### Added

- **Floating widget**: draggable, resizable, always-on-top desktop display
  with large green/blue rates — for panels whose tray slot is too small to
  hold legible tray text. Enable from the tray menu or Settings; position
  and size are remembered.
- **Tray layout & text size options**: choose between two-line (square) and
  side-by-side (wide, text-width-sized) tray text, and scale the tray text
  size from 0.6x to 2x in Settings.
- Live download/upload throughput in the system tray, sampled from OS
  interface counters with suspend/resume and counter-reset guards.
- Per-interface selection with automatic filtering of loopback and virtual
  interfaces (docker, bridges, veth, VMware/VirtualBox); VPN tunnels opt-in.
- Bits-per-second or bytes-per-second display, decimal or 1024-based units.
- Tray text rendered with a contrasting outline for legibility on light and
  dark panels; HiDPI-aware rendering.
- Settings dialog: units, update interval, interface selection, tray text
  colour, launch-at-login.
- Launch-at-login support: XDG autostart (Linux), HKCU Run key (Windows),
  LaunchAgent plist (macOS, App-Translocation-safe).
- Single-instance enforcement via OS-level advisory file locks.
- Configuration as TOML with safe defaults, clamping and forward-compatible
  parsing; corrupt or partial config files never crash the app.
- Test suite: pure-core unit tests plus offscreen GUI smoke tests; CI across
  Linux/Windows/macOS on Python 3.11–3.14 with ruff and pyright gates.

[Unreleased]: https://github.com/rafi138/speedpulse/compare/v0.1.3...HEAD
[0.1.3]: https://github.com/rafi138/speedpulse/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/rafi138/speedpulse/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/rafi138/speedpulse/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/rafi138/speedpulse/releases/tag/v0.1.0
