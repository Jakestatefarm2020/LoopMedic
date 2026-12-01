#!/usr/bin/env bash
# LoopMedic for Linux - by Jake, (c) 2026
# Guided setup + install. Run as your normal user:  ./install.sh   (it asks for sudo when needed)
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
if [ "$(id -u)" -eq 0 ]; then
    echo "Run ./install.sh as your normal user (not with sudo) - it asks for sudo itself."
    exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 is missing. Install it first: Arch: sudo pacman -S python | Debian/Ubuntu: sudo apt install python3 | Fedora: sudo dnf install python3 | openSUSE: sudo zypper install python3"
    exit 1
fi
exec python3 loopmedic/setup_loopmedic.py "$@"
