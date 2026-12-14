// LoopMedic tray app - by Jake, (c) 2026
// Shows LoopMedic's status (written by the SYSTEM watchdog to status.json) as a
// tray icon + panel, and a pop-up with a countdown when it trips.
// The watchdog does the actual shutdown, so protection never depends on this app.
// Build: ..\build.ps1 (the in-box .NET Framework compiler; it lists the references this file needs)

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Media;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Runtime.InteropServices;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("LoopMedic tray")]
[assembly: System.Reflection.AssemblyCompany("Jake")]
[assembly: System.Reflection.AssemblyProduct("LoopMedic")]
[assembly: System.Reflection.AssemblyCopyright("(c) 2026 Jake")]
[assembly: System.Reflection.AssemblyVersion("2.5.4.0")]

namespace LoopMedicTray
{
    static class Program
    {
        [DllImport("user32.dll")] static extern bool SetProcessDPIAware();

        [STAThread]
        static void Main(string[] args)
        {
            bool created;
            string show = null;
            string dir = AppDomain.CurrentDomain.BaseDirectory;
            for (int i = 0; i < args.Length - 1; i++)
            {
                if (args[i] == "--dir") dir = args[i + 1];
                if (args[i] == "--theme") Theme.Apply(args[i + 1]);   // screenshots: a theme for this run only (not saved)
                if (args[i] == "--show") show = args[i + 1];          // screenshots: also open "log" (power-off log), "checkup", "board-fans" or "report"
                if (args[i] == "--report-dir") TrayContext.ReportFolder = args[i + 1];   // tests
                if (args[i] == "--fake-gpu") GpuReader.FakeFile = args[i + 1];   // screenshots: made-up graphics card (no real hardware shown)
            }
            // one tray per data folder (a test tray with --dir can run next to the real one)
            string mutexName = "Local\\LoopMedicTray" + (args.Contains("--dir") ? "-" + (Path.GetFullPath(dir).ToLowerInvariant().GetHashCode() & 0x7fffffff) : "");
            using (var mutex = new Mutex(true, mutexName, out created))
            {
                if (!created)
                {
                    // --restarted: the old copy is just quitting (version change) - wait for it instead of leaving.
                    if (!args.Contains("--restarted")) return;
                    try { created = mutex.WaitOne(15000); } catch (AbandonedMutexException) { created = true; }
                    if (!created) return;
                }
                bool open = args.Contains("--open");
                try { SetProcessDPIAware(); } catch { }
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                var ctx = new TrayContext(dir);
                if (open) ctx.OpenPanelSoon();
                if (show != null) ctx.ShowSoon(show);
                Application.Run(ctx);
            }
        }
    }

    // ------------------------------------------------------------------ data
    class FanInfo { public string Id, Name, State = "", StoppedAt; public double? Rpm, LastRpm; public bool IsPump; }

    class Status
    {
        public DateTime At;
        public string State = "OFFLINE";
        public bool ReadOk;          // the file was read and parsed (false = missing, locked mid-save, or garbled)
        public bool DryRun;
        public bool Air;             // air cooler mode: the CPU fan is watched instead of a pump
        public string Cooler { get { return Air ? "CPU fan" : "Pump"; } }
        public string cooler { get { return Air ? "CPU fan" : "pump"; } }
        public double? PumpRpm, CpuTemp, PumpMinRpm, PumpStoppedRpm, CpuMaxTemp, DayMaxTemp, DayMinPump, PauseCpuLimit;
        public DateTime? LastPowerOffAt, SelfTestAt;
        public string LastPowerOffReason;
        public string ShutdownHardware;                                 // "Windows recorded a serious hardware error...", or null
        public string ShutdownKind, ShutdownAt, ShutdownText;            // power-off log: how the last boot ended (a day)
        public string CheckupTitle; public bool CheckupGood; public DateTime? CheckupAt;   // the latest monthly checkup
        public List<string> CheckupLines = new List<string>();
        public string HealthId, HealthText;
        public bool MailOn, EarlyWarningOn;   // early warning (pump slowing down): a notification only, never drawn in the panel
        public bool SelfTestOk;
        public BoardFanAsk BoardFans;   // ASUS: fans on the board's second sensor chip, and nobody answered yet (or "I'll move it")
        public string CpuName = "";
        public DateTime? PausedUntil, TripDeadline;
        public string TripKind, TripReason, TripId, Version = "";
        public double? TestAvailableIn;
        public List<FanInfo> Fans = new List<FanInfo>();
        public List<string> Degraded = new List<string>(), Notes = new List<string>();

        static double? Num(Dictionary<string, object> d, string k)
        {
            object o;
            if (!d.TryGetValue(k, out o) || o == null) return null;
            try { return Convert.ToDouble(o, CultureInfo.InvariantCulture); } catch { return null; }
        }
        static string Str(Dictionary<string, object> d, string k)
        {
            object o;
            return d.TryGetValue(k, out o) && o != null ? Convert.ToString(o, CultureInfo.InvariantCulture) : null;
        }
        static List<string> Names(Dictionary<string, object> d, string k)
        {
            object o;
            return d.TryGetValue(k, out o) && o is object[] ? ((object[])o).Where(x => x != null).Select(x => Convert.ToString(x)).ToList() : new List<string>();
        }
        static DateTime? Date(Dictionary<string, object> d, string k)
        {
            string s = Str(d, k);
            DateTime t;
            if (s != null && DateTime.TryParse(s, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out t)) return t.ToLocalTime();
            return null;
        }

        public static Status Load(string path)
        {
            var st = new Status();
            try
            {
                if (!File.Exists(path)) return st;
                string json;
                using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (var sr = new StreamReader(fs)) json = sr.ReadToEnd();
                var d = new JavaScriptSerializer().DeserializeObject(json) as Dictionary<string, object>;
                if (d == null) return st;
                st.At = Date(d, "at") ?? DateTime.MinValue;
                st.State = Str(d, "state") ?? "OFFLINE";
                st.DryRun = (Str(d, "dryRun") ?? "").ToLowerInvariant() == "true";
                st.Air = (Str(d, "coolerType") ?? "") == "air";
                st.PumpRpm = Num(d, "pumpRpm"); st.CpuTemp = Num(d, "cpuTemp");
                st.PumpMinRpm = Num(d, "pumpMinRpm"); st.CpuMaxTemp = Num(d, "cpuMaxTemp");
                st.DayMaxTemp = Num(d, "dayMaxTemp"); st.DayMinPump = Num(d, "dayMinPump");
                st.CpuName = Str(d, "cpuName") ?? "";
                st.PausedUntil = Date(d, "pausedUntil"); st.TripDeadline = Date(d, "tripDeadline");
                st.PauseCpuLimit = Num(d, "pauseCpuLimit");
                st.TripKind = Str(d, "tripKind"); st.TripReason = Str(d, "tripReason"); st.TripId = Str(d, "tripId"); st.TestAvailableIn = Num(d, "testAvailableIn");
                st.Version = Str(d, "version") ?? "";
                st.PumpStoppedRpm = Num(d, "pumpStoppedRpm");
                object sub;
                if (d.TryGetValue("lastPowerOff", out sub) && sub is Dictionary<string, object>)
                {
                    var lp = (Dictionary<string, object>)sub;
                    st.LastPowerOffAt = Date(lp, "at"); st.LastPowerOffReason = Str(lp, "reason");
                }
                if (d.TryGetValue("lastShutdown", out sub) && sub is Dictionary<string, object>)
                {
                    var ls = (Dictionary<string, object>)sub;
                    st.ShutdownKind = Str(ls, "kind"); st.ShutdownAt = Str(ls, "at"); st.ShutdownText = Str(ls, "verdictText"); st.ShutdownHardware = Str(ls, "hardwareShort");
                }
                if (d.TryGetValue("checkup", out sub) && sub is Dictionary<string, object>)
                {
                    var ck = (Dictionary<string, object>)sub;
                    object gd, ln;
                    st.CheckupTitle = Str(ck, "title"); st.CheckupAt = Date(ck, "at");
                    st.CheckupGood = ck.TryGetValue("good", out gd) && gd is bool && (bool)gd;
                    if (ck.TryGetValue("lines", out ln) && ln is object[]) foreach (var x in (object[])ln) { if (x != null) st.CheckupLines.Add(Convert.ToString(x)); }
                }
                object mo;
                st.MailOn = d.TryGetValue("mail", out mo) && mo is bool && (bool)mo;
                st.EarlyWarningOn = d.TryGetValue("earlyWarning", out mo) && mo is bool && (bool)mo;
                if (d.TryGetValue("healthWarning", out sub) && sub is Dictionary<string, object>)
                {
                    var hw = (Dictionary<string, object>)sub;
                    st.HealthId = Str(hw, "id"); st.HealthText = Str(hw, "text");
                }
                if (d.TryGetValue("selfTest", out sub) && sub is Dictionary<string, object>)
                {
                    var stt = (Dictionary<string, object>)sub;
                    st.SelfTestAt = Date(stt, "at"); st.SelfTestOk = (Str(stt, "ok") ?? "").ToLowerInvariant() == "true";
                }
                if (d.TryGetValue("boardFans", out sub) && sub is Dictionary<string, object>)
                {
                    var bf = (Dictionary<string, object>)sub;
                    st.BoardFans = new BoardFanAsk {
                        Board = Str(bf, "board") ?? "", Fans = Names(bf, "fans"), BuiltIn = Names(bf, "builtIn"), Answer = Str(bf, "answer"), Since = Date(bf, "since"),
                        CanMove = (Str(bf, "canMove") ?? "").ToLowerInvariant() == "true", Pump = (Str(bf, "pump") ?? "").ToLowerInvariant() == "true" };
                }
                object dg;
                if (d.TryGetValue("degraded", out dg))
                {
                    if (dg is object[]) foreach (var x in (object[])dg) { if (x != null) st.Degraded.Add(Convert.ToString(x)); }
                    else if (dg is string && ((string)dg).Length > 0) st.Degraded.Add((string)dg);
                }
                object nt;
                if (d.TryGetValue("notes", out nt) && nt is object[])
                    foreach (var x in (object[])nt) { if (x != null) st.Notes.Add(Convert.ToString(x)); }
                object fo;
                if (d.TryGetValue("fans", out fo) && fo is object[])
                {
                    foreach (var f in (object[])fo)
                    {
                        var fd = f as Dictionary<string, object>;
                        if (fd == null) continue;
                        st.Fans.Add(new FanInfo {
                            Id = Str(fd, "id") ?? "", Name = Str(fd, "name") ?? "Fan", Rpm = Num(fd, "rpm"),
                            IsPump = (Str(fd, "pump") ?? "").ToLowerInvariant() == "true",
                            State = Str(fd, "state") ?? "", LastRpm = Num(fd, "lastRpm"), StoppedAt = Str(fd, "stoppedAt")
                        });
                    }
                }
                st.ReadOk = true;
                if ((DateTime.Now - st.At).TotalSeconds > 20) st.State = "OFFLINE";   // 20 s without data = offline
            }
            catch { st.State = "OFFLINE"; }
            return st;
        }
    }

    // Fans on an ASUS board's second sensor chip (the watchdog's BoardFans explains why): what to say, and how often.
    class BoardFanAsk
    {
        public string Board = "", Answer;
        public List<string> Fans = new List<string>(), BuiltIn = new List<string>();   // on a header / part of the board
        public bool CanMove, Pump;
        public DateTime? Since;   // when they said "I'll move it"

        static string Plain(string n)
        {
            if (n.Equals("CPU Optional Fan", StringComparison.OrdinalIgnoreCase)) return "CPU_OPT";
            return n;
        }
        static string Join(List<string> l) { return l.Count < 2 ? string.Join("", l) : string.Join(", ", l.Take(l.Count - 1)) + " and " + l[l.Count - 1]; }
        public string Header { get { return Join(Fans.Select(Plain).ToList()); } }
        string Own { get { return Join(BuiltIn.Select(n => n.Replace("Fan", "fan").Replace("Chipset", "chipset").Replace("Heat Sink", "heatsink")).ToList()); } }
        bool Many { get { return Fans.Count + BuiltIn.Count > 1; } }
        public string HideText { get { return Many ? "Hide these fans" : "Hide this fan"; } }
        public string Title { get { return Board + " detected"; } }

        public string Text
        {
            get
            {
                if (Answer == "move")
                    return "You said you'd move the plug on " + Header + ", but " + (Pump ? "your pump" : "a fan") + " is still on it. Checking this header can cause stutter on some ASUS boards.";
                if (!CanMove)
                    return "Checking your board's built-in " + Own + " can cause stutter on some ASUS boards. If you notice stutter, hide " + (Many ? "them" : "it") +
                           ": LoopMedic stops checking, and the " + (Many ? "fans keep" : "fan keeps") + " working as before.";
                return (Pump ? "Your pump" : "A fan") + " is plugged into " + Header + ". Checking this header can cause stutter on some ASUS boards. If you notice stutter, move the plug to another header.";
            }
        }
        // Smaller print under it, or null.
        public string More
        {
            get
            {
                if (Pump) return "LoopMedic needs this reading to protect your PC, so it can't be hidden.";
                if (CanMove && BuiltIn.Count > 0) return "Hiding also covers the built-in " + Own + ", which " + (BuiltIn.Count > 1 ? "are" : "is") + " checked the same way.";
                return null;
            }
        }
        public string[] Steps
        {
            get
            {
                return Pump
                    ? new[] { "Shut the PC down first. Unplugging the pump while it's on makes LoopMedic power the PC off.",
                              "Move the plug to another header. AIO_PUMP is best if you have it. The pump must run at full speed there.",
                              "Start the PC and run Install.bat again right away. Until then LoopMedic still watches the old header." }
                    : new[] { "Shut the PC down.",
                              "Move the plug from " + Header + " to another fan header, such as CHA_FAN.",
                              "Start the PC. LoopMedic notices by itself and stops checking the old header." };
            }
        }

        // What to show now: "ask" (at most twice, on two different sign-ins), "remind" (once, at a sign-in after they
        // said they'd move it), or null. seen = what was already shown; a line to remember is added to it.
        public string Next(List<string> seen, DateTime signedIn)
        {
            string key;
            if (Answer == "move")
            {
                if (!Since.HasValue || signedIn <= Since.Value) return null;   // the PC wasn't restarted since: nothing could be moved yet
                key = "remind|" + Board + "|" + Since.Value.ToString("o");
                if (seen.Contains(key)) return null;
                seen.Add(key);
                return "remind";
            }
            string head = "ask|" + Board + "|" + (CanMove ? "header" : "built-in") + "|";
            key = head + signedIn.ToString("o");
            if (seen.Contains(key) || seen.Count(l => l.StartsWith(head)) >= 2) return null;
            seen.Add(key);
            return "ask";
        }
    }

    // ------------------------------------------------------------------ look
    // Themes (tray right-click > Themes) change the background, graphs, fan bars and links: Accent = the "all good"
    // graph colour and the pump bar, Accent2 = the other fan bars. STATUS colours never change with the theme, so the
    // state is readable at a glance: green ARMED / Live, amber warnings, red alarms, blue tests, grey paused.
    static class Theme
    {
        public static readonly string[] Names = { "Carbon", "Stealth", "Atomic", "Dark Side", "Neon Dark", "Neon Light", "Ice" };
        public static string Name = "Carbon";
        public static bool Dark = true;
        public static Color Bg, Card, CardHot, CardAlt, Line, Text, Dim, Accent, Accent2, CpuAccent, Link, WarnText, UpdateBtn;
        public static readonly Color Green = Color.FromArgb(76, 194, 107), Amber = Color.FromArgb(240, 168, 48),
                                     Red = Color.FromArgb(229, 72, 77), Blue = Color.FromArgb(76, 154, 255),
                                     Grey = Color.FromArgb(138, 143, 152), Off = Color.FromArgb(90, 90, 98);

        static Theme() { Apply(Load()); }

        static Color C(int r, int g, int b) { return Color.FromArgb(r, g, b); }

