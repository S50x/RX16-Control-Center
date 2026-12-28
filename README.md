# RX16 Control Center

A lightweight control center for the **ACEMAGIC RX16** laptop (AMD Ryzen 7 H 255 "Hawk Point", Radeon 780M) on Windows 11.
مركز تحكم خفيف لجهاز **ACEMAGIC RX16**: البطارية، الحساسات، أوضاع الطاقة، والتحكم بواط المعالج.

## Features
- **Battery**: charge level, charge/discharge watts, time left, health, live charge-cycle count, lifespan estimate, monthly usage
- **Power modes**: Adaptive / Eco / Balanced / Performance (Windows power mode + CPU limits + SMU wattage limits, 8–54 W)
- **Sensors**: CPU/GPU temperature, clocks, load, real CPU-core watts from the SMU power table, RAM
- **Running apps** with battery impact, **NZXT-style overlay** (Ctrl+Shift+O), tray icon, notifications (80 % charge, low battery)
- Arabic / English UI, updates from GitHub Releases (asks before installing, SHA-256 verified)
- Light on resources: ~0.05 % CPU and ~36 MB RAM in the background

## Install
Download `RX16 Control Center Setup <version>.exe` from [Releases](../../releases) and run it.
Embedded Python and the WebView2 SDK are bundled. Wattage control also needs the [PawnIO](https://pawnio.eu) driver: `winget install namazso.PawnIO`.

> Since 1.5.1 wattage control uses the signed PawnIO driver instead of RyzenAdj's WinRing0/inpoutx64; updating removes inpoutx64. It only runs on the RX16's CPU family (Hawk Point). Battery/charging needs a laptop.

## Project layout
| Path | |
|---|---|
| `app/` | the service (`x16power.pyw`), UI (`ui/index.html`), sensors, updater, SMU access (`smu.py`), bundled Python / WebView2 / PawnIO module |
| `source/` | C# host exe (tray, overlay, WebView2 window), setup wizard, build & release scripts |

Build: `source\build.ps1` → `source\build-setup.ps1` → `source\release.ps1 -Notes "..."`.

## Third-party
[PawnIO.Modules](https://github.com/namazso/PawnIO.Modules) `RyzenSMU.bin` 0.2.12 (LGPL-2.1, see `app/pawnio/COPYING`) · SMU mailbox details from [RyzenAdj](https://github.com/FlyGoat/RyzenAdj) · [Python](https://www.python.org/) embeddable (PSF License) · [Microsoft WebView2](https://www.nuget.org/packages/Microsoft.Web.WebView2) SDK.
