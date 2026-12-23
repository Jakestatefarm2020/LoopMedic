"""LoopMedic for Linux - PySide6 GUI Setup Wizard (Carbon theme).
The same steps and wording as the Windows window (Setup-Gui.ps1): nothing is picked for the user, Back keeps what was
typed, and anything slow runs in a thread, so the window never freezes."""
import json
import os
import subprocess
import tempfile
import threading
import time
import uuid


def run_gui(smod):
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPen, QPixmap
    from PySide6.QtWidgets import (
        QApplication, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
        QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QRadioButton,
        QStackedWidget, QTextEdit, QVBoxLayout, QWidget,
    )

    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")

    def logo_icon():
        pm = QPixmap(64, 64)
        pm.fill(Qt.transparent)
        g = QPainter(pm)
        g.setRenderHint(QPainter.Antialiasing)
        g.setBrush(QColor(10, 11, 13))
        g.setPen(QPen(QColor(36, 40, 48), 2))
        g.drawRoundedRect(2, 2, 60, 60, 14, 14)
        sh = QPainterPath()
        sh.moveTo(32, 9); sh.lineTo(49, 16); sh.lineTo(49, 30)
        sh.quadTo(48, 46, 32, 54.5); sh.quadTo(16, 46, 15, 30)
        sh.lineTo(15, 16); sh.closeSubpath()
        g.setBrush(Qt.NoBrush)
        g.setPen(QPen(QColor(212, 219, 230), 3.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        g.drawPath(sh)
        pl = QPainterPath()
        pl.moveTo(19, 33); pl.lineTo(24.5, 33); pl.lineTo(28, 23); pl.lineTo(33.5, 41)
        pl.lineTo(38.5, 30); pl.lineTo(41.5, 33); pl.lineTo(45, 33)
        g.setPen(QPen(QColor(26, 228, 255), 3.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        g.drawPath(pl)
        g.end()
        return QIcon(pm)

    class Window(QWidget):
        def closeEvent(self, ev):    # noqa: N802 (Qt's name)
            if on_close():
                ev.accept()
            else:
                ev.ignore()

    w = Window()
    w.setWindowTitle("LoopMedic Setup")
    w.setFixedSize(640, 580)
    ico = logo_icon()
    w.setWindowIcon(ico)
    w.setStyleSheet("""
        QWidget { background:#0a0b0d; color:#eaedf2; font-family:"Segoe UI",sans-serif; font-size:13px; }
        QLineEdit, QTextEdit, QListWidget, QComboBox { background:#14161a; border:1px solid #242830; border-radius:6px; padding:5px 8px; }
        QPushButton { background:#14161a; border:1px solid #242830; border-radius:6px; padding:6px 14px; font-weight:600; }
        QPushButton:hover { background:#1e2127; }
        QPushButton:disabled { color:#5a6170; }
        QPushButton#primary { background:#1ae4ff; color:#0a0b0d; border-color:#1ae4ff; }
        QPushButton#primary:disabled { background:#14161a; color:#5a6170; border-color:#242830; }
        QCheckBox::indicator, QRadioButton::indicator { width:14px; height:14px; border:1px solid #5a6474; background:#14161a; }
        QCheckBox::indicator { border-radius:3px; }
        QRadioButton::indicator { border-radius:8px; }
        QCheckBox::indicator:checked, QRadioButton::indicator:checked { background:#1ae4ff; border-color:#1ae4ff; }
        QListWidget::item { padding:4px 2px; }
        QListWidget::item:selected { background:#1e2a38; color:#1ae4ff; }
        QLabel#dim { color:#8a94a6; }
        QLabel#warn { color:#f0a830; }
        QProgressBar { background:#14161a; border:1px solid #242830; border-radius:4px; max-height:8px; }
        QProgressBar::chunk { background:#1ae4ff; }
    """)

    root = QVBoxLayout(w)
    root.setContentsMargins(18, 16, 18, 16)
    root.setSpacing(12)

    hdr = QHBoxLayout()
    pic = QLabel(); pic.setPixmap(ico.pixmap(32, 32))
    hdr.addWidget(pic)
    ttl_box = QVBoxLayout(); ttl_box.setSpacing(1)
    lbl_title = QLabel("LoopMedic Setup"); lbl_title.setFont(QFont("Segoe UI", 14, QFont.Bold))
    lbl_step = QLabel("Step 1 of 6 - Sensors"); lbl_step.setStyleSheet("color:#8a94a6; font-size:12px;")
    ttl_box.addWidget(lbl_title); ttl_box.addWidget(lbl_step)
    hdr.addLayout(ttl_box); hdr.addStretch()
    root.addLayout(hdr)

    stack = QStackedWidget()
    root.addWidget(stack, 1)

    ftr = QHBoxLayout()
    ftr.addStretch()
    btn_back = QPushButton("Back")
    btn_next = QPushButton("Next"); btn_next.setObjectName("primary")
    ftr.addWidget(btn_back); ftr.addWidget(btn_next)
    root.addLayout(ftr)

    def text(t, name="", bold=False):
        lb = QLabel(t)
        lb.setWordWrap(True)
        if name:
            lb.setObjectName(name)
        if bold:
            f = lb.font(); f.setBold(True); lb.setFont(f)
        return lb

    def page(*items):
        p = QWidget(); lay = QVBoxLayout(p); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(9)
        for it in items:
            if isinstance(it, (QHBoxLayout, QGridLayout)):
                lay.addLayout(it)
            elif it is None:
                lay.addStretch()
            else:
                lay.addWidget(it)
        stack.addWidget(p)
        return p

    sensors = smod.pg.scan_sensors()
    fans = sorted(smod.pg.fan_sensors(sensors), key=lambda f: f.read() or 0, reverse=True)
    temp = smod.pg.find_cpu_temp(sensors)
    cpu = smod.pg.cpu_model()
    old, old_pump, old_note = smod.saved_settings(fans, cpu, temp)
    old_mail = smod.saved_mail()
    st = {"air": False, "pump": None, "max_temp": 85, "hot_s": 30, "early": False, "keep": None,
          "installed": False, "busy": "", "cancel": None}

    def what():
        return "CPU fan" if st["air"] else "pump"

    # Step 1: what was found
    can_watch = bool(fans or temp)
    if can_watch:
        page(text(f"CPU: {cpu or 'unknown'}"),
             text(f"CPU temperature: {temp.read():.0f} C now" if temp and temp.read() is not None else "CPU temperature: not found"),
             text(f"Fan speeds: {len(fans)} found on the motherboard" if fans else "Fan speeds: none found on the motherboard"), None)
    else:
        page(text("LoopMedic can't find anything to watch on this PC.", "warn", True),
             text("It found no fan speeds and no CPU temperature, so it couldn't protect this PC. Nothing has been installed.\n\n"
                  "Try 'sudo sensors-detect' (from the lm_sensors package), then run ./install.sh again."), None)

    # Step 2a: keep the settings from an earlier install?
    rb_keep = QRadioButton("Yes, keep them"); rb_new = QRadioButton("No, choose again")
    if old:
        lim = float(old.get("CpuMaxTempC") or 0)
        page(text("LoopMedic is already installed with these settings:", bold=True),
             text(f"Cooler:  {'air cooler' if old.get('CoolerType') == 'air' else 'AIO or water loop'}\n"
                  f"{'CPU fan' if old.get('CoolerType') == 'air' else 'Pump'}:  "
                  + (f"{old_pump.label} ({old_pump.read() or 0:,.0f} rpm now)" if old_pump else "none, CPU temperature only")
                  + f"\nCPU limit:  {f'{lim:g} C for {smod.kept_hot_seconds(old, cpu):g} seconds' if lim > 0 else 'the suggested one for your CPU'}"
                  + f"\nEarly warning:  {'on' if old.get('EarlyWarning') is True else 'off'}"),
             text("Keep these settings?", bold=True), rb_keep, rb_new, None)
    else:
        page(None)

    # Step 2b: cooler type
    rb_aio = QRadioButton("A liquid cooler: an all-in-one (AIO) or a custom water loop. It has a pump."); rb_aio.setChecked(True)
    rb_air = QRadioButton("An air cooler: a metal heatsink with a fan on it.")
    page(*([text(old_note, "warn")] if old_note else []), text("What cools your CPU?", bold=True), rb_aio, rb_air, None)

    # Step 3: live fan list. Nothing is picked for the user: the fastest fan is often a case fan.
    lb_fans = text("")
    lw_fans = QListWidget()
    # fixed-width, so the speeds line up; "monospace" is whatever this Linux uses for that
    have = set(QFontDatabase.families())
    mono = next((n for n in ("DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", "Hack", "Consolas") if n in have), "monospace")
    lw_fans.setStyleSheet(f"font-family:'{mono}','monospace';")
    for f in fans:
        it = QListWidgetItem("")
        it.setData(Qt.UserRole, f)
        lw_fans.addItem(it)
    chk_nopump = QCheckBox("")
    lb_warn = text("", "warn"); lb_warn.setMinimumHeight(70); lb_warn.setAlignment(Qt.AlignTop)
    page(lb_fans, lw_fans, chk_nopump, lb_warn)

    def picked():
        it = lw_fans.currentItem()
        return it.data(Qt.UserRole) if it and it.isSelected() else None

    def refresh_fans():
        for i in range(lw_fans.count()):
            it = lw_fans.item(i); f = it.data(Qt.UserRole)
            it.setText(f"{f.label:<26} {int(f.read() or 0):>7,} rpm")
        update_fan_page()

    def update_fan_page():
        if stack.currentIndex() != 3:
            return
        f, ok, msg = picked(), True, ""
        if chk_nopump.isChecked():
            if not temp:
                ok, msg = False, f"LoopMedic can't read this CPU's temperature, so it needs a {what()} to watch. Please pick one."
            elif not fans:
                msg = "No fan speeds were found on this motherboard, so LoopMedic will watch the CPU temperature only."
        elif not f:
            ok = False
            if not st["air"] and not any((x.read() or 0) >= 1000 for x in fans):
                msg = ("None of these is spinning at pump speed. Some coolers only report their pump over USB to their own app. "
                       "If yours does, tick the box above.")
        else:
            v = f.read() or 0
            if st["air"] and v <= 150:
                ok, msg = False, ('That fan is not spinning right now. If it is your CPU fan, it probably stops when the PC is idle ("zero RPM" or '
                                  '"fan stop" mode), and LoopMedic would see that as a dead fan. Turn that mode off in the BIOS and run setup again, '
                                  'pick another fan, or tick the box above.')
            elif not st["air"] and v < 500:
                ok, msg = False, ("That one is under 500 rpm, so it is not a running pump. Pick the one your pump is plugged into, "
                                  "or tick the box above.")
            elif not st["air"] and v < 1000:
                msg = "That's slow for a pump. Please check it isn't a case fan."
            elif st["air"] and v < 300:
                msg = "That fan is very slow. Make sure it never stops completely when the PC is idle."
        lb_warn.setText(msg)
        btn_next.setEnabled(ok)

    def on_pick():
        if picked():
            chk_nopump.setChecked(False)
        update_fan_page()

    def on_nopump(on):
        if on:
            lw_fans.clearSelection(); lw_fans.setCurrentRow(-1)
        update_fan_page()
    lw_fans.itemSelectionChanged.connect(on_pick)
    chk_nopump.toggled.connect(on_nopump)
    timer = QTimer()
    timer.timeout.connect(refresh_fans)

    # Step 4: CPU limit + early warning
    chips = smod.chip_table().get("chips", [])
    ed_lim = QLineEdit(); ed_lim.setFixedWidth(60)
    lb_hot = text("", bold=True); lb_hot.setWordWrap(False)
    lb_why = text("", "dim")
    cb_chip = QComboBox(); cb_chip.addItem("(use the one setup found)")
    cb_chip.addItems([str(c["family"]) for c in chips])
    row_lim = QHBoxLayout()
    lb_lim = text("Power the PC off if the CPU stays at", bold=True); lb_lim.setWordWrap(False)
    for x in (lb_lim, ed_lim, lb_hot):
        row_lim.addWidget(x)
    row_lim.addStretch()
    row_chip = QHBoxLayout(); row_chip.addWidget(QLabel("Wrong CPU family? Pick yours:")); row_chip.addWidget(cb_chip, 1)
    chk_early = QCheckBox(""); lb_early = text("", "dim")
    if temp:
        page(text(f"{cpu}, now at {temp.read() or 0:.0f} C", "dim"), row_lim, lb_why, row_chip,
             text("Your own limit can be from 60 to 105. This check can't be turned off.", "dim"), chk_early, lb_early, None)
    else:
        lb_notemp = text("", "warn")
        page(lb_notemp, chk_early, lb_early, None)

    def chip_advice():
        """The seconds belong to the CPU family, not to the number typed."""
        i = cb_chip.currentIndex()
        trip, hot, why = smod.describe_chip(chips[i - 1]) if i > 0 else smod.suggest_limit(cpu)
        st["hot_s"] = hot
        lb_hot.setText(f"C or hotter for {hot:g} seconds.")
        lb_why.setText(why)
        return trip
    ed_lim.setText(f"{chip_advice():g}")
    cb_chip.currentIndexChanged.connect(lambda _: ed_lim.setText(f"{chip_advice():g}"))

    # Step 5: alerts. An earlier install's alerts are the starting point; blank secret boxes keep the saved ones.
    om = old_mail or {}

    def saved(name):
        return bool(om.get(name) or om.get(name + "Protected"))
    keep_hint = " (saved, blank = keep)"
    chk_ntfy = QCheckBox("Phone notification with the free ntfy app (subscribe to the same topic in the app)")
    chk_ntfy.setChecked(om.get("NtfyEnabled") is True)
    ed_ntfy_srv = QLineEdit(str(om.get("NtfyServer") or "https://ntfy.sh")); ed_ntfy_topic = QLineEdit()
    btn_gen = QPushButton("Random topic")
    btn_gen.clicked.connect(lambda: (ed_ntfy_topic.setText("loopmedic-" + uuid.uuid4().hex[:24]), chk_ntfy.setChecked(True)))
    chk_disc = QCheckBox("Discord message: webhook address" + (keep_hint if saved("DiscordWebhook") else ""))
    chk_disc.setChecked(om.get("DiscordEnabled") is True); ed_disc = QLineEdit()
    chk_smtp = QCheckBox("Email"); chk_smtp.setChecked(om.get("Enabled") is True)
    srv0 = str(om.get("Server") or "")
    ed_srv = QLineEdit(srv0 if srv0 and srv0 != "smtp.example.com" else "smtp.gmail.com")
    ed_port = QLineEdit(str(om.get("Port") or 587)); ed_port.setFixedWidth(60)
    ed_usr = QLineEdit(str(om.get("Username") or "")); ed_pwd = QLineEdit(); ed_pwd.setEchoMode(QLineEdit.Password)
    ed_to = QLineEdit(str(om.get("To") or ""))
    chk_monthly = QCheckBox("Also email a short monthly checkup"); chk_monthly.setChecked(om.get("MonthlyCheckup") is True)
    g_ntfy = QGridLayout(); g_ntfy.setVerticalSpacing(2)
    for col, (h, e) in enumerate((("Server", ed_ntfy_srv), ("Topic" + (keep_hint if saved("NtfyTopic") else ""), ed_ntfy_topic))):
        g_ntfy.addWidget(text(h, "dim"), 0, col); g_ntfy.addWidget(e, 1, col)
    g_ntfy.addWidget(btn_gen, 1, 2)
    g_mail = QGridLayout(); g_mail.setVerticalSpacing(2)
    for (r0, c0, sp), h, e in (((0, 0, 1), "Mail server", ed_srv), ((0, 1, 1), "Port", ed_port), ((0, 2, 1), "User name (usually your email)", ed_usr),
                               ((2, 0, 1), "App password" + (keep_hint if saved("Password") else ""), ed_pwd),
                               ((2, 1, 2), "Send alerts to (blank = your user name)", ed_to)):
        g_mail.addWidget(text(h, "dim"), r0, c0, 1, sp); g_mail.addWidget(e, r0 + 1, c0, 1, sp)
    btn_test = QPushButton("Send test alert"); lbl_ares = text("")
    lbl_ares.setTextInteractionFlags(Qt.TextSelectableByMouse)
    r_test = QHBoxLayout(); r_test.addWidget(btn_test); r_test.addWidget(lbl_ares, 1)
    page(text("Get a message when something goes wrong. To skip this, leave the boxes empty and press Next.", "dim"),
         chk_ntfy, g_ntfy, chk_disc, ed_disc, chk_smtp, g_mail,
         text("Gmail, Outlook and most big providers need an app password here, not your normal one.", "dim"),
         chk_monthly, r_test, None)

    def alert_problem():
        """What's missing or wrong in the alert settings, in plain words ('' = fine)."""
        if chk_ntfy.isChecked():
            srv = ed_ntfy_srv.text().strip()
            if srv and not srv.startswith(("http://", "https://")):
                return "The ntfy server must start with https://"
            if not ed_ntfy_topic.text().strip() and not saved("NtfyTopic"):
                return 'ntfy is ticked but has no topic. Press "Random topic", or untick ntfy.'
        if chk_disc.isChecked():
            hook = ed_disc.text().strip()
            if not hook and not saved("DiscordWebhook"):
                return "Discord is ticked but has no webhook address. Paste it in, or untick Discord."
            if hook and not hook.startswith("https://"):
                return "The Discord webhook address must start with https://"
        if chk_smtp.isChecked():
            port = ed_port.text().strip()
            if not ed_srv.text().strip():
                return "Email is ticked but has no mail server. Fill it in, or untick Email."
            if not (port.isdigit() and 1 <= int(port) <= 65535):
                return "The email port must be a number. Most providers use 587."
            if int(port) == 465:
                return "Port 465 is not supported. Use 587, which most providers also offer."
            if not ed_usr.text().strip():
                return "Email is ticked but has no user name. That is usually your email address."
        return ""

    def build_mail():
        port = int(ed_port.text()) if ed_port.text().strip().isdigit() else 587
        usr = ed_usr.text().strip()
        doc = {
            "_read_me": "LoopMedic alerts. Edit with: sudo nano /etc/loopmedic/mail.json - LoopMedic picks up changes within seconds.",
            "Enabled": chk_smtp.isChecked(), "Server": ed_srv.text().strip(), "Port": port,
            "Security": "none" if port == 25 and om.get("Security") == "none" else "starttls",
            "Username": usr, "From": om["From"] if om.get("From") and om.get("Username") == usr else usr,
            "To": ed_to.text().strip() or usr, "MonthlyCheckup": chk_monthly.isChecked(),
            "NtfyEnabled": chk_ntfy.isChecked(), "NtfyServer": ed_ntfy_srv.text().strip() or "https://ntfy.sh",
            "DiscordEnabled": chk_disc.isChecked(),
        }
        for name, on, new in (("Password", chk_smtp.isChecked(), ed_pwd.text()), ("NtfyTopic", chk_ntfy.isChecked(), ed_ntfy_topic.text().strip()),
                              ("DiscordWebhook", chk_disc.isChecked(), ed_disc.text().strip())):
            if on and new:
                doc[name] = new             # the service encodes it as soon as it sees it
            else:
                doc[name] = om.get(name) or ""
                if om.get(name + "Protected"):
                    doc[name + "Protected"] = om[name + "Protected"]
        return json.dumps(doc, indent=2) + "\n"

    # Step 6: safe test + install
    lb_ready = text("")
    lb_know = text("Good to know: in a real emergency you get a 30-second countdown (5 seconds if the CPU is already too hot), and you can cancel it. "
                   "After that the PC powers off at once and unsaved work is lost.", "warn")
    lb_prog = text("", "dim"); bar = QProgressBar(); bar.setTextVisible(False); bar.setRange(0, 72)
    log_box = QTextEdit(); log_box.setReadOnly(True)
    page(lb_ready, lb_know, lb_prog, bar, log_box)

    # ---- slow work runs in a thread; the window looks for its result ten times a second
    def in_thread(fn, done, tick=None):
        box = {}

        def run():
            try:
                box["r"] = fn()
            except BaseException as e:  # noqa: BLE001 - shown in the window
                box["e"] = e
        th = threading.Thread(target=run, daemon=True)
        t0 = time.time()
        poll = QTimer(w)

        def check():
            if tick:
                tick(time.time() - t0)
            if not th.is_alive():
                poll.stop()
                done(box.get("r"), box.get("e"))
        poll.timeout.connect(check)
        th.start()
        poll.start(100)

    def set_busy(kind):
        st["busy"] = kind
        st["cancel"] = threading.Event()
        for b in (btn_back, btn_next, btn_test):
            b.setEnabled(not kind)

    def on_close():
        if st["busy"] in ("", "alert"):
            return True
        if st["busy"] == "install":
            QMessageBox.information(w, "LoopMedic Setup", "LoopMedic is being installed. Please wait, it takes about a minute.\n\n"
                                                          "If it's waiting for your password, type it in the terminal window.")
            return False
        if QMessageBox.question(w, "LoopMedic Setup", "Stop setup? LoopMedic has not been installed.") == QMessageBox.Yes and st["busy"] == "test":
            st["cancel"].set()      # the test stops, then the window closes
        return False

    def test_alert():
        if not (chk_ntfy.isChecked() or chk_disc.isChecked() or chk_smtp.isChecked()):
            lbl_ares.setText("Tick ntfy, Discord or Email first."); return
        bad = alert_problem()
        if bad:
            lbl_ares.setText(bad); return
        doc = build_mail()
        set_busy("alert"); lbl_ares.setText("Sending...")

        def send():
            with tempfile.TemporaryDirectory(prefix="loopmedic-mail-test-") as td:
                path = os.path.join(td, "mail.json")
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600), "w", encoding="utf-8") as f:
                    f.write(doc)
                r = subprocess.run([os.sys.executable, os.path.join(smod.HERE, "loopmedic.py"), "--test-mail", "--mail", path,
                                    "--data-dir", td, "--log", ""], capture_output=True, text=True, timeout=120)
                return r.returncode, (r.stdout + r.stderr).strip()

        def sent(res, err):
            set_busy("")
            code, out = res if res else (1, str(err))
            lbl_ares.setText("\n".join(out.splitlines()[-3:]) + ("\nCheck that it arrived (look in spam too)." if code == 0 else ""))
        in_thread(send, sent)
    btn_test.clicked.connect(test_alert)

    def stop_install(headline):
        set_busy("")
        bar.setRange(0, 72); bar.setValue(0)
        lb_prog.setObjectName("warn"); lb_prog.setStyleSheet("color:#f0a830;"); lb_prog.setText(headline)
        btn_next.setText("Try again")

    def write_config():
        cfg_path = os.path.join(smod.ROOT, "config.json")
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
        if st["keep"]:
            cfg.update({k: v for k, v in old.items() if k in cfg})
        cfg.update({
            "EarlyWarning": st["early"], "PumpSensorId": st["pump"].id if st["pump"] else "", "CpuTempSensorId": temp.id if temp else "",
            "CpuName": cpu, "CpuMaxTempC": st["max_temp"], "CpuHotSeconds": st["hot_s"], "CoolerType": "air" if st["air"] else "aio",
        })
        if not st["keep"]:     # CPU fans idle much slower than pumps (the same numbers as the text setup)
            cfg["PumpMinRpm"] = int(max(160, min(250, ((st["pump"].read() or 400) if st["pump"] else 400) * 0.6))) if st["air"] else 500
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        return cfg_path

    def start_test():
        set_busy("test")
        log_box.clear(); lb_prog.setStyleSheet("color:#8a94a6;"); lb_prog.setText("Safe test...")
        cfg_path = write_config()
        has_pump, name, stop, lines = st["pump"] is not None, what(), st["cancel"], []
        log_box.append((f"Watching: {st['pump'].label} as your {name}" if has_pump else "Watching: the CPU temperature only")
                       + (f", CPU limit {st['max_temp']:g} C for {st['hot_s']:g} seconds." if temp else "."))
        log_box.append(f"Testing: pretending your {name} has stopped (nothing will power off)..." if has_pump else "Checking that the CPU temperature can be read...")

        def tick(sec):
            if has_pump:
                bar.setValue(min(72, int(sec)))
                lb_prog.setText(f"Safe test: about {max(1, 72 - int(sec))} seconds left")

        def tested(ok, err):
            if stop.is_set():
                set_busy(""); w.close(); return
            if not ok:
                log_box.append("TEST FAILED, so nothing was installed. What LoopMedic wrote:")
                log_box.append("\n".join(lines[-25:]) or str(err or ""))
                stop_install("The test failed. LoopMedic was not installed.")
                return
            log_box.append("TEST PASSED.\nInstalling. If you're asked for your password, type it in the terminal window.")
            set_busy("install")
            lb_prog.setText("Installing: usually under a minute"); bar.setRange(0, 0)
            was_on = any(om.get(k) is True for k in ("Enabled", "NtfyEnabled", "DiscordEnabled"))
            on = chk_smtp.isChecked() or chk_ntfy.isChecked() or chk_disc.isChecked()
            mail_txt = build_mail() if on or was_on else None
            in_thread(lambda: (smod.install(cfg_path, True, mail_txt), smod.protection_state())[1], installed)
        in_thread(lambda: smod.dry_run_test(cfg_path, has_pump, name, stop=stop, lines=lines), tested, tick)

    def installed(state, err):
        if err is not None:
            log_box.append(f"{err}")
            stop_install("The install failed. The reason is below.")
            return
        set_busy(""); st["installed"] = True
        bar.setRange(0, 72); bar.setValue(72)
        kind, why = state
        colour, head = {"ok": ("#4cc26b", "Done. LoopMedic is running."),
                        "degraded": ("#f0a830", "Installed, but LoopMedic needs your attention."),
                        "silent": ("#f0a830", "Installed, but LoopMedic hasn't started reporting yet.")}[kind]
        lb_prog.setStyleSheet(f"color:{colour};"); lb_prog.setText(head)
        log_box.append(head)
        if kind == "degraded":
            log_box.append(f"It reports a problem: {why}")
        elif kind == "silent":
            log_box.append("Restart the PC. If its icon isn't green after that, look in /var/log/loopmedic/loopmedic.log.")
        log_box.append("Look for the shield icon in the system tray. It may be hidden behind an arrow. Click it to see live readings.")
        btn_back.setEnabled(False); btn_next.setText("Finish"); btn_next.setEnabled(True)

    # Pages: 0 found, 1 keep?, 2 cooler, 3 fan, 4 limit, 5 alerts, 6 test + install
    def go(idx):
        timer.stop()
        stack.setCurrentIndex(idx)
        titles = ["Step 1 of 6 - Getting ready", "Step 2 of 6 - Your current settings", "Step 2 of 6 - Your CPU cooler", f"Step 3 of 6 - Pick your {what()}",
                  "Step 4 of 6 - CPU temperature limit", "Step 5 of 6 - Alerts (optional)", "Step 6 of 6 - Test and install"]
        lbl_step.setText(titles[idx])
        btn_back.setEnabled(idx > 0 and not st["installed"])
        btn_next.setText("Test && Install" if idx == 6 else "Next")
        btn_next.setEnabled(can_watch if idx == 0 else (rb_keep.isChecked() or rb_new.isChecked()) if idx == 1 else True)
        if idx == 3:
            lb_fans.setText(f"Fan speeds on your motherboard, live (fastest on top). Which one is your {what()}?")
            chk_nopump.setText(f"My {what()} isn't in this list. Watch the CPU temperature only.")
            if not fans:
                chk_nopump.setChecked(True); chk_nopump.setEnabled(False)
            refresh_fans()
            timer.start(1000)
        elif idx == 4:
            if not temp:
                lb_notemp.setText(f"LoopMedic can't read this CPU's temperature, so it can only watch your {what()}. If the {what()} keeps spinning but "
                                  "the CPU overheats, LoopMedic won't notice.")
            chk_early.setText(f"Also warn me if the {what()} slowly gets weaker (experimental)")
            lb_early.setText(f"LoopMedic learns your {what()}'s normal speed for about 5 days, then shows a warning if it runs 12% slower for 3 days. "
                             "It never powers the PC off for this. It may give false warnings.")
            chk_early.setVisible(st["pump"] is not None); lb_early.setVisible(st["pump"] is not None)   # it watches a speed
        elif idx == 6:
            has = st["pump"] is not None
            lb_ready.setText("That's all the questions. " + (f"First comes a safe test that pretends your {what()} has stopped. Nothing powers off." if has
                             else "First comes a quick check that your CPU temperature can be read.")
                             + " Then LoopMedic installs itself and starts at every boot. You may be asked for your password in the terminal window.")

    for rb in (rb_keep, rb_new):
        rb.toggled.connect(lambda _: stack.currentIndex() == 1 and btn_next.setEnabled(True))

    def on_next():
        i = stack.currentIndex()
        if i == 0:
            go(1 if old else 2)
        elif i == 1:
            st["keep"] = rb_keep.isChecked()
            if not st["keep"]:
                go(2); return
            lim = float(old.get("CpuMaxTempC") or 0)
            st.update(air=old.get("CoolerType") == "air", pump=old_pump, early=old.get("EarlyWarning") is True)
            if not temp:
                st.update(max_temp=0, hot_s=30)
            elif lim > 0:
                st.update(max_temp=lim, hot_s=smod.kept_hot_seconds(old, cpu))
            else:
                st["max_temp"], st["hot_s"], _ = smod.suggest_limit(cpu)
            go(5)
        elif i == 2:
            if st["air"] != rb_air.isChecked():
                st["air"] = rb_air.isChecked()
                lw_fans.clearSelection(); lw_fans.setCurrentRow(-1); chk_nopump.setChecked(False)
            go(3)
        elif i == 3:
            st["pump"] = None if chk_nopump.isChecked() else picked()
            go(4)
        elif i == 4:
            txt = ed_lim.text().strip().rstrip("cC ")
            if temp and not (txt.isdigit() and 60 <= int(txt) <= 105):
                QMessageBox.warning(w, "LoopMedic Setup", "The CPU limit must be a number from 60 to 105.")
                return
            st["max_temp"] = int(txt) if temp else 0
            st["early"] = st["pump"] is not None and chk_early.isChecked()
            go(5)
        elif i == 5:
            bad = alert_problem()
            if bad:
                lbl_ares.setText(bad); return
            go(6)
        elif st["installed"]:
            w.close()
        else:
            start_test()

    def on_back():
        i = stack.currentIndex()
        go({2: 1 if old else 0, 5: 1 if st["keep"] else 4}.get(i, i - 1))
    btn_back.clicked.connect(on_back)
    btn_next.clicked.connect(on_next)
    go(0)
    w.show()
    app.exec()
    return 0
