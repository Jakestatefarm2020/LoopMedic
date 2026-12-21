# LoopMedic

**Powers your PC off if your CPU cooler stops (Air Cooler, AIO, or Custom Liquid), instead of letting the CPU sit at its thermal limit unnoticed.** Works with **air coolers** (watches the CPU fan) as well as **AIOs and custom liquid loops** (watches the pump). Setup asks which cooler you have.

<p align="center">
  <img src="docs/panel.png" alt="LoopMedic tray panel in AIO / Liquid Cooler mode (Neon Dark theme)" width="320">&nbsp;&nbsp;&nbsp;
  <img src="docs/panel-air.png" alt="LoopMedic tray panel in Air Cooler mode showing CPU fan (Neon Dark theme)" width="320">
</p>

LoopMedic runs quietly from startup and checks your CPU cooler (pump or CPU fan) and CPU temperature every 2 seconds.

| When...                                                  | for...                    | then...                                                 |
|----------------------------------------------------------|---------------------------|---------------------------------------------------------|
| the pump / CPU fan has **stopped** (150 rpm or less)     | 10 s                      | an alarm with a 30 s countdown, then a forced power-off |
| the CPU is at or above its limit                         | 30 s (60 s on some chips) | same                                                    |
| the pump / CPU fan is **slower** than usual              | 10 s                      | a warning only                                          |

It only reads sensors: it never changes a fan or pump speed and leaves your cooler's app alone.
"Only reads" means no setting is ever changed. To read the sensors, though, the driver (PawnIO on Windows,
the kernel's hwmon drivers on Linux) briefly writes the sensor chip's index and bank registers - that's
how those chips are read, and why monitoring tools share a lock so they don't get in each other's way.

**Also:** a **power-off log** (the last 5 minutes of pump speed and CPU temperature, shown as graphs
after a power-off, and a plain verdict if the PC ever went off unexpectedly) · a short **monthly checkup** ·
your graphics card's temperature in the tray (view only) · **ntfy** phone push, **Discord** webhook, and
optional SMTP email alerts · **dead case-fan warnings** with auto-learning zero-RPM curves · **seven tray
themes** · a **guided GUI setup wizard** (with CLI fallback on Linux) · a self-check at every boot and a
self-test every month · an **experimental** early warning for a pump or fan that is slowly slowing down
(off unless you turn it on in setup).

<p align="center">
  <img src="docs/power-off-log.png" alt="LoopMedic power-off log window showing 5-minute cooler and CPU graphs plus plain-English verdict after an unexpected power loss" width="460"><br>
  <sub><em>Power-off log shown on the next boot after an unexpected power cut — 5 minutes of cooler speed &amp; CPU temperature plus a plain-English verdict.</em></sub>
</p>

> **No warranty.** LoopMedic is an *extra* layer of protection on top of the ones your PC already has (BIOS
> fan-fail and temperature shutdowns, the CPU's own thermal limits). It can miss a failure, and it can power
> your PC off when nothing is wrong. Use it at your own risk; see [LICENSE.md](LICENSE.md).

## Download

From the [latest release](../../releases/latest), under **Assets**:

> [!IMPORTANT]
> Don't use GitHub's green **Code → Download ZIP** button. That's the source code only, without the sensor
> library LoopMedic needs, so setup can't run from it.

- **Windows 10 / 11:** `LoopMedic.zip` - unzip, run `Install.bat`, follow the setup.
  Guide: [windows/package/README.txt](windows/package/README.txt)
- **Linux (systemd):** `LoopMedic-Linux.tar.gz` - unpack, run `bash install.sh` as your normal user.
  Guide: [linux/README.txt](linux/README.txt)
- **LoopAnalyzer (Windows Early Preview):** [analyzer-v0.5](../../releases/tag/analyzer-v0.5) - optional PC health & crash diagnostics companion for LoopMedic 2.5.5+.

**Updating:** click the version number at the top of the tray panel. Nothing checks in the background.
Releases are signed, and the tray refuses a download whose signature doesn't match.

**Release signing keys** (RSA-3072; fingerprint = SHA-256 of the key's modulus). Updates are accepted only if
signed by one of these two:

| key | fingerprint |
|---|---|
| Main   | `D2DD 9D2B 5A05 B6CF E1DE 1FF4 E5D7 B3D9 0F10 8D8C 0394 70A7 F1CD BA84 76E2 D6FC` |
| Backup | `F39B 6717 DC87 ACB9 DBAD 67A7 C362 B5C0 98A3 1F5A 18AD F417 99BE 77DD 295F 872D` |
| LoopAnalyzer | `74CA 60C8 66BC B6AA 313B BE09 A320 0980 9685 168E 41EF E9B8 AB15 F02A 39C9 597C` |

<details>
<summary><b>For developers</b>: repo layout, building, tests</summary>

```
windows/   C# watchdog (src/), tray app (tray/), installer + setup scripts, tests
linux/     Python (standard library) systemd service, PySide6 tray, setup, tests
tools/     pack-release.py (builds + signs both packages), panel-screenshot.py, real-tests/
```

- **Windows:** put the [LibreHardwareMonitorLib](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)
  0.9.6 DLLs in `windows/lhm/`, run `windows/build.ps1`, then `windows/tests/run-tests.py` (fake sensors,
  never powers off).
- **Linux:** nothing to build; `linux/tests/run-tests.py`.
- **Packages:** `python tools/pack-release.py [folder]`. Needs the signed [PawnIO](https://pawnio.eu)
  installer in `windows/package/pawnio/` and the author's release key, so packages you build yourself won't
  pass the trays' updater.

How it works, including the threat model: [windows/ARCHITECTURE.md](windows/ARCHITECTURE.md).
What changed: [windows/CHANGELOG.md](windows/CHANGELOG.md) · [linux/CHANGELOG.md](linux/CHANGELOG.md).

</details>

## License

[PolyForm Noncommercial 1.0.0](LICENSE.md): free to use, change and share for any noncommercial purpose.
Commercial use needs the author's permission. Third-party parts (LibreHardwareMonitorLib, PawnIO) keep their
own licenses: [THIRD-PARTY-NOTICES.txt](windows/package/THIRD-PARTY-NOTICES.txt).
