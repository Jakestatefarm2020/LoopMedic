#!/usr/bin/env python3
"""
LoopMedic tray icon for Linux (made for KDE Plasma) - by Jake, (c) 2026

Shows the shield icon, a live panel (pump, CPU, every fan) and the trip pop-up
with a countdown. It only READS /run/loopmedic/status.json and drops small
request files into /var/lib/loopmedic/control. The power-off itself is done by
the root service, so closing this app never turns the protection off.

Needs PySide6 (CachyOS / Arch: sudo pacman -S pyside6).

Options (mostly for testing):
  --status FILE  --control DIR  --log FILE   other locations
  --open                                     open the panel at start
  --shot-panel PNG / --shot-trip PNG         render to a picture and exit
"""
import argparse
import base64
import getpass
import glob
import grp
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QAction, QActionGroup, QBrush, QColor, QCursor, QDesktopServices, QFont, QFontMetricsF, QGuiApplication,
                           QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon, QWidget

AUTHOR = "by Jake"

try:
    # loopmedic.py sits next to this file (/opt/loopmedic); it holds the one copy of the release key
    from loopmedic import VERSION as TRAY_VERSION, verify_signature
except Exception:
    TRAY_VERSION = "0"

    def verify_signature(data, sig, key=None):   # can't check -> never install
        return False

# ------------------------------------------------------------------ updates
# Only when the user clicks the version in the panel. Asks GitHub for the latest release, downloads
# LoopMedic-Linux.tar.gz + .sig and refuses anything the LoopMedic release key didn't sign.
REPO = "Jakestatefarm2020/LoopMedic"
def version_tuple(v):
    try:
        return tuple(int(x) for x in v.strip().lstrip("vV").split("."))
    except ValueError:
        return None


def http_get(url, accept=None):
    headers = {"User-Agent": "LoopMedic-tray"}
    if accept:
        headers["Accept"] = accept
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
        return r.read()


def check_latest(current):
    """Returns (release dict or None if up to date, error text or None)."""
    try:
        d = json.loads(http_get(f"https://api.github.com/repos/{REPO}/releases/latest", "application/vnd.github+json"))
    except urllib.error.HTTPError as e:
        return None, "No release has been published on GitHub yet." if e.code == 404 else f"GitHub answered {e.code}."
    except (urllib.error.URLError, OSError, ValueError) as e:
        return None, f"Couldn't reach GitHub ({e})."
    rel = {"version": str(d.get("tag_name") or "").lstrip("vV"), "notes": d.get("body") or "",
           "page": d.get("html_url") or f"https://github.com/{REPO}/releases"}
    for a in d.get("assets") or []:
        if a.get("name") == "LoopMedic-Linux.tar.gz":
            rel["pkg"] = a.get("browser_download_url")
        if a.get("name") == "LoopMedic-Linux.tar.gz.sig":
            rel["sig"] = a.get("browser_download_url")
    new, now = version_tuple(rel["version"]), version_tuple(current)
    return (rel if new and now and new > now else None), None


def download_update(rel):
    """Download + signature check (a fast pre-filter: the root step checks again in a root-only folder).
    Returns (package, sig) paths in a temp folder, or raises with a readable message."""
    if not rel.get("pkg") or not rel.get("sig"):
        raise RuntimeError("This release has no signed Linux package - download it from GitHub instead.")
    data = http_get(rel["pkg"])
    sig_text = http_get(rel["sig"]).strip()
    sig = base64.b64decode(sig_text)
    if not verify_signature(data, sig):
        raise RuntimeError("The download FAILED the signature check, so it was not installed. Please tell the author.")
    work = tempfile.mkdtemp(prefix="loopmedic-update-")
    pkg = os.path.join(work, "LoopMedic-Linux.tar.gz")
    with open(pkg, "wb") as f:
        f.write(data)
    sig_path = pkg + ".sig"
    with open(sig_path, "wb") as f:
        f.write(sig_text)
    return pkg, sig_path


def plain_notes(md):
    lines = [l.lstrip("#").strip() if l.startswith("#") else l for l in (md or "").replace("\r\n", "\n").split("\n")]
    text = "\n".join(lines).replace("**", "").replace("`", "").strip()
    return text or "(no notes for this release)"


class Bridge(QObject):
    """Hands results from download threads back to the Qt thread."""
    done = Signal(object)


# ------------------------------------------------------------------ theme
# Themes (tray right-click > Themes) change the background, graphs, fan bars and links: Accent = the "all good"
# graph colour and the pump bar, Accent2 = the other fan bars. STATUS colours never change with the theme, so the
# state is readable at a glance: green ARMED / Live, amber warnings, red alarms, blue tests, grey paused.
THEMES = {
    # name: (Bg, Card, Hot, CardAlt, Line, Text, Dim, Accent, Accent2, Link, Dark)
    "Carbon": ((10, 11, 13), (20, 22, 26), (30, 33, 39), (15, 17, 21), (36, 40, 48), (234, 237, 242), (122, 130, 145),
               (212, 219, 230), (116, 126, 144), (176, 185, 200), True),
    "Stealth": ((9, 11, 12), (18, 22, 25), (27, 34, 38), (14, 17, 20), (33, 41, 46), (229, 236, 234), (118, 133, 136),
                (52, 199, 123), (155, 126, 222), (155, 126, 222), True),
    "Atomic": ((10, 20, 38), (18, 34, 64), (26, 48, 88), (14, 27, 51), (34, 60, 108), (238, 243, 252), (142, 164, 204),
               (245, 197, 49), (157, 180, 216), (247, 209, 86), True),
    "Dark Side": ((11, 8, 14), (22, 16, 26), (33, 24, 40), (17, 12, 21), (44, 32, 52), (243, 237, 245), (146, 132, 156),
                  (237, 85, 146), (126, 151, 201), (244, 122, 172), True),
    "Neon Dark": ((7, 10, 23), (14, 20, 41), (22, 31, 62), (10, 15, 32), (30, 42, 82), (238, 243, 255), (130, 145, 186),
                  (26, 228, 255), (255, 71, 194), (94, 236, 255), True),
    "Neon Light": ((248, 249, 252), (236, 239, 248), (224, 228, 242), (242, 244, 250), (210, 216, 235), (22, 26, 46), (94, 104, 138),
                   (56, 72, 245), (219, 36, 118), (45, 60, 220), False),
    "Ice": ((241, 248, 253), (224, 239, 249), (208, 229, 245), (232, 243, 251), (190, 219, 238), (12, 34, 52), (68, 102, 128),
            (0, 145, 194), (38, 102, 235), (0, 126, 174), False),
}
THEME_FILE = os.path.join(os.path.expanduser("~"), ".config", "loopmedic", "theme.txt")   # per user


class T:
    name = "Carbon"
    Dark = True
    Green, Amber, Red, Blue = QColor(76, 194, 107), QColor(240, 168, 48), QColor(229, 72, 77), QColor(76, 154, 255)
    Grey, Off = QColor(138, 143, 152), QColor(90, 90, 98)

    @staticmethod
    def apply(name):
        if name not in THEMES:
            name = "Carbon"
        v = THEMES[name]
        T.Bg, T.Card, T.Hot, T.CardAlt, T.Line, T.Text, T.Dim, T.Accent, T.Accent2, T.Link = [QColor(*x) for x in v[:10]]
        T.Dark = v[10]
        T.CpuAccent = T.Accent   # all themes: Pump = CPU = Pump Fan (primary accent)
        T.name = name
        # Long warning lines: the same amber, a shade deeper on the light themes so the words stay readable.
        T.WarnText = T.Amber if T.Dark else QColor(174, 102, 0)

    @staticmethod
    def load():
        try:
            with open(THEME_FILE, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return "Carbon"

    @staticmethod
    def save():
        try:
            os.makedirs(os.path.dirname(THEME_FILE), exist_ok=True)
            with open(THEME_FILE, "w", encoding="utf-8") as f:
                f.write(T.name)
        except OSError:
            pass

    @staticmethod
    def on(bg):
        """Text that reads on top of a coloured button: black on light colours, white on dark ones."""
        c = QColor(bg)
        return QColor(0, 0, 0) if c.red() * 0.299 + c.green() * 0.587 + c.blue() * 0.114 > 150 else QColor(255, 255, 255)

    @staticmethod
    def for_state(s):
        return {"ARMED": T.Green, "WATCHING": T.Amber, "DEGRADED": T.Amber, "TRIPPED": T.Red, "TEST": T.Blue,
                "STARTING": T.Blue, "PAUSED": T.Grey}.get(s, T.Off)

    @staticmethod
    def label(s):
        return {"ARMED": "ARMED", "WATCHING": "WATCHING", "DEGRADED": "DEGRADED", "TRIPPED": "TRIPPED", "TEST": "TEST",
                "STARTING": "STARTING", "PAUSED": "PAUSED"}.get(s, "OFFLINE")


T.apply(T.load())
FAMILY = None


def font(px, bold=False):
    f = QFont(FAMILY)
    f.setPixelSize(int(round(px)))
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return f


def rounded(r, rad):
    p = QPainterPath()
    p.addRoundedRect(r, rad, rad)
    return p


def text_w(f, s):
    return QFontMetricsF(f).horizontalAdvance(s)


def text_h(f):
    return QFontMetricsF(f).height()


def fmt_n(v):
    return f"{v:,.0f}"


def parse_when(s):
    if not isinstance(s, str) or not s:
        return None
    try:
        t = s.strip().replace("Z", "+00:00")
        # .NET writes 7 fraction digits; Python 3.10 wants 6
        if "." in t:
            head, rest = t.split(".", 1)
            digits = "".join(ch for ch in rest if ch.isdigit())
            tail = rest[len(digits):]
            t = head + "." + (digits + "000000")[:6] + tail
        dt = datetime.fromisoformat(t)
        return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        return None


# ------------------------------------------------------------------ status
class Status:
    def __init__(self):
        self.at = datetime.min
        self.state = "OFFLINE"
        self.dry_run = False
        self.air = False        # air cooler mode: the CPU fan is watched instead of a pump
        self.version = ""
        self.degraded = []
        self.notes = []
        self.pump_rpm = self.cpu_temp = self.pump_min = self.cpu_max = self.pump_stopped = None
        self.last_off_at = self.last_off_reason = None
        self.shutdown_kind = self.shutdown_at = self.shutdown_text = None   # power-off log: how the last boot ended (a day)
        self.checkup_title, self.checkup_good, self.checkup_at, self.checkup_lines = None, False, None, []
        self.selftest_at, self.selftest_ok = None, None
        self.day_max_temp = self.day_min_pump = None
        self.paused_until = self.trip_deadline = None
        self.pause_cpu_limit = None
        self.trip_kind = self.trip_reason = self.trip_id = None
        self.test_available_in = 0
        self.cpu_name = ""
        self.mail_on = self.early_on = False
        self.health_id = self.health_text = None   # early warning: a notification only, never drawn in the panel
        self.fans = []
        self.read_ok = False    # file read and parsed (False = missing, mid-write or garbled)

    @property
    def cooler_title(self):
        return "CPU fan" if self.air else "Pump"

    @property
    def cooler(self):
        return "CPU fan" if self.air else "pump"

    @staticmethod
    def load(path):
        st = Status()
        try:
            with open(path, encoding="utf-8-sig") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return st
        num = lambda k: float(d[k]) if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool) else None
        st.at = parse_when(d.get("at")) or datetime.min
        st.state = str(d.get("state") or "OFFLINE")
        st.dry_run = bool(d.get("dryRun"))
        st.air = d.get("coolerType") == "air"
        st.version = str(d.get("version") or "")
        dg = d.get("degraded") or []
        st.degraded = [str(x) for x in (dg if isinstance(dg, list) else [dg]) if x]
        nt = d.get("notes") or []
        st.notes = [str(x) for x in nt if x] if isinstance(nt, list) else []
        st.pump_rpm, st.cpu_temp = num("pumpRpm"), num("cpuTemp")
        st.pump_min, st.cpu_max = num("pumpMinRpm"), num("cpuMaxTemp")
        st.pump_stopped = num("pumpStoppedRpm")
        lo = d.get("lastPowerOff")
        if isinstance(lo, dict):
            st.last_off_at, st.last_off_reason = parse_when(lo.get("at")), str(lo.get("reason") or "")
        ls = d.get("lastShutdown")
        if isinstance(ls, dict):
            st.shutdown_kind, st.shutdown_at, st.shutdown_text = ls.get("kind"), ls.get("at"), ls.get("verdictText")
        ck = d.get("checkup")
        if isinstance(ck, dict):
            st.checkup_title, st.checkup_good, st.checkup_at = ck.get("title"), ck.get("good") is True, parse_when(ck.get("at"))
            st.checkup_lines = [str(x) for x in (ck.get("lines") if isinstance(ck.get("lines"), list) else []) if x]
        sti = d.get("selfTest")
        if isinstance(sti, dict):
            st.selftest_at, st.selftest_ok = parse_when(sti.get("at")), bool(sti.get("ok"))
        st.day_max_temp, st.day_min_pump = num("dayMaxTemp"), num("dayMinPump")
        st.paused_until = parse_when(d.get("pausedUntil"))
        pl = d.get("pauseCpuLimit")
        st.pause_cpu_limit = float(pl) if isinstance(pl, (int, float)) else None
        st.trip_deadline = parse_when(d.get("tripDeadline"))
        st.trip_kind, st.trip_reason = d.get("tripKind"), d.get("tripReason")
        st.trip_id = d.get("tripId") if isinstance(d.get("tripId"), str) else None
        st.test_available_in = num("testAvailableIn") or 0
        st.cpu_name = str(d.get("cpuName") or "")
        st.mail_on = d.get("mail") is True
        st.early_on = d.get("earlyWarning") is True
        hw = d.get("healthWarning")
        if isinstance(hw, dict) and hw.get("id") and hw.get("text"):
            st.health_id, st.health_text = str(hw["id"]), str(hw["text"])
        for f in d.get("fans") or []:
            if isinstance(f, dict):
                r = f.get("rpm")
                lr = f.get("lastRpm")
                st.fans.append({"id": str(f.get("id") or ""),
                                "name": str(f.get("name") or "?"),
                                "rpm": float(r) if isinstance(r, (int, float)) and not isinstance(r, bool) else None,
                                "pump": bool(f.get("pump")),
                                "state": str(f.get("state") or ""),
                                "last_rpm": float(lr) if isinstance(lr, (int, float)) and not isinstance(lr, bool) else None,
                                "stopped_at": f.get("stoppedAt")})
        st.read_ok = True
        if (datetime.now() - st.at).total_seconds() > 20:   # 20 s without data = offline
            st.state = "OFFLINE"
        return st


