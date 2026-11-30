# Security Policy

LoopMedic runs as SYSTEM on Windows and as root on Linux, and it can power the PC off. Security bugs and
safety bugs both matter here.

## Supported versions

| Version | Supported |
|---|---|
| 2.4.x (latest) | Yes |
| Older | No. Please update first |

## How to report

**Please don't open a public issue for a security problem.**

Report it privately through GitHub: the repository's **Security** tab, then **Report a vulnerability**.

Please include:

- The LoopMedic version and platform (Windows 10/11, or Linux distro)
- What the problem is and what an attacker or a fault could do with it
- Steps to reproduce, or a proof of concept
- Any log lines that help (Windows: `C:\ProgramData\LoopMedic\loopmedic.log`;
  Linux: `journalctl -u loopmedic` or `/var/log/loopmedic/loopmedic.log`)

## What counts

Report privately:

- A way for a standard (non-admin) user or program to gain admin, SYSTEM or root rights through LoopMedic
- A way to **stop or delay a power-off** without it being shown loudly as paused or not protecting
- A way to make LoopMedic **power off falsely** from a standard user account (beyond the "power off now" button,
  which is intended)
- Bypassing the update signature check, downgrade protection or archive path checks
- Reading or recovering the stored email password from a standard user account
- Anything that makes LoopMedic write to fan, pump, GPU or cooler settings (it must be read-only)

Known and accepted (no need to report):

- Any local user can pause protection for up to 30 minutes at a time, by design
- Windows downloads aren't code-signed, so SmartScreen warns
- Manual installs (zip + Install.bat) rely on GitHub HTTPS, not the release signature

Ordinary bugs, such as a missed or false trip that isn't caused by someone on purpose, can go in a normal issue
using the **Missed or false power-off** template.

## What to expect

LoopMedic is maintained by one person in their spare time. We'll do our absolute best to reply to your report
and resolve the problem, with the most serious issues first. If you'd like credit, we're happy to add it to
the CHANGELOG.

Please give a reasonable amount of time to fix the problem before you disclose it publicly.
