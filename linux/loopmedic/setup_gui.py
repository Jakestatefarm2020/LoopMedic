"""LoopMedic for Linux - PySide6 GUI Setup Wizard (Carbon theme)."""
import json
import os
import subprocess
import tempfile
import uuid


def run_gui(smod):
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
    from PySide6.QtWidgets import (
        QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit,
        QListWidget, QListWidgetItem, QMessageBox, QPushButton, QRadioButton,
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

    w = QWidget()
    w.setWindowTitle("LoopMedic Setup")
    w.setFixedSize(620, 500)
    ico = logo_icon()
    w.setWindowIcon(ico)
    w.setStyleSheet("""
        QWidget { background:#0a0b0d; color:#eaedf2; font-family:"Segoe UI",sans-serif; font-size:13px; }
        QLineEdit, QTextEdit, QListWidget, QComboBox { background:#14161a; border:1px solid #242830; border-radius:6px; padding:5px 8px; }
        QPushButton { background:#14161a; border:1px solid #242830; border-radius:6px; padding:6px 14px; font-weight:600; }
        QPushButton:hover { background:#1e2127; }
        QPushButton#primary { background:#1ae4ff; color:#0a0b0d; border-color:#1ae4ff; }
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

    sensors = smod.pg.scan_sensors()
    fans = sorted(smod.pg.fan_sensors(sensors), key=lambda f: f.read() or 0, reverse=True)
    temp = smod.pg.find_cpu_temp(sensors)
    cpu = smod.pg.cpu_model()
    st = {"air": False, "pump": None, "max_temp": 85, "hot_s": None, "early": False, "installed": False}

    # Page 1: Sensors
    p1 = QWidget(); l1 = QVBoxLayout(p1)
    l1.addWidget(QLabel(f"CPU: {cpu}\nTemperature sensor: {temp.label + ' (' + str(temp.read()) + ' C)' if temp else 'not found'}"))
    l1.addWidget(QLabel(f"Detected {len(fans)} motherboard fan header(s)."))
    l1.addStretch(); stack.addWidget(p1)

    # Page 2: Cooler type
    p2 = QWidget(); l2 = QVBoxLayout(p2)
    l2.addWidget(QLabel("What cools your CPU?"))
    rb_aio = QRadioButton("An AIO or custom water loop (it has a pump)"); rb_aio.setChecked(True)
    rb_air = QRadioButton("An air cooler (a heatsink with a fan)")
    l2.addWidget(rb_aio); l2.addWidget(rb_air); l2.addStretch(); stack.addWidget(p2)

    # Page 3: Live fan list
    p3 = QWidget(); l3 = QVBoxLayout(p3)
    l3.addWidget(QLabel("Live motherboard fan speeds (fastest on top):"))
    lw_fans = QListWidget()
    for f in fans:
        it = QListWidgetItem(f"{f.label:<26} {int(f.read() or 0):,} rpm")
        it.setData(Qt.UserRole, f)
        lw_fans.addItem(it)
    if fans:
        lw_fans.setCurrentRow(0)
    l3.addWidget(lw_fans, 1)
    chk_nopump = QCheckBox("Not on a motherboard header (CPU temperature-only protection)")
    l3.addWidget(chk_nopump); stack.addWidget(p3)

    timer = QTimer()
    def refresh_fans():
        for i in range(lw_fans.count()):
            it = lw_fans.item(i); f = it.data(Qt.UserRole)
            it.setText(f"{f.label:<26} {int(f.read() or 0):,} rpm")
    timer.timeout.connect(refresh_fans)

    # Page 4: CPU limit + early warning
    p4 = QWidget(); l4 = QVBoxLayout(p4)
    lim_row = smod.pg.lookup_cpu_limit(cpu, smod.pg.load_cpu_limits(os.path.join(smod.HERE, "cpu-limits.json")))
    sug = int(lim_row[0])
    l4.addWidget(QLabel(f"CPU: {cpu}\nSuggested limit: {sug} C"))
    ed_lim = QLineEdit(str(sug)); l4.addWidget(QLabel("CPU limit (60-105 C):")); l4.addWidget(ed_lim)
    chk_early = QCheckBox("Turn on experimental early warning (learns baseline over 5 days)")
    l4.addWidget(chk_early); l4.addStretch(); stack.addWidget(p4)

    # Page 5: Alerts
    p5 = QWidget(); l5 = QVBoxLayout(p5)
    chk_ntfy = QCheckBox("ntfy phone push (free, no account)")
    ed_ntfy_srv = QLineEdit("https://ntfy.sh"); ed_ntfy_topic = QLineEdit()
    btn_gen = QPushButton("Random topic")
    btn_gen.clicked.connect(lambda: (ed_ntfy_topic.setText("loopmedic-" + uuid.uuid4().hex[:24]), chk_ntfy.setChecked(True)))
    r_ntfy = QHBoxLayout(); r_ntfy.addWidget(ed_ntfy_srv); r_ntfy.addWidget(ed_ntfy_topic); r_ntfy.addWidget(btn_gen)
    chk_disc = QCheckBox("Discord webhook URL"); ed_disc = QLineEdit()
    chk_smtp = QCheckBox("Email (SMTP)"); ed_srv = QLineEdit("smtp.gmail.com"); ed_usr = QLineEdit(); ed_pwd = QLineEdit(); ed_pwd.setEchoMode(QLineEdit.Password); ed_to = QLineEdit()
    r_smtp = QHBoxLayout(); r_smtp.addWidget(ed_srv); r_smtp.addWidget(ed_usr); r_smtp.addWidget(ed_pwd); r_smtp.addWidget(ed_to)
    btn_test = QPushButton("Send test alert"); lbl_ares = QLabel("")
    l5.addWidget(chk_ntfy); l5.addLayout(r_ntfy); l5.addWidget(chk_disc); l5.addWidget(ed_disc)
    l5.addWidget(chk_smtp); l5.addLayout(r_smtp); l5.addWidget(btn_test); l5.addWidget(lbl_ares); l5.addStretch()
    stack.addWidget(p5)

    def build_mail():
        return json.dumps({
            "_read_me": "LoopMedic alerts.",
            "Enabled": chk_smtp.isChecked(), "Server": ed_srv.text().strip(), "Port": 587, "Security": "starttls",
            "Username": ed_usr.text().strip(), "Password": ed_pwd.text(), "From": ed_usr.text().strip(),
            "To": ed_to.text().strip() or ed_usr.text().strip(), "MonthlyCheckup": False,
            "NtfyEnabled": chk_ntfy.isChecked(), "NtfyServer": ed_ntfy_srv.text().strip() or "https://ntfy.sh",
            "NtfyTopic": ed_ntfy_topic.text().strip(),
            "DiscordEnabled": chk_disc.isChecked(), "DiscordWebhook": ed_disc.text().strip(),
        }, indent=2) + "\n"

    def test_alert():
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".json") as tf:
            tf.write(build_mail()); tp = tf.name
        try:
            r = subprocess.run([os.sys.executable, os.path.join(smod.HERE, "loopmedic.py"), "--test-mail", "--mail", tp], capture_output=True, text=True)
            lbl_ares.setText((r.stdout or r.stderr).strip())
        finally:
            try:
                os.remove(tp)
            except OSError:
                pass
    btn_test.clicked.connect(test_alert)

    # Page 6: Safe test + install
    p6 = QWidget(); l6 = QVBoxLayout(p6)
    l6.addWidget(QLabel("Ready to run the safe dry-run test and install LoopMedic + tray icon?"))
    log_box = QTextEdit(); log_box.setReadOnly(True); l6.addWidget(log_box, 1)
    stack.addWidget(p6)

    titles = [
        "Step 1 of 6 - Sensors", "Step 2 of 6 - Cooler Type", "Step 3 of 6 - Pick Pump / CPU Fan",
        "Step 4 of 6 - CPU Temperature Limit", "Step 5 of 6 - Optional Alerts", "Step 6 of 6 - Safe Test & Install",
    ]
    def go(idx):
        timer.stop()
        stack.setCurrentIndex(idx)
        lbl_step.setText(titles[idx])
        btn_back.setEnabled(idx > 0 and not st["installed"])
        btn_next.setText("Test & Install" if idx == 5 else ("Finish" if st["installed"] else "Next"))
        if idx == 2:
            timer.start(1000)

    def on_next():
        i = stack.currentIndex()
        if i == 0:
            go(1)
        elif i == 1:
            st["air"] = rb_air.isChecked(); go(2)
        elif i == 2:
            if chk_nopump.isChecked():
                st["pump"] = None
            elif lw_fans.currentItem():
                f = lw_fans.currentItem().data(Qt.UserRole)
                v = f.read() or 0
                if not st["air"] and v < 500:
                    QMessageBox.warning(w, "LoopMedic Setup", "That sensor reads under 500 rpm - pick your pump header or check temperature-only.")
                    return
                if st["air"] and v <= 150:
                    QMessageBox.warning(w, "LoopMedic Setup", "That fan reads 0 rpm - pick a spinning CPU fan or check temperature-only.")
                    return
                st["pump"] = f
            go(3)
        elif i == 3:
            txt = ed_lim.text().strip().rstrip("cC ")
            if not txt.isdigit() or not (60 <= int(txt) <= 105):
                QMessageBox.warning(w, "LoopMedic Setup", "Enter a CPU temperature limit between 60 and 105 C.")
                return
            st["max_temp"] = int(txt); st["early"] = chk_early.isChecked(); go(4)
        elif i == 4:
            go(5)
        elif i == 5:
            if st["installed"]:
                w.close(); return
            btn_back.setEnabled(False); btn_next.setEnabled(False)
            cfg_path = os.path.join(smod.ROOT, "config.json")
            cfg = json.load(open(cfg_path, encoding="utf-8"))
            cfg.update({
                "EarlyWarning": st["early"],
                "PumpSensorId": st["pump"].id if st["pump"] else "",
                "CpuTempSensorId": temp.id if temp else "",
                "CpuName": cpu, "CpuMaxTempC": st["max_temp"],
                "CoolerType": "air" if st["air"] else "aio",
            })
            if st["air"]:
                cfg["PumpMinRpm"] = int(max(160, min(250, ((st["pump"].read() or 400) if st["pump"] else 400) * 0.6)))
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
            log_box.append("Running safe dry-run test...")
            app.processEvents()
            what = "CPU fan" if st["air"] else "pump"
            if not smod.dry_run_test(cfg_path, st["pump"] is not None, what):
                log_box.append("TEST FAILED - not installing."); btn_back.setEnabled(True); btn_next.setEnabled(True); return
            log_box.append("TEST PASSED. Installing service & tray...")
            app.processEvents()
            mail_txt = build_mail() if (chk_smtp.isChecked() or chk_ntfy.isChecked() or chk_disc.isChecked()) else None
            smod.install(cfg_path, True, mail_txt)
            st["installed"] = True
            log_box.append("Done. LoopMedic is running.")
            btn_next.setText("Finish"); btn_next.setEnabled(True)

    btn_back.clicked.connect(lambda: go(stack.currentIndex() - 1))
    btn_next.clicked.connect(on_next)
    go(0)
    w.show()
    app.exec()
    return 0