# ------------------------------------------------------------------ icon
def make_icon(state, sz=64):
    pm = QPixmap(sz, sz)
    pm.fill(Qt.transparent)
    g = QPainter(pm)
    g.setRenderHint(QPainter.Antialiasing)
    w, m = float(sz), sz * 0.06
    p = QPainterPath()
    p.moveTo(w / 2, m)
    p.lineTo(w - m * 1.5, w * 0.2)
    p.lineTo(w - m * 1.5, w * 0.5)
    p.cubicTo(w - m * 2, w * 0.78, w * 0.68, w * 0.9, w / 2, w - m)
    p.cubicTo(w * 0.32, w * 0.9, m * 2, w * 0.78, m * 1.5, w * 0.5)
    p.lineTo(m * 1.5, w * 0.2)
    p.closeSubpath()
    g.fillPath(p, T.for_state(state))
    g.setPen(QPen(QColor(0, 0, 0, 160), max(1.0, sz / 16)))
    g.drawPath(p)
    glyph = {"TRIPPED": "!", "WATCHING": "!", "PAUSED": "II", "OFFLINE": "?", "DEGRADED": "?", "TEST": "T"}.get(state, "")
    if not glyph:
        pen = QPen(Qt.white, sz / 8)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        g.setPen(pen)
        g.drawPolyline([QPointF(w * 0.32, w * 0.5), QPointF(w * 0.46, w * 0.64), QPointF(w * 0.7, w * 0.36)])
    else:
        f = QFont(FAMILY)
        f.setPixelSize(int(sz * 0.42))
        f.setBold(True)
        g.setFont(f)
        g.setPen(Qt.white)
        g.drawText(QRectF(0, -sz * 0.02, w, w), Qt.AlignCenter, glyph)
    g.end()
    return QIcon(pm)


def sparkline(g, r, hist, c, floor):
    if len(hist) < 2:
        return
    lo, hi = min(hist), max(hist)
    pad = max((hi - lo) * 0.15, abs(hi) * 0.03, floor)   # same scaling as the Windows tray
    lo, hi = lo - pad, hi + pad
    n = len(hist)
    pts = [QPointF(r.x() + r.width() * i / (n - 1), r.bottom() - r.height() * (v - lo) / (hi - lo)) for i, v in enumerate(hist)]
    area = QPainterPath(QPointF(pts[0].x(), r.bottom()))
    for p in pts:
        area.lineTo(p)
    area.lineTo(pts[-1].x(), r.bottom())
    area.closeSubpath()
    grad = QLinearGradient(0, r.top(), 0, r.bottom())
    top = QColor(c)
    top.setAlpha(70)
    bot = QColor(c)
    bot.setAlpha(0)
    grad.setColorAt(0, top)
    grad.setColorAt(1, bot)
    g.fillPath(area, QBrush(grad))
    pen = QPen(c, 1.6)
    pen.setJoinStyle(Qt.RoundJoin)
    g.setPen(pen)
    g.drawPolyline(pts)


class Clickable:
    def __init__(self):
        self.buttons = []   # (QRectF, text, callback)
        self.hover = None

    def hit(self, pos):
        for r, t, cb in self.buttons:
            if r.contains(pos):
                return t, cb
        return None, None