        public static void Apply(string name)
        {
            switch (name)
            {
                case "Stealth":      // Shadow Emerald & Violet: void-black base, emerald Pump/CPU, muted violet GPU/fans
                    Bg = C(9, 11, 12); Card = C(18, 22, 25); CardAlt = C(14, 17, 20); CardHot = C(27, 34, 38); Line = C(33, 41, 46);
                    Text = C(229, 236, 234); Dim = C(118, 133, 136);
                    Accent = C(52, 199, 123); Accent2 = C(155, 126, 222);
                    Link = C(155, 126, 222); Dark = true;
                    break;
                case "Atomic":       // Vault cobalt-navy, hazard yellow-gold Pump/CPU, brushed steel GPU/fans
                    Bg = C(10, 20, 38); Card = C(18, 34, 64); CardAlt = C(14, 27, 51); CardHot = C(26, 48, 88); Line = C(34, 60, 108);
                    Text = C(238, 243, 252); Dim = C(142, 164, 204);
                    Accent = C(245, 197, 49); Accent2 = C(157, 180, 216);
                    Link = C(247, 209, 86); Dark = true;
                    break;
                case "Dark Side":    // Void obsidian, eclipse rose-magenta Pump/CPU, cold imperial steel GPU/fans
                    Bg = C(11, 8, 14); Card = C(22, 16, 26); CardAlt = C(17, 12, 21); CardHot = C(33, 24, 40); Line = C(44, 32, 52);
                    Text = C(243, 237, 245); Dim = C(146, 132, 156);
                    Accent = C(237, 85, 146); Accent2 = C(126, 151, 201);
                    Link = C(244, 122, 172); Dark = true;
                    break;
                case "Neon Dark":    // Cyber midnight cobalt, laser electric-cyan Pump/CPU, hot neon-magenta GPU/fans
                    Bg = C(7, 10, 23); Card = C(14, 20, 41); CardAlt = C(10, 15, 32); CardHot = C(22, 31, 62); Line = C(30, 42, 82);
                    Text = C(238, 243, 255); Dim = C(130, 145, 186);
                    Accent = C(26, 228, 255); Accent2 = C(255, 71, 194);
                    Link = C(94, 236, 255); Dark = true;
                    break;
                case "Neon Light":   // Daylight cool-alabaster, electric cobalt-indigo Pump/CPU, neon berry-pink GPU/fans
                    Bg = C(248, 249, 252); Card = C(236, 239, 248); CardAlt = C(242, 244, 250); CardHot = C(224, 228, 242); Line = C(210, 216, 235);
                    Text = C(22, 26, 46); Dim = C(94, 104, 138);
                    Accent = C(56, 72, 245); Accent2 = C(219, 36, 118);
                    Link = C(45, 60, 220); Dark = false;
                    break;
                case "Ice":          // Frosted ice-white, bright electric blue-teal Pump/CPU, glacier sapphire GPU/fans
                    Bg = C(241, 248, 253); Card = C(224, 239, 249); CardAlt = C(232, 243, 251); CardHot = C(208, 229, 245); Line = C(190, 219, 238);
                    Text = C(12, 34, 52); Dim = C(68, 102, 128);
                    Accent = C(0, 145, 194); Accent2 = C(38, 102, 235);
                    Link = C(0, 126, 174); Dark = false;
                    break;
                default:             // Carbon: matte monochrome carbon, brushed silver telemetry, dark pewter fans
                    name = "Carbon";
                    Bg = C(10, 11, 13); Card = C(20, 22, 26); CardAlt = C(15, 17, 21); CardHot = C(30, 33, 39); Line = C(36, 40, 48);
                    Text = C(234, 237, 242); Dim = C(122, 130, 145);
                    Accent = C(212, 219, 230); Accent2 = C(116, 126, 144);
                    Link = C(176, 185, 200); Dark = true;
                    break;
            }
            CpuAccent = Accent;   // all themes: Pump = CPU = Pump Fan (primary accent)
            Name = name;
            // "Update now" button: the theme's main colour where the other fans are muted, else the second colour.
            UpdateBtn = name == "Carbon" || name == "Atomic" || name == "Dark Side" ? Accent : Accent2;
            // Long warning lines: the same amber, a shade deeper on the light themes so the words stay readable.
            WarnText = Dark ? Amber : Color.FromArgb(174, 102, 0);
        }

        // Text that reads on top of a coloured button: black on light colours, white on dark ones.
        public static Color On(Color bg) { return bg.R * 0.299 + bg.G * 0.587 + bg.B * 0.114 > 150 ? Color.Black : Color.White; }

        // The choice is per user (each Windows account can pick its own).
        static string SettingsFile { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LoopMedic", "theme.txt"); } }
        static string Load() { try { return File.Exists(SettingsFile) ? File.ReadAllText(SettingsFile).Trim() : "Carbon"; } catch { return "Carbon"; } }
        public static void Save() { try { Directory.CreateDirectory(Path.GetDirectoryName(SettingsFile)); File.WriteAllText(SettingsFile, Name); } catch { } }

        public static Color ForState(string s)
        {
            switch (s)
            {
                case "ARMED": return Green;
                case "WATCHING": return Amber;
                case "DEGRADED": return Amber;
                case "TRIPPED": return Red;
                case "TEST": case "STARTING": return Blue;
                case "PAUSED": return Grey;
                default: return Off;
            }
        }
        public static string Label(string s)
        {
            switch (s)
            {
                case "ARMED": return "ARMED";
                case "WATCHING": return "WATCHING";
                case "DEGRADED": return "DEGRADED";
                case "TRIPPED": return "TRIPPED";
                case "TEST": return "TEST";
                case "STARTING": return "STARTING";
                case "PAUSED": return "PAUSED";
                default: return "OFFLINE";
            }
        }
        public static float Scale()
        {
            using (var g = Graphics.FromHwnd(IntPtr.Zero)) return g.DpiX / 96f;
        }

        [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);
        public static void RoundCorners(Form f)
        {
            try { int pref = 2; DwmSetWindowAttribute(f.Handle, 33, ref pref, 4); } catch { }   // Win11 rounded corners
            try { int dark = Dark ? 1 : 0; DwmSetWindowAttribute(f.Handle, 20, ref dark, 4); } catch { }
        }

        public static GraphicsPath Rounded(RectangleF r, float rad)
        {
            var p = new GraphicsPath();
            float d = rad * 2;
            p.AddArc(r.X, r.Y, d, d, 180, 90);
            p.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            p.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            p.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            p.CloseFigure();
            return p;
        }

        public static void Spark(Graphics g, RectangleF r, List<double> v, Color c, double floor)
        {
            if (v.Count < 2) return;
            double min = v.Min(), max = v.Max();
            double pad = Math.Max((max - min) * 0.15, Math.Max(Math.Abs(max) * 0.03, floor));
            min -= pad; max += pad;
            var pts = new PointF[v.Count];
            for (int i = 0; i < v.Count; i++)
            {
                float x = r.X + r.Width * i / (float)(Math.Max(v.Count - 1, 1));
                float y = r.Bottom - (float)((v[i] - min) / (max - min)) * r.Height;
                pts[i] = new PointF(x, y);
            }
            // area fill: 14% alpha gradient under the line
            var area = new PointF[v.Count + 2];
            area[0] = new PointF(pts[0].X, r.Bottom);
            Array.Copy(pts, 0, area, 1, v.Count);
            area[area.Length - 1] = new PointF(pts[pts.Length - 1].X, r.Bottom);
            using (var brush = new SolidBrush(Color.FromArgb(36, c)))
            using (var gp = new GraphicsPath()) { gp.AddPolygon(area); g.FillPath(brush, gp); }
            using (var pen = new Pen(c, 1.6f)) g.DrawLines(pen, pts);
        }
    }

    class Btn { public RectangleF Rect; public string Text; public Action Click; public bool Accent; }

    // ------------------------------------------------------------------ tray
    class TrayContext : ApplicationContext
    {
        readonly string dir, statusPath, controlDir, logPath;
        readonly NotifyIcon ni = new NotifyIcon();
        readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
        readonly Dictionary<string, Icon> icons = new Dictionary<string, Icon>();
        readonly ContextMenuStrip menu = new ContextMenuStrip();
        readonly ToolStripMenuItem miPause, miTest, miThemes, miRelearn, miMail, miFlight, miCheckup, miGpu;
        public readonly List<double> PumpHist = new List<double>(), CpuHist = new List<double>(), GpuHist = new List<double>();
        public readonly GpuReader Gpu = new GpuReader();
        public bool ShowGpu = GpuReader.FakeFile != null || GpuReader.ShowSetting();
        public bool HasFlightLog;
        string flightKey = "";
        DateTime lastGpuRead = DateTime.MinValue;
        public string Dir { get { return dir; } }
        public Status Current = new Status();
        DateTime lastAt = DateTime.MinValue, lastHeartbeat = DateTime.MinValue;
        string iconState = null;
        PanelForm panel;
        TripForm popup;
        string dismissedTrip = null;

        public TrayContext(string dir)
        {
            this.dir = dir;
            statusPath = Path.Combine(dir, "status.json");
            controlDir = Path.Combine(dir, "control");
            logPath = Path.Combine(dir, "loopmedic.log");

            menu.Items.Add("Open panel", null, delegate { ShowPanel(); });
            miPause = new ToolStripMenuItem("Pause 30 min", null, delegate { TogglePause(); });
            miTest = new ToolStripMenuItem("Run test (no shutdown)", null, delegate { RunTest(); });
            menu.Items.Add(miPause);
            menu.Items.Add(miTest);
            menu.Items.Add("Open log", null, delegate { OpenLog(); });
            miFlight = new ToolStripMenuItem("Last power-off log", null, delegate { ShowFlightLog(); });
            menu.Items.Add(miFlight);
            miCheckup = new ToolStripMenuItem("Last checkup", null, delegate { ShowCheckup(); });
            menu.Items.Add(miCheckup);
            menu.Items.Add("Save sensor report", null, delegate { SaveSensorReport(); });
            miThemes = new ToolStripMenuItem("Themes");
            foreach (string n in Theme.Names)
            {
                string name = n;
                miThemes.DropDownItems.Add(new ToolStripMenuItem(name, null, delegate { SetTheme(name); }));
            }
            menu.Items.Add(miThemes);
            miGpu = new ToolStripMenuItem("Show graphics card", null, delegate { ToggleGpu(); });
            menu.Items.Add(miGpu);
            miRelearn = new ToolStripMenuItem("Relearn normal pump speed", null, delegate { Relearn(); });
            menu.Items.Add(miRelearn);
            miMail = new ToolStripMenuItem("Send a test alert", null, delegate {
                if (WriteControl("mail-test.json", "at", DateTime.Now, true)) Balloon("Test alert on its way - check your email (and spam), ntfy or Discord in a minute.");
            });
            menu.Items.Add(miMail);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Exit tray icon (protection keeps running)", null, delegate { ExitApp(); });
            menu.Opening += delegate
            {
                miPause.Text = Current.State == "PAUSED" ? "Resume protection" : "Pause 30 min";
                foreach (ToolStripMenuItem t in miThemes.DropDownItems) t.Checked = t.Text == Theme.Name;
                miRelearn.Text = "Relearn normal " + Current.cooler + " speed";
                miRelearn.Visible = Current.EarlyWarningOn;   // only with the (experimental) early warning on
                miMail.Visible = Current.MailOn;   // only once email alerts are set up (mail.json)
                miFlight.Visible = File.Exists(Path.Combine(dir, "flight-previous.json"));
                miCheckup.Visible = Current.CheckupLines.Count > 0;
                miGpu.Checked = ShowGpu;
            };

            ni.ContextMenuStrip = menu;
            ni.MouseClick += (s, e) => { if (e.Button == MouseButtons.Left) TogglePanel(); };
            ni.BalloonTipClicked += delegate { var a = balloonClick; balloonClick = null; if (a != null) a(); };
            ni.BalloonTipClosed += delegate { balloonClick = null; };
            ni.Visible = true;

            timer.Interval = 1000;
            timer.Tick += delegate { Tick(); };
            timer.Start();
            Tick();
            NotifyIfUpdated();
        }

        void Tick()
        {
            // One failed read (the watchdog swapping the file in at that instant) must not count as "offline":
            // keep the last good status until it is genuinely 20 s old.
            var st = Status.Load(statusPath);
            if (st.ReadOk) lastGood = st;
            else if (lastGood != null && (DateTime.Now - lastGood.At).TotalSeconds <= 20) st = lastGood;
            Current = st;
            if (Current.At != lastAt && Current.State != "OFFLINE")
            {
                lastAt = Current.At;
                if (Current.PumpRpm.HasValue) Push(PumpHist, Current.PumpRpm.Value);
                if (Current.CpuTemp.HasValue) Push(CpuHist, Current.CpuTemp.Value);
            }
            UpdateIcon();
            Notify();

            if ((DateTime.Now - lastHeartbeat).TotalSeconds >= 5)
            {
                lastHeartbeat = DateTime.Now;
                WriteControl("tray.json", "at", DateTime.Now, false, null, Updater.TrayVersion);
            }

            // A trip or test is running whenever status.json describes one (a test can show as WATCHING or PAUSED).
            bool tripping = Current.State != "OFFLINE" && Current.TripKind != null && Current.TripDeadline.HasValue;
            CheckVersion(tripping);
            string tripKey = tripping ? (Current.TripId ?? Current.TripDeadline.Value.ToString("o")) : null;
            // A different trip than the open pop-up was made for (say a real trip right after a test): close it,
            // so its buttons can never act on the new trip. The next tick opens the right pop-up.
            if (popup != null && tripping && popup.TripId != Current.TripId) popup.Close();
            if (tripping && popup == null && tripKey != dismissedTrip)
            {
                popup = new TripForm(this, Current);
                popup.FormClosed += delegate { dismissedTrip = tripKey; popup = null; };
                popup.Show();
                popup.Activate();
            }
            if (!tripping && popup != null) popup.Close();
            if (panel != null && panel.Visible && ShowGpu && (DateTime.Now - lastGpuRead).TotalSeconds >= 2)
            {
                lastGpuRead = DateTime.Now;
                var gr = Gpu.Last;
                if (gr != null && gr.Core.HasValue) Push(GpuHist, gr.Core.Value);
                Gpu.ReadSoon(dir);
            }
            string fk = (Current.ShutdownAt ?? "") + "|" + (Current.LastPowerOffAt.HasValue ? Current.LastPowerOffAt.Value.ToString("o") : "");
            if (fk != flightKey) { flightKey = fk; HasFlightLog = FlightLog.Load(dir) != null; }
            if (panel != null && panel.Visible) panel.Invalidate();
        }

        static void Push(List<double> l, double v) { l.Add(v); if (l.Count > 300) l.RemoveAt(0); }

        void ToggleGpu()
        {
            ShowGpu = !ShowGpu;
            GpuReader.SaveSetting(ShowGpu);
            GpuHist.Clear();
            if (panel != null) panel.Invalidate();
        }
        public void ShowFlightLog()
        {
            var f = FlightLog.Load(dir);
            if (f == null) { MessageBox.Show("The last power-off log can't be read (it's missing, damaged, or from a different LoopMedic version).", "LoopMedic", MessageBoxButtons.OK, MessageBoxIcon.Information); return; }
            var form = new FlightLogForm(f, OpenLog);
            form.Show(); form.Activate();
        }
        // Every sensor reading as a text file on the desktop. The watchdog makes it (the tray can't read the sensors).
        System.Windows.Forms.Timer reportTimer;
        public void SaveSensorReport()
        {
            if (reportTimer != null) return;   // one is on its way
            if (Current.State == "OFFLINE") { Balloon("LoopMedic isn't running, so there are no readings to save."); return; }
            DateTime asked = DateTime.Now;
            if (!WriteControl("sensor-report.json", "at", asked, true)) return;
            reportTimer = new System.Windows.Forms.Timer { Interval = 500 };
            reportTimer.Tick += delegate
            {
                string text = ReportFor(Path.Combine(dir, "sensor-report.json"), asked);
                if (text == null && (DateTime.Now - asked).TotalSeconds < 20) return;
                reportTimer.Stop(); reportTimer.Dispose(); reportTimer = null;
                if (text == null) { Balloon("LoopMedic didn't answer, so no report was saved. Try again in a minute."); return; }
                string file = null;
                try
                {
                    file = Path.Combine(ReportFolder ?? Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                                        "LoopMedic sensor report " + asked.ToString("yyyy-MM-dd HH.mm.ss", CultureInfo.InvariantCulture) + ".txt");
                    File.WriteAllText(file, text, new System.Text.UTF8Encoding(true));
                }
                catch (Exception e) { Balloon("Couldn't save the sensor report: " + e.Message); return; }
                Notice("Sensor report saved", "It's on your desktop: " + Path.GetFileName(file) + ". Click to open it.", false, ToolTipIcon.Info,
                       delegate { try { Process.Start("notepad.exe", "\"" + file + "\""); } catch { } });
            };
            reportTimer.Start();
        }
        public static string ReportFolder;   // tests: somewhere else than the desktop
        // The watchdog's answer to the request made at that moment, or null if it isn't there yet.
        static string ReportFor(string path, DateTime asked)
        {
            try
            {
                if (!File.Exists(path)) return null;
                string json;
                using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (var sr = new StreamReader(fs)) json = sr.ReadToEnd();
                var d = new JavaScriptSerializer().DeserializeObject(json) as Dictionary<string, object>;
                DateTime at;
                if (d == null || !DateTime.TryParse(Convert.ToString(d["at"]), CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out at)) return null;
                return Math.Abs((at.ToUniversalTime() - asked.ToUniversalTime()).TotalMilliseconds) < 5 ? Convert.ToString(d["text"]) : null;
            }
            catch { return null; }
        }
        public void ShowCheckup()
        {
            if (Current.CheckupLines.Count == 0) return;
            var form = new CheckupForm(Current);
            form.Show(); form.Activate();
        }

