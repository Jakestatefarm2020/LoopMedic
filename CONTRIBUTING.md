# Contributing to LoopMedic

Thanks for helping. LoopMedic is a safety tool, so changes are judged first on whether they could cause a
**missed** power-off or a **false** one.

## Ways to help

- **Hardware reports:** tell us your motherboard, cooler and whether LoopMedic found the pump and CPU sensors.
  Use the **Hardware report** issue template.
- **Missed or false power-offs:** these are the most valuable reports. Use the **Missed or false power-off**
  template and attach logs.
- **Bug reports and feature ideas:** use the matching issue template.
- **Code:** please open an issue first for anything bigger than a small fix, so we can agree on the approach.

Security problems go through the [security policy](SECURITY.md), not public issues.

## Design rules

Every change has to respect these, in this order:

1. Never miss a real failure.
2. Never power off falsely.
3. Never silently stop protecting. If protection can't run, the user is told.
4. Every existing trip or guard is load-bearing. Weakening one is a deliberate, documented decision.
5. Hardware access is read-only. LoopMedic never writes fan, pump, GPU or cooler settings.

Also:

- Windows and Linux are kept in feature parity. A change to one needs the matching change to the other, or a
  clear note why not.
- Use the monotonic clock for timing, not wall-clock time.
- See `windows/ARCHITECTURE.md` for how the pieces fit together.

## Building and testing

Windows (needs .NET Framework 4.x and Python 3.8+). First put the
[LibreHardwareMonitorLib](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) 0.9.6 DLLs in
`windows/lhm/` (they aren't in the repo), then:

```powershell
cd windows
.\build.ps1
python tests\run-tests.py
```

Linux (needs Python 3):

```bash
cd linux
python3 tests/run-tests.py
```

All tests use fake sensors and dry-run mode. Nothing powers off.

## Pull requests

- Keep each pull request to one change.
- Add or update tests on both platforms for any change to trip logic, timers, control files, setup or updates.
- Update the CHANGELOG for that platform, and the README or ARCHITECTURE.md if behavior changes.
- All tests must pass on both platforms.
- Never commit secrets, signing keys or personal email settings.
- Releases are built and signed by the maintainer only.

## License

LoopMedic is released under the PolyForm Noncommercial License 1.0.0 (see `LICENSE.md`). By contributing, you
agree that your contribution is released under the same license.