# ------------------------------------------------------------------ panel
class Panel(QWidget, Clickable):
    W = 340

    def __init__(self, app):
        QWidget.__init__(self, None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        Clickable.__init__(self)
        self.app = app
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setWindowTitle("LoopMedic")
        self.resize(self.W, 420)
        self.need = 420

    def changeEvent(self, e):
        if e.type() == e.Type.ActivationChange and not self.isActiveWindow() and self.isVisible():
            self.hide()
            self.app.panel_hidden_at = datetime.now()
        super().changeEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.hide()

    def mouseMoveEvent(self, e):
        t, _ = self.hit(e.position())
        if t != self.hover:
            self.hover = t
            self.setCursor(Qt.PointingHandCursor if t else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        self.hover = None
        self.update()

    def mousePressEvent(self, e):
        _, cb = self.hit(e.position())
        if cb:
            cb()

    def place(self):
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        wa = scr.availableGeometry()
        geo = self.app.tray.geometry()
        anchor = geo.center() if geo.isValid() and not geo.isEmpty() else QCursor.pos()
        m = 12
        x = min(max(anchor.x() - self.width() // 2, wa.left() + m), wa.right() - self.width() - m)
        y = wa.bottom() - self.height() - m if anchor.y() > wa.center().y() else wa.top() + m
        self.move(x, y)   # Wayland may ignore this and let KWin place the window

    def paintEvent(self, e):
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setRenderHint(QPainter.TextAntialiasing)
        st = self.app.current
        self.buttons = []
        W, pad, y = float(self.width()), 16.0, 14.0
        g.fillPath(rounded(QRectF(0, 0, W, self.height()), 10), T.Bg)

        fBig, fMid, fSmall, fTiny, fHead = font(22, True), font(13), font(11.5), font(10, True), font(16, True)
        # header
        g.setFont(fHead)
        g.setPen(T.Text)
        g.drawText(QPointF(pad, y + QFontMetricsF(fHead).ascent()), "LoopMedic")
        # the version doubles as "check for updates": soft blue + hand cursor on hover, click to check
        vtext = "v" + (st.version or TRAY_VERSION) + ("  checking..." if self.app.update_busy else "")
        g.setFont(fTiny)
        g.setPen(T.Link if self.hover == "#version" else T.Dim)
        vx, vbase = pad + text_w(fHead, "LoopMedic") + 5, y + QFontMetricsF(fHead).ascent()
        g.drawText(QPointF(vx, vbase), vtext)
        fm = QFontMetricsF(fTiny)
        self.buttons.append((QRectF(vx - 2, vbase - fm.ascent() - 3, text_w(fTiny, vtext) + 4, fm.height() + 6), "#version",
                             self.app.check_updates))
        sc = T.for_state(st.state)
        label = T.label(st.state) + (" (DRY RUN)" if st.dry_run else "")
        lw = text_w(fTiny, label)
        pill = QRectF(W - pad - lw - 28, y + 2, lw + 28, 22)
        bg = QColor(sc)
        bg.setAlpha(40)
        g.fillPath(rounded(pill, 11), bg)
        g.setBrush(sc)
        g.setPen(Qt.NoPen)
        g.drawEllipse(QRectF(pill.x() + 9, pill.y() + 7.5, 7, 7))
        g.setFont(fTiny)
        g.setPen(sc)
        g.drawText(QRectF(pill.x() + 20, pill.y(), lw + 4, pill.height()), Qt.AlignVCenter | Qt.AlignLeft, label)
        y += 38

        # what's weakening the protection
        if st.degraded:
            g.setFont(fSmall)
            g.setPen(T.WarnText)
            for line in st.degraded:
                box = QRectF(pad, y, W - pad * 2, 200)
                br = g.boundingRect(box, Qt.TextWordWrap, "⚠ " + line)
                g.drawText(box, Qt.TextWordWrap, "⚠ " + line)
                y += br.height() + 2
            y += 6
        # quiet notes (no pop-up): shown here only
        if st.notes:
            g.setFont(fSmall)
            g.setPen(T.Dim)
            for line in st.notes:
                box = QRectF(pad, y, W - pad * 2, 200)
                br = g.boundingRect(box, Qt.TextWordWrap, "i  " + line)
                g.drawText(box, Qt.TextWordWrap, "i  " + line)
                y += br.height() + 2
            y += 6

        y = self.draw_metric(g, y, pad, W, st.cooler_title, fmt_n(st.pump_rpm) if st.pump_rpm is not None else "—", "rpm",
                        self.pump_color(st), self.app.pump_hist,
                        # headroom of 10% of the speed above and below, so normal one-reading wiggles look small
                        max(50, (st.pump_rpm or 0) * 0.10), fBig, fMid, fSmall)
        y = self.draw_metric(g, y, pad, W, "CPU", f"{st.cpu_temp:.1f}" if st.cpu_temp is not None else "—", "°C",
                        self.cpu_color(st), self.app.cpu_hist, 1, fBig, fMid, fSmall)
        gpu = self.app.gpu.last if self.app.show_gpu else None
        if gpu:
            y = self.draw_gpu(g, y, pad, W, gpu, fSmall)

        g.setFont(fSmall)
        g.setPen(QPen(T.Line, 1))
        g.drawLine(QPointF(pad, y), QPointF(W - pad, y))
        y += 8
        g.setFont(fSmall)
        asc = QFontMetricsF(fSmall).ascent()
        lw = 45
        if st.pump_stopped is not None:     # v2.2+: trips only on a stopped pump; slow = warning
            self.draw_spec(g, pad, y + asc, lw, fSmall, "Trips:", f"{st.cooler_title} ", f"≤ {fmt_n(st.pump_stopped)} rpm",
                           "  ·  CPU ", f"≥ {st.cpu_max:.0f} °C" if st.cpu_max else "trip off")
            y += 18
            head = f"{max(0, st.cpu_max - st.cpu_temp):.0f}° headroom" if st.cpu_temp is not None and st.cpu_max else ""
            self.draw_spec(g, pad, y + asc, lw, fSmall, "Warns:", f"{st.cooler_title} ", f"< {fmt_n(st.pump_min or 0)} rpm",
                           "  ·  CPU " if head else "", head)
            y += 18
        else:
            self.draw_spec(g, pad, y + asc, lw, fSmall, "Trips:", f"{st.cooler_title} ", f"< {fmt_n(st.pump_min or 0)} rpm",
                           "  ·  CPU ", f"≥ {st.cpu_max:.0f} °C" if st.cpu_max else "trip off")
            y += 18
            if st.cpu_temp is not None and st.cpu_max:
                self.draw_spec(g, pad, y + asc, lw, fSmall, "Warns:", "CPU ", f"{max(0, st.cpu_max - st.cpu_temp):.0f}° headroom", "", "")
                y += 18
        self.draw_spec(g, pad, y + asc, lw, fSmall, "Today:", f"{st.cooler_title} ",
                       f"min {fmt_n(st.day_min_pump)} rpm" if st.day_min_pump is not None else "—",
                       "  ·  CPU ", f"peak {st.day_max_temp:.0f} °C" if st.day_max_temp is not None else "—")
        y += 18
        if st.selftest_at:
            g.setPen(T.Dim if st.selftest_ok else T.WarnText)
            g.drawText(QPointF(pad, y + asc), f"Self-test: {'OK' if st.selftest_ok else 'FAILED'} ({st.selftest_at:%d %b %Y})")
            y += 18
        if st.checkup_at and st.checkup_lines and (datetime.now() - st.checkup_at).total_seconds() <= 7 * 86400:
            ck = f"{st.checkup_title or 'Checkup'}: {'all good' if st.checkup_good else 'needs a look'}"
            g.setPen(T.Dim if st.checkup_good else T.WarnText)
            g.drawText(QPointF(pad, y + asc), ck)
            self.link(g, "View", pad + text_w(fSmall, ck) + 6, y, fSmall, self.app.show_checkup)
            y += 18
        unexpected_at = parse_when(st.shutdown_at) if st.shutdown_kind == "unexpected" else None
        if st.last_off_at or unexpected_at:
            g.setPen(T.WarnText)
            box = QRectF(pad, y, W - pad * 2, 200)
            txt = (f"⚡ LoopMedic powered off this PC on {st.last_off_at:%d %b at %H:%M}: {st.last_off_reason}" if st.last_off_at
                   else f"⚡ This PC powered off unexpectedly ({unexpected_at:%d %b at %H:%M}).")
            br = g.boundingRect(box, Qt.TextWordWrap, txt)
            g.drawText(box, Qt.TextWordWrap, txt)
            y += br.height() + 2
            if self.app.has_flight:
                self.link(g, "View log", pad, y, fSmall, self.app.show_flight_log)
                y += 18
            g.setFont(fSmall)
            g.setPen(T.Dim)
        y += 4
        if st.state == "PAUSED" and st.paused_until:
            g.setPen(T.WarnText)
            what = (f" - pump check off, CPU backstop on at {st.pause_cpu_limit:.0f} C" if st.pause_cpu_limit is not None
                    else " - not protecting!")
            g.drawText(QPointF(pad, y - 4 + asc), f"Paused until {st.paused_until:%H:%M}{what}")
            y += 16

        # fans
        g.setPen(QPen(T.Line, 1))
        g.drawLine(QPointF(pad, y), QPointF(W - pad, y))
        y += 8
        g.setFont(fTiny)
        g.setPen(T.Dim)
        g.drawText(QPointF(pad, y + QFontMetricsF(fTiny).ascent()), "FANS")
        g.drawText(QPointF(W - pad - text_w(fTiny, "RPM"), y + QFontMetricsF(fTiny).ascent()), "RPM")
        y += 18
        live = [f for f in st.fans if (f["rpm"] and f["rpm"] > 0) or f["state"] in ("idle", "stopped")]
        spinning = [f for f in live if f["rpm"] and f["rpm"] > 0]
        top = max([f["rpm"] for f in spinning] + [1])
        track = QColor(T.Hot.red(), T.Hot.green(), T.Hot.blue(), 230) if T.Dark else QColor(T.Line.red(), T.Line.green(), T.Line.blue(), 178)
        g.setFont(fSmall)
        fm_small = QFontMetricsF(fSmall)
        for f in live:
            is_idle = f["state"] == "idle" and (not f["rpm"] or f["rpm"] <= 0)
            is_stopped = f["state"] == "stopped" and (not f["rpm"] or f["rpm"] <= 0)
            fc = T.WarnText if is_stopped else (T.Dim if is_idle else (T.Accent if f["pump"] else T.Accent2))
            g.setBrush(fc)
            g.setPen(Qt.NoPen)
            g.drawEllipse(QRectF(pad, y + (fm_small.height() - 5) / 2, 5, 5))
            g.setPen(T.WarnText if is_stopped else (T.Dim if is_idle else (T.Accent if f["pump"] else T.Text)))
            name = f["name"] + (f"  · {st.cooler_title}" if f["pump"] else "")
            g.drawText(QPointF(pad + 11, y + asc), fm_small.elidedText(name, Qt.ElideRight, 108))
            r = "0 rpm  STOPPED" if is_stopped else ("Idle" if is_idle else fmt_n(f["rpm"]) + " rpm")
            g.setPen(T.WarnText if is_stopped else (T.Dim if is_idle else T.Text))
            g.drawText(QPointF(W - pad - text_w(fSmall, r), y + asc), r)
            bar = QRectF(pad + 124, y + (fm_small.height() - 3) / 2, W - pad * 2 - 124 - (100 if is_stopped else 74), 3)
            g.fillPath(rounded(bar, 1.5), track)
            if is_stopped:
                g.setPen(QPen(T.WarnText, 1))
                g.drawPath(rounded(bar, 1.5))
            elif not is_idle and f["rpm"]:
                fw = bar.width() * f["rpm"] / top
                if fw > 3:
                    g.fillPath(rounded(QRectF(bar.x(), bar.y(), fw, bar.height()), 1.5), fc)
            y += 22
            if is_stopped:
                when = f" at {f['stopped_at']}" if f.get("stopped_at") else ""
                was = f" (was {fmt_n(f['last_rpm'])} rpm)" if f.get("last_rpm") else ""
                note = f"Stopped{when}{was}. Warning only. "
                g.setPen(T.WarnText)
                g.drawText(QPointF(pad + 11, y + asc), note)
                nx = pad + 11 + text_w(fSmall, note)
                fid = f["id"]
                if nx + 95 <= W - pad:
                    self.link(g, "It's meant to be off", nx, y, fSmall, lambda _=False, x=fid: self.app.mute_fan(x))
                else:
                    y += 16
                    self.link(g, "It's meant to be off", pad + 11, y, fSmall, lambda _=False, x=fid: self.app.mute_fan(x))
                y += 18
        g.setPen(T.Dim)
        # empty headers (0 rpm) aren't listed; say so only if nothing at all is spinning
        if st.fans and not live:
            g.drawText(QPointF(pad, y + asc), "No fans spinning (all headers 0 rpm)")
            y += 18
        if not st.fans:
            g.drawText(QPointF(pad, y + asc), "No fan data yet")
            y += 18

        # buttons
        y += 6
        g.setPen(QPen(T.Line, 1))
        g.drawLine(QPointF(pad, y), QPointF(W - pad, y))
        y += 10
        bw, bh = (W - pad * 2 - 16) / 3, 30
        paused = st.state == "PAUSED"
        self.button(g, QRectF(pad, y, bw, bh), "Resume" if paused else "Pause 30 min", self.app.toggle_pause, fSmall, paused)
        self.button(g, QRectF(pad + bw + 8, y, bw, bh), "Run test", self.app.run_test, fSmall, False)
        self.button(g, QRectF(pad + (bw + 8) * 2, y, bw, bh), "Open log", self.app.open_log, fSmall, False)
        y += bh + 8

        # Live indicator: up to 10 s old = Live; 10-20 s = waiting; older = offline
        age = max(0, int((datetime.now() - st.at).total_seconds())) if st.at != datetime.min else 999
        if st.state == "OFFLINE":
            upd, uc = "Offline - no data from LoopMedic", T.Dim
        elif age <= 10:
            upd, uc = "Live", T.Green
        else:
            upd, uc = f"Waiting for sensors… ({age} s old)", T.WarnText
        th = text_h(fTiny)
        g.setBrush(uc)
        g.setPen(Qt.NoPen)
        g.drawEllipse(QRectF(pad, y + (th - 7) / 2, 7, 7))
        g.setFont(fTiny)
        g.setPen(uc)
        g.drawText(QPointF(pad + 12, y + QFontMetricsF(fTiny).ascent()), upd)
        g.setPen(T.Dim)
        g.drawText(QPointF(W - pad - text_w(fTiny, AUTHOR), y + QFontMetricsF(fTiny).ascent()), AUTHOR)
        y += th + 12
        g.end()

        need = int(y + 0.999)
        if abs(need - self.height()) > 2:
            self.need = need
            bottom = self.y() + self.height()
            anchored_bottom = self.y() > (self.screen().availableGeometry().center().y() if self.screen() else 0)
            self.resize(self.W, need)
            if anchored_bottom and self.isVisible():
                self.move(self.x(), bottom - need)

    @staticmethod
    def pump_color(st):
        if st.pump_rpm is None:
            return T.Dim
        if st.pump_stopped is not None:
            if st.pump_rpm <= st.pump_stopped:
                return T.Red
            if st.pump_min and st.pump_rpm < st.pump_min:
                return T.Amber
            return T.Accent
        if st.pump_min and st.pump_rpm < st.pump_min:
            return T.Red
        if st.pump_min and st.pump_rpm < st.pump_min * 2:
            return T.Amber
        return T.Accent

    @staticmethod
    def cpu_color(st):
        if st.cpu_temp is None:
            return T.Dim
        lim = st.cpu_max if st.cpu_max else 95
        if st.cpu_temp >= lim:
            return T.Red
        if st.cpu_temp >= lim - 10:
            return T.Amber
        return T.CpuAccent

    @staticmethod
    def draw_spec(g, x, base, lw, f, label, k1, v1, k2, v2):
        g.setFont(f)
        g.setPen(T.Dim)
        g.drawText(QPointF(x, base), label)
        cx = x + lw
        for txt, col in ((k1, T.Dim), (v1, T.Text), (k2, T.Dim), (v2, T.Text)):
            if not txt:
                continue
            g.setPen(col)
            g.drawText(QPointF(cx, base), txt)
            cx += text_w(f, txt)

    def draw_metric(self, g, y, pad, W, label, value, unit, c, hist, floor, fBig, fMid, fSmall):
        card = QRectF(pad, y, W - pad * 2, 56)
        cp = rounded(card, 6)
        g.fillPath(cp, T.Card)
        g.save()
        g.setClipPath(cp)
        g.fillRect(QRectF(card.x(), card.y(), 3, card.height()), c)
        g.restore()
        g.setPen(QPen(T.Line, 1))
        g.drawPath(cp)
        g.setFont(fSmall)
        g.setPen(T.Dim)
        g.drawText(QPointF(card.x() + 12, card.y() + 6 + QFontMetricsF(fSmall).ascent()), label)
        g.setFont(fBig)
        g.setPen(c)
        base = card.y() + 19 + QFontMetricsF(fBig).ascent()
        g.drawText(QPointF(card.x() + 11, base), value)
        g.setFont(fMid)
        g.setPen(T.Dim)
        g.drawText(QPointF(card.x() + 11 + text_w(fBig, value) + 4, base), unit)
        sparkline(g, QRectF(card.x() + card.width() * 0.5, card.y() + 12, card.width() * 0.5 - 12, card.height() - 24), hist, c, floor)
        return y + card.height() + 8

    def link(self, g, text, x, y, f, cb):
        """A text link (theme link colour, underlined on hover)."""
        key = "#link:" + text
        self.buttons.append((QRectF(x, y, text_w(f, text), text_h(f)), key, cb))
        lf = QFont(f)
        lf.setUnderline(self.hover == key)
        g.setFont(lf)
        g.setPen(T.Link)
        g.drawText(QPointF(x, y + QFontMetricsF(f).ascent()), text)
        g.setFont(f)

    def draw_gpu(self, g, y, pad, W, r, fSmall):
        """Graphics card, view only: one short card under the CPU (theme's other-fans colour, never a status colour)."""
        card = QRectF(pad, y, W - pad * 2, 46)
        cp = rounded(card, 6)
        g.fillPath(cp, T.Card)
        g.save()
        g.setClipPath(cp)
        g.fillRect(QRectF(card.x(), card.y(), 3, card.height()), T.Accent2)
        g.restore()
        g.setPen(QPen(T.Line, 1))
        g.drawPath(cp)
        x = card.x() + 12
        spark = QRectF(card.right() - 12 - 64, card.y() + 11, 64, 24)
        asc = QFontMetricsF(fSmall).ascent()
        g.setFont(fSmall)
        g.setPen(T.Dim)
        title = f"GPU  ·  {r['model']}" if r.get("model") else "GPU"
        g.drawText(QPointF(x, card.y() + 5 + asc), QFontMetricsF(fSmall).elidedText(title, Qt.ElideRight, max(0.0, spark.x() - x - 6)))
        fVal = font(15.5, True)
        fUnit = font(11)
        num = f"{r['core']:.0f}"
        base = card.y() + 21 + QFontMetricsF(fVal).ascent()
        g.setFont(fVal)
        g.setPen(T.Accent2)
        g.drawText(QPointF(x, base), num)
        num_w = text_w(fVal, num)
        g.setFont(fUnit)
        g.setPen(T.Dim)
        g.drawText(QPointF(x + num_w + 3, base), "°C")
        parts = []
        if r.get("hot") is not None:
            parts.append(f"Hot {r['hot']:.0f}°")
        if r.get("fan") is not None:
            parts.append("fan off" if r["fan"] <= 0 and r["core"] < 60 else f"{r['fan']:,.0f} rpm")
        dx = x + num_w + text_w(fUnit, "°C") + 9
        g.setFont(fSmall)
        g.setPen(T.Dim)
        g.drawText(QPointF(dx, base), QFontMetricsF(fSmall).elidedText("  ·  ".join(parts), Qt.ElideRight, max(0.0, spark.x() - dx - 6)))
        sparkline(g, spark, self.app.gpu_hist, T.Accent2, 1)
        return y + card.height() + 8

    def button(self, g, r, text, cb, f, accent):
        self.buttons.append((r, text, cb))
        hot = self.hover == text
        p = rounded(r, 6)
        g.fillPath(p, T.Accent if accent else (T.Hot if hot else T.CardAlt))
        g.setPen(QPen(T.Accent if accent else T.Line, 1))
        g.drawPath(p)
        g.setFont(f)
        g.setPen(T.on(T.Accent) if accent else T.Text)
        g.drawText(r, Qt.AlignCenter, text)


# ------------------------------------------------------------------ graphics card (view only)
# The tray reads the graphics card - never the protection service - and only while the panel is open, every 2 s on a
# background thread. AMD / Intel / nouveau: the kernel's hwmon files (readable by any user). NVIDIA's own driver
# has none, so libnvidia-ml (NVML) is used when it's installed. Read-only: nothing here can change a fan or a clock.
# A graphics card that's runtime-suspended (laptops) is not woken up.
GPU_FILE = os.path.join(os.path.expanduser("~"), ".config", "loopmedic", "gpu.txt")   # per user


def gpu_short_name(n):
    """'AMD Radeon RX 7800 XT' -> 'RX 7800 XT', 'NVIDIA GeForce RTX 4070' -> 'RTX 4070'"""
    import re
    n = re.sub(r"\((R|TM)\)", "", n or "", flags=re.I)
    n = re.sub(r"\[|\]", " ", n)
    n = re.sub(r"\b(AMD|ATI|NVIDIA|Intel|Corporation|Radeon|GeForce|Advanced Micro Devices, Inc\.)\b", "", n, flags=re.I)
    n = re.sub(r"\bGraphics\s*$", "", n, flags=re.I)
    return re.sub(r"\s+", " ", n).strip(" ,/")


def gpu_show_setting(sysfs="/sys"):
    """On by default on desktops; off on laptops (reading a sleeping graphics card wakes it up)."""
    try:
        with open(GPU_FILE, encoding="utf-8") as f:
            return f.read().strip() != "off"
    except OSError:
        pass
    return not glob.glob(os.path.join(sysfs, "class", "power_supply", "BAT*"))


def gpu_save_setting(on):
    try:
        os.makedirs(os.path.dirname(GPU_FILE), exist_ok=True)
        with open(GPU_FILE, "w", encoding="utf-8") as f:
            f.write("on" if on else "off")
    except OSError:
        pass


class GpuReader:
    def __init__(self, sysfs="/sys"):
        self.sysfs = sysfs
        self.last = None       # {"model", "core", "hot", "fan"} or None
        self.busy = False
        self.dev = None        # chosen /sys/class/drm/cardN/device
        self.model = ""
        self.nvml = None
        self.picked = False

    def read_soon(self):
        if self.busy:
            return
        self.busy = True

        def work():
            try:
                self.last = self._read()
            except Exception:  # noqa: BLE001 - a graphics card problem just hides the row
                self.last = None
            finally:
                self.busy = False
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _txt(p):
        try:
            with open(p, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return None

    def _num(self, p):
        v = self._txt(p)
        try:
            return float(v) if v is not None else None
        except ValueError:
            return None

    def _pci_name(self, dev):
        n = self._txt(os.path.join(dev, "product_name"))
        if n:
            return n
        ven = (self._txt(os.path.join(dev, "vendor")) or "")[2:].lower()      # "0x1002" -> "1002"
        did = (self._txt(os.path.join(dev, "device")) or "")[2:].lower()
        for ids in ("/usr/share/hwdata/pci.ids", "/usr/share/misc/pci.ids", "/usr/share/pci.ids"):
            try:
                with open(ids, encoding="utf-8", errors="replace") as f:
                    in_ven = False
                    for line in f:
                        if not line.startswith("\t"):
                            in_ven = line[:4].lower() == ven
                        elif in_ven and not line.startswith("\t\t") and line[1:5].lower() == did:
                            name = line[5:].strip()
                            return name.split("[", 1)[1].rstrip("]") if "[" in name else name
            except OSError:
                continue
        return ""

    def _pick(self):
        """One discrete card: NVIDIA, then AMD, then Intel Arc. Built-in graphics are skipped. Between two of the
        same make, the one with a fan wins, then the one with more memory (an APU can be given 4 GB+ of RAM)."""
        self.picked = True
        best = (0, False, 0)
        for card in sorted(glob.glob(os.path.join(self.sysfs, "class", "drm", "card[0-9]*"))):
            if "-" in os.path.basename(card):
                continue
            dev = os.path.join(card, "device")
            ven = (self._txt(os.path.join(dev, "vendor")) or "").lower()
            mons = glob.glob(os.path.join(dev, "hwmon", "hwmon*"))
            has_fan = any(os.path.exists(os.path.join(m, "fan1_input")) for m in mons)
            vram = self._num(os.path.join(dev, "mem_info_vram_total")) or 0
            score = 0
            if ven == "0x10de":
                score = 3
            elif ven == "0x1002" and (has_fan or vram >= 4 * 1024 ** 3):
                score = 2
            elif ven == "0x8086" and has_fan:
                score = 1
            key = (score, has_fan, vram)
            if score and key > best:
                best, self.dev = key, dev
        if self.dev:
            self.model = gpu_short_name(self._pci_name(self.dev))
        if not self.dev or (self._txt(os.path.join(self.dev, "vendor")) or "").lower() == "0x10de" and \
                not glob.glob(os.path.join(self.dev, "hwmon", "hwmon*", "temp1_input")):
            self._open_nvml()

    def _open_nvml(self):
        try:
            import ctypes
            lib = ctypes.CDLL("libnvidia-ml.so.1")
            if lib.nvmlInit_v2() != 0:
                return
            h = ctypes.c_void_p()
            if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) != 0:
                return
            buf = ctypes.create_string_buffer(96)
            if lib.nvmlDeviceGetName(h, buf, 96) == 0:
                self.model = gpu_short_name(buf.value.decode(errors="replace"))
            self.nvml = (lib, h)
        except (OSError, AttributeError):
            self.nvml = None

    def _read(self):
        if not self.picked:
            self._pick()
        if self.nvml:
            import ctypes
            lib, h = self.nvml
            t = ctypes.c_uint()
            if lib.nvmlDeviceGetTemperature(h, 0, ctypes.byref(t)) != 0:
                return None
            fan = None

            class FanInfo(ctypes.Structure):
                _fields_ = [("version", ctypes.c_uint), ("fan", ctypes.c_uint), ("speed", ctypes.c_uint)]
            fi = FanInfo(ctypes.sizeof(FanInfo) | (1 << 24), 0, 0)
            try:
                if lib.nvmlDeviceGetFanSpeedRPM(h, ctypes.byref(fi)) == 0:
                    fan = float(fi.speed)
            except AttributeError:   # older driver: no rpm reading
                pass
            return {"model": self.model, "core": float(t.value), "hot": None, "fan": fan}
        if not self.dev:
            return None
        if self._txt(os.path.join(self.dev, "power", "runtime_status")) == "suspended":
            return None      # asleep: never wake it just to show a number
        for m in glob.glob(os.path.join(self.dev, "hwmon", "hwmon*")):
            temps = {}
            for p in glob.glob(os.path.join(m, "temp*_input")):
                v = self._num(p)
                if v is not None:
                    label = (self._txt(p.replace("_input", "_label")) or "").lower()
                    temps[label or os.path.basename(p)] = v / 1000
            if not temps:
                continue
            core = temps.get("edge", temps.get("gpu", next(iter(temps.values()))))
            hot = temps.get("junction")
            fan = self._num(os.path.join(m, "fan1_input"))
            return {"model": self.model, "core": core, "hot": hot, "fan": fan}
        return None


# ------------------------------------------------------------------ power-off log window ("View log")
def load_flight(data_dir):
    """flight-previous.json (written by the service at the first start after a power-off), or None if missing,
    too big (64 KB), damaged or another format."""
    p = os.path.join(data_dir, "flight-previous.json")
    try:
        if os.path.getsize(p) > 64 * 1024:
            return None
        with open(p, encoding="utf-8-sig") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or d.get("v") != 1 or not isinstance(d.get("shutdown"), dict):
        return None
    ok = (lambda x: isinstance(x, (int, float)) and not isinstance(x, bool))  # noqa: E731
    rows = []
    samples = d.get("samples")
    for row in samples if isinstance(samples, list) else []:
        if isinstance(row, list) and len(row) == 4 and ok(row[0]) and all(x is None or ok(x) for x in row[1:]):
            rows.append([None if x is None else float(x) for x in row])
    d["samples"] = rows
    if not isinstance(d.get("logTail"), list):
        d["logTail"] = []
    if not isinstance(d.get("trip"), dict):
        d["trip"] = None
    for k in ("pumpMin", "pumpStopped", "cpuMax"):
        if not ok(d.get(k)):
            d[k] = None
    return d


class InfoWindow(QWidget, Clickable):
    def __init__(self, title, w):
        QWidget.__init__(self, None, Qt.Window)
        Clickable.__init__(self)
        self.setWindowTitle(title)
        self.setMouseTracking(True)
        self.resize(w, 300)
        self.need = 300

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()

    def mouseMoveEvent(self, e):
        t, _ = self.hit(e.position())
        if t != self.hover:
            self.hover = t
            self.setCursor(Qt.PointingHandCursor if t else Qt.ArrowCursor)
            self.update()

    def mousePressEvent(self, e):
        _, cb = self.hit(e.position())
        if cb:
            cb()

    def button(self, g, r, text, cb, f):
        self.buttons.append((r, text, cb))
        g.fillPath(rounded(r, 6), T.Hot if self.hover == text else T.Card)
        g.setFont(f)
        g.setPen(T.Text)
        g.drawText(r, Qt.AlignCenter, text)

    @staticmethod
    def wrapped(g, text, f, c, x, y, w):
        g.setFont(f)
        g.setPen(c)
        box = QRectF(x, y, w, 400)
        br = g.boundingRect(box, Qt.TextWordWrap, text)
        g.drawText(box, Qt.TextWordWrap, text)
        return br.height()

    def fit(self, y):
        need = int(y + 0.999)
        if abs(need - self.height()) > 2:
            self.need = need
            self.resize(self.width(), need)


class FlightLogWindow(InfoWindow):
    def __init__(self, d, open_log):
        super().__init__("LoopMedic - power-off log", 600)
        self.d, self.open_log = d, open_log
        trip = d.get("trip") if isinstance(d.get("trip"), dict) else {}
        self.trip_t = trip.get("t") if isinstance(trip.get("t"), (int, float)) else None

    def paintEvent(self, e):
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setRenderHint(QPainter.TextAntialiasing)
        self.buttons = []
        d, sh = self.d, self.d["shutdown"]
        W, pad, y = float(self.width()), 18.0, 14.0
        w = W - pad * 2
        g.fillRect(QRectF(0, 0, W, self.height()), T.Bg)
        fHead, fSmall, fTiny = font(16, True), font(12), font(10.5)
        fMono = QFont("monospace")
        fMono.setStyleHint(QFont.Monospace)
        fMono.setPixelSize(11)
        kind = sh.get("kind")
        y += self.wrapped(g, "LoopMedic powered this PC off" if kind == "loopmedic" else "This PC powered off unexpectedly", fHead, T.WarnText, pad, y, w) + 2
        when = parse_when(sh.get("at"))
        y += self.wrapped(g, f"{when:%a %d %b, %H:%M}" if when else "", fSmall, T.Dim, pad, y, w) + 6
        if kind == "loopmedic":
            y += self.wrapped(g, f"Why: {sh.get('reason')}.", fSmall, T.Text, pad, y, w) + 4
        else:
            if sh.get("kindLine"):
                y += self.wrapped(g, str(sh["kindLine"]), fSmall, T.Text, pad, y, w) + 4
            y += self.wrapped(g, str(sh.get("verdictText") or ""), fSmall, T.Text, pad, y, w) + 4
        y += 6
        what = str(d.get("pumpLabel") or "pump")
        watched = d.get("pumpWatched") is True
        cpu_max = float(d.get("cpuMax") or 0)
        rows = d["samples"]
        if len(rows) < 2:
            y += self.wrapped(g, "No readings were saved before the power-off.", fSmall, T.Dim, pad, y, w) + 8
        else:
            if watched:
                y = self.graph(g, y, pad, w, f"{what[:1].upper() + what[1:]} (rpm)", 1, d.get("pumpStopped"), d.get("pumpMin"), T.Accent, fTiny, True)
            y = self.graph(g, y, pad, w, "CPU (°C)", 2, cpu_max or None, None, T.CpuAccent, fTiny, False)
            y += self.wrapped(g, self.key_numbers(what, watched, cpu_max), fSmall, T.Text, pad, y, w) + 8
        tail = [str(x) for x in (d.get("logTail") or [])]
        if tail:
            g.setFont(fTiny)
            g.setPen(T.Dim)
            g.drawText(QPointF(pad, y + QFontMetricsF(fTiny).ascent()), "LAST LOG LINES")
            y += 18
            lh = QFontMetricsF(fMono).height() + 1
            card = QRectF(pad, y, w, len(tail) * lh + 12)
            g.fillPath(rounded(card, 6), T.Card)
            g.setFont(fMono)
            fm = QFontMetricsF(fMono)
            for i, line in enumerate(tail):
                g.drawText(QPointF(card.x() + 8, card.y() + 6 + i * lh + fm.ascent()), fm.elidedText(line, Qt.ElideRight, card.width() - 16))
            y += card.height() + 10
        bw, bh = 120, 30
        self.button(g, QRectF(W - pad - bw, y, bw, bh), "Close", self.close, fSmall)
        self.button(g, QRectF(W - pad - bw * 2 - 8, y, bw, bh), "Open full log", self.open_log, fSmall)
        y += bh + 14
        g.end()
        self.fit(y)

    def key_numbers(self, what, watched, cpu_max):
        rows = self.d["samples"]
        bits = []
        rpms = [r[1] for r in rows if r[1] is not None]
        temps = [r[2] for r in rows if r[2] is not None]
        if watched and rpms:
            bits.append(f"lowest {what} {min(rpms):,.0f} rpm")
        if temps:
            bits.append(f"hottest CPU {max(temps):.0f} °C")
        if rows[-1][3] is not None:
            bits.append(f"CPU load at the end {rows[-1][3]:.0f}%")
        pmin, end, since = float(self.d.get("pumpMin") or 0), rows[-1][0], None
        for r in reversed(rows):   # when it went wrong: the start of the last unbroken run of warning signs
            bad = (watched and r[1] is not None and r[1] < pmin) or (cpu_max and r[2] is not None and r[2] >= cpu_max - 10)
            if not bad:
                break
            since = r[0]
        ago = (lambda s: f"{s:.0f} s" if s < 90 else f"{s / 60:.1f} min")
        tail = f"Trouble started {ago(end - since)} before the end." if since is not None else "No warning signs in these readings."
        if bits:
            bits[0] = bits[0][:1].upper() + bits[0][1:]
        return " · ".join(bits) + ". " + tail

    def graph(self, g, y, pad, w, label, col, red, amber, c, f, is_rpm):
        """The last ~5 minutes, time = seconds before the last reading; dashed lines = trip (red) and warning (amber);
        a dotted mark where the trip happened; gaps (sleep) are left open."""
        rows = self.d["samples"]
        card = QRectF(pad, y, w, 120)
        g.fillPath(rounded(card, 8), T.Card)
        g.setFont(f)
        g.setPen(T.Dim)
        asc = QFontMetricsF(f).ascent()
        g.drawText(QPointF(card.x() + 10, card.y() + 6 + asc), label)
        plot = QRectF(card.x() + 46, card.y() + 24, card.width() - 58, card.height() - 44)
        end = rows[-1][0]
        span = max(60.0, min(300.0, end - rows[0][0]))
        vals = [r[col] for r in rows if r[col] is not None]
        if not vals:
            g.drawText(QPointF(plot.x(), plot.y() + asc), "no readings")
            return y + card.height() + 8
        lo, hi = min(vals), max(vals)
        for v in (red, amber):
            if isinstance(v, (int, float)):
                lo, hi = min(lo, v), max(hi, v)
        padv = max((hi - lo) * 0.1, 50 if is_rpm else 2)
        lo, hi = max(0.0, lo - padv), hi + padv
        X = (lambda t: plot.x() + (t - (end - span)) / span * plot.width())
        Y = (lambda v: plot.bottom() - (v - lo) / (hi - lo) * plot.height())
        g.setPen(QPen(T.Line, 1))
        g.drawLine(QPointF(plot.x(), plot.bottom()), QPointF(plot.right(), plot.bottom()))
        g.setPen(T.Dim)
        fmt = (lambda v: f"{v:,.0f}") if is_rpm else (lambda v: f"{v:.0f}")
        g.drawText(QPointF(card.x() + 6, plot.y() + asc / 2), fmt(hi))
        g.drawText(QPointF(card.x() + 6, plot.bottom() + asc / 2), fmt(lo))
        m = 0
        while m * 60 <= span:
            tl = "0" if m == 0 else f"-{m} min"
            tw = text_w(f, tl)
            tx = max(plot.x() - tw / 2, min(X(end - m * 60) - tw / 2, plot.right() - tw))
            g.drawText(QPointF(tx, plot.bottom() + 2 + asc), tl)
            m += 1
        for v, lc in ((amber, T.Amber), (red, T.Red)):
            if isinstance(v, (int, float)) and lo <= v <= hi:
                pen = QPen(lc, 1.2)
                pen.setStyle(Qt.DashLine)
                g.setPen(pen)
                g.drawLine(QPointF(plot.x(), Y(v)), QPointF(plot.right(), Y(v)))
        if self.trip_t is not None and end - span <= self.trip_t <= end + 1:
            pen = QPen(T.Text, 1)
            pen.setStyle(Qt.DotLine)
            g.setPen(pen)
            g.drawLine(QPointF(X(self.trip_t), plot.y()), QPointF(X(self.trip_t), plot.bottom()))
        pen = QPen(c, 1.8)
        pen.setJoinStyle(Qt.RoundJoin)
        g.setPen(pen)
        run, prev_t = [], None
        for r in rows:
            t = r[0]
            if t < end - span:
                continue
            if r[col] is None or (prev_t is not None and t - prev_t > 10):
                if len(run) > 1:
                    g.drawPolyline(run)
                run = []
            if r[col] is not None:
                run.append(QPointF(X(t), Y(r[col])))
            prev_t = t
        if len(run) > 1:
            g.drawPolyline(run)
        return y + card.height() + 8


class CheckupWindow(InfoWindow):
    def __init__(self, st):
        super().__init__("LoopMedic - " + (st.checkup_title or "checkup"), 520)
        self.st = st

    def paintEvent(self, e):
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setRenderHint(QPainter.TextAntialiasing)
        self.buttons = []
        st = self.st
        W, pad, y = float(self.width()), 18.0, 14.0
        g.fillRect(QRectF(0, 0, W, self.height()), T.Bg)
        fHead, fSmall = font(16, True), font(12)
        y += self.wrapped(g, st.checkup_title or "Checkup", fHead, T.Text, pad, y, W - pad * 2) + 6
        g.setFont(fSmall)
        asc = QFontMetricsF(fSmall).ascent()
        g.setPen(T.Green if st.checkup_good else T.WarnText)
        g.drawText(QPointF(pad, y + asc), "All good" if st.checkup_good else "Needs a look")
        if st.checkup_at:
            made = f"made {st.checkup_at:%d %b}"
            g.setPen(T.Dim)
            g.drawText(QPointF(W - pad - text_w(fSmall, made), y + asc), made)
        y += 26
        for line in st.checkup_lines:
            g.setPen(T.Dim)
            g.drawText(QPointF(pad, y + asc), "•")
            y += self.wrapped(g, line, fSmall, T.Text, pad + 14, y, W - pad * 2 - 14) + 6
        y += 6
        self.button(g, QRectF(W - pad - 120, y, 120, 30), "Close", self.close, fSmall)
        y += 44
        g.end()
        self.fit(y)


# ------------------------------------------------------------------ trip pop-up
class TripPopup(QWidget, Clickable):
    def __init__(self, app, st):
        QWidget.__init__(self, None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        Clickable.__init__(self)
        self.app = app
        self.is_test = st.trip_kind == "test" or st.state == "TEST"
        self.trip_id = st.trip_id   # the trip this pop-up was opened for; its buttons act on this trip only
        what = st.cooler_title.upper()
        self.title = f"TEST: SIMULATED {what} FAILURE" if self.is_test else (
            "CPU TEMPERATURE LIMIT REACHED" if st.trip_kind == "cpu" else f"{what} FAILURE DETECTED")
        self.reason = st.trip_reason or ""
        self.deadline = st.trip_deadline or datetime.now() + timedelta(seconds=30)
        self.total = max(1.0, (self.deadline - datetime.now()).total_seconds())
        self.acted = False
        self.setWindowTitle("LoopMedic - " + self.title)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.resize(500, 242)
        scr = QGuiApplication.primaryScreen().availableGeometry()
        self.move(scr.center().x() - 250, scr.center().y() - 121)
        self.t = QTimer(self)
        self.t.timeout.connect(self.tick)
        self.t.start(200)

    def tick(self):
        self.update()
        if self.is_test and datetime.now() > self.deadline + timedelta(seconds=3):
            self.close()

    def mouseMoveEvent(self, e):
        t, _ = self.hit(e.position())
        if t != self.hover:
            self.hover = t
            self.setCursor(Qt.PointingHandCursor if t else Qt.ArrowCursor)
            self.update()

    def mousePressEvent(self, e):
        _, cb = self.hit(e.position())
        if cb and not self.acted:
            cb()

    def paintEvent(self, e):
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        self.buttons = []
        W, pad = float(self.width()), 22.0
        accent = T.Blue if self.is_test else T.Red
        left = max(0.0, (self.deadline - datetime.now()).total_seconds())
        g.fillPath(rounded(QRectF(0, 0, W, self.height()), 10), T.Bg)
        g.save()
        g.setClipPath(rounded(QRectF(0, 0, W, self.height()), 10))
        g.fillRect(QRectF(0, 0, W, 6), accent)
        g.restore()

        fT, fR, fC, fB, fS = font(20, True), font(13), font(15, True), font(13, True), font(11.5)
        y = 24.0
        g.setFont(fT)
        g.setPen(accent)
        g.drawText(QPointF(pad, y + QFontMetricsF(fT).ascent()), "⚠  " + self.title)
        y += 36
        g.setFont(fR)
        g.setPen(T.Text)
        g.drawText(QRectF(pad, y, W - pad * 2, 40), Qt.TextWordWrap, self.reason)
        y += 40
        if self.is_test:
            cd = f"A real trip would power off in {int(left + 0.999)} s" if left > 0 else "Test finished - nothing powered off."
        elif self.acted:
            cd = "OK"
        else:
            cd = f"Powering off in {int(left + 0.999)} s" if left > 0 else "Powering off…"
        g.setFont(fC)
        g.drawText(QPointF(pad, y + QFontMetricsF(fC).ascent()), cd)
        y += 30
        bar = QRectF(pad, y, W - pad * 2, 6)
        g.fillPath(rounded(bar, 3), T.Card)
        fw = bar.width() * left / self.total
        if fw > 6:
            g.fillPath(rounded(QRectF(bar.x(), bar.y(), fw, bar.height()), 3), accent)
        y += 22
        bh = 38
        if self.is_test:
            self.button(g, QRectF(W - pad - 160, y, 160, bh), "Close", self.close_test, fB, T.Blue, T.on(T.Blue))
        else:
            self.button(g, QRectF(pad, y, 170, bh), "Shut down now", self.shutdown_now, fB, T.Red, T.on(T.Red))
            self.button(g, QRectF(W - pad - 190, y, 190, bh), "Cancel shutdown", self.cancel, fB, T.Card, T.Text)
        y += bh + 10
        g.setFont(fS)
        g.setPen(T.Dim)
        g.drawText(QPointF(pad, y + QFontMetricsF(fS).ascent()),
                   "This was only a test of the pop-up." if self.is_test else "No choice = the PC powers off to protect the hardware.")
        g.end()

    def button(self, g, r, text, cb, f, bg, fg):
        self.buttons.append((r, text, cb))
        c = QColor(bg).lighter(118) if self.hover == text else QColor(bg)
        g.fillPath(rounded(r, 7), c)
        g.setFont(f)
        g.setPen(QColor(fg))
        g.drawText(r, Qt.AlignCenter, text)

    def close_test(self):
        self.acted = True
        self.app.cancel(True, self.trip_id)
        self.close()

    def shutdown_now(self):
        self.acted = True
        self.app.shutdown_now(self.trip_id)
        self.update()

    def cancel(self):
        self.acted = True
        self.app.cancel(False, self.trip_id)
        self.close()


# ------------------------------------------------------------------ app
class TrayApp:
    def __init__(self, a):
        self.a = a
        self.current = Status.load(a.status)
        self.pump_hist, self.cpu_hist, self.gpu_hist = [], [], []
        self.gpu = GpuReader(a.sysfs)
        self.show_gpu = gpu_show_setting(a.sysfs)
        self.last_gpu_read = datetime.min
        self.has_flight, self.flight_key = False, None
        self.windows = []               # open View log / checkup windows (kept so Qt doesn't drop them)
        self.state_dir = os.path.join(os.path.expanduser("~"), ".local", "state", "loopmedic")
        self.shown_once = set()
        self.icons = {}
        self.icon_state = None
        self.panel = None
        self.popup = None
        self.popup_deadline = None
        self.panel_hidden_at = datetime.min
        self.last_heartbeat = datetime.min
        self.version_noted = False
        self.last_problem = None
        self.pending_problem = None     # what we see now, waiting to prove it isn't a blip
        self.pending_since = datetime.now()
        self.last_good = None           # last status that read cleanly
        self.last_at = None
        self.started = datetime.now()
        self.seen_off_path = os.path.join(os.path.expanduser("~"), ".local", "state", "loopmedic", "seen-poweroff.txt")
        self.seen_off_checked = False
        self.seen_health_path = os.path.join(os.path.expanduser("~"), ".local", "state", "loopmedic", "seen-health.txt")
        self.shown_health = set()
        self.update_busy = False
        self.bridge = Bridge()
        self.bridge.done.connect(lambda f: f())   # run a callable on the Qt thread

        self.tray = QSystemTrayIcon()
        self.tray.setIcon(self.icon_for(self.current.state))
        menu = QMenu()
        self.act_open = QAction("Open panel")
        self.act_pause = QAction("Pause 30 min")
        self.act_test = QAction("Run test")
        self.act_log = QAction("Open log")
        self.act_exit = QAction("Exit tray icon (protection keeps running)")
        self.act_open.triggered.connect(self.show_panel)
        self.act_pause.triggered.connect(self.toggle_pause)
        self.act_test.triggered.connect(self.run_test)
        self.act_log.triggered.connect(self.open_log)
        self.act_exit.triggered.connect(QApplication.quit)
        self.act_relearn = QAction("Relearn normal pump speed")
        self.act_relearn.triggered.connect(self.relearn)
        self.act_mail = QAction("Send a test alert")
        self.act_mail.triggered.connect(self.mail_test)
        self.act_mail.setVisible(False)
        self.act_flight = QAction("Last power-off log")
        self.act_flight.triggered.connect(self.show_flight_log)
        self.act_checkup = QAction("Last checkup")
        self.act_checkup.triggered.connect(self.show_checkup)
        self.act_gpu = QAction("Show graphics card")
        self.act_gpu.setCheckable(True)
        self.act_gpu.setChecked(self.show_gpu)
        self.act_gpu.triggered.connect(self.toggle_gpu)
        for x in (self.act_open, self.act_pause, self.act_test, self.act_log, self.act_flight, self.act_checkup):
            menu.addAction(x)
        themes = menu.addMenu("Themes")
        self.theme_group = QActionGroup(themes)
        for name in THEMES:
            act = QAction(name, self.theme_group)
            act.setCheckable(True)
            act.setChecked(name == T.name)
            act.triggered.connect(lambda _=False, n=name: self.set_theme(n))
            themes.addAction(act)
        menu.addAction(self.act_gpu)
        menu.addAction(self.act_relearn)
        menu.addAction(self.act_mail)
        menu.addSeparator()
        menu.addAction(self.act_exit)
        self.menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.on_activated)
        self.tray.show()

        self.timer = QTimer()
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.tick()
        self.notify_if_updated()

    # ---- updates (only when the version in the panel is clicked)
    def later(self, f):
        self.bridge.done.emit(f)

    def check_updates(self):
        if self.update_busy:
            return
        self.update_busy = True
        current = self.current.version or TRAY_VERSION
        if self.panel:
            self.panel.update()

        def work():
            rel, err = check_latest(current)

            def show():
                self.update_busy = False
                if self.panel:
                    self.panel.update()
                if err:
                    self.tray.showMessage("LoopMedic - couldn't check for updates", err, QSystemTrayIcon.Warning, 8000)
                elif not rel:
                    self.tray.showMessage("LoopMedic is up to date", f"You're on the latest version ({current}).",
                                          QSystemTrayIcon.Information, 6000)
                else:
                    self.offer_update(current, rel)
            self.later(show)
        threading.Thread(target=work, daemon=True).start()

    def offer_update(self, current, rel):
        box = QMessageBox()
        box.setWindowTitle("LoopMedic update")
        box.setIcon(QMessageBox.Information)
        box.setText(f"LoopMedic {rel['version']} is available (you have {current}).\nUpdating keeps your settings.")
        box.setInformativeText("What's new:\n\n" + plain_notes(rel["notes"]))
        b_update = box.addButton("Update now", QMessageBox.AcceptRole)
        box.addButton("Later", QMessageBox.RejectRole)
        b_log = box.addButton("Full changelog", QMessageBox.HelpRole)
        box.setDefaultButton(b_update)
        box.exec()
        if box.clickedButton() == b_log:
            QDesktopServices.openUrl(QUrl(rel["page"]))
        elif box.clickedButton() == b_update:
            self.run_update(rel)

    def run_update(self, rel):
        self.tray.showMessage("LoopMedic", f"Downloading LoopMedic {rel['version']}...", QSystemTrayIcon.Information, 4000)
        user, group = getpass.getuser(), grp.getgrgid(os.getgid()).gr_name

        def work():
            try:
                pkg, sig = download_update(rel)
            except (RuntimeError, OSError, urllib.error.URLError, ValueError, tarfile.TarError) as e:
                msg = str(e)
                self.later(lambda: self.tray.showMessage("LoopMedic update failed", msg, QSystemTrayIcon.Warning, 15000))
                return
            # pkexec asks for your password; the INSTALLED loopmedic.py (root-owned) copies the files into a
            # root-only folder, checks signature + version again there, then runs the new setup (settings kept)
            r = subprocess.run(["pkexec", "/usr/bin/python3", "/opt/loopmedic/loopmedic.py", "--apply-update", pkg, sig,
                                "--user", user, "--group", group], capture_output=True, text=True)

            def after():
                if r.returncode == 0:
                    subprocess.Popen(["/usr/bin/python3", "/opt/loopmedic/loopmedic_tray.py"], start_new_session=True,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    QApplication.quit()   # the new tray takes over (it says "updated")
                elif r.returncode in (126, 127):
                    self.tray.showMessage("LoopMedic", "Update cancelled - no administrator permission.", QSystemTrayIcon.Warning, 8000)
                else:
                    tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or ["unknown error"]
                    self.tray.showMessage("LoopMedic update failed", tail[0][:200], QSystemTrayIcon.Warning, 15000)
            self.later(after)
        threading.Thread(target=work, daemon=True).start()

    def notify_if_updated(self):
        f = os.path.join(os.path.expanduser("~"), ".local", "state", "loopmedic", "last-version.txt")
        try:
            before = open(f, encoding="utf-8").read().strip() if os.path.exists(f) else ""
            if before == TRAY_VERSION:
                return
            os.makedirs(os.path.dirname(f), exist_ok=True)
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(TRAY_VERSION)
            if before:
                self.tray.showMessage("LoopMedic updated", f"Now running version {TRAY_VERSION} (was {before}). Your settings were kept.",
                                      QSystemTrayIcon.Information, 8000)
        except OSError:
            pass

    # ---- loop
    def tick(self):
        st = Status.load(self.a.status)
        # one failed read must not count as "offline": keep the last good status until it is 20 s old
        if st.read_ok:
            self.last_good = st
        elif self.last_good and (datetime.now() - self.last_good.at).total_seconds() <= 20:
            st = self.last_good
        self.current = st
        if st.state != "OFFLINE" and st.at != self.last_at:
            self.last_at = st.at
            if st.pump_rpm is not None:
                self.push(self.pump_hist, st.pump_rpm)
            if st.cpu_temp is not None:
                self.push(self.cpu_hist, st.cpu_temp)
        self.update_icon()
        self.notify()
        self.notify_last_poweroff()
        if (datetime.now() - self.last_heartbeat).total_seconds() >= 5:
            if self.write_control("tray.json", "at", datetime.now(), False, version=TRAY_VERSION):
                self.last_heartbeat = datetime.now()
        self.act_pause.setText("Resume protection" if st.state == "PAUSED" else "Pause 30 min")
        self.act_relearn.setText(f"Relearn normal {st.cooler} speed")
        self.act_relearn.setVisible(st.early_on)   # only with the (experimental) early warning on
        self.act_mail.setVisible(st.mail_on)   # only once email alerts are set up (mail.json)
        self.notify_health()
        self.notify_shutdown()
        self.notify_checkup()
        fk = (st.shutdown_at, st.last_off_at)
        if fk != self.flight_key:
            self.flight_key = fk
            self.has_flight = load_flight(self.a.data) is not None
        self.act_flight.setVisible(os.path.exists(os.path.join(self.a.data, "flight-previous.json")))
        self.act_checkup.setVisible(bool(st.checkup_lines))
        # graphics card: read only while the panel is open, every 2 s, in the background
        if self.panel and self.panel.isVisible() and self.show_gpu and (datetime.now() - self.last_gpu_read).total_seconds() >= 2:
            self.last_gpu_read = datetime.now()
            if self.gpu.last:
                self.push(self.gpu_hist, self.gpu.last["core"])
            self.gpu.read_soon()

        # a trip or test is running whenever status.json describes one (a test can show as WATCHING or PAUSED)
        tripping = st.state != "OFFLINE" and st.trip_kind is not None and st.trip_deadline is not None
        trip_key = (st.trip_id or st.trip_deadline) if tripping else None
        if self.check_version(st, tripping):
            return
        if tripping and trip_key != self.popup_deadline:   # a new trip (say a real one right after a test): new pop-up
            self.popup_deadline = trip_key
            self.show_popup(st)
        if not tripping and self.popup and self.popup.isVisible() and not self.popup.is_test:
            self.popup.close()   # cancelled elsewhere (or test over)
        if self.panel and self.panel.isVisible():
            self.panel.update()

    def check_version(self, st, tripping):
        """status.json names the service's version. If this tray is another version (an update replaced the files
        but this copy kept running), restart from the file on disk when that one matches - never during a
        countdown - otherwise say so once. True if the tray is quitting. Protection never depends on the tray."""
        if tripping or self.version_noted or st.state == "OFFLINE" or not st.version or st.version == TRAY_VERSION:
            return False
        self.version_noted = True
        on_disk = None
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "loopmedic.py"), encoding="utf-8") as f:
                m = re.search(r'^VERSION = "(\d+\.\d+\.\d+)"', f.read(), re.M)
            on_disk = m.group(1) if m else None
        except OSError:
            pass
        if on_disk == st.version:
            try:
                subprocess.Popen([sys.executable, os.path.abspath(__file__)] + sys.argv[1:], start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                QApplication.quit()
                return True
            except OSError:
                pass
        self.tray.showMessage("LoopMedic", f"This tray app is version {TRAY_VERSION}, LoopMedic is {st.version}. Protection isn't "
                              "affected. Log out and back in (or run the installer again) to update the tray app.",
                              QSystemTrayIcon.Warning, 10000)
        return False

    def toggle_gpu(self):
        self.show_gpu = not self.show_gpu
        self.act_gpu.setChecked(self.show_gpu)
        gpu_save_setting(self.show_gpu)
        self.gpu_hist.clear()
        if self.panel:
            self.panel.update()

    def _keep(self, w):
        self.windows = [x for x in self.windows if x.isVisible()] + [w]
        w.resize(w.width(), w.need)
        w.show()
        w.raise_()
        w.activateWindow()

    def show_flight_log(self):
        d = load_flight(self.a.data)
        if d is None:
            QMessageBox.information(None, "LoopMedic", "The last power-off log can't be read (it's missing, damaged, "
                                    "or from a different LoopMedic version).")
            return
        self._keep(FlightLogWindow(d, self.open_log))

    def show_checkup(self):
        if self.current.checkup_lines:
            self._keep(CheckupWindow(self.current))

    def first_time(self, name, key):
        """Shown once per thing, remembered per user (and per tray, if the file can't be written)."""
        if (name, key) in self.shown_once:
            return False
        self.shown_once.add((name, key))
        path = os.path.join(self.state_dir, name)
        try:
            with open(path, encoding="utf-8") as f:
                seen = [x.strip() for x in f if x.strip()]
        except OSError:
            seen = []
        if key in seen:
            return False
        try:
            os.makedirs(self.state_dir, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join((seen + [key])[-20:]) + "\n")
        except OSError:
            pass
        return True

    def notify_shutdown(self):
        """An unexpected power-off: one notification (the panel keeps the note for a day, View log keeps the details)."""
        st = self.current
        if st.shutdown_kind != "unexpected" or not st.shutdown_at or not self.first_time("seen-shutdown.txt", str(st.shutdown_at)):
            return
        t = str(st.shutdown_text or "")
        self.tray.showMessage("This PC powered off unexpectedly", (t[:217] + "..." if len(t) > 220 else t) +
                              " Details: LoopMedic panel > View log.", QSystemTrayIcon.Warning, 15000)

    def notify_checkup(self):
        """Monthly checkup: a notification ONLY when it needs a look (an all-good month just sits in the panel)."""
        st = self.current
        if st.checkup_good or not st.checkup_at or not st.checkup_lines or (datetime.now() - st.checkup_at).total_seconds() > 7 * 86400:
            return
        if not self.first_time("seen-checkup.txt", st.checkup_at.isoformat()):
            return
        bad = [x for x in st.checkup_lines if not x.endswith(": none.") and not x.startswith(("Protected the whole", "Self-test: passed", "Hottest"))
               and "never below" not in x]
        t = " ".join(bad or st.checkup_lines)
        self.tray.showMessage(f"LoopMedic {(st.checkup_title or 'checkup').lower()}: needs a look", t[:217] + "..." if len(t) > 220 else t,
                              QSystemTrayIcon.Warning, 15000)

    @staticmethod
    def push(lst, v):
        lst.append(v)
        if len(lst) > 300:
            del lst[0]

    def set_theme(self, name):
        T.apply(name)
        T.save()
        self.icons.clear()
        self.icon_state = None
        self.tray.setIcon(self.icon_for(self.current.state))
        self.icon_state = self.current.state
        if self.panel:
            self.panel.update()

    def icon_for(self, s):
        if s not in self.icons:
            self.icons[s] = make_icon(s)
        return self.icons[s]

    def update_icon(self):
        st = self.current
        tip = f"LoopMedic - {T.label(st.state)}"
        if st.state != "OFFLINE":
            tip += f"\n{st.cooler_title} {fmt_n(st.pump_rpm) + ' rpm' if st.pump_rpm is not None else '—'} · CPU " + \
                   (f"{st.cpu_temp:.1f} °C" if st.cpu_temp is not None else "—")
        self.tray.setToolTip(tip)
        if st.state != self.icon_state:
            self.icon_state = st.state
            self.tray.setIcon(self.icon_for(st.state))

    # ---- notifications when protection gets weaker or comes back
    def notify(self):
        st = self.current
        if st.state == "OFFLINE":
            if (datetime.now() - self.started).total_seconds() < 45:
                return   # give the service a moment after logon
            problem = "LoopMedic isn't sending data - your PC may NOT be protected. Check: systemctl status loopmedic"
        elif st.degraded:
            problem = "\n".join(st.degraded)
        else:
            problem = ""
        # only notify once a change has held for 5 s, so a one-poll hiccup doesn't pop "off" then "back on"
        if problem != self.pending_problem:
            self.pending_problem, self.pending_since = problem, datetime.now()
        if (datetime.now() - self.pending_since).total_seconds() < 5:
            return
        if self.last_problem is None:
            self.last_problem = problem
            if problem:
                self.warn(problem)
            return
        if problem == self.last_problem:
            return
        if problem:
            self.warn(problem)
        else:
            self.tray.showMessage("LoopMedic", "Protection is back to normal.", QSystemTrayIcon.Information, 4000)
        self.last_problem = problem

    def notify_last_poweroff(self):
        """Once per power-off (if it was within 24 h): tell the user why their PC turned off."""
        st = self.current
        if self.seen_off_checked or not st.read_ok or st.state == "OFFLINE":
            return
        self.seen_off_checked = True
        if not st.last_off_at or (datetime.now() - st.last_off_at).total_seconds() > 24 * 3600:
            return
        key = st.last_off_at.isoformat()
        try:
            with open(self.seen_off_path, encoding="utf-8") as f:
                if f.read().strip() == key:
                    return
        except OSError:
            pass
        try:
            os.makedirs(os.path.dirname(self.seen_off_path), exist_ok=True)
            with open(self.seen_off_path, "w", encoding="utf-8") as f:
                f.write(key)
        except OSError:
            pass
        self.tray.showMessage("LoopMedic powered off this PC",
                              f"{st.last_off_at:%d %b at %H:%M}: {st.last_off_reason}\n"
                              "Check the pump/cooler before heavy use. Details: journalctl -t loopmedic",
                              QSystemTrayIcon.Critical, 20000)

    def notify_health(self):
        """Early warning (the pump has been slowing down for days): one notification per warning, remembered per user."""
        st = self.current
        if not st.health_id or st.health_id in self.shown_health:
            return
        self.shown_health.add(st.health_id)
        try:
            with open(self.seen_health_path, encoding="utf-8") as f:
                seen = [l.strip() for l in f if l.strip()]
        except OSError:
            seen = []
        if st.health_id in seen:
            return
        try:
            os.makedirs(os.path.dirname(self.seen_health_path), exist_ok=True)
            with open(self.seen_health_path, "w", encoding="utf-8") as f:
                f.write("\n".join((seen + [st.health_id])[-20:]) + "\n")
        except OSError:
            pass
        title = f"LoopMedic early warning: {st.cooler} slowing down"
        if shutil.which("notify-send"):   # stays in the notification history
            subprocess.Popen(["notify-send", "-a", "LoopMedic", "-i", "dialog-warning", title, st.health_text])
        else:
            self.tray.showMessage(title, st.health_text, QSystemTrayIcon.Warning, 20000)

    def relearn(self):
        w = self.current.cooler
        q = QMessageBox.question(None, "LoopMedic",
                                 f"Forget what LoopMedic has learned about your {w}'s normal speed and learn it again?\n\n"
                                 f"Use this after you change the {w} speed on purpose. Learning takes about 5 days, and early warnings "
                                 f"pause until then. Protection (power-off when the {w} stops or the CPU overheats) is not affected.")
        if q == QMessageBox.Yes and self.write_control("health-reset.json", "at", datetime.now(), True):
            self.balloon(f"LoopMedic is learning your {w}'s normal speed again (about 5 days).")

    def mail_test(self):
        if self.write_control("mail-test.json", "at", datetime.now(), True):
            self.balloon("Test alert on its way - check your email (and spam), ntfy or Discord in a minute.")

    def warn(self, text):
        if len(text) > 250:
            text = text[:247] + "..."
        self.tray.showMessage("LoopMedic - protection reduced", text, QSystemTrayIcon.Warning, 10000)

    def balloon(self, text):
        self.tray.showMessage("LoopMedic", text, QSystemTrayIcon.Information, 4000)

    # ---- trip pop-up (+ a critical notification that stays on screen, in case a window rule hides the pop-up)
    def show_popup(self, st):
        if self.popup:
            self.popup.close()
        self.popup = TripPopup(self, st)
        self.popup.show()
        self.popup.raise_()
        self.popup.activateWindow()
        if st.trip_kind != "test" and st.state != "TEST":
            title = "CPU TEMPERATURE LIMIT REACHED" if st.trip_kind == "cpu" else f"{st.cooler_title.upper()} FAILURE DETECTED"
            body = f"{st.trip_reason or ''}\nThe PC powers off in about 30 s. Open the LoopMedic pop-up to cancel."
            if shutil.which("notify-send"):
                subprocess.Popen(["notify-send", "-u", "critical", "-a", "LoopMedic", "-i", "dialog-warning", title, body])
            else:
                self.tray.showMessage(title, body, QSystemTrayIcon.Critical, 30000)
        self.play_alert()

    @staticmethod
    def play_alert():
        snd = "/usr/share/sounds/freedesktop/stereo/dialog-warning.oga"
        for cmd in (["canberra-gtk-play", "-i", "dialog-warning"], ["paplay", snd], ["pw-play", snd]):
            if shutil.which(cmd[0]) and (cmd[0] == "canberra-gtk-play" or os.path.exists(snd)):
                try:
                    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return
                except OSError:
                    pass
        QApplication.beep()

    # ---- actions
    def write_control(self, name, field, value, show_error, trip_id=None, version=None):
        """trip_id: cancel / power-off-now name the trip they're for (from status.json); the service ignores any other."""
        try:
            path = os.path.join(self.a.control, name)
            tmp = path + ".tmp"
            doc = {field: value.astimezone().isoformat()}
            if trip_id is not None:
                doc["tripId"] = trip_id
            if version is not None:
                doc["version"] = version
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f)
            os.replace(tmp, path)
            return True
        except OSError:
            if show_error:
                self.tray.showMessage("LoopMedic", "Couldn't reach LoopMedic's control folder. Run install.sh again.",
                                      QSystemTrayIcon.Warning, 4000)
            return False

    def mute_fan(self, fid):
        if not fid:
            return
        try:
            path = os.path.join(self.a.control, "fan-mute.json")
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"id": fid, "at": datetime.now().astimezone().isoformat()}, f)
            os.replace(tmp, path)
        except OSError:
            pass

    def toggle_pause(self):
        if self.current.state == "PAUSED":
            self.write_control("pause.json", "until", datetime.now() - timedelta(minutes=1), True)
            self.balloon("Protection resumed.")
        elif self.write_control("pause.json", "until", datetime.now() + timedelta(minutes=30), True):
            self.balloon("Protection paused for 30 minutes. It resumes on its own.")

    def run_test(self):
        st = self.current
        if st.state == "TRIPPED":
            self.balloon("A real power-off countdown is running - no test now.")
            return
        if (st.test_available_in or 0) > 0:
            self.balloon(f"Test available in {max(1, math.ceil(st.test_available_in / 60))} min (one test every 5 minutes).")
            return
        if self.write_control("test.json", "requested", datetime.now(), True):
            self.balloon("Test requested - the trip pop-up should appear within a few seconds. Nothing will power off.")

    def open_log(self):
        try:
            if sys.platform.startswith("win"):
                os.startfile(self.a.log)  # noqa - preview on Windows only
            else:
                subprocess.Popen(["xdg-open", self.a.log], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass

    def cancel(self, is_test, trip_id):
        self.write_control("cancel.json", "at", datetime.now(), True, trip_id or "")
        self.balloon("Test finished. In a real trip the PC would have powered off." if is_test else
                     "Power-off cancelled. Check your cooling! LoopMedic re-arms in 2 minutes.")

    def shutdown_now(self, trip_id):
        """Ask the service to cut power now; if nothing happens within 5 s, ask systemd ourselves."""
        self.write_control("poweroff.json", "at", datetime.now(), False, trip_id or "")
        QTimer.singleShot(5000, lambda: subprocess.Popen(["systemctl", "poweroff", "-i"]) if not sys.platform.startswith("win") else None)

    # ---- panel
    def on_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.toggle_panel()

    def toggle_panel(self):
        if self.panel and self.panel.isVisible():
            self.panel.hide()
            return
        if (datetime.now() - self.panel_hidden_at).total_seconds() < 0.3:
            return   # the click on the icon is what closed it
        self.show_panel()

    def show_panel(self):
        if not self.panel:
            self.panel = Panel(self)
        self.panel.resize(Panel.W, self.panel.need)
        self.panel.place()
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()


def render(widget, path):
    widget.resize(widget.width(), widget.height())
    widget.grab()                      # first pass measures the height
    if isinstance(widget, (Panel, InfoWindow)):
        widget.resize(widget.width(), widget.need)
    widget.grab().save(path)


def main():
    ap = argparse.ArgumentParser(description="LoopMedic tray icon")
    ap.add_argument("--status", default=os.environ.get("LOOPMEDIC_STATUS", "/run/loopmedic/status.json"))
    ap.add_argument("--control", default=os.environ.get("LOOPMEDIC_CONTROL", "/var/lib/loopmedic/control"))
    ap.add_argument("--log", default=os.environ.get("LOOPMEDIC_LOG", "/var/log/loopmedic/loopmedic.log"))
    ap.add_argument("--data", default=os.environ.get("LOOPMEDIC_DATA"), help="the service's data folder (power-off log)")
    ap.add_argument("--sysfs", default="/sys", help="(tests) where to read the graphics card from")
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--shot-panel")
    ap.add_argument("--shot-trip")
    ap.add_argument("--shot-log")
    ap.add_argument("--shot-checkup")
    ap.add_argument("--history", type=int, default=0, help="(screenshots) seconds of history to sample first")
    ap.add_argument("--theme", help="a theme for this run only (screenshots; not saved)")
    a = ap.parse_args()
    if not a.data:
        a.data = os.path.dirname(a.control.rstrip("/")) or "/var/lib/loopmedic"
    if a.theme:
        T.apply(a.theme)

    app = QApplication(sys.argv)
    app.setApplicationName("LoopMedic")
    app.setDesktopFileName("loopmedic-tray")
    app.setQuitOnLastWindowClosed(False)
    global FAMILY
    FAMILY = app.font().family()

    if a.shot_panel or a.shot_trip or a.shot_log or a.shot_checkup:
        tray = TrayApp(a)
        for _ in range(a.history):     # fake a little history for the sparklines
            st = Status.load(a.status)
            if st.pump_rpm is not None:
                tray.push(tray.pump_hist, st.pump_rpm)
            if st.cpu_temp is not None:
                tray.push(tray.cpu_hist, st.cpu_temp)
            import time
            time.sleep(1)
        tray.current = Status.load(a.status)
        if tray.show_gpu:
            tray.gpu.last = tray.gpu._read()
            for _ in range(12):
                if tray.gpu.last:
                    tray.push(tray.gpu_hist, tray.gpu.last["core"])
        tray.has_flight = load_flight(a.data) is not None
        if a.shot_log:
            render(FlightLogWindow(load_flight(a.data), tray.open_log), a.shot_log)
        if a.shot_checkup:
            render(CheckupWindow(tray.current), a.shot_checkup)
        if a.shot_panel:
            p = Panel(tray)
            render(p, a.shot_panel)
        if a.shot_trip:
            render(TripPopup(tray, tray.current), a.shot_trip)
        tray.tray.hide()
        return 0

    if not QSystemTrayIcon.isSystemTrayAvailable():
        print("No system tray found (on GNOME install the AppIndicator extension).", file=sys.stderr)
    tray = TrayApp(a)
    if a.open:
        QTimer.singleShot(800, tray.show_panel)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