        // Shown once per thing, remembered per user (and per tray, if the file can't be written).
        readonly HashSet<string> shownOnce = new HashSet<string>();
        bool FirstTime(string file, string key)
        {
            if (shownOnce.Contains(file + key)) return false;
            shownOnce.Add(file + key);
            string seenFile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LoopMedic", file);
            try
            {
                var seen = File.Exists(seenFile) ? File.ReadAllLines(seenFile).Select(l => l.Trim()).Where(l => l.Length > 0).ToList() : new List<string>();
                if (seen.Contains(key)) return false;
                seen.Add(key);
                Directory.CreateDirectory(Path.GetDirectoryName(seenFile));
                File.WriteAllLines(seenFile, seen.Skip(Math.Max(0, seen.Count - 20)).ToArray());
            }
            catch { }
            return true;
        }
        // an unexpected power-off: one notification (the panel keeps the note for a day, View log keeps the details)
        void NotifyShutdown()
        {
            if (Current.ShutdownKind != "unexpected" || Current.ShutdownAt == null || !FirstTime("seen-shutdown.txt", Current.ShutdownAt)) return;
            powerOffNoticeAt = DateTime.Now;
            string t = ((Current.ShutdownHardware ?? "") + " " + (Current.ShutdownText ?? "")).Trim();
            if (t.Length > 220) t = t.Substring(0, 217) + "...";
            Notice("This PC powered off unexpectedly", t + " Details: LoopMedic panel > View log.", false, ToolTipIcon.Warning);
        }
        // monthly checkup: a notification ONLY when it needs a look (an all-good month just sits in the panel)
        void NotifyCheckup()
        {
            if (Current.CheckupGood || !Current.CheckupAt.HasValue || Current.CheckupLines.Count == 0 || (DateTime.Now - Current.CheckupAt.Value).TotalDays > 7) return;
            if (!FirstTime("seen-checkup.txt", Current.CheckupAt.Value.ToString("o"))) return;
            powerOffNoticeAt = DateTime.Now;
            var bad = Current.CheckupLines.Where(l => !l.EndsWith(": none.") && !l.StartsWith("Protected the whole") && !l.StartsWith("Self-test: passed")
                                                       && !l.StartsWith("Hottest") && !l.Contains("never below")).ToList();
            string t = string.Join(" ", bad.Count > 0 ? bad : Current.CheckupLines);
            if (t.Length > 220) t = t.Substring(0, 217) + "...";
            Notice("LoopMedic " + (Current.CheckupTitle ?? "checkup").ToLowerInvariant() + ": needs a look", t, false, ToolTipIcon.Warning);
        }

        // Windows notifications when protection gets weaker or comes back.
        string lastProblem = null;          // what we last warned about ("" = all good)
        string pendingProblem = null;       // what we see right now, waiting to prove it isn't a blip
        DateTime pendingSince;
        Status lastGood;                    // last status that read cleanly
        readonly DateTime trayStarted = DateTime.Now;
        // "Why did my PC turn off?" - once per power-off, within a day of it, remembered per user.
        DateTime powerOffNoticeAt = DateTime.MinValue;
        readonly HashSet<string> shownPowerOffs = new HashSet<string>();
        void NotifyLastPowerOff()
        {
            if (!Current.LastPowerOffAt.HasValue || (DateTime.Now - Current.LastPowerOffAt.Value).TotalHours > 24) return;
            string key = Current.LastPowerOffAt.Value.ToString("o");
            if (shownPowerOffs.Contains(key)) return;       // this tray already showed it (even if the file below can't be written)
            shownPowerOffs.Add(key);
            // Remember every power-off already shown, not just the last one: two trays (e.g. a test tray) sharing
            // this file must not keep "un-seeing" each other's and re-showing the notice every second.
            string seenFile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LoopMedic", "seen-poweroff.txt");
            try
            {
                var seen = File.Exists(seenFile) ? File.ReadAllLines(seenFile).Select(l => l.Trim()).Where(l => l.Length > 0).ToList() : new List<string>();
                if (seen.Contains(key)) return;
                seen.Add(key);
                Directory.CreateDirectory(Path.GetDirectoryName(seenFile));
                File.WriteAllLines(seenFile, seen.Skip(Math.Max(0, seen.Count - 20)).ToArray());
            }
            catch { }
            powerOffNoticeAt = DateTime.Now;
            Notice("LoopMedic powered off this PC",
                Current.LastPowerOffAt.Value.ToString("t") + ": " + (Current.LastPowerOffReason ?? "") + ". Check your cooler before heavy use. Details: Event Viewer > Application > LoopMedic.",
                true, ToolTipIcon.Warning);
        }

        // Early warning (the pump has been slowing down for days): one Windows notification per warning, remembered per
        // user. It stays in the notification center; the panel never shows it.
        readonly HashSet<string> shownHealth = new HashSet<string>();
        void NotifyHealth()
        {
            if (string.IsNullOrEmpty(Current.HealthId) || string.IsNullOrEmpty(Current.HealthText) || shownHealth.Contains(Current.HealthId)) return;
            shownHealth.Add(Current.HealthId);
            string seenFile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LoopMedic", "seen-health.txt");
            try
            {
                var seen = File.Exists(seenFile) ? File.ReadAllLines(seenFile).Select(l => l.Trim()).Where(l => l.Length > 0).ToList() : new List<string>();
                if (seen.Contains(Current.HealthId)) return;
                seen.Add(Current.HealthId);
                Directory.CreateDirectory(Path.GetDirectoryName(seenFile));
                File.WriteAllLines(seenFile, seen.Skip(Math.Max(0, seen.Count - 20)).ToArray());
            }
            catch { }
            Notice("LoopMedic early warning: " + Current.cooler + " slowing down", Current.HealthText, false, ToolTipIcon.Warning);
        }

