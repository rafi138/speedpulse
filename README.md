# SpeedPulse

> The pulse of your connection, in your tray. Live network throughput for
> Windows, macOS and Linux — with speed tests on the way.

**Status: early development (v0.1).** SpeedPulse lives in your system tray
and shows your real-time download/upload throughput, measured from the OS's
interface counters — no external servers involved.

## Features (v0.1)

- **Live throughput** — aggregate down/up rates updated every second
- **GNOME panel text** — on Ubuntu/GNOME the panel itself draws the rates
  next to the icon in the system font, the same size as the battery
  percentage
- **Floating widget** — a large, draggable, always-on-top desktop display
  for when the tray slot is too small; resizable, position remembered
- **Adjustable tray text** — two-line (square) or side-by-side (wide)
  layout, 0.6x–2x text size
- **Per-interface control** — physical interfaces by default; virtual
  interfaces (docker, bridges, loopback) filtered out; VPN tunnels opt-in
- **Bits or bytes** — Mbps or MB/s, decimal or 1024-based units
- **Dark & light panels** — outlined tray text that stays legible anywhere
- **Launch at startup** — app-managed autostart, no installer tricks
- **Single instance** — only one copy runs per user session; a second
  launch simply exits
- **Settings that persist** — plain TOML in your config directory

## Roadmap

| Release | Scope |
|---|---|
| v0.1 (in progress) | Live throughput tray app |
| v0.2 | Speed tests: built-in HTTP backend, optional Ookla CLI integration (never bundled), LibreSpeed for self-hosters; scheduled + on-demand |
| v0.3 | History with graphs, data-usage totals, data-cap alerts, CSV/JSON export |
| v1.0 | Polished installers: `.deb`, Windows installer + portable, macOS dmg — all built by CI from a git tag |

## Install

**PyPI** (once a version has been published — check the
[project page](https://pypi.org/project/speedpulse/)):

```bash
pip install speedpulse        # or: pipx install speedpulse
```

**From the GitHub releases** (preferred for end users): grab the `.deb`,
Windows installer/portable, or macOS dmg from the
[releases page](https://github.com/rafi138/speedpulse/releases).

**From source:**

```bash
git clone https://github.com/rafi138/speedpulse
cd speedpulse
python -m venv .venv && source .venv/bin/activate
pip install -e .
speedpulse
```

- **GNOME/Ubuntu**: needs the *AppIndicator and KStatusNotifierItem Support*
  extension (pre-installed on Ubuntu). GNOME gives every tray icon a fixed
  16×16 px square — too small for legible text — so there SpeedPulse shows
  the rates as **panel text** next to its icon instead: drawn by GNOME in
  the system font, the same size as the battery percentage.
- **KDE, Xfce, Cinnamon, MATE** and most other Linux desktops show tray
  icons natively.
- Windows/macOS: no extra requirements.

## Platform notes

- **GNOME without the AppIndicator extension**: GNOME Shell has no tray of
  its own, so nothing can show a tray icon. SpeedPulse detects this and logs
  a hint (`speedpulse -v`).
- **Icon-only on GNOME**: Settings → *Show rates as panel text* switches the
  indicator back to an icon without text, like on other desktops.
- **Classic tray icon on GNOME**: `SPEEDPULSE_TRAY=qt speedpulse` bypasses
  the panel-text indicator and uses Qt's generic tray icon — the escape
  hatch should the indicator ever misbehave.
- **Tray text too small elsewhere**: try Settings → *Tray layout* and *Tray
  text size*, or enable the *floating widget*.
- **Unsigned builds**: until code signing is set up, Windows may show a
  SmartScreen prompt and macOS Gatekeeper requires *System Settings →
  Privacy & Security → Open Anyway* on first launch.

## Development

```bash
pip install -e ".[dev]"
pre-commit install
pytest            # pure-core tests + offscreen GUI smoke tests
ruff check . && ruff format --check .
pyright src tests
```

On Linux the tests also need `dbus-daemon`: the GNOME panel-text indicator
is exercised against a private session bus.

The codebase is strictly split: `src/speedpulse/core/` is pure Python
(headless-testable, no GUI imports); `src/speedpulse/ui/` is a thin Qt
adapter layer. See [PLAN.md](PLAN.md) for the full architecture and roadmap.

## Contributing

Contributions are welcome — please open an issue first for anything beyond
small fixes. PRs are reviewed by the maintainer before merging; see
[CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