        // ASUS boards with a fan on the second sensor chip: a notification, and a small window when it's clicked.
        List<string> boardSeen;
        BoardFansForm boardForm;
        void NotifyBoardFans()
        {
            var ask = Current.BoardFans;
            if (ask == null || Current.State == "OFFLINE" || Current.TripKind != null) return;
            string f = Path.Combine(dir == AppDomain.CurrentDomain.BaseDirectory ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LoopMedic") : dir, "seen-board-fans.txt");
            if (boardSeen == null)
            {
                boardSeen = new List<string>();
                try { if (File.Exists(f)) boardSeen = File.ReadAllLines(f).Where(l => l.Length > 0).ToList(); } catch { }
            }
            string what = ask.Next(boardSeen, SignIn.Time);
            if (what == null) return;
            try { Directory.CreateDirectory(Path.GetDirectoryName(f)); File.WriteAllLines(f, boardSeen.Skip(Math.Max(0, boardSeen.Count - 20)).ToArray()); } catch { }
            powerOffNoticeAt = DateTime.Now;
            Notice(ask.Title, ask.Text + " Click to choose.", false, ToolTipIcon.Warning, ShowBoardFans);
        }
        public void ShowBoardFans()
        {
            if (boardForm != null && !boardForm.IsDisposed) { boardForm.Activate(); return; }
            if (Current.BoardFans == null) return;   // answered or moved meanwhile
            boardForm = new BoardFansForm(this, Current.BoardFans);
            boardForm.Show(); boardForm.Activate();
        }
        public bool AnswerBoardFans(string answer)
        {
            try
            {
                if (!Directory.Exists(controlDir)) Directory.CreateDirectory(controlDir);
                File.WriteAllText(Path.Combine(controlDir, "board-fans.json"), "{\"answer\":\"" + answer + "\",\"at\":\"" + DateTime.Now.ToString("o", CultureInfo.InvariantCulture) + "\"}");
                return true;
            }
            catch { Balloon("Couldn't reach LoopMedic's control folder. Reinstall LoopMedic."); return false; }
        }

        public void Relearn()
        {
            string w = Current.cooler;
            if (MessageBox.Show("Forget what LoopMedic has learned about your " + w + "'s normal speed and learn it again?\n\n" +
                                "Use this after you change the " + w + " speed on purpose. Learning takes about 5 days, and early warnings " +
                                "pause until then. Protection (power-off when the " + w + " stops or the CPU overheats) is not affected.",
                                "LoopMedic", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
            if (WriteControl("health-reset.json", "at", DateTime.Now, true)) Balloon("LoopMedic is learning your " + w + "'s normal speed again (about 5 days).");
        }

        void Notify()
        {
            NotifyLastPowerOff();
            if ((DateTime.Now - powerOffNoticeAt).TotalSeconds >= 15) NotifyShutdown();
            if ((DateTime.Now - powerOffNoticeAt).TotalSeconds >= 15) NotifyCheckup();
            if ((DateTime.Now - powerOffNoticeAt).TotalSeconds >= 15) NotifyHealth();
            if ((DateTime.Now - powerOffNoticeAt).TotalSeconds >= 15) NotifyBoardFans();
            if ((DateTime.Now - powerOffNoticeAt).TotalSeconds < 15) return;   // let that one be read first
            string s = Current.State;
            string problem;
            if (s == "OFFLINE") problem = "LoopMedic isn't sending data - your PC may NOT be protected. Check the LoopMedic task or reinstall.";
            else if (Current.Degraded.Count > 0) problem = string.Join("\n", Current.Degraded.ToArray());
            else problem = "";
            if (s == "OFFLINE" && (DateTime.Now - trayStarted).TotalSeconds < 45) return;   // give it a moment after logon
            // only notify once a change has held for 5 s, so a one-poll hiccup doesn't pop "off" then "back on"
            if (problem != pendingProblem) { pendingProblem = problem; pendingSince = DateTime.Now; }
            if ((DateTime.Now - pendingSince).TotalSeconds < 5) return;
            if (lastProblem == null) { lastProblem = problem; if (problem != "") Warn(problem); return; }
            if (problem == lastProblem) return;
            if (problem != "") Warn(problem);
            else Notice("LoopMedic", "Protection is back to normal.", false, ToolTipIcon.Info);
            lastProblem = problem;
        }
        void Warn(string text)
        {
            if (text.Length > 250) text = text.Substring(0, 247) + "...";
            Notice("LoopMedic - protection reduced", text, false, ToolTipIcon.Warning);
        }

        void SetTheme(string name)
        {
            Theme.Apply(name);
            Theme.Save();
            foreach (var ic in icons.Values) ic.Dispose();
            icons.Clear();
            iconState = null;
            UpdateIcon();
            if (panel != null) { panel.BackColor = Theme.Bg; Theme.RoundCorners(panel); panel.Invalidate(); }
        }

        void UpdateIcon()
        {
            string s = Current.State;
            string tip;
            if (s == "OFFLINE") tip = "LoopMedic: no data - is it running?";
            else
            {
                tip = "LoopMedic " + Theme.Label(s);
                if (Current.PumpRpm.HasValue) tip += " · " + Current.Cooler + " " + Current.PumpRpm.Value.ToString("N0") + " rpm";
                if (Current.CpuTemp.HasValue) tip += " · CPU " + Current.CpuTemp.Value.ToString("0") + "°C";
            }
            if (tip.Length > 63) tip = tip.Substring(0, 63);
            ni.Text = tip;
            if (s == iconState) return;
            iconState = s;
            Icon ic;
            if (!icons.TryGetValue(s, out ic)) { ic = MakeIcon(s); icons[s] = ic; }
            ni.Icon = ic;
        }

        [DllImport("user32.dll")] static extern bool DestroyIcon(IntPtr h);

        public static Icon MakeIcon(string state)
        {
            using (var bmp = Shield(Math.Max(SystemInformation.SmallIconSize.Width, 16), state))
            {
                IntPtr h = bmp.GetHicon();
                var ic = (Icon)Icon.FromHandle(h).Clone();
                DestroyIcon(h);
                return ic;
            }
        }

        public static Bitmap Shield(int sz, string state)
        {
            var bmp = new Bitmap(sz, sz);
            using (var g = Graphics.FromImage(bmp))
            {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
                float w = sz, m = sz * 0.06f;
                var p = new GraphicsPath();
                p.AddLine(w / 2, m, w - m * 1.5f, w * 0.2f);
                p.AddLine(w - m * 1.5f, w * 0.2f, w - m * 1.5f, w * 0.5f);
                p.AddBezier(w - m * 1.5f, w * 0.5f, w - m * 2, w * 0.78f, w * 0.68f, w * 0.9f, w / 2, w - m);
                p.AddBezier(w / 2, w - m, w * 0.32f, w * 0.9f, m * 2, w * 0.78f, m * 1.5f, w * 0.5f);
                p.AddLine(m * 1.5f, w * 0.5f, m * 1.5f, w * 0.2f);
                p.CloseFigure();
                using (var b = new SolidBrush(Theme.ForState(state))) g.FillPath(b, p);
                using (var pen = new Pen(Color.FromArgb(160, 0, 0, 0), Math.Max(1f, sz / 16f))) g.DrawPath(pen, p);
                string glyph = state == "TRIPPED" || state == "WATCHING" ? "!" : state == "PAUSED" ? "II" : state == "OFFLINE" || state == "DEGRADED" ? "?" : state == "TEST" ? "T" : "";
                if (glyph == "")
                {
                    using (var pen = new Pen(Color.White, sz / 8f) { StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round })
                        g.DrawLines(pen, new[] { new PointF(w * 0.32f, w * 0.5f), new PointF(w * 0.46f, w * 0.64f), new PointF(w * 0.7f, w * 0.36f) });
                }
                else
                {
                    using (var f = new Font("Segoe UI", sz * 0.42f, FontStyle.Bold, GraphicsUnit.Pixel))
                    using (var sf = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
                        g.DrawString(glyph, f, Brushes.White, new RectangleF(0, -sz * 0.02f, w, w), sf);
                }
            }
            return bmp;
        }

        // A notification: a Windows toast (stays in the notification center; important ones stay on screen until
        // dismissed), or the old tray balloon if toasts aren't available.
        // onClick: what a click on it does (on this thread), if anything.
        Action balloonClick;
        void Notice(string title, string text, bool important, ToolTipIcon icon, Action onClick = null)
        {
            if (onClick != null && !ui.IsHandleCreated) ui.CreateControl();   // here, on the tray's own thread: the click arrives on another one
            if (Toast.Show(title, text, important, onClick == null ? (Action)null : delegate { RunOnUi(onClick); })) return;
            balloonClick = onClick;
            ni.ShowBalloonTip(important ? 15000 : 10000, title, text, icon);
        }

        // ---- actions
        // tripId: cancel / power-off-now name the trip they're for (from status.json); the watchdog ignores any other.
        public bool WriteControl(string file, string field, DateTime value, bool showError, string tripId = null, string version = null)
        {
            try
            {
                if (!Directory.Exists(controlDir)) { try { Directory.CreateDirectory(controlDir); } catch { } }   // the watchdog also recreates it
                string extra = tripId != null ? ",\"tripId\":\"" + tripId.Replace("\\", "").Replace("\"", "") + "\"" : "";
                if (version != null) extra += ",\"version\":\"" + version + "\"";
                File.WriteAllText(Path.Combine(controlDir, file), "{\"" + field + "\":\"" + value.ToString("o", CultureInfo.InvariantCulture) + "\"" + extra + "}");
                return true;
            }
            catch
            {
                if (showError) ni.ShowBalloonTip(4000, "LoopMedic", "Couldn't reach LoopMedic's control folder. Reinstall LoopMedic.", ToolTipIcon.Warning);
                return false;
            }
        }
        public void MuteFan(string id)
        {
            if (string.IsNullOrEmpty(id)) return;
            try
            {
                if (!Directory.Exists(controlDir)) Directory.CreateDirectory(controlDir);
                string esc = id.Replace("\\", "\\\\").Replace("\"", "\\\"");
                File.WriteAllText(Path.Combine(controlDir, "fan-mute.json"), "{\"id\":\"" + esc + "\",\"at\":\"" + DateTime.Now.ToString("o", CultureInfo.InvariantCulture) + "\"}");
            }
            catch { }
        }
        public void TogglePause()
        {
            if (Current.State == "PAUSED") { WriteControl("pause.json", "until", DateTime.Now.AddMinutes(-1), true); Balloon("Protection resumed."); }
            else if (WriteControl("pause.json", "until", DateTime.Now.AddMinutes(30), true)) Balloon("Protection paused for 30 minutes. It resumes on its own.");
        }
        public void RunTest()
        {
            double wait = Current.TestAvailableIn ?? 0;
            if (Current.State == "TRIPPED") { Balloon("A real power-off countdown is running - no test now."); return; }
            if (wait > 0) { Balloon("Test available in " + Math.Max(1, (int)Math.Ceiling(wait / 60)) + " min (one test every 5 minutes)."); return; }
            if (WriteControl("test.json", "requested", DateTime.Now, true)) Balloon("Test requested - the trip pop-up should appear within a few seconds. Nothing will shut down.");
        }
        public void OpenLog() { try { Process.Start("notepad.exe", "\"" + logPath + "\""); } catch { } }
        public void Balloon(string text) { ni.ShowBalloonTip(4000, "LoopMedic", text, ToolTipIcon.Info); }

        // ---- updates (only when the user clicks the version in the panel; nothing checks in the background)
        readonly Control ui = new Control();   // hands results from the download thread back to the UI thread
        UpdateForm updateForm;
        public void CheckForUpdates()
        {
            if (Updater.Busy) return;
            if (updateForm != null && !updateForm.IsDisposed) { updateForm.Activate(); return; }
            if (!ui.IsHandleCreated) ui.CreateControl();
            string current = Current.Version.Length > 0 ? Current.Version : Updater.TrayVersion;
            if (panel != null) panel.Invalidate();
            Updater.Check(current, delegate (Updater.Release rel, string error)
            {
                ui.BeginInvoke((Action)delegate
                {
                    if (panel != null) panel.Invalidate();
                    if (error != null) Notice("LoopMedic - couldn't check for updates", error, false, ToolTipIcon.Warning);
                    else if (rel == null) Notice("LoopMedic is up to date", "You're on the latest version (" + current + ").", false, ToolTipIcon.Info);
                    else { updateForm = new UpdateForm(this, current, rel); updateForm.Show(); updateForm.Activate(); }
                });
            });
        }
        public void RunOnUi(Action a) { if (!ui.IsHandleCreated) ui.CreateControl(); ui.BeginInvoke(a); }

        // After an update the new tray says so once.
        void NotifyIfUpdated()
        {
            if (dir != AppDomain.CurrentDomain.BaseDirectory) return;   // a test tray (--dir) isn't an update
            try
            {
                string f = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LoopMedic", "last-version.txt");
                string before = File.Exists(f) ? File.ReadAllText(f).Trim() : "";
                if (before == Updater.TrayVersion) return;
                Directory.CreateDirectory(Path.GetDirectoryName(f));
                File.WriteAllText(f, Updater.TrayVersion);
                if (before.Length > 0) Notice("LoopMedic updated", "Now running version " + Updater.TrayVersion + " (was " + before + "). Your settings were kept.", false, ToolTipIcon.Info);
            }
            catch { }
        }

        public void CancelShutdown(bool isTest, string tripId)
        {
            if (!isTest) RunHidden("shutdown.exe", "/a");
            WriteControl("cancel.json", "at", DateTime.Now, true, tripId ?? "");
            Balloon(isTest ? "Test finished. In a real trip the PC would have shut down." : "Shutdown cancelled. Check your cooling! LoopMedic re-arms in 2 minutes.");
        }
        // Ask the watchdog's power-off helper to cut power now (forced, skips Windows Update).
        // If nothing happens within 5 s, fall back to a plain forced shutdown.
        public void ShutdownNow(string tripId)
        {
            WriteControl("poweroff.json", "at", DateTime.Now, false, tripId ?? "");
            var fallback = new System.Windows.Forms.Timer { Interval = 5000 };
            fallback.Tick += delegate { fallback.Stop(); RunHidden("shutdown.exe", "/s /f /t 0"); };
            fallback.Start();
        }
        static void RunHidden(string exe, string args)
        {
            try { Process.Start(new ProcessStartInfo(exe, args) { CreateNoWindow = true, UseShellExecute = false }); } catch { }
        }

        DateTime panelHiddenAt = DateTime.MinValue;
        void TogglePanel()
        {
            if (panel != null && panel.Visible) { panel.Hide(); return; }
            if ((DateTime.Now - panelHiddenAt).TotalMilliseconds < 300) return;   // click on icon closed it
            ShowPanel();
        }
        void ShowPanel()
        {
            if (panel == null)
            {
                panel = new PanelForm(this);
                panel.Deactivate += delegate { panel.Hide(); panelHiddenAt = DateTime.Now; };
            }
            panel.PlaceNearTray();
            panel.Show();
            panel.Activate();
        }
        public void ShowSoon(string what)
        {
            var once = new System.Windows.Forms.Timer { Interval = 6000 };
            once.Tick += delegate { once.Stop(); once.Dispose(); if (what == "log") ShowFlightLog(); else if (what == "checkup") ShowCheckup(); else if (what == "board-fans") ShowBoardFans(); else if (what == "report") SaveSensorReport(); };
            once.Start();
        }
        public void OpenPanelSoon()
        {
            var once = new System.Windows.Forms.Timer { Interval = 2500 };
            once.Tick += delegate { once.Stop(); once.Dispose(); ShowPanel(); };
            once.Start();
        }
        // status.json names the watchdog's version. If this tray is another version (an update replaced the files but
        // this copy kept running), restart from the file on disk when that one matches - never during a countdown -
        // otherwise say so once. Protection never depends on the tray.
        bool versionNoted;
        void CheckVersion(bool tripping)
        {
            if (tripping || versionNoted || Current.State == "OFFLINE" || Current.Version.Length == 0 || Current.Version == Updater.TrayVersion) return;
            versionNoted = true;
            string onDisk = null;
            try { var v = AssemblyName.GetAssemblyName(Application.ExecutablePath).Version; onDisk = v.Major + "." + v.Minor + "." + v.Build; } catch { }
            if (onDisk == Current.Version)
            {
                try
                {
                    var args = Environment.GetCommandLineArgs().Skip(1).Where(a => a != "--restarted").Select(a => "\"" + a.Replace("\"", "") + "\"");
                    System.Diagnostics.Process.Start(Application.ExecutablePath, string.Join(" ", args.Concat(new[] { "--restarted" })));
                    ExitApp();
                    return;
                }
                catch { }
            }
            ni.ShowBalloonTip(10000, "LoopMedic", "This tray app is version " + Updater.TrayVersion + ", LoopMedic is " + Current.Version +
                ". Protection isn't affected. Sign out and back in (or run the installer again) to update the tray app.", ToolTipIcon.Warning);
        }
        void ExitApp()
        {
            ni.Visible = false;
            timer.Stop();
            Application.Exit();
        }
    }

    // ------------------------------------------------------------------ panel
    class PanelForm : Form
    {
        readonly TrayContext app;
        readonly float S;
        readonly List<Btn> buttons = new List<Btn>();
        Btn hover;
        int measured;   // height the last paint actually needed

        public PanelForm(TrayContext app)
        {
            this.app = app;
            S = Theme.Scale();
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = false;
            TopMost = true;
            BackColor = Theme.Bg;
            DoubleBuffered = true;
            Width = (int)(340 * S);
            Height = (int)(300 * S);
            KeyPreview = true;
            KeyDown += (s, e) => { if (e.KeyCode == Keys.Escape) Hide(); };
            MouseMove += (s, e) => { var h = buttons.FirstOrDefault(b => b.Rect.Contains(e.Location)); if (h != hover) { hover = h; Cursor = h != null ? Cursors.Hand : Cursors.Default; Invalidate(); } };
            MouseLeave += delegate { hover = null; Invalidate(); };
            MouseClick += (s, e) => { var b = buttons.FirstOrDefault(x => x.Rect.Contains(e.Location)); if (b != null) b.Click(); };
        }
        protected override void OnHandleCreated(EventArgs e) { base.OnHandleCreated(e); Theme.RoundCorners(this); }
        protected override CreateParams CreateParams { get { var cp = base.CreateParams; cp.ExStyle |= 0x80; return cp; } }   // tool window: no Alt+Tab

        int ContentHeight()
        {
            var st = app.Current;
            int fans = st.Fans.Count(f => f.Rpm.HasValue && f.Rpm.Value > 0);
            bool empties = st.Fans.Any(f => !f.Rpm.HasValue || f.Rpm.Value <= 0);
            if (measured > 0) return measured;
            return (int)((340 + fans * 22 + (empties ? 18 : 0) + (st.Fans.Count == 0 ? 18 : 0)) * S);
        }

        public void PlaceNearTray()
        {
            Height = ContentHeight();
            var scr = Screen.FromPoint(Cursor.Position);
            var wa = scr.WorkingArea;
            int m = (int)(12 * S);
            int x = Math.Min(Math.Max(Cursor.Position.X - Width / 2, wa.Left + m), wa.Right - Width - m);
            int y = wa.Bottom < scr.Bounds.Bottom ? wa.Bottom - Height - m : wa.Top + m;
            Location = new Point(x, y);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            var g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;
            var st = app.Current;
            buttons.Clear();
            float W = Width, pad = 16 * S, y = 14 * S;

            using (var fBig = new Font("Segoe UI Semibold", 22f * S, GraphicsUnit.Pixel))
            using (var fMid = new Font("Segoe UI", 13f * S, GraphicsUnit.Pixel))
            using (var fSmall = new Font("Segoe UI", 11.5f * S, GraphicsUnit.Pixel))
            using (var fTiny = new Font("Segoe UI Semibold", 10f * S, GraphicsUnit.Pixel))
            using (var bText = new SolidBrush(Theme.Text))
            using (var bDim = new SolidBrush(Theme.Dim))
            {
                using (var fHead = new Font("Segoe UI Semibold", 16f * S, GraphicsUnit.Pixel))
                {
                    g.DrawString("LoopMedic", fHead, bText, pad, y);
                    // The version doubles as "check for updates": soft blue + hand cursor on hover, click to check.
                    string ver = st.Version.Length > 0 ? st.Version : Updater.TrayVersion;
                    var hs = g.MeasureString("LoopMedic", fHead);
                    string vtext = Updater.Busy ? "v" + ver + "  checking..." : "v" + ver;
                    var vs = g.MeasureString(vtext, fTiny);
                    var vr = new RectangleF(pad + hs.Width, y + hs.Height - vs.Height - 3 * S, vs.Width, vs.Height);
                    var link = new Btn { Rect = RectangleF.Inflate(vr, 2 * S, 3 * S), Text = "#version", Click = delegate { app.CheckForUpdates(); } };
                    buttons.Add(link);
                    using (var vb = new SolidBrush(hover != null && hover.Text == "#version" ? Theme.Link : Theme.Dim))
                        g.DrawString(vtext, fTiny, vb, vr.X, vr.Y);
                }

                // state pill
                Color sc = Theme.ForState(st.State);
                string label = Theme.Label(st.State) + (st.DryRun ? " (DRY RUN)" : "");
                var ls = g.MeasureString(label, fTiny);
                var pill = new RectangleF(W - pad - ls.Width - 26 * S, y + 2 * S, ls.Width + 26 * S, 22 * S);
                using (var pb = new SolidBrush(Color.FromArgb(40, sc))) using (var path = Theme.Rounded(pill, 11 * S)) g.FillPath(pb, path);
                using (var db = new SolidBrush(sc)) g.FillEllipse(db, pill.X + 9 * S, pill.Y + 7.5f * S, 7 * S, 7 * S);
                using (var tb = new SolidBrush(sc)) g.DrawString(label, fTiny, tb, pill.X + 19 * S, pill.Y + (pill.Height - ls.Height) / 2);
                y += 38 * S;

                // what's weakening the protection, if anything
                if (st.Degraded.Count > 0)
                {
                    using (var ab = new SolidBrush(Theme.WarnText))
                    {
                        foreach (var line in st.Degraded)
                        {
                            var box = new RectangleF(pad, y, W - pad * 2, 200 * S);
                            var sz = g.MeasureString("⚠ " + line, fSmall, (int)box.Width);
                            g.DrawString("⚠ " + line, fSmall, ab, box);
                            y += sz.Height + 2 * S;
                        }
                    }
                    y += 6 * S;
                }
                // quiet notes (no pop-up): shown here only
                if (st.Notes.Count > 0)
                {
                    using (var nb = new SolidBrush(Theme.Dim))
                    {
                        foreach (var line in st.Notes)
                        {
                            var box = new RectangleF(pad, y, W - pad * 2, 200 * S);
                            var sz = g.MeasureString("i  " + line, fSmall, (int)box.Width);
                            g.DrawString("i  " + line, fSmall, nb, box);
                            y += sz.Height + 2 * S;
                        }
                    }
                    y += 6 * S;
                }

                // big rows
                DrawMetric(g, ref y, pad, W, st.Cooler, st.PumpRpm.HasValue ? st.PumpRpm.Value.ToString("N0") : "—", "rpm",
                    // Pump graph gets headroom of 10% of the speed above and below, so the sensor's normal
                    // one-reading wiggles (a few %) look like small ticks instead of filling the graph.
                    PumpColor(st), app.PumpHist, Math.Max(50, (st.PumpRpm ?? 0) * 0.10), fBig, fMid, fSmall, bDim);
                DrawMetric(g, ref y, pad, W, "CPU", st.CpuTemp.HasValue ? st.CpuTemp.Value.ToString("0.0") : "—", "°C",
                    CpuColor(st), app.CpuHist, 1, fBig, fMid, fSmall, bDim);
                var gpu = app.ShowGpu ? app.Gpu.Last : null;
                if (gpu != null) DrawGpu(g, ref y, pad, W, gpu, fSmall, bDim);

                // limits + today (aligned label column, highlighted values)
                using (var lp = new Pen(Theme.Line)) g.DrawLine(lp, pad, y, W - pad, y);
                y += 8 * S;
                float lw = 45 * S;
                if (st.PumpStoppedRpm.HasValue)
                {
                    DrawSpec(g, pad, y, lw, W - pad, fSmall, bDim, bText, "Trips:", st.Cooler + " ", "≤ " + st.PumpStoppedRpm.Value.ToString("N0") + " rpm",
                        "  ·  CPU ", st.CpuMaxTemp.HasValue && st.CpuMaxTemp.Value > 0 ? "≥ " + st.CpuMaxTemp.Value.ToString("0") + " °C" : "trip off");
                    y += 18 * S;
                    string headVal = st.CpuTemp.HasValue && st.CpuMaxTemp.HasValue && st.CpuMaxTemp.Value > 0
                        ? Math.Max(0, st.CpuMaxTemp.Value - st.CpuTemp.Value).ToString("0") + "° headroom" : null;
                    DrawSpec(g, pad, y, lw, W - pad, fSmall, bDim, bText, "Warns:", st.Cooler + " ", "< " + (st.PumpMinRpm ?? 0).ToString("N0") + " rpm",
                        headVal != null ? "  ·  CPU " : "", headVal ?? "");
                    y += 18 * S;
                }
                else
                {
                    DrawSpec(g, pad, y, lw, W - pad, fSmall, bDim, bText, "Trips:", st.Cooler + " ", "< " + (st.PumpMinRpm ?? 0).ToString("N0") + " rpm",
                        "  ·  CPU ", st.CpuMaxTemp.HasValue && st.CpuMaxTemp.Value > 0 ? "≥ " + st.CpuMaxTemp.Value.ToString("0") + " °C" : "trip off");
                    y += 18 * S;
                    if (st.CpuTemp.HasValue && st.CpuMaxTemp.HasValue && st.CpuMaxTemp.Value > 0)
                    {
                        DrawSpec(g, pad, y, lw, W - pad, fSmall, bDim, bText, "Warns:", "CPU ", Math.Max(0, st.CpuMaxTemp.Value - st.CpuTemp.Value).ToString("0") + "° headroom", "", "");
                        y += 18 * S;
                    }
                }
                DrawSpec(g, pad, y, lw, W - pad, fSmall, bDim, bText, "Today:", st.Cooler + " ",
                    st.DayMinPump.HasValue ? "min " + st.DayMinPump.Value.ToString("N0") + " rpm" : "—",
                    "  ·  CPU ", st.DayMaxTemp.HasValue ? "peak " + st.DayMaxTemp.Value.ToString("0") + " °C" : "—");
                y += 18 * S;
                if (st.SelfTestAt.HasValue)
                {
                    string stx = "Self-test: " + (st.SelfTestOk ? "OK" : "FAILED") + " (" + st.SelfTestAt.Value.ToString("MMM d") + ")";
                    using (var sb = new SolidBrush(st.SelfTestOk ? Theme.Dim : Theme.Red)) g.DrawString(stx, fSmall, sb, pad, y);
                    y += 18 * S;
                }
                if (st.CheckupAt.HasValue && st.CheckupLines.Count > 0 && (DateTime.Now - st.CheckupAt.Value).TotalDays <= 7)
                {
                    string ck = (st.CheckupTitle ?? "Checkup") + ": " + (st.CheckupGood ? "all good" : "needs a look");
                    using (var cb = new SolidBrush(st.CheckupGood ? Theme.Dim : Theme.WarnText)) g.DrawString(ck, fSmall, cb, pad, y);
                    Link(g, "View", pad + g.MeasureString(ck, fSmall).Width + 4 * S, y, fSmall, delegate { app.ShowCheckup(); });
                    y += 18 * S;
                }
                DateTime unexpectedAt = DateTime.MinValue;
                bool unexpected = st.ShutdownKind == "unexpected" && st.ShutdownAt != null &&
                                  DateTime.TryParse(st.ShutdownAt, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out unexpectedAt);
                if (st.LastPowerOffAt.HasValue || unexpected)
                {
                    using (var ab = new SolidBrush(Theme.WarnText))
                    {
                        string lpx = st.LastPowerOffAt.HasValue
                            ? "⚡ LoopMedic powered off this PC " + st.LastPowerOffAt.Value.ToString("MMM d, h:mm tt") + ": " + (st.LastPowerOffReason ?? "")
                            : "⚡ This PC powered off unexpectedly (" + unexpectedAt.ToLocalTime().ToString("MMM d, h:mm tt") + ").";
                        var box = new RectangleF(pad, y, W - pad * 2, 200 * S);
                        var sz = g.MeasureString(lpx, fSmall, (int)box.Width);
                        g.DrawString(lpx, fSmall, ab, box);
                        y += sz.Height + 2 * S;
                    }
                    if (app.HasFlightLog) { Link(g, "View log", pad, y, fSmall, delegate { app.ShowFlightLog(); }); y += 18 * S; }
                }
                y += 4 * S;
                if (st.State == "PAUSED" && st.PausedUntil.HasValue)
                {
                    string what = st.PauseCpuLimit.HasValue ? " - pump check off, CPU backstop on at " + st.PauseCpuLimit.Value.ToString("0", CultureInfo.InvariantCulture) + " C" : " - not protecting!";
                    using (var ab = new SolidBrush(Theme.WarnText)) g.DrawString("Paused until " + st.PausedUntil.Value.ToString("t") + what, fSmall, ab, pad, y - 4 * S);
                }

                // fans
                using (var lp = new Pen(Theme.Line)) g.DrawLine(lp, pad, y, W - pad, y);
                y += 8 * S;
                g.DrawString("FANS", fTiny, bDim, pad, y);
                var rpmH = g.MeasureString("RPM", fTiny);
                g.DrawString("RPM", fTiny, bDim, W - pad - rpmH.Width, y);
                y += 18 * S;
                var live = st.Fans.Where(f => (f.Rpm.HasValue && f.Rpm.Value > 0) || f.State == "idle" || f.State == "stopped").ToList();
                var spinning = live.Where(f => f.Rpm.HasValue && f.Rpm.Value > 0).ToList();
                double maxRpm = Math.Max(1, spinning.Count > 0 ? spinning.Max(f => f.Rpm.Value) : 1);
                Color trackCol = Theme.Dark ? Color.FromArgb(230, Theme.CardHot) : Color.FromArgb(178, Theme.Line);
                foreach (var f in live)
                {
                    bool isIdle = f.State == "idle" && (!f.Rpm.HasValue || f.Rpm.Value <= 0);
                    bool isStopped = f.State == "stopped" && (!f.Rpm.HasValue || f.Rpm.Value <= 0);
                    Color fc = isStopped ? Theme.WarnText : (isIdle ? Theme.Dim : (f.IsPump ? Theme.Accent : Theme.Accent2));
                    float dot = 5 * S, fh = g.MeasureString(f.Name, fSmall).Height;
                    using (var db = new SolidBrush(fc)) g.FillEllipse(db, pad, y + (fh - dot) / 2, dot, dot);
                    string name = f.Name + (f.IsPump ? "  · " + st.Cooler : "");
                    Color nameCol = isStopped ? Theme.WarnText : (isIdle ? Theme.Dim : (f.IsPump ? Theme.Accent : Theme.Text));
                    using (var nb = new SolidBrush(nameCol))
                    using (var sf = new StringFormat(StringFormatFlags.NoWrap) { Trimming = StringTrimming.EllipsisCharacter })
                        g.DrawString(name, fSmall, nb, new RectangleF(pad + 11 * S, y, 108 * S, fh), sf);
                    string r = isStopped ? "0 rpm  STOPPED" : (isIdle ? "Idle" : f.Rpm.Value.ToString("N0") + " rpm");
                    var rs = g.MeasureString(r, fSmall);
                    using (var rb = new SolidBrush(isStopped ? Theme.WarnText : (isIdle ? Theme.Dim : Theme.Text)))
                        g.DrawString(r, fSmall, rb, W - pad - rs.Width, y);
                    var bar = new RectangleF(pad + 124 * S, y + (fh - 3 * S) / 2, W - pad * 2 - 124 * S - (isStopped ? 100 * S : 74 * S), 3 * S);
                    using (var bb = new SolidBrush(trackCol)) using (var bp = Theme.Rounded(bar, 1.5f * S)) g.FillPath(bb, bp);
                    if (isStopped)
                        using (var sp = new Pen(Theme.WarnText)) using (var bp = Theme.Rounded(bar, 1.5f * S)) g.DrawPath(sp, bp);
                    else if (!isIdle && f.Rpm.HasValue)
                    {
                        var fill = new RectangleF(bar.X, bar.Y, (float)(bar.Width * f.Rpm.Value / maxRpm), bar.Height);
                        if (fill.Width > 3 * S)
                            using (var fb = new SolidBrush(fc)) using (var fp = Theme.Rounded(fill, 1.5f * S)) g.FillPath(fb, fp);
                    }
                    y += 22 * S;
                    if (isStopped)
                    {
                        string note = "Stopped" + (f.StoppedAt != null ? " at " + f.StoppedAt : "") +
                            (f.LastRpm.HasValue && f.LastRpm.Value > 0 ? " (was " + f.LastRpm.Value.ToString("N0") + " rpm)" : "") + ". Warning only. ";
                        using (var wb = new SolidBrush(Theme.WarnText)) g.DrawString(note, fSmall, wb, pad + 11 * S, y);
                        float nx = pad + 11 * S + g.MeasureString(note, fSmall).Width;
                        string fanId = f.Id;
                        if (nx + 95 * S <= W - pad)
                            Link(g, "It's meant to be off", nx, y, fSmall, delegate { app.MuteFan(fanId); });
                        else
                        {
                            y += 16 * S;
                            Link(g, "It's meant to be off", pad + 11 * S, y, fSmall, delegate { app.MuteFan(fanId); });
                        }
                        y += 18 * S;
                    }
                }
                // empty headers (0 rpm) aren't listed; say so only if nothing at all is spinning
                if (live.Count == 0 && st.Fans.Count > 0) { g.DrawString("No fans spinning (all headers 0 rpm)", fSmall, bDim, pad, y); y += 18 * S; }
                if (st.Fans.Count == 0) { g.DrawString("No fan data yet", fSmall, bDim, pad, y); y += 18 * S; }

                // buttons
                y += 6 * S;
                using (var lp = new Pen(Theme.Line)) g.DrawLine(lp, pad, y, W - pad, y);
                y += 10 * S;
                float bw = (W - pad * 2 - 16 * S) / 3f, bh = 30 * S;
                string pauseText = st.State == "PAUSED" ? "Resume" : "Pause 30 min";
                AddButton(g, new RectangleF(pad, y, bw, bh), pauseText, delegate { app.TogglePause(); }, fSmall, st.State == "PAUSED");
                AddButton(g, new RectangleF(pad + bw + 8 * S, y, bw, bh), "Run test", delegate { app.RunTest(); }, fSmall, false);
                AddButton(g, new RectangleF(pad + (bw + 8 * S) * 2, y, bw, bh), "Open log", delegate { app.OpenLog(); }, fSmall, false);
                y += bh + 8 * S;

                // Live indicator: data up to 10 s old = Live; 10-20 s = waiting; older = offline
                int age = Math.Max(0, (int)(DateTime.Now - st.At).TotalSeconds);
                string upd; Color uc;
                if (st.State == "OFFLINE") { upd = "Offline - no data from LoopMedic"; uc = Theme.Dim; }
                else if (age <= 10) { upd = "Live"; uc = Theme.Green; }
                else { upd = "Waiting for sensors… (" + age + " s old)"; uc = Theme.Amber; }
                using (var ub = new SolidBrush(uc))
                {
                    float dot = 7 * S, th = g.MeasureString(upd, fTiny).Height;
                    g.FillEllipse(ub, pad, y + (th - dot) / 2, dot, dot);
                    g.DrawString(upd, fTiny, ub, pad + dot + 5 * S, y);
                }
                var by = g.MeasureString("by Jake", fTiny);
                g.DrawString("by Jake", fTiny, bDim, W - pad - by.Width, y);
                y += by.Height + 12 * S;
            }

            // grow/shrink to fit what was drawn, keeping the bottom edge anchored near the tray
            int need = (int)Math.Ceiling(y);
            if (Math.Abs(need - Height) > 2)
            {
                measured = need;
                bool anchoredBottom = Top > Screen.FromControl(this).WorkingArea.Top + Screen.FromControl(this).WorkingArea.Height / 2;
                int bottom = Bottom;
                Height = need;
                if (anchoredBottom) Top = bottom - Height;
                Invalidate();
            }
        }

        static Color PumpColor(Status st)
        {
            if (!st.PumpRpm.HasValue) return Theme.Dim;
            if (st.PumpStoppedRpm.HasValue)
            {
                if (st.PumpRpm.Value <= st.PumpStoppedRpm.Value) return Theme.Red;       // stopped
                if (st.PumpMinRpm.HasValue && st.PumpRpm.Value < st.PumpMinRpm.Value) return Theme.Amber;   // slow
                return Theme.Accent;
            }
            if (st.PumpMinRpm.HasValue && st.PumpRpm.Value < st.PumpMinRpm.Value) return Theme.Red;
            if (st.PumpMinRpm.HasValue && st.PumpRpm.Value < st.PumpMinRpm.Value * 2) return Theme.Amber;
            return Theme.Accent;
        }
        static Color CpuColor(Status st)
        {
            if (!st.CpuTemp.HasValue) return Theme.Dim;
            double lim = st.CpuMaxTemp.HasValue && st.CpuMaxTemp.Value > 0 ? st.CpuMaxTemp.Value : 95;
            if (st.CpuTemp.Value >= lim) return Theme.Red;
            if (st.CpuTemp.Value >= lim - 10) return Theme.Amber;
            return Theme.CpuAccent;
        }

        static void DrawSpec(Graphics g, float x, float y, float lw, float right, Font f, Brush bDim, Brush bText,
                             string label, string k1, string v1, string k2, string v2)
        {
            g.DrawString(label, f, bDim, x, y);
            float cx = x + lw;
            Action<string, Brush> put = (s, b) =>
            {
                if (string.IsNullOrEmpty(s) || cx >= right) return;
                float w = g.MeasureString(s, f, 1000, StringFormat.GenericTypographic).Width;
                g.DrawString(s, f, b, cx, y, StringFormat.GenericTypographic);
                cx += w;
            };
            put(k1, bDim); put(v1, bText); put(k2, bDim); put(v2, bText);
        }

        void DrawMetric(Graphics g, ref float y, float pad, float W, string label, string value, string unit, Color c,
                        List<double> hist, double floor, Font fBig, Font fMid, Font fSmall, Brush bDim)
        {
            var card = new RectangleF(pad, y, W - pad * 2, 56 * S);
            using (var cp = Theme.Rounded(card, 6 * S))
            {
                using (var cb = new SolidBrush(Theme.Card)) g.FillPath(cb, cp);
                var st = g.Save();
                g.SetClip(cp);
                using (var rb = new SolidBrush(c)) g.FillRectangle(rb, card.X, card.Y, 3 * S, card.Height);
                g.Restore(st);
                using (var lp = new Pen(Theme.Line)) g.DrawPath(lp, cp);
            }
            g.DrawString(label, fSmall, bDim, card.X + 12 * S, card.Y + 6 * S);
            using (var vb = new SolidBrush(c)) g.DrawString(value, fBig, vb, card.X + 9 * S, card.Y + 19 * S);
            var vs = g.MeasureString(value, fBig);
            g.DrawString(unit, fMid, bDim, card.X + 9 * S + vs.Width - 4 * S, card.Y + 30 * S);
            Theme.Spark(g, new RectangleF(card.X + card.Width * 0.5f, card.Y + 12 * S, card.Width * 0.5f - 12 * S, card.Height - 24 * S), hist, c, floor);
            y += card.Height + 8 * S;
        }

        // a text link (theme link colour, underlined on hover)
        void Link(Graphics g, string text, float x, float y, Font f, Action click)
        {
            var sz = g.MeasureString(text, f);
            var b = new Btn { Rect = new RectangleF(x, y, sz.Width, sz.Height), Text = "#link:" + text, Click = click };
            buttons.Add(b);
            bool hot = hover != null && hover.Text == b.Text;
            using (var lf = new Font(f, hot ? FontStyle.Underline : FontStyle.Regular)) using (var lb = new SolidBrush(Theme.Link)) g.DrawString(text, lf, lb, x, y);
        }

        // graphics card, view only: one short card under the CPU (theme's other-fans colour, never a status colour)
        void DrawGpu(Graphics g, ref float y, float pad, float W, GpuReading r, Font fSmall, Brush bDim)
        {
            var card = new RectangleF(pad, y, W - pad * 2, 46 * S);
            using (var cp = Theme.Rounded(card, 6 * S))
            {
                using (var cb = new SolidBrush(Theme.Card)) g.FillPath(cb, cp);
                var st = g.Save();
                g.SetClip(cp);
                using (var rb = new SolidBrush(Theme.Accent2)) g.FillRectangle(rb, card.X, card.Y, 3 * S, card.Height);
                g.Restore(st);
                using (var lp = new Pen(Theme.Line)) g.DrawPath(lp, cp);
            }
            float x = card.X + 12 * S;
            var spark = new RectangleF(card.Right - 12 * S - 64 * S, card.Y + 11 * S, 64 * S, 24 * S);
            using (var fVal = new Font("Segoe UI Semibold", 15.5f * S, GraphicsUnit.Pixel))
            using (var fUnit = new Font("Segoe UI", 11f * S, GraphicsUnit.Pixel))
            using (var vb = new SolidBrush(Theme.Accent2))
            using (var sf = new StringFormat(StringFormatFlags.NoWrap) { Trimming = StringTrimming.EllipsisCharacter })
            {
                string title = !string.IsNullOrEmpty(r.Model) ? "GPU  ·  " + r.Model : "GPU";
                g.DrawString(title, fSmall, bDim, new RectangleF(x, card.Y + 5 * S, Math.Max(0, spark.X - x - 6 * S), 15 * S), sf);
                string num = r.Core.Value.ToString("0");
                g.DrawString(num, fVal, vb, x - 1 * S, card.Y + 21 * S);
                float numW = g.MeasureString(num, fVal).Width;
                g.DrawString("°C", fUnit, bDim, x + numW - 3 * S, card.Y + 25 * S);
                var parts = new List<string>();
                if (r.Hot.HasValue) parts.Add("Hot " + r.Hot.Value.ToString("0") + "°");
                if (r.Fan.HasValue) parts.Add(r.Fan.Value <= 0 && r.Core.Value < 60 ? "fan off" : r.Fan.Value.ToString("N0") + " rpm");
                float dx = x + numW + 20 * S;
                g.DrawString(string.Join("  ·  ", parts), fSmall, bDim, new RectangleF(dx, card.Y + 24 * S, Math.Max(0, spark.X - dx - 6 * S), 16 * S), sf);
            }
            Theme.Spark(g, spark, app.GpuHist, Theme.Accent2, 1);
            y += card.Height + 8 * S;
        }

        void AddButton(Graphics g, RectangleF r, string text, Action click, Font f, bool accent)
        {
            var b = new Btn { Rect = r, Text = text, Click = click, Accent = accent };
            buttons.Add(b);
            bool hot = hover != null && hover.Text == text;
            Color bg = accent ? Theme.Accent : (hot ? Theme.CardHot : Theme.CardAlt);
            using (var p = Theme.Rounded(r, 6 * S))
            {
                using (var bb = new SolidBrush(bg)) g.FillPath(bb, p);
                using (var lp = new Pen(accent ? Theme.Accent : Theme.Line)) g.DrawPath(lp, p);
            }
            using (var sf = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
            using (var tb = new SolidBrush(accent ? Theme.On(Theme.Accent) : Theme.Text)) g.DrawString(text, f, tb, r, sf);
        }
    }

    // ------------------------------------------------------------------ graphics card (view only)
    // The tray reads the graphics card - never the protection service - and only while the panel is open, every
    // 2 s on a background thread. LibreHardwareMonitor with ONLY the GPU switched on: no admin rights or driver
    // needed. It's loaded by reflection, so a missing or different library just hides the GPU row. Read-only:
    // nothing here can change a fan or a clock.
    class GpuReading { public string Model; public double? Core, Hot, Fan; }

    class GpuReader
    {
        object computer, hw;
        string model;
        volatile bool failed, busy;
        public volatile GpuReading Last;
        public static string FakeFile;    // screenshots only: {"model", "core", "hot", "fan"} read instead of the real card
        readonly object gate = new object();

        public void ReadSoon(string dir)
        {
            if (busy || failed) return;
            busy = true;
            ThreadPool.QueueUserWorkItem(delegate
            {
                try { Read(dir); }
                catch { failed = true; Last = null; }
                finally { busy = false; }
            });
        }

        static object Get(object o, string prop) { var p = o.GetType().GetProperty(prop); return p != null ? p.GetValue(o, null) : null; }

        void Open(string dir)
        {
            string dll = Path.Combine(dir, "lhm", "LibreHardwareMonitorLib.dll");
            if (!File.Exists(dll)) dll = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "lhm", "LibreHardwareMonitorLib.dll");
            if (!File.Exists(dll)) { failed = true; return; }
            var asm = Assembly.LoadFrom(dll);
            var type = asm.GetType("LibreHardwareMonitor.Hardware.Computer");
            computer = Activator.CreateInstance(type);
            type.GetProperty("IsGpuEnabled").SetValue(computer, true, null);
            type.GetMethod("Open", Type.EmptyTypes).Invoke(computer, null);
            // one discrete card: NVIDIA, then AMD, then Intel Arc. Built-in graphics (names ending in "Graphics") are skipped.
            int best = 0;
            foreach (object h in (System.Collections.IEnumerable)Get(computer, "Hardware"))
            {
                string kind = Convert.ToString(Get(h, "HardwareType")), name = Convert.ToString(Get(h, "Name")) ?? "";
                int score = kind == "GpuNvidia" ? 3
                          : kind == "GpuAmd" ? (Regex.IsMatch(name, @"Graphics\s*$", RegexOptions.IgnoreCase) ? 0 : 2)
                          : kind == "GpuIntel" ? (Regex.IsMatch(name, @"Arc.*\b[AB]\d{3}", RegexOptions.IgnoreCase) ? 1 : 0) : 0;
                if (score > best) { best = score; hw = h; model = ShortName(name); }
            }
        }

        // "AMD Radeon RX 7800 XT" -> "RX 7800 XT", "NVIDIA GeForce RTX 4070" -> "RTX 4070"
        public static string ShortName(string n)
        {
            n = Regex.Replace(n ?? "", @"\((R|TM)\)", "", RegexOptions.IgnoreCase);
            n = Regex.Replace(n, @"\b(AMD|NVIDIA|Intel|Radeon|GeForce)\b", "", RegexOptions.IgnoreCase);
            n = Regex.Replace(n, @"\bGraphics\s*$", "", RegexOptions.IgnoreCase);
            return Regex.Replace(n, @"\s+", " ").Trim();
        }

        void Read(string dir)
        {
            if (FakeFile != null)
            {
                Dictionary<string, object> f;
                try { f = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(FakeFile)) as Dictionary<string, object>; }
                catch (IOException) { return; }   // caught mid-replace: keep the last reading
                Func<string, double?> num = k => f != null && f.ContainsKey(k) && f[k] != null ? (double?)Convert.ToDouble(f[k], CultureInfo.InvariantCulture) : null;
                Last = new GpuReading { Model = f != null && f.ContainsKey("model") ? Convert.ToString(f["model"]) : "", Core = num("core"), Hot = num("hot"), Fan = num("fan") };
                return;
            }
            lock (gate)
            {
                if (computer == null) Open(dir);
                if (hw == null) { failed = true; Last = null; return; }
                hw.GetType().GetMethod("Update", Type.EmptyTypes).Invoke(hw, null);
                double? core = null, hot = null, fan = null;
                foreach (object s in (System.Collections.IEnumerable)Get(hw, "Sensors"))
                {
                    string type = Convert.ToString(Get(s, "SensorType")), name = Convert.ToString(Get(s, "Name")) ?? "";
                    object v = Get(s, "Value");
                    if (v == null) continue;
                    double d = Convert.ToDouble(v, CultureInfo.InvariantCulture);
                    if (double.IsNaN(d)) continue;
                    if (type == "Temperature" && name == "GPU Core") core = d;
                    else if (type == "Temperature" && name.IndexOf("Hot Spot", StringComparison.OrdinalIgnoreCase) >= 0) hot = d;
                    else if (type == "Fan" && !fan.HasValue) fan = d;
                }
                Last = core.HasValue ? new GpuReading { Model = model, Core = core, Hot = hot, Fan = fan } : null;
            }
        }

        // the graphics card row: on by default on desktops, off on laptops (reading a sleeping graphics card wakes it up)
        static string SettingsFile { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LoopMedic", "gpu.txt"); } }
        public static bool ShowSetting()
        {
            try { if (File.Exists(SettingsFile)) return File.ReadAllText(SettingsFile).Trim() != "off"; } catch { }
            try
            {
                var b = SystemInformation.PowerStatus.BatteryChargeStatus;
                return (b & BatteryChargeStatus.NoSystemBattery) != 0 || b == BatteryChargeStatus.Unknown;
            }
            catch { return true; }
        }
        public static void SaveSetting(bool on)
        {
            try { Directory.CreateDirectory(Path.GetDirectoryName(SettingsFile)); File.WriteAllText(SettingsFile, on ? "on" : "off"); } catch { }
        }
    }

    // ------------------------------------------------------------------ power-off log window ("View log")
    // Shows flight-previous.json, written by the watchdog at the first start after a power-off: the last ~5 minutes
    // of pump speed and CPU temperature, a few key numbers, what LoopMedic makes of it, and the last log lines.
    // The tray only ever reads it (capped at 64 KB, format version checked).
    class FlightLog
    {
        public Dictionary<string, object> Doc, Shutdown;
        public List<double?[]> Samples = new List<double?[]>();
        public double? TripT;

        public static FlightLog Load(string dir)
        {
            try
            {
                string p = Path.Combine(dir, "flight-previous.json");
                var fi = new FileInfo(p);
                if (!fi.Exists || fi.Length > 64 * 1024) return null;
                string json;
                using (var fs = new FileStream(p, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (var sr = new StreamReader(fs)) json = sr.ReadToEnd();
                var d = new JavaScriptSerializer().DeserializeObject(json) as Dictionary<string, object>;
                object o;
                if (d == null || !d.TryGetValue("v", out o) || Convert.ToInt32(o) != 1) return null;
                var f = new FlightLog { Doc = d };
                if (d.TryGetValue("shutdown", out o)) f.Shutdown = o as Dictionary<string, object>;
                if (f.Shutdown == null) return null;
                if (d.TryGetValue("samples", out o) && o is object[])
                    foreach (object s in (object[])o)
                    {
                        var a = s as object[];
                        if (a == null || a.Length != 4 || a[0] == null) continue;
                        var row = new double?[4];
                        for (int i = 0; i < 4; i++) row[i] = a[i] == null ? (double?)null : Convert.ToDouble(a[i], CultureInfo.InvariantCulture);
                        f.Samples.Add(row);
                    }
                if (d.TryGetValue("trip", out o) && o is Dictionary<string, object>)
                {
                    object t;
                    if (((Dictionary<string, object>)o).TryGetValue("t", out t) && t != null) f.TripT = Convert.ToDouble(t, CultureInfo.InvariantCulture);
                }
                return f;
            }
            catch { return null; }
        }
        public string S(string k) { object o; return Doc.TryGetValue(k, out o) && o != null ? Convert.ToString(o, CultureInfo.InvariantCulture) : null; }
        public double? N(string k) { object o; try { return Doc.TryGetValue(k, out o) && o != null && !(o is bool) ? Convert.ToDouble(o, CultureInfo.InvariantCulture) : (double?)null; } catch { return null; } }
        public string Sh(string k) { object o; return Shutdown.TryGetValue(k, out o) && o != null ? Convert.ToString(o, CultureInfo.InvariantCulture) : null; }
        public string[] LogTail()
        {
            object o;
            return Doc.TryGetValue("logTail", out o) && o is object[] ? ((object[])o).Select(x => Convert.ToString(x)).ToArray() : new string[0];
        }
    }

    class InfoForm : Form
    {
        protected readonly float S;
        protected readonly List<Btn> buttons = new List<Btn>();
        protected Btn hover;
        public InfoForm(string title, int w, int h)
        {
            S = Theme.Scale();
            Text = title;
            FormBorderStyle = FormBorderStyle.FixedSingle; MaximizeBox = false; MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Theme.Bg; DoubleBuffered = true;
            ClientSize = new Size((int)(w * S), (int)(h * S));
            try { Icon = TrayContext.MakeIcon("ARMED"); } catch { }
            KeyPreview = true;
            KeyDown += (s, e) => { if (e.KeyCode == Keys.Escape) Close(); };
            MouseMove += (s, e) => { var hv = buttons.FirstOrDefault(b => b.Rect.Contains(e.Location)); if (hv != hover) { hover = hv; Cursor = hv != null ? Cursors.Hand : Cursors.Default; Invalidate(); } };
            MouseClick += (s, e) => { var b = buttons.FirstOrDefault(x => x.Rect.Contains(e.Location)); if (b != null) b.Click(); };
        }
        protected override void OnHandleCreated(EventArgs e) { base.OnHandleCreated(e); Theme.RoundCorners(this); }

        protected void Button(Graphics g, RectangleF r, string text, Action click, Font f)
        {
            buttons.Add(new Btn { Rect = r, Text = text, Click = click });
            bool hot = hover != null && hover.Text == text;
            using (var bb = new SolidBrush(hot ? Theme.CardHot : Theme.Card)) using (var p = Theme.Rounded(r, 6 * S)) g.FillPath(bb, p);
            using (var sf = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
            using (var tb = new SolidBrush(Theme.Text)) g.DrawString(text, f, tb, r, sf);
        }
        protected float Wrapped(Graphics g, string text, Font f, Brush b, float x, float y, float w)
        {
            var sz = g.MeasureString(text, f, (int)w);
            g.DrawString(text, f, b, new RectangleF(x, y, w, sz.Height + 2));
            return sz.Height;
        }
        protected void Fit(float y)
        {
            int need = (int)Math.Ceiling(y);
            if (Math.Abs(need - ClientSize.Height) > 2) { ClientSize = new Size(ClientSize.Width, need); Invalidate(); }
        }
    }

    class FlightLogForm : InfoForm
    {
        readonly FlightLog f;
        readonly Action openLog;
        public FlightLogForm(FlightLog f, Action openLog) : base("LoopMedic - power-off log", 600, 640) { this.f = f; this.openLog = openLog; }

        static string When(string iso)
        {
            DateTime t;
            return iso != null && DateTime.TryParse(iso, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out t) ? t.ToLocalTime().ToString("ddd MMM d, h:mm tt") : "";
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            var g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;
            buttons.Clear();
            float W = ClientSize.Width, pad = 18 * S, y = 14 * S, w = W - pad * 2;
            using (var fHead = new Font("Segoe UI Semibold", 16f * S, GraphicsUnit.Pixel))
            using (var fSmall = new Font("Segoe UI", 12f * S, GraphicsUnit.Pixel))
            using (var fTiny = new Font("Segoe UI", 10.5f * S, GraphicsUnit.Pixel))
            using (var fMono = new Font("Consolas", 10.5f * S, GraphicsUnit.Pixel))
            using (var bText = new SolidBrush(Theme.Text)) using (var bDim = new SolidBrush(Theme.Dim)) using (var bWarn = new SolidBrush(Theme.WarnText))
            {
                string kind = f.Sh("kind");
                y += Wrapped(g, kind == "loopmedic" ? "LoopMedic powered this PC off" : "This PC powered off unexpectedly", fHead, bWarn, pad, y, w) + 2 * S;
                g.DrawString(When(f.Sh("at")), fSmall, bDim, pad, y); y += 22 * S;
                if (kind == "loopmedic") y += Wrapped(g, "Why: " + f.Sh("reason") + ".", fSmall, bText, pad, y, w) + 4 * S;
                else
                {
                    if (f.Sh("kindLine") != null) y += Wrapped(g, f.Sh("kindLine"), fSmall, bText, pad, y, w) + 4 * S;
                    y += Wrapped(g, f.Sh("verdictText") ?? "", fSmall, bText, pad, y, w) + 4 * S;
                    if (f.Sh("hardwareText") != null) y += Wrapped(g, f.Sh("hardwareText"), fSmall, bText, pad, y, w) + 4 * S;
                }
                y += 6 * S;

                string what = f.S("pumpLabel") ?? "pump";
                string What = what.Length > 0 ? char.ToUpperInvariant(what[0]) + what.Substring(1) : what;
                bool watched = f.Doc.ContainsKey("pumpWatched") && f.Doc["pumpWatched"] is bool && (bool)f.Doc["pumpWatched"];
                double cpuMax = f.N("cpuMax") ?? 0;
                if (f.Samples.Count < 2) { g.DrawString("No readings were saved before the power-off.", fSmall, bDim, pad, y); y += 24 * S; }
                else
                {
                    if (watched) Graph(g, ref y, pad, w, What + " (rpm)", 1, f.N("pumpStopped"), f.N("pumpMin"), Theme.Accent, fTiny, bDim, "#,0");
                    Graph(g, ref y, pad, w, "CPU (°C)", 2, cpuMax > 0 ? (double?)cpuMax : null, null, Theme.CpuAccent, fTiny, bDim, "0");
                    y += Wrapped(g, KeyNumbers(what, watched, cpuMax), fSmall, bText, pad, y, w) + 8 * S;
                }

                var tail = f.LogTail();
                if (tail.Length > 0)
                {
                    g.DrawString("LAST LOG LINES", fTiny, bDim, pad, y); y += 18 * S;
                    float lh = fMono.GetHeight(g) + 1 * S;
                    var card = new RectangleF(pad, y, w, tail.Length * lh + 12 * S);
                    using (var cb = new SolidBrush(Theme.Card)) using (var cp = Theme.Rounded(card, 6 * S)) g.FillPath(cb, cp);
                    using (var sf = new StringFormat(StringFormatFlags.NoWrap) { Trimming = StringTrimming.EllipsisCharacter })
                        for (int i = 0; i < tail.Length; i++)
                            g.DrawString(tail[i], fMono, bDim, new RectangleF(card.X + 8 * S, card.Y + 6 * S + i * lh, card.Width - 16 * S, lh), sf);
                    y += card.Height + 10 * S;
                }

                float bw = 120 * S, bh = 30 * S;
                Button(g, new RectangleF(W - pad - bw, y, bw, bh), "Close", delegate { Close(); }, fSmall);
                Button(g, new RectangleF(W - pad - bw * 2 - 8 * S, y, bw, bh), "Open full log", delegate { openLog(); }, fSmall);
                y += bh + 14 * S;
            }
            Fit(y);
        }

        string KeyNumbers(string what, bool watched, double cpuMax)
        {
            var bits = new List<string>();
            var rpms = f.Samples.Where(s => s[1].HasValue).Select(s => s[1].Value).ToList();
            var temps = f.Samples.Where(s => s[2].HasValue).Select(s => s[2].Value).ToList();
            if (watched && rpms.Count > 0) bits.Add("Lowest " + what + " " + rpms.Min().ToString("#,0") + " rpm");
            if (temps.Count > 0) bits.Add("hottest CPU " + temps.Max().ToString("0") + " °C");
            var last = f.Samples[f.Samples.Count - 1];
            if (last[3].HasValue) bits.Add("CPU load at the end " + last[3].Value.ToString("0") + "%");
            // when it went wrong: the start of the last unbroken run of warning signs
            double pmin = f.N("pumpMin") ?? 0, end = last[0].Value;
            double? since = null;
            for (int i = f.Samples.Count - 1; i >= 0; i--)
            {
                var s = f.Samples[i];
                bool bad = (watched && s[1].HasValue && s[1].Value < pmin) || (cpuMax > 0 && s[2].HasValue && s[2].Value >= cpuMax - 10);
                if (!bad) break;
                since = s[0];
            }
            string tail = since.HasValue ? "Trouble started " + Ago(end - since.Value) + " before the end." : "No warning signs in these readings.";
            if (bits.Count > 0) bits[0] = char.ToUpperInvariant(bits[0][0]) + bits[0].Substring(1);
            return string.Join(" · ", bits) + ". " + tail;
        }
        static string Ago(double s) { return s < 90 ? s.ToString("0") + " s" : (s / 60).ToString("0.#") + " min"; }

        // one graph: the last ~5 minutes, time = seconds before the last reading; dashed lines = the trip (red) and
        // warning (amber) lines; a dashed white mark where the trip happened; gaps (sleep) are left open
        void Graph(Graphics g, ref float y, float pad, float w, string label, int col, double? redLine, double? amberLine, Color c, Font fn, Brush bDim, string fmt)
        {
            var card = new RectangleF(pad, y, w, 120 * S);
            using (var cb = new SolidBrush(Theme.Card)) using (var cp = Theme.Rounded(card, 8 * S)) g.FillPath(cb, cp);
            g.DrawString(label, fn, bDim, card.X + 10 * S, card.Y + 6 * S);
            var plot = new RectangleF(card.X + 46 * S, card.Y + 24 * S, card.Width - 58 * S, card.Height - 44 * S);
            double end = f2(f.Samples[f.Samples.Count - 1][0]), span = Math.Max(60, Math.Min(300, end - f2(f.Samples[0][0])));
            var vals = f.Samples.Where(s => s[col].HasValue).Select(s => s[col].Value).ToList();
            if (vals.Count == 0) { g.DrawString("no readings", fn, bDim, plot.X, plot.Y); y += card.Height + 8 * S; return; }
            double lo = vals.Min(), hi = vals.Max();
            if (redLine.HasValue) { lo = Math.Min(lo, redLine.Value); hi = Math.Max(hi, redLine.Value); }
            if (amberLine.HasValue) { lo = Math.Min(lo, amberLine.Value); hi = Math.Max(hi, amberLine.Value); }
            double padV = Math.Max((hi - lo) * 0.1, col == 1 ? 50 : 2); lo = Math.Max(0, lo - padV); hi += padV;
            Func<double, float> X = t => plot.X + (float)((t - (end - span)) / span) * plot.Width;
            Func<double, float> Y = v => plot.Bottom - (float)((v - lo) / (hi - lo)) * plot.Height;
            using (var gp = new Pen(Theme.Line, 1f)) { g.DrawLine(gp, plot.X, plot.Bottom, plot.Right, plot.Bottom); }
            g.DrawString(hi.ToString(fmt), fn, bDim, card.X + 6 * S, plot.Y - 7 * S);
            g.DrawString(lo.ToString(fmt), fn, bDim, card.X + 6 * S, plot.Bottom - 7 * S);
            for (int m = 0; m * 60 <= span; m++)
            {
                string tl = m == 0 ? "0" : "-" + m + " min";
                var ts = g.MeasureString(tl, fn);
                float tx = X(end - m * 60);
                g.DrawString(tl, fn, bDim, Math.Max(plot.X - ts.Width / 2, Math.Min(tx - ts.Width / 2, plot.Right - ts.Width)), plot.Bottom + 2 * S);
            }
            Action<double?, Color> dashed = delegate (double? v, Color lc)
            {
                if (!v.HasValue || v.Value < lo || v.Value > hi) return;
                using (var p = new Pen(lc, 1.2f) { DashStyle = DashStyle.Dash }) g.DrawLine(p, plot.X, Y(v.Value), plot.Right, Y(v.Value));
            };
            dashed(amberLine, Theme.Amber);
            dashed(redLine, Theme.Red);
            if (f.TripT.HasValue && f.TripT.Value >= end - span && f.TripT.Value <= end + 1)
                using (var p = new Pen(Theme.Text, 1f) { DashStyle = DashStyle.Dot }) g.DrawLine(p, X(f.TripT.Value), plot.Y, X(f.TripT.Value), plot.Bottom);
            var run = new List<PointF>();
            double? prevT = null;
            using (var pen = new Pen(c, 1.8f) { LineJoin = LineJoin.Round })
            {
                foreach (var s in f.Samples)
                {
                    double t = s[0].Value;
                    if (t < end - span) continue;
                    if (!s[col].HasValue || (prevT.HasValue && t - prevT.Value > 10))
                    {
                        if (run.Count > 1) g.DrawLines(pen, run.ToArray());
                        run.Clear();
                    }
                    if (s[col].HasValue) run.Add(new PointF(X(t), Y(s[col].Value)));
                    prevT = t;
                }
                if (run.Count > 1) g.DrawLines(pen, run.ToArray());
            }
            y += card.Height + 8 * S;
        }
        static double f2(double? v) { return v ?? 0; }
    }

    // ------------------------------------------------------------------ monthly checkup window
    class CheckupForm : InfoForm
    {
        readonly Status st;
        public CheckupForm(Status st) : base("LoopMedic - " + (st.CheckupTitle ?? "checkup"), 520, 300) { this.st = st; }
        protected override void OnPaint(PaintEventArgs e)
        {
            var g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;
            buttons.Clear();
            float W = ClientSize.Width, pad = 18 * S, y = 14 * S, w = W - pad * 2;
            using (var fHead = new Font("Segoe UI Semibold", 16f * S, GraphicsUnit.Pixel))
            using (var fSmall = new Font("Segoe UI", 12f * S, GraphicsUnit.Pixel))
            using (var bText = new SolidBrush(Theme.Text)) using (var bDim = new SolidBrush(Theme.Dim))
            {
                g.DrawString(st.CheckupTitle ?? "Checkup", fHead, bText, pad, y); y += 28 * S;
                using (var vb = new SolidBrush(st.CheckupGood ? Theme.Green : Theme.WarnText))
                    g.DrawString(st.CheckupGood ? "All good" : "Needs a look", fSmall, vb, pad, y);
                if (st.CheckupAt.HasValue)
                {
                    string d = "made " + st.CheckupAt.Value.ToString("MMM d");
                    var ds = g.MeasureString(d, fSmall);
                    g.DrawString(d, fSmall, bDim, W - pad - ds.Width, y);
                }
                y += 26 * S;
                foreach (string line in st.CheckupLines)
                {
                    g.DrawString("•", fSmall, bDim, pad, y);
                    y += Wrapped(g, line, fSmall, bText, pad + 14 * S, y, w - 14 * S) + 6 * S;
                }
                y += 6 * S;
                float bw = 120 * S, bh = 30 * S;
                Button(g, new RectangleF(W - pad - bw, y, bw, bh), "Close", delegate { Close(); }, fSmall);
                y += bh + 14 * S;
            }
            Fit(y);
        }
    }

    // The question about fans on an ASUS board's second sensor chip. Closing it without an answer changes nothing.
    class BoardFansForm : InfoForm
    {
        readonly TrayContext app; readonly BoardFanAsk ask; bool steps;
        public BoardFansForm(TrayContext app, BoardFanAsk ask) : base("LoopMedic", 500, 220) { this.app = app; this.ask = ask; }
        void Choose(string a)
        {
            if (!app.AnswerBoardFans(a)) return;
            if (a != "move") { Close(); return; }
            steps = true; hover = null; Cursor = Cursors.Default; Invalidate();
        }
        protected override void OnPaint(PaintEventArgs e)
        {
            var g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;
            buttons.Clear();
            float W = ClientSize.Width, pad = 18 * S, y = 14 * S, w = W - pad * 2, bh = 30 * S;
            using (var fHead = new Font("Segoe UI Semibold", 16f * S, GraphicsUnit.Pixel))
            using (var fBody = new Font("Segoe UI", 13f * S, GraphicsUnit.Pixel))
            using (var fSmall = new Font("Segoe UI", 12f * S, GraphicsUnit.Pixel))
            using (var bText = new SolidBrush(Theme.Text)) using (var bDim = new SolidBrush(Theme.Dim))
            {
                y += Wrapped(g, steps ? "How to move it" : ask.Title, fHead, bText, pad, y, w) + 8 * S;
                if (steps)
                {
                    for (int i = 0; i < ask.Steps.Length; i++)
                    {
                        g.DrawString((i + 1) + ".", fBody, bDim, pad, y);
                        y += Wrapped(g, ask.Steps[i], fBody, bText, pad + 18 * S, y, w - 18 * S) + 6 * S;
                    }
                    y += 8 * S;
                    Button(g, new RectangleF(W - pad - 120 * S, y, 120 * S, bh), "Close", delegate { Close(); }, fSmall);
                }
                else
                {
                    y += Wrapped(g, ask.Text, fBody, bText, pad, y, w) + 8 * S;
                    if (ask.More != null) y += Wrapped(g, ask.More, fSmall, bDim, pad, y, w) + 6 * S;
                    y += 8 * S;
                    float x = pad, gap = 8 * S;
                    int n = (ask.CanMove ? 1 : 0) + (ask.Pump ? 0 : 1) + 1;
                    float bw = (w - gap * (n - 1)) / n;
                    if (ask.CanMove) { Button(g, new RectangleF(x, y, bw, bh), "I'll move it", delegate { Choose("move"); }, fSmall); x += bw + gap; }
                    if (!ask.Pump) { Button(g, new RectangleF(x, y, bw, bh), ask.HideText, delegate { Choose("hide"); }, fSmall); x += bw + gap; }
                    Button(g, new RectangleF(x, y, bw, bh), "Leave it alone", delegate { Choose("keep"); }, fSmall);
                }
                y += bh + 14 * S;
            }
            Fit(y);
        }
    }

    // When this user signed in. A shutdown always ends the sign-in (with Fast Startup the PC's own uptime doesn't
    // start over), so this is how the tray knows whether the PC was off since some moment.
    static class SignIn
    {
        [DllImport("wtsapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern bool WTSQuerySessionInformation(IntPtr server, int session, int info, out IntPtr buffer, out int bytes);
        [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr p);
        static DateTime? time;
        public static DateTime Time
        {
            get
            {
                if (time.HasValue) return time.Value;
                IntPtr p = IntPtr.Zero; int n;
                try
                {
                    // WTSINFOW ends with six 8-byte times: ..., LogonTime, CurrentTime
                    if (WTSQuerySessionInformation(IntPtr.Zero, -1, 24, out p, out n) && n >= 16)
                    {
                        long t = Marshal.ReadInt64(p, n - 16);
                        if (t > 0) time = DateTime.FromFileTime(t);
                    }
                }
                catch { }
                finally { if (p != IntPtr.Zero) WTSFreeMemory(p); }
                if (!time.HasValue) time = Process.GetCurrentProcess().StartTime;
                return time.Value;
            }
        }
    }

    // ------------------------------------------------------------------ trip pop-up
    // Update check (only when the user clicks the version in the panel). Asks GitHub for the latest release,
    // downloads LoopMedic.zip + LoopMedic.zip.sig, and refuses anything the release key didn't sign.
    static class Updater
    {
        public const string Repo = "Jakestatefarm2020/LoopMedic";
        // Public half of the LoopMedic release signing key (RSA-3072). The private half never leaves the author's
        // PC; a release that wasn't signed with it is never installed, even if someone got into the GitHub account.
        const string KeyModulus = "90PksaPHuTI9JIRU4CFL7dWDKaUDSGOrGCzGP8uwaAW8UqZsEfGJY9aeQY9cI1NcPOrwDWSBJZgkYC3brpgKLwzt1RCtwGS4+cuB/bEsYfFj7y5wUv58k/iXxSwJhYZhrVBhnoU48g/FEL/oZyQrqJsLw139aAW54AxxFS4Q2fehI2nFuTiB6vRvOQILXvW756vnuccAILq1Duxfn+pZpfZq5111pfFopqaJaE1y9nEZ98trjDCgJuXI9WSIS2enYprBs3Wh34tkbjrOV/pPjzHxiuZUD7i+xfS2UhMmUwTQ5ifyL3kmNO7mVnoKxshSen5JhEhhnN5XQCNa3Y3PcGEV+CTrZn4hs1aNp4PX7HZyA1nu6XFOMVn8G5Sy+Meq4YxrvwZuQ1KPpReTIsyCv4gHhOfZJVgiNvHIvmH7L5TywQnYhV5EMc0rt/VJNw+fCOCjAeHdHWUpiaGb5WpAqziWP3ExDppYTjpGo7cmf38wHBxSNomRqOl6WXpjLZnF";
        // Backup release key (RSA-3072, kept offline). Never used unless the main key is lost or leaked: then a
        // release signed with this one still installs, and the release after it can drop the old key.
        const string BackupKeyModulus = "qoY8xV58p7vch/+PdTMyJxKZCqd3N2gsmgRo9NCIJN08aDLwBJbqEGw+v+wfJhXGDBCTQC8rueyzGDYo0pgbpt0niYGlWcVGZ4gelHlJzyr1S77JlwMBWeW9bUPljL4N0LSrGd7FpXaUvaSqeWMntJdxeGMaRBPQ8zRvjvYeR+KoS85Bn/UyJb8do2hKmMG77Kuccy+R6Lk19hizZpxc8vG3NkajmzGqXz4WdnWtan3xqbyCSh53/xzlQLELOFej352bBd+9RAGXZiC16ErR1cgfCdM1VPyl/Ivtu7Iypd3h6GhrQ4zBuJtiAfSU3NO8dvrlImZSIk2okj5qoo+NmWZJGvHAQGDadCSLatQmO7+M4GM5s82He7cCk7jz3Vx5dTBcKYd8hqHmdRGDLlUC22wbawYx1O4GE2Ku72lS6AEAm5aGMiGbnijAd3NrBq5SN/E4iwV/OzKp6qpaOtP8IfCPk5QOtn5RbgCRiK042YYCcU0YWiOkceGAJ69475F5";
        const string KeyExponent = "AQAB";

        public class Release { public string Version, Notes, PageUrl, ZipUrl, SigUrl; }
        public static volatile bool Busy;
        public static string TrayVersion
        {
            get { var v = Assembly.GetExecutingAssembly().GetName().Version; return v.Major + "." + v.Minor + "." + v.Build; }
        }

        static WebClient Client()
        {
            ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072;   // TLS 1.2 (GitHub requires it)
            var wc = new WebClient();
            wc.Headers[HttpRequestHeader.UserAgent] = "LoopMedic-tray";
            return wc;
        }

        // done(release, error): release = null and error = null means "up to date".
        public static void Check(string current, Action<Release, string> done)
        {
            Busy = true;
            new Thread(delegate ()
            {
                Release found = null; string error = null;
                try
                {
                    string json;
                    using (var wc = Client())
                    {
                        wc.Headers[HttpRequestHeader.Accept] = "application/vnd.github+json";
                        json = wc.DownloadString("https://api.github.com/repos/" + Repo + "/releases/latest");
                    }
                    var d = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(json);
                    string tag = d.ContainsKey("tag_name") ? d["tag_name"] as string ?? "" : "";
                    var r = new Release
                    {
                        Version = tag.TrimStart('v', 'V'),
                        Notes = d.ContainsKey("body") ? d["body"] as string ?? "" : "",
                        PageUrl = d.ContainsKey("html_url") ? d["html_url"] as string : "https://github.com/" + Repo + "/releases"
                    };
                    var assets = d.ContainsKey("assets") ? d["assets"] as System.Collections.ArrayList : null;
                    if (assets != null)
                        foreach (var o in assets)
                        {
                            var a = o as Dictionary<string, object>;
                            if (a == null) continue;
                            string name = a["name"] as string, url = a["browser_download_url"] as string;
                            if (name == "LoopMedic.zip") r.ZipUrl = url;
                            if (name == "LoopMedic.zip.sig") r.SigUrl = url;
                        }
                    Version vNew, vNow;
                    if (Version.TryParse(r.Version, out vNew) && Version.TryParse(current, out vNow) && vNew > vNow) found = r;
                }
                catch (WebException e)
                {
                    var resp = e.Response as HttpWebResponse;
                    error = resp != null && resp.StatusCode == HttpStatusCode.NotFound ? "No release has been published on GitHub yet."
                          : "Couldn't reach GitHub (" + e.Message + ").";
                }
                catch (Exception e) { error = "Unexpected answer from GitHub (" + e.Message + ")."; }
                finally { Busy = false; }
                done(found, error);
            }) { IsBackground = true }.Start();
        }

        // Download + signature check (a fast pre-filter: the elevated step checks again in an admin-only folder).
        // Returns { zip, sig } paths in %TEMP%, or throws a readable message.
        public static string[] Download(Release r, Action<string> progress)
        {
            if (r.ZipUrl == null || r.SigUrl == null) throw new Exception("This release has no signed Windows package - download it from GitHub instead.");
            string dir = Path.Combine(Path.GetTempPath(), "LoopMedic-update-" + r.Version);
            if (Directory.Exists(dir)) Directory.Delete(dir, true);
            Directory.CreateDirectory(dir);
            byte[] zip, sig;
            string sigText;
            using (var wc = Client())
            {
                progress("Downloading LoopMedic " + r.Version + "...");
                zip = wc.DownloadData(r.ZipUrl);
                sigText = wc.DownloadString(r.SigUrl).Trim();
                sig = Convert.FromBase64String(sigText);
            }
            progress("Checking the signature...");
            if (!Verify(zip, sig))
                throw new Exception("The download FAILED the signature check, so it was not installed. Please tell the author.");
            string zp = Path.Combine(dir, "LoopMedic.zip"), sp = Path.Combine(dir, "LoopMedic.zip.sig");
            File.WriteAllBytes(zp, zip);
            File.WriteAllText(sp, sigText);
            return new[] { zp, sp };
        }

        // signed by the main or the backup release key
        public static bool Verify(byte[] data, byte[] sig)
        {
            return VerifyWith(data, sig, KeyModulus) || VerifyWith(data, sig, BackupKeyModulus);
        }

        static bool VerifyWith(byte[] data, byte[] sig, string modulus)
        {
            try
            {
                using (var rsa = new RSACryptoServiceProvider())
                using (var sha = SHA256.Create())
                {
                    rsa.ImportParameters(new RSAParameters { Modulus = Convert.FromBase64String(modulus), Exponent = Convert.FromBase64String(KeyExponent) });
                    return rsa.VerifyHash(sha.ComputeHash(data), CryptoConfig.MapNameToOID("SHA256"), sig);
                }
            }
            catch { return false; }
        }
    }

    // "LoopMedic x.y is available" window: what's new, Update now / Later, link to the full changelog.
    class UpdateForm : Form
    {
        readonly TrayContext app;
        readonly Updater.Release rel;
        readonly Label status;
        readonly Button bUpdate, bLater;

        public UpdateForm(TrayContext app, string current, Updater.Release rel)
        {
            this.app = app;
            this.rel = rel;
            float S = Theme.Scale();
            Text = "LoopMedic update";
            Icon = TrayContext.MakeIcon("ARMED");
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            TopMost = true;
            BackColor = Theme.Bg;
            ForeColor = Theme.Text;
            Font = new Font("Segoe UI", 11f * S, GraphicsUnit.Pixel);
            ClientSize = new Size((int)(460 * S), (int)(340 * S));
            int pad = (int)(18 * S), w = ClientSize.Width - pad * 2;

            var title = new Label { Text = "LoopMedic " + rel.Version + " is available", Font = new Font("Segoe UI Semibold", 16f * S, GraphicsUnit.Pixel),
                                    Location = new Point(pad, pad), Size = new Size(w, (int)(26 * S)) };
            var sub = new Label { Text = "You have " + current + ". Updating keeps your settings.", ForeColor = Theme.Dim,
                                  Location = new Point(pad, pad + (int)(30 * S)), Size = new Size(w, (int)(18 * S)) };
            var head = new Label { Text = "WHAT'S NEW", Font = new Font("Segoe UI Semibold", 10f * S, GraphicsUnit.Pixel), ForeColor = Theme.Dim,
                                   Location = new Point(pad, pad + (int)(60 * S)), Size = new Size(w, (int)(16 * S)) };
            var notes = new TextBox { Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, BorderStyle = BorderStyle.None,
                                      BackColor = Theme.Card, ForeColor = Theme.Text, Text = Clean(rel.Notes), TabStop = false,
                                      Location = new Point(pad, pad + (int)(80 * S)), Size = new Size(w, (int)(150 * S)) };
            var link = new LinkLabel { Text = "Full changelog on GitHub", LinkColor = Theme.Link, ActiveLinkColor = Theme.UpdateBtn, VisitedLinkColor = Theme.Link,
                                       LinkBehavior = LinkBehavior.HoverUnderline, AutoSize = true, Location = new Point(pad, pad + (int)(238 * S)) };
            link.LinkClicked += delegate { try { Process.Start(rel.PageUrl); } catch { } };
            status = new Label { ForeColor = Theme.Dim, Location = new Point(pad, pad + (int)(258 * S)), Size = new Size(w, (int)(18 * S)) };
            int bh = (int)(32 * S), bw = (int)(120 * S), by = ClientSize.Height - pad - bh;
            bLater = Flat("Later", Theme.Card, new Rectangle(ClientSize.Width - pad - bw, by, bw, bh));
            bUpdate = Flat("Update now", Theme.UpdateBtn, new Rectangle(ClientSize.Width - pad - bw * 2 - (int)(8 * S), by, bw, bh));
            bLater.Click += delegate { Close(); };
            bUpdate.Click += delegate { StartUpdate(); };
            Controls.AddRange(new Control[] { title, sub, head, notes, link, status, bUpdate, bLater });
            AcceptButton = bUpdate;
            CancelButton = bLater;
        }
        protected override void OnHandleCreated(EventArgs e) { base.OnHandleCreated(e); Theme.RoundCorners(this); }

        static Button Flat(string text, Color bg, Rectangle r)
        {
            var b = new Button { Text = text, FlatStyle = FlatStyle.Flat, BackColor = bg, ForeColor = bg == Theme.Card ? Theme.Text : Theme.On(bg), Bounds = r, Cursor = Cursors.Hand };
            b.FlatAppearance.BorderSize = 0;
            return b;
        }

        // Release notes are Markdown; show them as plain text.
        static string Clean(string md)
        {
            if (string.IsNullOrEmpty(md)) return "(no notes for this release)";
            var lines = md.Replace("\r\n", "\n").Split('\n')
                          .Select(l => System.Text.RegularExpressions.Regex.Replace(l, @"^#+\s*", "").Replace("**", "").Replace("`", ""));
            return string.Join("\r\n", lines.ToArray()).Trim();
        }

        void StartUpdate()
        {
            bUpdate.Enabled = bLater.Enabled = false;
            status.ForeColor = Theme.Dim;
            new Thread(delegate ()
            {
                try
                {
                    string[] files = Updater.Download(rel, s => app.RunOnUi(delegate { status.Text = s; }));
                    app.RunOnUi(delegate { Launch(files[0], files[1]); });
                }
                catch (Exception ex)
                {
                    app.RunOnUi(delegate { status.Text = ex.Message; status.ForeColor = Theme.WarnText; bUpdate.Enabled = bLater.Enabled = true; });
                }
            }) { IsBackground = true }.Start();
        }

        // The installed LoopMedic.exe (admin-only folder) does the rest as admin: copies both files into an
        // admin-only staging folder, checks the signature and version again there, then runs the new installer.
        void Launch(string zip, string sig)
        {
            try
            {
                string exe = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "LoopMedic.exe");
                if (!File.Exists(exe)) throw new FileNotFoundException("LoopMedic.exe isn't next to the tray app - run Install.bat from the download instead.");
                Process.Start(new ProcessStartInfo(exe, "--apply-update --package \"" + zip + "\" --sig \"" + sig + "\"") { Verb = "runas", UseShellExecute = true });
                status.Text = "Installing - LoopMedic restarts in a moment. You can close this.";
                bLater.Text = "Close";
                bLater.Enabled = true;
            }
            catch (System.ComponentModel.Win32Exception)
            {
                status.Text = "Update cancelled - Windows didn't get admin permission.";
                status.ForeColor = Theme.WarnText;
                bUpdate.Enabled = bLater.Enabled = true;
            }
            catch (Exception ex)
            {
                status.Text = ex.Message;
                status.ForeColor = Theme.WarnText;
                bUpdate.Enabled = bLater.Enabled = true;
            }
        }
    }

    // Windows toast notifications. A desktop app needs an app ID registered under HKCU for them to show with a
    // name + icon and stay in the notification center. Any failure (older Windows, policy) returns false and the
    // caller falls back to a tray balloon.
    static class Toast
    {
        const string AppId = "LoopMedic.Tray";
        static bool registered, broken;

        static readonly List<object> clickable = new List<object>();   // kept alive, or Windows can't report the click

        public static bool Show(string title, string text, bool stayUntilDismissed, Action onClick = null)
        {
            if (broken) return false;
            try { Register(); ShowCore(title, text, stayUntilDismissed, onClick); return true; }
            catch { broken = true; return false; }
        }

        static void Register()
        {
            if (registered) return;
            registered = true;
            try
            {
                string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LoopMedic");
                Directory.CreateDirectory(dir);
                string png = Path.Combine(dir, "loopmedic-icon.png");
                using (var bmp = TrayContext.Shield(64, "ARMED")) bmp.Save(png, System.Drawing.Imaging.ImageFormat.Png);
                using (var k = Microsoft.Win32.Registry.CurrentUser.CreateSubKey(@"Software\Classes\AppUserModelId\" + AppId))
                {
                    k.SetValue("DisplayName", "LoopMedic");
                    k.SetValue("IconUri", png);
                }
            }
            catch { }
        }

        // Kept separate so a missing WinRT (very old Windows) fails here, inside Show's try, not at startup.
        [System.Runtime.CompilerServices.MethodImpl(System.Runtime.CompilerServices.MethodImplOptions.NoInlining)]
        static void ShowCore(string title, string text, bool stay, Action onClick)
        {
            string x = "<toast" + (stay ? " scenario='reminder'" : "") + "><visual><binding template='ToastGeneric'>" +
                       "<text>" + System.Security.SecurityElement.Escape(title) + "</text>" +
                       "<text>" + System.Security.SecurityElement.Escape(text) + "</text></binding></visual>" +
                       (stay ? "<actions><action activationType='system' arguments='dismiss' content=''/></actions>" : "") + "</toast>";
            var xml = new Windows.Data.Xml.Dom.XmlDocument();
            xml.LoadXml(x);
            Windows.UI.Notifications.ToastNotificationManager.CreateToastNotifier(AppId).Show(Clickable(new Windows.UI.Notifications.ToastNotification(xml), onClick));
        }
        static Windows.UI.Notifications.ToastNotification Clickable(Windows.UI.Notifications.ToastNotification n, Action onClick)
        {
            if (onClick != null) { n.Activated += delegate { onClick(); }; clickable.Add(n); }
            return n;
        }
    }

    class TripForm : Form
    {
        readonly TrayContext app;
        readonly float S;
        readonly bool isTest;
        readonly string title, reason;
        public readonly string TripId;   // the trip this pop-up was opened for
        readonly DateTime deadline;
        readonly double total;
        readonly System.Windows.Forms.Timer t = new System.Windows.Forms.Timer();
        readonly List<Btn> buttons = new List<Btn>();
        Btn hover;
        bool acted;

        public TripForm(TrayContext app, Status st)
        {
            this.app = app;
            S = Theme.Scale();
            isTest = st.TripKind == "test" || st.State == "TEST";
            TripId = st.TripId;
            string what = st.Cooler.ToUpperInvariant();
            title = isTest ? "TEST: SIMULATED " + what + " FAILURE" : st.TripKind == "cpu" ? "CPU TEMPERATURE LIMIT REACHED" : what + " FAILURE DETECTED";
            reason = st.TripReason ?? "";
            deadline = st.TripDeadline ?? DateTime.Now.AddSeconds(15);
            total = Math.Max(1, (deadline - DateTime.Now).TotalSeconds);
            FormBorderStyle = FormBorderStyle.None;
            TopMost = true;
            ShowInTaskbar = true;
            Text = "LoopMedic - " + title;
            BackColor = Theme.Bg;
            DoubleBuffered = true;
            Width = (int)(500 * S);
            Height = (int)(242 * S);
            // Near the top of the main screen, not the middle: Windows' own "You're about to be signed out" box
            // (from the backup shutdown) always sits in the middle and would cover this one.
            StartPosition = FormStartPosition.Manual;
            var wa = Screen.PrimaryScreen.WorkingArea;
            Location = new Point(wa.Left + (wa.Width - Width) / 2, wa.Top + Math.Max((int)(24 * S), wa.Height / 12));
            t.Interval = 200;
            t.Tick += delegate { Invalidate(); if (DateTime.Now > deadline.AddSeconds(3) && isTest) Close(); };
            t.Start();
            MouseMove += (s, e) => { var h = buttons.FirstOrDefault(b => b.Rect.Contains(e.Location)); if (h != hover) { hover = h; Cursor = h != null ? Cursors.Hand : Cursors.Default; Invalidate(); } };
            MouseClick += (s, e) => { var b = buttons.FirstOrDefault(x => x.Rect.Contains(e.Location)); if (b != null && !acted) b.Click(); };
            Shown += delegate { SystemSounds.Hand.Play(); };
        }
        protected override void OnHandleCreated(EventArgs e) { base.OnHandleCreated(e); Theme.RoundCorners(this); }
        protected override void OnFormClosed(FormClosedEventArgs e) { t.Stop(); base.OnFormClosed(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            var g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;
            buttons.Clear();
            float W = Width, pad = 22 * S;
            Color accent = isTest ? Theme.Blue : Theme.Red;
            double left = Math.Max(0, (deadline - DateTime.Now).TotalSeconds);

            using (var band = new SolidBrush(accent)) g.FillRectangle(band, 0, 0, W, 6 * S);
            using (var fT = new Font("Segoe UI Semibold", 20f * S, GraphicsUnit.Pixel))
            using (var fR = new Font("Segoe UI", 13f * S, GraphicsUnit.Pixel))
            using (var fC = new Font("Segoe UI Semibold", 15f * S, GraphicsUnit.Pixel))
            using (var fB = new Font("Segoe UI Semibold", 13f * S, GraphicsUnit.Pixel))
            using (var fS = new Font("Segoe UI", 11.5f * S, GraphicsUnit.Pixel))
            using (var bA = new SolidBrush(accent))
            using (var bText = new SolidBrush(Theme.Text))
            using (var bDim = new SolidBrush(Theme.Dim))
            {
                float y = 24 * S;
                g.DrawString("⚠  " + title, fT, bA, pad, y); y += 36 * S;
                g.DrawString(reason, fR, bText, new RectangleF(pad, y, W - pad * 2, 40 * S)); y += 40 * S;

                string cd;
                if (isTest) cd = left > 0 ? "A real trip would shut down in " + Math.Ceiling(left) + " s" : "Test finished - nothing shut down.";
                else if (acted) cd = "OK";
                else cd = left > 0 ? "Powering off in " + Math.Ceiling(left) + " s" : "Powering off…";
                g.DrawString(cd, fC, bText, pad, y); y += 30 * S;

                var bar = new RectangleF(pad, y, W - pad * 2, 6 * S);
                using (var bb = new SolidBrush(Theme.Card)) using (var bp = Theme.Rounded(bar, 3 * S)) g.FillPath(bb, bp);
                var fill = new RectangleF(bar.X, bar.Y, (float)(bar.Width * left / total), bar.Height);
                if (fill.Width > 6 * S) using (var fp = Theme.Rounded(fill, 3 * S)) g.FillPath(bA, fp);
                y += 22 * S;

                float bh = 38 * S;
                if (isTest)
                {
                    AddButton(g, new RectangleF(W - pad - 160 * S, y, 160 * S, bh), "Close", delegate { acted = true; app.CancelShutdown(true, TripId); Close(); }, fB, Theme.Blue, Theme.On(Theme.Blue));
                }
                else
                {
                    AddButton(g, new RectangleF(pad, y, 170 * S, bh), "Shut down now", delegate { acted = true; app.ShutdownNow(TripId); }, fB, Theme.Red, Theme.On(Theme.Red));
                    AddButton(g, new RectangleF(W - pad - 190 * S, y, 190 * S, bh), "Cancel shutdown", delegate { acted = true; app.CancelShutdown(false, TripId); Close(); }, fB, Theme.Card, Theme.Text);
                }
                y += bh + 10 * S;
                g.DrawString(isTest ? "This was only a test of the pop-up." : "No choice = the PC powers off to protect the hardware.", fS, bDim, pad, y);
            }
        }

        void AddButton(Graphics g, RectangleF r, string text, Action click, Font f, Color bg, Color fg)
        {
            buttons.Add(new Btn { Rect = r, Text = text, Click = click });
            bool hot = hover != null && hover.Text == text;
            using (var bb = new SolidBrush(hot ? ControlPaint.Light(bg, 0.15f) : bg)) using (var p = Theme.Rounded(r, 7 * S)) g.FillPath(bb, p);
            using (var sf = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
            using (var tb = new SolidBrush(fg)) g.DrawString(text, f, tb, r, sf);
        }
    }
}
