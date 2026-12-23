// LoopMedic - powers the PC off if the AIO pump stops or the CPU overheats.
// by Jake, (c) 2026. See LICENSE.
//
// One program, three jobs (all run as SYSTEM from the "LoopMedic" scheduled task):
//   LoopMedic.exe                 supervisor: runs the watchdog and restarts it within seconds if it
//                                 exits or stops responding (the task restarts the supervisor itself)
//   LoopMedic.exe --worker        the watchdog: reads sensors every PollSeconds, decides, writes status.json
//   LoopMedic.exe --poweroff ...  countdown + forced power-off, started by the watchdog on a trip. It is its
//                                 own process so a stuck sensor read can't delay it.
//
// Sensors come from LibreHardwareMonitorLib (needs the PawnIO driver). USB cooler links are never
// touched - the cooler's own app (CAM, iCUE...) keeps them. The tray app (LoopMedicTray.exe, runs as the
// user) only reads status.json and drops small request files in control\ (pause / test / cancel /
// power off now / heartbeat). Those files are only ever parsed as dates - never run.
//
// Testing switches (worker): --dry-run --once --duration N --simulate-pump N --simulate-healthy S
//   --simulate-stall N --simulate-sleep N [--simulate-sleep-at S] --simulate-busy N [--simulate-busy-at S] --fake-sensors FILE --root DIR --no-eventlog
//   --selftest-interval-hours H --selftest-min-uptime S --crash-after S --hang-after S

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;

[assembly: AssemblyTitle("LoopMedic")]
[assembly: AssemblyDescription("LoopMedic watchdog - powers the PC off if the AIO pump stops or the CPU overheats")]
[assembly: AssemblyCompany("Jake")]
[assembly: AssemblyCopyright("(c) 2026 Jake")]
[assembly: AssemblyVersion("2.5.6.0")]

namespace LoopMedic
{
    // ------------------------------------------------------------------ options
    class Options
    {
        public string Mode = "supervise";     // supervise | worker | poweroff | testmail | applyupdate
        public string Root;
        public bool DryRun, Once, NoEventLog, SelfTestRun, RootGiven, AllowDowngrade, ApplyDryRun;
        public string Package, Signature, TestKey;   // --apply-update
        public int NpClearSeconds = 120;   // healthy this long before "Protecting again" (tests make it short)
        public int StuckSeconds = 600;     // a reading that hasn't changed this long (pump: 3x) counts as stuck (tests make it short)
        public int BoardLookSeconds = 30;  // ASUS second sensor chip: how long to look for spinning fans after a start (tests make it short)
        public int FanStopSeconds = 60, FanCoolStopSeconds = 900, FanHotStopSeconds = 120;   // dead case-fan warning thresholds (tests make them short)
        public double FanLearnDays = 2.0;   // zero-RPM learning period (tests make it short)
        public int Duration, SimulateStall, SimulateSleep, SimulateSleepAt = 10, SimulateBusy, SimulateBusyAt = 10, SimulateHealthy, Delay = 30, CrashAfter, HangAfter, Parent;
        public double SimulatePump = -1, SelfTestIntervalHours = 24 * 30, SelfTestMinUptime = 600, CheckupMinDays = Checkup.MinDays;
        public string FakeSensors, TripStarted, TripId, Reason = "", Kind = "pump";
        public List<string> PassThrough = new List<string>();   // what the supervisor hands to the worker

        public static Options Parse(string[] a)
        {
            var o = new Options();
            o.Root = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
            for (int i = 0; i < a.Length; i++)
            {
                string k = a[i].ToLowerInvariant();
                Func<string> next = delegate { i++; return i < a.Length ? a[i] : ""; };
                bool pass = true;
                switch (k)
                {
                    case "--worker": o.Mode = "worker"; pass = false; break;
                    case "--supervise": o.Mode = "supervise"; pass = false; break;
                    case "--poweroff": o.Mode = "poweroff"; pass = false; break;
                    case "--parent": o.Parent = ParseInt(next()); pass = false; break;
                    case "--root": o.Root = next(); o.RootGiven = true; o.PassThrough.Add(k); o.PassThrough.Add(o.Root); pass = false; break;
                    case "--dry-run": o.DryRun = true; break;
                    case "--test-mail": o.Mode = "testmail"; pass = false; break;
                    case "--apply-update": o.Mode = "applyupdate"; pass = false; break;
                    case "--package": o.Package = next(); pass = false; break;
                    case "--sig": o.Signature = next(); pass = false; break;
                    case "--allow-downgrade": o.AllowDowngrade = true; pass = false; break;
                    case "--apply-dry-run": o.ApplyDryRun = true; pass = false; break;
                    case "--test-key": o.TestKey = next(); pass = false; break;
                    case "--once": o.Once = true; break;
                    case "--no-eventlog": o.NoEventLog = true; break;
                    case "--self-test": o.SelfTestRun = true; break;
                    case "--duration": o.Duration = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--simulate-stall": o.SimulateStall = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--simulate-sleep": o.SimulateSleep = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--simulate-sleep-at": o.SimulateSleepAt = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--simulate-busy": o.SimulateBusy = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--simulate-busy-at": o.SimulateBusyAt = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--simulate-healthy": o.SimulateHealthy = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--simulate-pump": o.SimulatePump = ParseDouble(next(), -1); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--crash-after": o.CrashAfter = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--np-clear-seconds": o.NpClearSeconds = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--board-look-seconds": o.BoardLookSeconds = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--stuck-seconds": o.StuckSeconds = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--fan-stop-seconds": o.FanStopSeconds = Math.Max(2, ParseInt(next())); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--fan-cool-stop-seconds": o.FanCoolStopSeconds = Math.Max(2, ParseInt(next())); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--fan-hot-stop-seconds": o.FanHotStopSeconds = Math.Max(2, ParseInt(next())); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--fan-learn-days": o.FanLearnDays = Math.Max(0, ParseDouble(next(), o.FanLearnDays)); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--hang-after": o.HangAfter = ParseInt(next()); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--fake-sensors": o.FakeSensors = next(); o.PassThrough.Add(k); o.PassThrough.Add(o.FakeSensors); pass = false; break;
                    case "--selftest-interval-hours": o.SelfTestIntervalHours = ParseDouble(next(), o.SelfTestIntervalHours); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--selftest-min-uptime": o.SelfTestMinUptime = ParseDouble(next(), o.SelfTestMinUptime); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--checkup-min-days": o.CheckupMinDays = ParseDouble(next(), o.CheckupMinDays); o.PassThrough.Add(k); o.PassThrough.Add(a[i]); pass = false; break;
                    case "--delay": o.Delay = ParseInt(next()); pass = false; break;
                    case "--trip-started": o.TripStarted = next(); pass = false; break;
                    case "--trip-id": o.TripId = next(); pass = false; break;
                    case "--reason": o.Reason = next(); pass = false; break;
                    case "--kind": o.Kind = next(); pass = false; break;
                    default: pass = false; break;
                }
                if (pass) o.PassThrough.Add(k);
            }
            if (o.FakeSensors != null) o.NoEventLog = true;   // tests never write to the real Event Viewer
            return o;
        }
        public static int ParseInt(string s) { int v; return int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out v) ? v : 0; }
        public static double ParseDouble(string s, double d) { double v; return double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out v) ? v : d; }
    }

    static class Program
    {
        public const string Version = "2.5.6";
        public static Options Opt;

        static int Main(string[] args)
        {
            Opt = Options.Parse(args);
            Paths.Init(Opt.Root);
            Events.Enabled = !Opt.NoEventLog;
            try
            {
                if (Opt.Mode == "testmail") return Mail.TestNow(Paths.Root);
                if (Opt.Mode == "applyupdate") return ApplyUpdate.Run(Opt);
                Clock.RaisePriority();   // the power-off countdown, the watchdog and its supervisor
                if (Opt.Mode == "poweroff") return PowerOff.Run(Opt);
                if (Opt.Mode == "worker" || Opt.Once) return Watchdog.Run(Opt);
                return Supervisor.Run(Opt);
            }
            catch (Exception e)
            {
                Log.Write("FATAL (" + Opt.Mode + "): " + e);
                return 1;
            }
        }
    }

    static class Paths
    {
        public static string Root, Log, Status, Control, Config, CpuLimits, SelfTest, LastPowerOff, Diagnostics, Exe;
        public static void Init(string root)
        {
            Root = root;
            Log = Path.Combine(root, "loopmedic.log");
            Status = Path.Combine(root, "status.json");
            Control = Path.Combine(root, "control");
            Config = Path.Combine(root, "config.json");
            CpuLimits = Path.Combine(root, "cpu-limits.json");
            SelfTest = Path.Combine(root, "selftest.json");
            LastPowerOff = Path.Combine(root, "last-poweroff.json");
            Diagnostics = Path.Combine(root, "diagnostics.json");
            Exe = Assembly.GetExecutingAssembly().Location;
        }
    }

    // ------------------------------------------------------------------ clock
    // Durations ("pump low for 10 s") use a monotonic clock: a clock change (daylight saving, internet time
    // sync, someone setting the time) must never delay a trip. Wall time is only used for display and for
    // dates written by the tray. Tests can shift the wall clock to prove that.
    static class Clock
    {
        static readonly Stopwatch sw = Stopwatch.StartNew();
        public static double OffsetSeconds;
        public static double Mono { get { return sw.Elapsed.TotalSeconds; } }
        public static DateTime Now { get { return DateTime.Now.AddSeconds(OffsetSeconds); } }

        // Total time this PC has spent asleep or hibernating since boot. GetTickCount64 counts sleep and
        // QueryUnbiasedInterruptTime doesn't, so the difference grows only while the PC sleeps. That tells a real
        // sleep apart from a long gap caused by a busy PC, which must never reset the trip timers.
        [DllImport("kernel32.dll")] static extern ulong GetTickCount64();
        [DllImport("kernel32.dll")] static extern bool QueryUnbiasedInterruptTime(out ulong unbiased100ns);
        public static double SimulatedSleepSeconds;   // tests: --simulate-sleep adds to it
        public static double AsleepTotal
        {
            get
            {
                ulong unbiased;
                if (!QueryUnbiasedInterruptTime(out unbiased)) return SimulatedSleepSeconds;
                return GetTickCount64() / 1000.0 - unbiased / 1e7 + SimulatedSleepSeconds;
            }
        }

        // Run ahead of ordinary programs. Windows starts scheduled tasks below normal priority, so a game or a
        // job using every core could hold the watchdog up for 20 s or more - just when the CPU runs hottest.
        // LoopMedic needs only a sliver of CPU, so High costs nothing.
        public static void RaisePriority()
        {
            try { Process.GetCurrentProcess().PriorityClass = ProcessPriorityClass.High; } catch { }
        }
    }

    // ------------------------------------------------------------------ log + event viewer
    static class Log
    {
        static readonly object gate = new object();
        public static void Write(string text) { Write(text, ""); }
        public static void Write(string text, string prefix)
        {
            string line = Clock.Now.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) + "  " + prefix + text;
            lock (gate)
            {
                for (int attempt = 0; attempt < 5; attempt++)
                {
                    try
                    {
                        var fi = new FileInfo(Paths.Log);
                        if (fi.Exists && fi.Length > 1024 * 1024)   // keeps at most ~2 MB: loopmedic.log + loopmedic.log.old
                        {
                            try { File.Copy(Paths.Log, Paths.Log + ".old", true); File.WriteAllText(Paths.Log, ""); } catch { }
                        }
                        using (var fs = new FileStream(Paths.Log, FileMode.Append, FileAccess.Write, FileShare.ReadWrite | FileShare.Delete))
                        using (var w = new StreamWriter(fs, new UTF8Encoding(false))) w.WriteLine(line);
                        break;
                    }
                    catch { Thread.Sleep(50); }
                }
            }
            try { Console.WriteLine(line); } catch { }
        }
    }

    // Windows Event Viewer > Windows Logs > Application, source "LoopMedic".
    static class Events
    {
        public static bool Enabled = true;
        public const int Started = 1000, Degraded = 1001, Normal = 1002, Tripped = 1010, Cancelled = 1011,
                         PoweringOff = 1012, TestTrip = 1013, SelfTestOk = 1020, SelfTestFailed = 1021,
                         Restarted = 1030, PumpSlow = 1040, LastPowerOff = 1050;
        public static void Info(int id, string msg) { Write(id, msg, EventLogEntryTypeShim.Information); }
        public static void Warn(int id, string msg) { Write(id, msg, EventLogEntryTypeShim.Warning); }
        public static void Error(int id, string msg) { Write(id, msg, EventLogEntryTypeShim.Error); }
        static void Write(int id, string msg, EventLogEntryTypeShim type)
        {
            if (!Enabled) return;
            try
            {
                if (msg.Length > 30000) msg = msg.Substring(0, 30000);
                EventLog.WriteEntry("LoopMedic", msg, (EventLogEntryType)(int)type, id);
            }
            catch { }   // source missing / no rights: the log file still has it
        }
        enum EventLogEntryTypeShim { Error = 1, Warning = 2, Information = 4 }
    }

    // ------------------------------------------------------------------ small helpers
    static class Json
    {
        public static readonly JavaScriptSerializer Ser = new JavaScriptSerializer();
        public static Dictionary<string, object> ReadFile(string path, int maxBytes)
        {
            try
            {
                var fi = new FileInfo(path);
                if (!fi.Exists || fi.Length > maxBytes) return null;
                string s;
                using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (var r = new StreamReader(fs)) s = r.ReadToEnd();
                return Ser.DeserializeObject(s) as Dictionary<string, object>;
            }
            catch { return null; }
        }
        public static double? Num(Dictionary<string, object> d, string k)
        {
            object o;
            if (d == null || !d.TryGetValue(k, out o) || o == null || o is bool) return null;
            try { double v = Convert.ToDouble(o, CultureInfo.InvariantCulture); return double.IsNaN(v) ? (double?)null : v; } catch { return null; }
        }
        public static string Str(Dictionary<string, object> d, string k)
        {
            object o;
            return d != null && d.TryGetValue(k, out o) && o != null ? Convert.ToString(o, CultureInfo.InvariantCulture) : null;
        }
        public static bool Bool(Dictionary<string, object> d, string k)
        {
            object o;
            return d != null && d.TryGetValue(k, out o) && o is bool && (bool)o;
        }
        public static DateTime? Date(Dictionary<string, object> d, string k)
        {
            string s = Str(d, k);
            DateTime t;
            if (s != null && DateTime.TryParse(s, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out t)) return t.ToLocalTime();
            return null;
        }
        public static void WriteAtomic(string path, object value)
        {
            string tmp = path + ".tmp";
            File.WriteAllText(tmp, Ser.Serialize(value));
            if (File.Exists(path)) File.Replace(tmp, path, null); else File.Move(tmp, path);
        }
        public static string Iso(DateTime t) { return t.ToString("o", CultureInfo.InvariantCulture); }
        // temp file written straight through to the disk -> swapped in: after a power cut it's the old file or the new one
        public static void WriteDurable(string path, string text)
        {
            string tmp = path + ".tmp";
            try
            {
                byte[] b = new UTF8Encoding(false).GetBytes(text);
                using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None, 4096, FileOptions.WriteThrough))
                { fs.Write(b, 0, b.Length); fs.Flush(true); }
                if (File.Exists(path)) File.Replace(tmp, path, null); else File.Move(tmp, path);
            }
            catch
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                throw;
            }
        }
    }

    // Reads a date out of a small request file in control\. Anything odd -> null. Also returns the file's
    // write time (requests are checked against when they were made).
    static class Control
    {
        public static DateTime? Read(string name, string field, out DateTime written)
        {
            written = DateTime.MinValue;
            string p = Path.Combine(Paths.Control, name);
            try
            {
                var fi = new FileInfo(p);
                if (!fi.Exists || fi.Length > 4096 || (fi.Attributes & FileAttributes.ReparsePoint) != 0) return null;
                written = fi.LastWriteTime.AddSeconds(Clock.OffsetSeconds);
                return Json.Date(Json.ReadFile(p, 4096), field);
            }
            catch { return null; }
        }
        public static DateTime? Read(string name, string field) { DateTime w; return Read(name, field, out w); }
        public static Dictionary<string, object> ReadDoc(string name)
        {
            string p = Path.Combine(Paths.Control, name);
            try { var fi = new FileInfo(p); return fi.Exists && fi.Length <= 4096 && (fi.Attributes & FileAttributes.ReparsePoint) == 0 ? Json.ReadFile(p, 4096) : null; }
            catch { return null; }
        }
        // The tray's check-in also names its version (tray.json). Only a plain x.y.z is taken; anything else
        // reads as "unknown", so nothing a user writes there reaches the log as-is.
        public static string TrayVersion()
        {
            string p = Path.Combine(Paths.Control, "tray.json");
            try
            {
                var fi = new FileInfo(p);
                if (!fi.Exists || fi.Length > 4096 || (fi.Attributes & FileAttributes.ReparsePoint) != 0) return null;
                string v = Json.Str(Json.ReadFile(p, 4096), "version");
                if (v == null) return "older than 2.4.1";
                return Regex.IsMatch(v, "^[0-9]{1,4}\\.[0-9]{1,4}\\.[0-9]{1,4}$") ? v : "unknown";
            }
            catch { return null; }
        }
        // Cancel / "power off now" count only for the trip they name (the tripId the tray copied from status.json),
        // and never when dated more than 5 s ahead. Without this, a request dated in the future (a clock that was
        // ahead when Cancel was pressed, a time change, or a hand-made file) would cancel later, real trips.
        public static bool ForTrip(string name, string tripId) { return ForTripAt(Path.Combine(Paths.Control, name), tripId); }
        // The watchdog's own "power off now" (hotter, faster) for the helper. It lives in the admin-only install
        // folder, NOT in control\: SYSTEM never writes into the folder users can change, so a user can't redirect
        // that write somewhere else (by emptying control\ and turning it into a link).
        public static string NowPath { get { return Path.Combine(Paths.Root, "poweroff-now.json"); } }
        public static bool ForTripAt(string p, string tripId)
        {
            if (string.IsNullOrEmpty(tripId)) return false;
            try
            {
                var fi = new FileInfo(p);
                if (!fi.Exists || fi.Length > 4096 || (fi.Attributes & FileAttributes.ReparsePoint) != 0) return false;
                var d = Json.ReadFile(p, 4096);
                if (d == null || Json.Str(d, "tripId") != tripId) return false;
                DateTime? at = Json.Date(d, "at");
                return at.HasValue && at.Value.ToUniversalTime() <= Clock.Now.ToUniversalTime().AddSeconds(5);
            }
            catch { return false; }
        }
        // control\ is where the tray app checks in and drops requests. If it's missing (deleted, or a hand-made
        // install folder), recreate it with the installer's permissions: Users may create files in it and change
        // or delete those files, but not delete, rename or re-attribute the folder itself. Without it the tray
        // can't check in, and every trip would also show the plain msg.exe fallback box.
        public static void EnsureFolder()
        {
            try
            {
                if (Directory.Exists(Paths.Control)) return;
                Directory.CreateDirectory(Paths.Control);
                var sec = Directory.GetAccessControl(Paths.Control);
                var users = new System.Security.Principal.SecurityIdentifier(System.Security.Principal.WellKnownSidType.BuiltinUsersSid, null);
                sec.AddAccessRule(new System.Security.AccessControl.FileSystemAccessRule(users,
                    System.Security.AccessControl.FileSystemRights.ReadAndExecute | System.Security.AccessControl.FileSystemRights.CreateFiles,
                    System.Security.AccessControl.InheritanceFlags.None,
                    System.Security.AccessControl.PropagationFlags.None, System.Security.AccessControl.AccessControlType.Allow));
                sec.AddAccessRule(new System.Security.AccessControl.FileSystemAccessRule(users,
                    System.Security.AccessControl.FileSystemRights.Modify,
                    System.Security.AccessControl.InheritanceFlags.ObjectInherit,
                    System.Security.AccessControl.PropagationFlags.InheritOnly, System.Security.AccessControl.AccessControlType.Allow));
                Directory.SetAccessControl(Paths.Control, sec);
                Log.Write("control folder was missing - recreated it (Users: add and change files).");
            }
            catch (Exception e) { Log.Write("control folder is missing and couldn't be recreated: " + e.Message); }
        }
        public static void WriteNow(DateTime at, string tripId)
        {
            try { Json.WriteAtomic(NowPath, new Dictionary<string, object> { { "at", Json.Iso(at) }, { "tripId", tripId } }); }
            catch (Exception e) { Log.Write("Couldn't hand \"power off now\" to the helper: " + e.Message); }
        }
    }

    // ------------------------------------------------------------------ power-off privilege
    static class Native
    {
        [DllImport("ntdll.dll")] public static extern int RtlAdjustPrivilege(int privilege, bool enable, bool currentThread, out bool wasEnabled);
        [DllImport("ntdll.dll")] public static extern int NtShutdownSystem(int action);   // 2 = ShutdownPowerOff
        public const int SeShutdownPrivilege = 19;

        // Can this process get the power-off right? Turns it on, then puts it back as it was.
        public static int CheckShutdownPrivilege()
        {
            if (FakeSensors.Active) return FakeSensors.PrivilegeFail ? unchecked((int)0xC0000061) : 0;
            bool was;
            int st = RtlAdjustPrivilege(SeShutdownPrivilege, true, false, out was);
            if (st == 0 && !was) { bool x; RtlAdjustPrivilege(SeShutdownPrivilege, false, false, out x); }
            return st;
        }
    }

    // ------------------------------------------------------------------ CPU limits table (cpu-limits.json)
    class CpuLimit
    {
        public string Family; public double TjMax; public bool RunsAtLimit; public double? HotSeconds;
        public double Trip { get { return RunsAtLimit ? TjMax : TjMax - 5; } }
    }
    static class CpuLimits
    {
        public static double Fallback = 95;
        static readonly List<KeyValuePair<Regex, CpuLimit>> table = new List<KeyValuePair<Regex, CpuLimit>>();
        public static void Load(string path)
        {
            var d = Json.ReadFile(path, 256 * 1024);
            if (d == null) return;
            Fallback = Json.Num(d, "fallbackTripC") ?? 95;
            object chips;
            if (!d.TryGetValue("chips", out chips) || !(chips is object[])) return;
            foreach (var c in (object[])chips)
            {
                var e = c as Dictionary<string, object>;
                if (e == null) continue;
                try
                {
                    var re = new Regex(Json.Str(e, "match") ?? "^$", RegexOptions.IgnoreCase);
                    table.Add(new KeyValuePair<Regex, CpuLimit>(re, new CpuLimit
                    {
                        Family = Json.Str(e, "family") ?? "?", TjMax = Json.Num(e, "tjmax") ?? 95,
                        RunsAtLimit = Json.Bool(e, "runsAtLimit"), HotSeconds = Json.Num(e, "hotSeconds")
                    }));
                }
                catch { }
            }
        }
        public static CpuLimit Lookup(string cpuName)
        {
            if (string.IsNullOrEmpty(cpuName)) return null;
            foreach (var kv in table) if (kv.Key.IsMatch(cpuName)) return kv.Value;
            return null;
        }
    }

    // ------------------------------------------------------------------ sensors
    class SensorInfo
    {
        public string Id, Name, Type, HardwareType, HardwareName;
        public Func<double?> Read;
        public SharedLock Lock;   // the lock this reading depends on (null = none)
        // Another program has kept that lock so long that this reading is old news.
        public bool Blocked { get { return Lock != null && Lock.BusyFor >= SharedLock.BlockedAfterSeconds; } }
    }

    // Monitoring programs take turns on the sensor chips with locks (mutexes) whose names they all know. The sensor
    // library waits only 10 ms for one, and if it's busy it skips the read WITHOUT an error and keeps the old value:
    // a hung program holding the lock would leave "2400 rpm" on screen with the pump stopped. So LoopMedic takes the
    // lock itself first, waits longer, and knows when it didn't get it. The library then takes the same lock again
    // (Windows lets the thread that has it do that), so nothing about the read itself changes.
    //   - The read is ALWAYS made, lock or not: this can only notice more than before, never read less.
    //   - The wait is short next to the 2 s poll, and the lock is held only for the read.
    class SharedLock
    {
        public const int WaitMs = 200;
        public const double BlockedAfterSeconds = 10;
        readonly Mutex mutex;
        double? missedSince;
        SharedLock(Mutex m) { mutex = m; }

        // null when it doesn't exist or can't be opened: then the reads work exactly as they do without it.
        public static SharedLock Open(string name)
        {
            try { return new SharedLock(Mutex.OpenExisting(name)); } catch { return null; }
        }

        // Seconds since the lock was first missed, 0 while we keep getting it.
        public double BusyFor { get { return missedSince.HasValue ? Clock.Mono - missedSince.Value : 0; } }

        public bool Enter()
        {
            bool got;
            try { got = mutex.WaitOne(WaitMs); }
            catch (AbandonedMutexException) { got = true; }   // its owner died holding it: it's ours now
            catch { got = false; }
            if (got) missedSince = null;
            else if (!missedSince.HasValue) missedSince = Clock.Mono;
            return got;
        }
        public void Exit() { try { mutex.ReleaseMutex(); } catch { } }
        public void Close() { try { mutex.Dispose(); } catch { } }
    }
    interface ISensorSource
    {
        void Update();
        List<SensorInfo> Sensors { get; }
        string Board { get; }                  // "ASUS ROG STRIX X670E-E GAMING WIFI"
        bool ReadController { get; set; }      // false = leave the board's embedded controller alone (see BoardFans)
        void Close();
    }

    // Test stand-in for the hardware: a JSON file the test rewrites while LoopMedic runs.
    //   { "cpuName": "...", "sensors": [ { "id", "name", "type": "Fan|Temperature", "hw": "SuperIO|Cpu", "value": 2400 } ],
    //     "clockOffsetSeconds": 0, "privilegeFail": false, "updateDelaySeconds": 0 }
    class FakeSensors : ISensorSource
    {
        public static bool Active, PrivilegeFail;
        readonly string path;
        readonly Dictionary<string, double?> values = new Dictionary<string, double?>();
        readonly List<SensorInfo> sensors = new List<SensorInfo>();
        // "boardLock" / "cpuLock": names of stand-in locks the test holds. Like the real library, a read that doesn't
        // get its lock keeps the old value and says nothing.
        SharedLock boardLock, cpuLock;
        public FakeSensors(string path)
        {
            this.path = path; Active = true; ReadController = true;
            var d = Json.ReadFile(path, 1024 * 1024);
            Board = d != null ? Json.Str(d, "boardName") ?? "" : "";
            string b = d != null ? Json.Str(d, "boardLock") : null, c = d != null ? Json.Str(d, "cpuLock") : null;
            if (b != null) boardLock = SharedLock.Open(b);
            if (c != null) cpuLock = SharedLock.Open(c);
            Load(true);
        }
        public List<SensorInfo> Sensors { get { return sensors; } }
        public string Board { get; private set; }
        public bool ReadController { get; set; }
        public void Close() { }
        public void Update()
        {
            boardHeld = boardLock == null || boardLock.Enter();
            cpuHeld = cpuLock == null || cpuLock.Enter();
            try { Load(false); }
            finally
            {
                if (boardLock != null && boardHeld) boardLock.Exit();
                if (cpuLock != null && cpuHeld) cpuLock.Exit();
            }
        }
        bool boardHeld = true, cpuHeld = true;
        void Load(bool first)
        {
            var d = Json.ReadFile(path, 1024 * 1024);
            if (d == null) return;   // mid-write: keep the last values
            if (!first && Json.Bool(d, "updateThrows")) throw new IOException("simulated sensor failure");
            Clock.OffsetSeconds = Json.Num(d, "clockOffsetSeconds") ?? 0;
            PrivilegeFail = Json.Bool(d, "privilegeFail");
            double delay = Json.Num(d, "updateDelaySeconds") ?? 0;
            if (!first && delay > 0) Thread.Sleep(TimeSpan.FromSeconds(delay));
            string cpu = Json.Str(d, "cpuName") ?? "";
            object arr;
            var seen = new HashSet<string>();
            if (d.TryGetValue("sensors", out arr) && arr is object[])
            {
                foreach (var o in (object[])arr)
                {
                    var s = o as Dictionary<string, object>;
                    if (s == null) continue;
                    string id = Json.Str(s, "id");
                    if (id == null) continue;
                    seen.Add(id);
                    bool isCpu = Json.Str(s, "hw") == "Cpu", needsLock = !isCpu || Json.Str(s, "type") == "Temperature";
                    if (!first && !ReadController && Json.Str(s, "hw") == "EmbeddedController") continue;
                    if (!first && needsLock && !(isCpu ? cpuHeld : boardHeld)) continue;   // skipped read: the old value stays
                    values[id] = Json.Num(s, "value");
                    if (first)
                    {
                        string hw = Json.Str(s, "hw") ?? "SuperIO";
                        string sid = id;
                        sensors.Add(new SensorInfo
                        {
                            Id = id, Name = Json.Str(s, "name") ?? id, Type = Json.Str(s, "type") ?? "Fan",
                            HardwareType = hw, HardwareName = hw == "Cpu" ? cpu : "Fake board",
                            Lock = !needsLock ? null : isCpu ? cpuLock : boardLock,
                            Read = delegate { double? v; return values.TryGetValue(sid, out v) ? v : null; }
                        });
                    }
                }
            }
            foreach (var k in values.Keys.ToList()) if (!seen.Contains(k)) values[k] = null;   // removed = not responding
            // "oneShot": { "<sensor id>": value } with a new "oneShotNonce" = that value for exactly ONE read
            // (a one-reading tach glitch), then back to the normal value.
            string nonce = Json.Str(d, "oneShotNonce");
            object os;
            if (!first && nonce != null && nonce != lastNonce && d.TryGetValue("oneShot", out os) && os is Dictionary<string, object>)
            {
                lastNonce = nonce;
                foreach (var kv in (Dictionary<string, object>)os)
                    if (values.ContainsKey(kv.Key)) values[kv.Key] = Json.Num((Dictionary<string, object>)os, kv.Key);
            }
        }
        string lastNonce;
    }

    // The real hardware, through LibreHardwareMonitorLib. Kept in its own class so the library is only
    // loaded when it's actually used (tests run without it).
    class LhmSensors : ISensorSource
    {
        readonly LibreHardwareMonitor.Hardware.Computer computer;
        readonly List<SensorInfo> sensors = new List<SensorInfo>();
        public string Board { get; private set; }
        public bool ReadController { get; set; }
        public LhmSensors()
        {
            ReadController = true;
            computer = new LibreHardwareMonitor.Hardware.Computer();
            computer.IsCpuEnabled = true;
            computer.IsMotherboardEnabled = true;
            computer.IsControllerEnabled = false;   // never touch USB cooler links (their app owns them)
            computer.Open();
            boardLock = SharedLock.Open("Global\\Access_ISABUS.HTP.Method");   // the motherboard's sensor chip
            cpuLock = SharedLock.Open("Global\\Access_PCI");                   // AMD CPU temperature
            ecLock = SharedLock.Open("Global\\Access_EC");                     // embedded controller (some ASUS boards)
            Update();
            foreach (var hw in computer.Hardware)
            {
                if (hw.HardwareType == LibreHardwareMonitor.Hardware.HardwareType.Motherboard) Board = hw.Name;
                Add(hw);
                foreach (var sub in hw.SubHardware) Add(sub);
            }
        }
        readonly SharedLock boardLock, cpuLock, ecLock;
        // The lock the library uses for this device (null = it doesn't use one: Intel CPUs, the board itself).
        SharedLock LockFor(LibreHardwareMonitor.Hardware.IHardware hw)
        {
            switch (hw.HardwareType)
            {
                case LibreHardwareMonitor.Hardware.HardwareType.SuperIO: return boardLock;
                case LibreHardwareMonitor.Hardware.HardwareType.EmbeddedController: return ecLock;
                case LibreHardwareMonitor.Hardware.HardwareType.Cpu:
                    return hw.Identifier.ToString().StartsWith("/amdcpu", StringComparison.OrdinalIgnoreCase) ? cpuLock : null;
            }
            return null;
        }

        void Add(LibreHardwareMonitor.Hardware.IHardware hw)
        {
            foreach (var s in hw.Sensors)
            {
                var sensor = s;
                sensors.Add(new SensorInfo
                {
                    Id = s.Identifier.ToString(), Name = s.Name, Type = s.SensorType.ToString(),
                    HardwareType = s.Hardware.HardwareType.ToString(), HardwareName = s.Hardware.Name,
                    // the CPU's load doesn't need the lock, only what is read from its sensors
                    Lock = s.SensorType == LibreHardwareMonitor.Hardware.SensorType.Load ? null : LockFor(s.Hardware),
                    Read = delegate
                    {
                        if (failed.Contains(sensor.Hardware)) return null;   // its update failed: unknown, not the old value
                        float? v = sensor.Value;
                        if (!v.HasValue || float.IsNaN(v.Value)) return null;
                        return Math.Round((double)v.Value, sensor.SensorType == LibreHardwareMonitor.Hardware.SensorType.Voltage ? 3 : 1);
                    }
                });
            }
        }
        public List<SensorInfo> Sensors { get { return sensors; } }
        // Each device on its own: one flaky device (it throws) can't stop the others being read. Its sensors read
        // "unknown" until it updates again, so the usual not-responding rules apply - never a frozen old value.
        readonly HashSet<LibreHardwareMonitor.Hardware.IHardware> failed = new HashSet<LibreHardwareMonitor.Hardware.IHardware>();
        public string Problem { get; private set; }
        public void Update()
        {
            failed.Clear();
            Problem = null;
            foreach (var hw in computer.Hardware)
            {
                One(hw);
                foreach (var sub in hw.SubHardware) One(sub);
            }
        }
        void One(LibreHardwareMonitor.Hardware.IHardware hw)
        {
            if (!ReadController && hw.HardwareType == LibreHardwareMonitor.Hardware.HardwareType.EmbeddedController) return;
            SharedLock l = LockFor(hw);
            bool held = l != null && l.Enter();
            try { hw.Update(); }   // with or without the lock, as before
            catch (Exception e)
            {
                failed.Add(hw);
                foreach (var sub in hw.SubHardware) failed.Add(sub);
                if (Problem == null) Problem = hw.Name + ": " + e.Message;
            }
            finally { if (held) l.Exit(); }
        }
        public void Close() { try { computer.Close(); } catch { } }
    }

    // ------------------------------------------------------------------ email alerts (optional, your own mail server)
    // mail.json next to config.json: off until "Enabled": true. Windows tells us when the file changes (no polling;
    // plus a cheap date check once a minute in case a change notice was missed). A plain-text password is encrypted
    // straight away (Windows DPAPI, this PC only) and the file is locked to SYSTEM + Administrators. A broken file is
    // logged and the previous settings stay in use. Emails are sent from a background thread with short timeouts:
    // a slow or dead mail server can never delay a trip or a power-off.
    static class Mail
    {
        class Settings
        {
            public bool SmtpEnabled, NtfyEnabled, DiscordEnabled, Monthly;
            public string Server, Security, User, Password, From, To;
            public int Port;
            public string NtfyServer, NtfyTopic, DiscordWebhook;
        }
        class Msg { public string Subject, Body; public bool Important; public int Attempt; public double NotBefore; }

        static readonly byte[] Entropy = Encoding.UTF8.GetBytes("LoopMedic mail v1");
        static string path;
        static Settings cur;
        static string curSig = "";
        static volatile bool changed;
        static double changedAt, lastDateCheck;
        static DateTime lastWrite = DateTime.MinValue;
        static FileSystemWatcher watcher;
        static readonly List<Msg> queue = new List<Msg>();
        static readonly AutoResetEvent wake = new AutoResetEvent(false);
        static readonly List<double> sentTimes = new List<double>();

        public static void Start(string root)
        {
            path = Path.Combine(root, "mail.json");
            Load();
            try
            {
                watcher = new FileSystemWatcher(root, "mail.json") { NotifyFilter = NotifyFilters.LastWrite | NotifyFilters.FileName | NotifyFilters.Size | NotifyFilters.CreationTime };
                FileSystemEventHandler h = delegate { changed = true; changedAt = Clock.Mono; };
                watcher.Changed += h; watcher.Created += h; watcher.Deleted += h;
                watcher.Renamed += delegate { changed = true; changedAt = Clock.Mono; };
                watcher.EnableRaisingEvents = true;
            }
            catch (Exception e) { Log.Write("Mail: can't watch mail.json for changes (" + e.Message + ") - it is checked once a minute instead."); }
            new Thread(Sender) { IsBackground = true, Name = "mail" }.Start();
        }

        // Called every poll: reload ~2 s after a change (the editor has finished saving), or when the once-a-minute
        // date check sees a change the watcher missed.
        public static void Poll(double now)
        {
            if (path == null) return;
            if (changed && now - changedAt >= 2) { changed = false; Load(); }
            else if (now - lastDateCheck >= 60)
            {
                lastDateCheck = now;
                DateTime w = File.Exists(path) ? File.GetLastWriteTimeUtc(path) : DateTime.MinValue;
                if (w != lastWrite) Load();
            }
        }

        public static bool On { get { return cur != null; } }
        public static bool MonthlyOn { get { var c = cur; return c != null && c.Monthly; } }

        public static void Send(string subject, string body, bool important)
        {
            if (cur == null) return;
            lock (queue) queue.Add(new Msg { Subject = "LoopMedic (" + Environment.MachineName + "): " + subject, Body = body, Important = important });
            wake.Set();
        }

        static void Load()
        {
            DateTime w = File.Exists(path) ? File.GetLastWriteTimeUtc(path) : DateTime.MinValue;
            lastWrite = w;
            if (w == DateTime.MinValue) { Set(null, "mail.json not found - email alerts off."); return; }
            Dictionary<string, object> d = null;
            for (int i = 0; i < 3 && d == null; i++)   // the editor may still hold the file for a moment
            {
                try
                {
                    var fi = new FileInfo(path);
                    if (fi.Length > 64 * 1024) { Log.Write("Mail: mail.json is too big - keeping the previous mail settings."); return; }
                    d = Json.Ser.DeserializeObject(File.ReadAllText(path)) as Dictionary<string, object>;
                    if (d == null) throw new Exception("not a JSON object");
                }
                catch (IOException) { Thread.Sleep(300); }
                catch (Exception e) { Log.Write("Mail: mail.json has a mistake (" + e.Message + ") - keeping the previous mail settings. Fix the file and save it again."); return; }
            }
            if (d == null) { Log.Write("Mail: couldn't read mail.json (in use) - will try again."); changed = true; changedAt = Clock.Mono; return; }

            // Plain-text secrets are encrypted at once (this PC only), and the file locked to SYSTEM + Administrators.
            bool rewrote = false;
            foreach (var pair in new[] {
                new[] { "Password", "PasswordProtected" },
                new[] { "NtfyTopic", "NtfyTopicProtected" },
                new[] { "DiscordWebhook", "DiscordWebhookProtected" } })
            {
                string plain = Json.Str(d, pair[0]) ?? "";
                if (plain.Length == 0) continue;
                try
                {
                    byte[] enc = System.Security.Cryptography.ProtectedData.Protect(Encoding.UTF8.GetBytes(plain), Entropy, System.Security.Cryptography.DataProtectionScope.LocalMachine);
                    d[pair[0]] = "";
                    d[pair[1]] = Convert.ToBase64String(enc);
                    rewrote = true;
                }
                catch (Exception e) { Log.Write("Mail: couldn't encrypt " + pair[0] + " in mail.json (" + e.Message + ")."); }
            }
            if (rewrote)
            {
                try { WritePretty(d); lastWrite = File.GetLastWriteTimeUtc(path); Log.Write("Mail: password encrypted in mail.json (only this PC can read it)."); }
                catch (Exception e) { Log.Write("Mail: couldn't save encrypted mail.json (" + e.Message + ")."); }
            }
            Lock();

            bool smtpOn = Json.Bool(d, "Enabled");
            bool ntfyOn = Json.Bool(d, "NtfyEnabled");
            bool discordOn = Json.Bool(d, "DiscordEnabled");
            if (!smtpOn && !ntfyOn && !discordOn) { Set(null, "Email alerts off (mail.json: \"Enabled\": false)."); return; }

            var s = new Settings
            {
                SmtpEnabled = smtpOn, NtfyEnabled = ntfyOn, DiscordEnabled = discordOn,
                Server = (Json.Str(d, "Server") ?? "").Trim(), Port = (int)(Json.Num(d, "Port") ?? 587),
                Security = (Json.Str(d, "Security") ?? "starttls").Trim().ToLowerInvariant(),
                User = (Json.Str(d, "Username") ?? "").Trim(), From = (Json.Str(d, "From") ?? "").Trim(), To = (Json.Str(d, "To") ?? "").Trim(),
                Monthly = Json.Bool(d, "MonthlyCheckup"),
                NtfyServer = (Json.Str(d, "NtfyServer") ?? "https://ntfy.sh").Trim().TrimEnd('/'),
                NtfyTopic = Unprotect(d, "NtfyTopicProtected", "NtfyTopic"),
                DiscordWebhook = Unprotect(d, "DiscordWebhookProtected", "DiscordWebhook")
            };
            if (s.From.Length == 0) s.From = s.User;
            s.Password = Unprotect(d, "PasswordProtected", "Password");

            string problem = null;
            if (smtpOn)
            {
                if (s.Server.Length == 0) problem = "\"Server\" is empty";
                else if (s.Port < 1 || s.Port > 65535) problem = "\"Port\" must be 1-65535";
                else if (s.To.Length == 0 || s.From.Length == 0) problem = "\"To\" and \"From\" (or \"Username\") are needed";
                else if (s.Security == "ssl" || s.Port == 465) problem = "port 465 / \"ssl\" isn't supported - use port 587 with \"Security\": \"starttls\"";
                else if (s.Security != "starttls" && s.Security != "none") problem = "\"Security\" must be \"starttls\" or \"none\"";
            }
            if (problem == null && ntfyOn)
            {
                if (!IsAllowedAlertUrl(s.NtfyServer, false)) problem = "\"NtfyServer\" must be https:// (or http://localhost / http://127.0.0.1)";
                else if (string.IsNullOrEmpty(s.NtfyTopic) || !Regex.IsMatch(s.NtfyTopic, "^[A-Za-z0-9._-]{1,128}$")) problem = "\"NtfyTopic\" must be 1-128 letters, digits, ., _, or -";
            }
            if (problem == null && discordOn)
            {
                if (!IsAllowedAlertUrl(s.DiscordWebhook, true)) problem = "\"DiscordWebhook\" must be a Discord webhook URL";
            }
            if (problem != null) { Log.Write("Mail: mail.json - " + problem + ". Keeping the previous mail settings."); return; }

            var summary = new List<string>();
            if (smtpOn)
            {
                string noLogin = "";
                if (s.Security == "none" && s.User.Length > 0)
                {
                    // A username/password over a plain connection would travel unencrypted: never sent. A local relay that
                    // needs no login still works; anything else should use port 587 with "Security": "starttls".
                    s.User = ""; s.Password = null;
                    noLogin = " Username and password NOT sent: \"Security\" is \"none\" (no encryption) - use port 587 with \"starttls\" if your server needs a login.";
                }
                summary.Add("Email alerts on: to " + s.To + " via " + s.Server + ":" + s.Port + " (" + s.Security + ")." + noLogin);
            }
            if (ntfyOn) summary.Add("ntfy on (" + s.NtfyServer + ").");
            if (discordOn) summary.Add("Discord webhook on.");
            Set(s, string.Join(" ", summary));
        }

        static string Unprotect(Dictionary<string, object> d, string protKey, string plainKey)
        {
            string prot = Json.Str(d, protKey) ?? "";
            if (prot.Length == 0) return "";
            try { return Encoding.UTF8.GetString(System.Security.Cryptography.ProtectedData.Unprotect(Convert.FromBase64String(prot), Entropy, System.Security.Cryptography.DataProtectionScope.LocalMachine)); }
            catch { Log.Write("Mail: the saved " + plainKey + " can't be read on this PC - type it into mail.json again (\"" + plainKey + "\": \"...\")."); return ""; }
        }

        static bool IsAllowedAlertUrl(string u, bool discord)
        {
            if (string.IsNullOrEmpty(u)) return false;
            if (u.StartsWith("http://127.0.0.1:", StringComparison.OrdinalIgnoreCase) || u.StartsWith("http://localhost:", StringComparison.OrdinalIgnoreCase) ||
                u.Equals("http://127.0.0.1", StringComparison.OrdinalIgnoreCase) || u.Equals("http://localhost", StringComparison.OrdinalIgnoreCase)) return true;
            if (!discord) return u.StartsWith("https://", StringComparison.OrdinalIgnoreCase);
            return u.StartsWith("https://discord.com/api/webhooks/", StringComparison.OrdinalIgnoreCase) ||
                   u.StartsWith("https://discordapp.com/api/webhooks/", StringComparison.OrdinalIgnoreCase);
        }

        static void Set(Settings s, string line)
        {
            string sig = s == null ? "" : s.SmtpEnabled + "|" + s.Server + "|" + s.Port + "|" + s.Security + "|" + s.User + "|" + s.From + "|" + s.To + "|" + (s.Password ?? "").GetHashCode()
                + "|" + s.NtfyEnabled + "|" + s.NtfyServer + "|" + (s.NtfyTopic ?? "").GetHashCode() + "|" + s.DiscordEnabled + "|" + (s.DiscordWebhook ?? "").GetHashCode();
            if (sig == curSig && (s != null) == (cur != null)) { cur = s; return; }
            bool wasOn = cur != null;
            cur = s; curSig = sig;
            if (s != null || wasOn) Log.Write("Mail: " + (wasOn && s != null ? "settings updated. " : "") + line);
        }

        static void Lock()
        {
            if (FakeSensors.Active || (Program.Opt != null && Program.Opt.NoEventLog)) return;   // tests run unelevated against their own folder
            try
            {
                var sec = new System.Security.AccessControl.FileSecurity();
                sec.SetAccessRuleProtection(true, false);
                foreach (var sid in new[] { System.Security.Principal.WellKnownSidType.LocalSystemSid, System.Security.Principal.WellKnownSidType.BuiltinAdministratorsSid })
                    sec.AddAccessRule(new System.Security.AccessControl.FileSystemAccessRule(new System.Security.Principal.SecurityIdentifier(sid, null),
                        System.Security.AccessControl.FileSystemRights.FullControl, System.Security.AccessControl.AccessControlType.Allow));
                File.SetAccessControl(path, sec);
            }
            catch { }
        }

        static void WritePretty(Dictionary<string, object> d)
        {
            var sb = new StringBuilder("{\r\n");
            int i = 0;
            foreach (var kv in d)
                sb.Append("  ").Append(Json.Ser.Serialize(kv.Key)).Append(": ").Append(Json.Ser.Serialize(kv.Value)).Append(++i < d.Count ? ",\r\n" : "\r\n");
            sb.Append("}\r\n");
            string tmp = path + ".tmp";
            File.WriteAllText(tmp, sb.ToString());
            if (File.Exists(path)) File.Replace(tmp, path, null); else File.Move(tmp, path);
        }

        static void SendNow(Settings s, Msg m)
        {
            var errs = new List<string>();
            int sent = 0;
            if (s.SmtpEnabled)
            {
                try
                {
                    using (var c = new System.Net.Mail.SmtpClient(s.Server, s.Port) { EnableSsl = s.Security == "starttls", Timeout = 20000, DeliveryMethod = System.Net.Mail.SmtpDeliveryMethod.Network })
                    using (var msg = new System.Net.Mail.MailMessage { From = new System.Net.Mail.MailAddress(s.From), Subject = m.Subject, Body = m.Body })
                    {
                        if (s.User.Length > 0) c.Credentials = new NetworkCredential(s.User, s.Password ?? "");
                        foreach (string to in s.To.Split(new[] { ',', ';' }, StringSplitOptions.RemoveEmptyEntries)) msg.To.Add(to.Trim());
                        c.Send(msg);
                    }
                    sent++;
                }
                catch (Exception e) { errs.Add("email: " + e.Message); }
            }
            if (s.NtfyEnabled)
            {
                try
                {
                    var req = (HttpWebRequest)WebRequest.Create(s.NtfyServer + "/" + Uri.EscapeDataString(s.NtfyTopic));
                    req.Method = "POST"; req.Timeout = 15000; req.ReadWriteTimeout = 15000;
                    req.UserAgent = "LoopMedic/" + Program.Version;
                    req.ContentType = "text/plain; charset=utf-8";
                    req.Headers["Title"] = Regex.Replace(m.Subject, @"[^\x20-\x7E]", "");
                    req.Headers["Priority"] = m.Important ? "urgent" : "default";
                    req.Headers["Tags"] = m.Important ? "rotating_light" : "white_check_mark";
                    byte[] raw = Encoding.UTF8.GetBytes(m.Body);
                    req.ContentLength = raw.Length;
                    using (var st = req.GetRequestStream()) st.Write(raw, 0, raw.Length);
                    using (var resp = req.GetResponse()) { }
                    sent++;
                }
                catch (Exception e) { errs.Add("ntfy: " + e.Message); }
            }
            if (s.DiscordEnabled)
            {
                try
                {
                    string txt = "**" + m.Subject + "**\n" + m.Body;
                    if (txt.Length > 1950) txt = txt.Substring(0, 1947) + "...";
                    string json = Json.Ser.Serialize(new Dictionary<string, object> { { "username", "LoopMedic" }, { "content", txt } });
                    var req = (HttpWebRequest)WebRequest.Create(s.DiscordWebhook);
                    req.Method = "POST"; req.Timeout = 15000; req.ReadWriteTimeout = 15000;
                    req.UserAgent = "LoopMedic/" + Program.Version;
                    req.ContentType = "application/json; charset=utf-8";
                    byte[] raw = Encoding.UTF8.GetBytes(json);
                    req.ContentLength = raw.Length;
                    using (var st = req.GetRequestStream()) st.Write(raw, 0, raw.Length);
                    using (var resp = req.GetResponse()) { }
                    sent++;
                }
                catch (Exception e) { errs.Add("discord: " + e.Message); }
            }
            if (errs.Count > 0 && sent == 0) throw new Exception(string.Join("; ", errs));
            if (errs.Count > 0) Log.Write("Mail: partial alert failure (" + string.Join("; ", errs) + ").");
        }

        static string TestBody()
        {
            return "This is a test alert from LoopMedic on " + Environment.MachineName + ".\r\n\r\nAlerts work. You'll get an alert when LoopMedic " +
                   "is about to power this PC off, when it's back on after that, when a warning starts or clears, if the monthly self-test fails, and if it can't protect this PC at all.";
        }

        // LoopMedic.exe --test-mail [--root <folder>]: send one test alert now, using <folder>\mail.json. Exit 0 = sent.
        public static int TestNow(string root)
        {
            path = Path.Combine(root, "mail.json");
            Load();
            if (cur == null) { Console.WriteLine("Alerts are off or mail.json has a problem - see the last lines of loopmedic.log."); return 2; }
            ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072;
            try
            {
                SendNow(cur, new Msg { Subject = "LoopMedic (" + Environment.MachineName + "): test alert", Body = TestBody() });
                var via = new List<string>();
                if (cur.SmtpEnabled) via.Add("email (" + cur.To + ")");
                if (cur.NtfyEnabled) via.Add("ntfy");
                if (cur.DiscordEnabled) via.Add("Discord");
                Console.WriteLine("Test alert sent via " + string.Join(", ", via) + ".");
                return 0;
            }
            catch (Exception e)
            {
                Console.WriteLine("Couldn't send: " + e.Message + (e.InnerException != null ? " / " + e.InnerException.Message : ""));
                return 1;
            }
        }

        // LoopMedic can't protect this PC (no sensors, broken settings): one email per boot, sent right away - the
        // watchdog exits after this (the supervisor retries), so the background sender would never get to it.
        // Up to 5 tries per boot (one per retry). Never throws.
        public static void SendNotProtecting(string root, string bootId, string text)
        {
            try
            {
                string mark = Path.Combine(root, NotProtectingMark);
                var d = Json.ReadFile(mark, 16 * 1024);
                int tries = 0;
                if (d != null && Json.Str(d, "boot") == bootId)
                {
                    if (Json.Bool(d, "sent")) return;
                    tries = (int)(Json.Num(d, "tries") ?? 0);
                    if (tries >= 5) return;
                }
                if (path == null) path = Path.Combine(root, "mail.json");
                Load();
                if (cur == null) return;
                ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072;   // TLS 1.2
                bool sent = false;
                try
                {
                    SendNow(cur, new Msg { Subject = "LoopMedic (" + Environment.MachineName + "): NOT PROTECTING",
                        Body = "LoopMedic is running on this PC but can NOT protect it right now:\r\n\r\n" + text +
                               "\r\n\r\nUntil this is fixed, the PC will NOT be powered off if the cooler stops or the CPU overheats. " +
                               "You'll get another email when protection is back." });
                    sent = true;
                    Log.Write("Mail: sent \"NOT PROTECTING\".");
                }
                catch (Exception e) { tries++; Log.Write("Mail: \"NOT PROTECTING\" not sent (" + e.Message + ")."); }
                Json.WriteAtomic(mark, new Dictionary<string, object> { { "boot", bootId }, { "tries", tries }, { "sent", sent }, { "at", Json.Iso(Clock.Now) } });
            }
            catch (Exception e) { Log.Write("Mail: NOT PROTECTING email error (" + e.Message + ")."); }
        }

        // Protection is running normally: if a NOT PROTECTING email went out, say it's back (once).
        public static void ProtectingAgain(string root)
        {
            string mark = Path.Combine(root, NotProtectingMark);
            var d = Json.ReadFile(mark, 16 * 1024);
            if (d != null && Json.Bool(d, "sent"))
                Send("Protecting again", "LoopMedic is protecting this PC again. The problem from the earlier \"NOT PROTECTING\" email has cleared.", true);
            try { File.Delete(mark); } catch { }
        }

        const string NotProtectingMark = "not-protecting-mail.json";

        // The tray's "Send a test alert" (control\mail-test.json).
        public static void SendTest() { Send("test alert", TestBody(), true); }

        static void Sender()
        {
            ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072;   // TLS 1.2
            while (true)
            {
                wake.WaitOne(TimeSpan.FromSeconds(10));
                while (true)
                {
                    Msg m = null;
                    double now = Clock.Mono;
                    lock (queue) { m = queue.FirstOrDefault(x => x.NotBefore <= now); if (m != null) queue.Remove(m); }
                    if (m == null) break;
                    var s = cur;
                    if (s == null) continue;
                    sentTimes.RemoveAll(t => now - t > 3600);
                    if (!m.Important && sentTimes.Count >= 6) { Log.Write("Mail: more than 6 emails this hour - not sending \"" + m.Subject + "\"."); continue; }
                    try
                    {
                        SendNow(s, m);
                        sentTimes.Add(now);
                        Log.Write("Mail: sent \"" + m.Subject + "\".");
                    }
                    catch (Exception e)
                    {
                        string why = e.InnerException != null ? e.Message + " / " + e.InnerException.Message : e.Message;
                        int max = m.Important ? 5 : 2;   // important ones keep trying for ~15 min (e.g. the network is still starting after a power-off)
                        if (++m.Attempt < max)
                        {
                            m.NotBefore = now + 30 * Math.Pow(2, m.Attempt - 1);
                            lock (queue) queue.Add(m);
                            Log.Write("Mail: not sent (" + why + ") - trying again in " + (int)(m.NotBefore - now) + " s.");
                        }
                        else Log.Write("Mail: not sent (" + why + ") - giving up on \"" + m.Subject + "\".");
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------------ early warning: a pump slowing down
    // A pump usually wears out slowly before it stops: its speed creeps down over days or weeks. Every
    // HealthSampleMinutes (20) the watchdog turns the ~600 readings of that window into one sample: the median
    // pump speed (and CPU temperature) per CPU-load band, so like is compared with like. Samples go to
    // health-samples.jsonl (60 days kept). EXPERIMENTAL: off unless "EarlyWarning": true (a setup question).
    // The first HealthLearnDays (5) of samples set the pump's NORMAL speed,
    // kept in health.json: a fixed reference, so a pump that wears out slowly can't drag its own "normal" down with
    // it. After that, the last HealthRecentDays (3) are compared with it. HealthWarnPercent (12) slower = a WARNING
    // ONLY: a line in the log, a Windows notification from the tray, and an email if mail is set up. It never
    // powers anything off and never shows as DEGRADED. A pump that runs clearly FASTER than its learned normal
    // means its speed setting was changed: LoopMedic forgets the old normal and learns the new one. A deliberate
    // slow-down can be relearned from the tray menu (control\health-reset.json).
    class HealthTracker
    {
        public class Sample { public DateTime At; public Dictionary<string, double[]> Bands = new Dictionary<string, double[]>(); }   // band -> [rpm, temp, readings]

        readonly string samplesPath, statePath, what;
        readonly double sampleSeconds, learnDays, recentDays, warnFraction;
        readonly int minReadings;
        readonly Action<string, string> notify;   // ("warn" | "clear", text) -> mail
        readonly List<Sample> samples = new List<Sample>();
        readonly Dictionary<string, List<double>> rpms = new Dictionary<string, List<double>>(), temps = new Dictionary<string, List<double>>();
        double windowStart;
        DateTime learnFrom = DateTime.MinValue, lastReset = DateTime.MinValue, normalUntil = DateTime.MinValue;
        readonly Dictionary<string, double> normal = new Dictionary<string, double>();   // band -> learned normal rpm
        public DateTime? WarnedAt;
        public double WarnedDrop;
        public string WarningText;

        public HealthTracker(string root, string what, double sampleMinutes, double learnDays, double recentDays, double warnPercent, int minReadings, Action<string, string> notify)
        {
            samplesPath = Path.Combine(root, "health-samples.jsonl");
            statePath = Path.Combine(root, "health.json");
            this.what = what; this.learnDays = learnDays; this.recentDays = recentDays; this.notify = notify;
            sampleSeconds = Math.Max(5, sampleMinutes * 60);
            warnFraction = Math.Max(0.03, warnPercent / 100.0);
            this.minReadings = Math.Max(1, minReadings);
            windowStart = Clock.Mono;
            var st = Json.ReadFile(statePath, 64 * 1024);
            if (st != null)
            {
                learnFrom = Json.Date(st, "learnFrom") ?? DateTime.MinValue;
                lastReset = Json.Date(st, "lastResetRequest") ?? DateTime.MinValue;
                WarnedAt = Json.Date(st, "warnedAt");
                WarnedDrop = Json.Num(st, "warnedDrop") ?? 0;
                WarningText = WarnedAt.HasValue ? Json.Str(st, "warning") : null;
                normalUntil = Json.Date(st, "normalUntil") ?? DateTime.MinValue;
                object no;
                if (st.TryGetValue("normal", out no) && no is Dictionary<string, object>)
                    foreach (var kv in (Dictionary<string, object>)no)
                        try { normal[kv.Key] = Convert.ToDouble(kv.Value, CultureInfo.InvariantCulture); } catch { }
            }
            Load();
        }

        public static string Band(double? load)
        {
            if (!load.HasValue) return "all";
            return load.Value < 25 ? "light" : load.Value < 60 ? "medium" : "heavy";
        }

        // One accepted reading (only while the pump is running normally: not paused, no countdown, not just after start or wake).
        public void Add(double rpm, double? temp, double? load)
        {
            string b = Band(load);
            if (!rpms.ContainsKey(b)) { rpms[b] = new List<double>(); temps[b] = new List<double>(); }
            rpms[b].Add(rpm);
            if (temp.HasValue) temps[b].Add(temp.Value);
        }

        // Every poll: closes the window when it's due, and handles a "relearn" request from the tray.
        public void Tick(DateTime wall, double now)
        {
            DateTime? reset = Control.Read("health-reset.json", "at");
            if (reset.HasValue && reset.Value > lastReset && reset.Value <= wall.AddMinutes(5))
            {
                lastReset = reset.Value;
                Relearn(wall, "Relearn requested from the tray: forgetting the old normal " + what + " speed and learning it again (about " + F(learnDays) + " days).");
            }
            if (now - windowStart < sampleSeconds) return;
            windowStart = now;
            var s = new Sample { At = wall };
            foreach (var kv in rpms)
                if (kv.Value.Count >= minReadings)
                    s.Bands[kv.Key] = new[] { Median(kv.Value), temps[kv.Key].Count > 0 ? Median(temps[kv.Key]) : double.NaN, kv.Value.Count };
            rpms.Clear(); temps.Clear();
            if (s.Bands.Count == 0) return;
            samples.Add(s);
            try { File.AppendAllText(samplesPath, Line(s) + "\n"); } catch { }
            Analyze(wall);
        }

        public void Analyze(DateTime wall)
        {
            var usable = samples.Where(x => x.At >= learnFrom).ToList();
            if (normal.Count == 0)
            {
                // Still learning: the normal speed is set once there are learnDays of history, from those first days.
                if (usable.Count == 0) return;
                DateTime first = usable.Min(x => x.At);
                if ((wall - first).TotalDays < learnDays) return;
                normalUntil = first.AddDays(learnDays);
                foreach (string band in usable.SelectMany(x => x.Bands.Keys).Distinct())
                {
                    var v = usable.Where(x => x.At < normalUntil && x.Bands.ContainsKey(band)).Select(x => x.Bands[band][0]).ToList();
                    if (v.Count >= 36) normal[band] = Median(v);   // at least ~12 h of running in that band
                }
                if (normal.Count == 0) return;
                Log.Write("Learned the normal " + what + " speed: " + string.Join(", ", normal.Select(kv => kv.Value.ToString("N0", CultureInfo.InvariantCulture) + " rpm" + (kv.Key == "all" ? "" : " at " + kv.Key + " CPU load")).ToArray()) +
                          ". Early warnings are on from now.");
                SaveState();
            }
            // judge only on a full recent window after learning (first verdict: learnDays + recentDays)
            DateTime cut = wall.AddDays(-recentDays);
            if (cut < normalUntil) return;
            string worstBand = null, fastBand = null; double worst = 0, wBase = 0, wRecent = 0, fastest = 0, fBase = 0, fRecent = 0;
            foreach (var kv in normal)
            {
                string band = kv.Key;
                var recent = usable.Where(x => x.At >= cut && x.Bands.ContainsKey(band)).Select(x => x.Bands[band][0]).ToList();
                if (recent.Count < 18) continue;   // ~6 h of recent running
                double bse = kv.Value, r = Median(recent), drop = 1 - r / bse;
                if (drop > worst) { worst = drop; worstBand = band; wBase = bse; wRecent = r; }
                if (-drop > fastest) { fastest = -drop; fastBand = band; fBase = bse; fRecent = r; }
            }
            // Slower = wear. Faster (with nothing slower) used to be taken as a changed speed setting and relearned
            // silently - but a pump running dry or with air in it often spins FASTER. So it warns too; Relearn (tray)
            // is the way to say "I changed it on purpose".
            bool slowWarn = worstBand != null && worst >= warnFraction;
            bool fastWarn = !slowWarn && fastBand != null && fastest >= warnFraction;
            if (slowWarn || fastWarn)
            {
                double size = slowWarn ? worst : fastest;
                bool first = !WarnedAt.HasValue;
                if (first || (wall - WarnedAt.Value).TotalDays >= 7 || size >= WarnedDrop + 0.05)
                {
                    WarnedAt = wall; WarnedDrop = size;
                    if (slowWarn)
                        WarningText = "Your " + what + " has run " + Pct(worst) + " slower than its normal over the last " + F(recentDays) + " days (" +
                            wRecent.ToString("N0", CultureInfo.InvariantCulture) + " rpm vs " + wBase.ToString("N0", CultureInfo.InvariantCulture) + " rpm" +
                            (worstBand == "all" ? "" : " at " + worstBand + " CPU load") + "). " + Cap(what) + "s often slow down as they wear out - check it soon. " +
                            "LoopMedic is still protecting this PC. If you lowered the " + what + " speed on purpose, right-click the tray icon > Relearn normal " + what + " speed.";
                    else
                        WarningText = "Your " + what + " has run " + Pct(fastest) + " faster than its normal over the last " + F(recentDays) + " days (" +
                            fRecent.ToString("N0", CultureInfo.InvariantCulture) + " rpm vs " + fBase.ToString("N0", CultureInfo.InvariantCulture) + " rpm" +
                            (fastBand == "all" ? "" : " at " + fastBand + " CPU load") + "). " +
                            (what == "pump" ? "A pump with air in it or low coolant often spins faster - check the loop. " : "") +
                            "LoopMedic is still protecting this PC. If you raised the " + what + " speed on purpose, right-click the tray icon > Relearn normal " + what + " speed.";
                    Log.Write("EARLY WARNING: " + WarningText);
                    SaveState();
                    if (notify != null) notify("warn", WarningText);
                }
            }
            else if (WarnedAt.HasValue && worst < warnFraction / 2 && fastest < warnFraction / 2)
            {
                Log.Write("Early warning cleared: the " + what + " is back to its normal speed.");
                WarnedAt = null; WarnedDrop = 0; WarningText = null;
                SaveState();
                if (notify != null) notify("clear", "Your " + what + " is back to its normal speed.");
            }
        }

        void Relearn(DateTime wall, string why)
        {
            Log.Write(why);
            learnFrom = wall;
            normal.Clear();
            normalUntil = DateTime.MinValue;
            samples.Clear();
            try { File.WriteAllText(samplesPath, ""); } catch { }
            WarnedAt = null; WarnedDrop = 0; WarningText = null;
            SaveState();
        }

        void Load()
        {
            try
            {
                if (!File.Exists(samplesPath)) return;
                DateTime oldest = Clock.Now.AddDays(-60);
                int dropped = 0;
                foreach (string line in File.ReadAllLines(samplesPath))
                {
                    var d = line.Length > 0 && line.Length < 4096 ? Json.Ser.DeserializeObject(line) as Dictionary<string, object> : null;
                    DateTime? at = Json.Date(d, "at");
                    object bo;
                    if (!at.HasValue || !d.TryGetValue("bands", out bo) || !(bo is Dictionary<string, object>)) { dropped++; continue; }
                    if (at.Value < oldest || at.Value < learnFrom) { dropped++; continue; }
                    var s = new Sample { At = at.Value };
                    foreach (var kv in (Dictionary<string, object>)bo)
                    {
                        var arr = kv.Value as object[];
                        if (arr == null || arr.Length < 3) continue;
                        try { s.Bands[kv.Key] = arr.Select(o => o == null ? double.NaN : Convert.ToDouble(o, CultureInfo.InvariantCulture)).ToArray(); } catch { }
                    }
                    if (s.Bands.Count > 0) samples.Add(s);
                }
                if (dropped > 0) File.WriteAllLines(samplesPath, samples.Select(Line).ToArray());   // prune old lines
            }
            catch { }
        }

        void SaveState()
        {
            try
            {
                Json.WriteAtomic(statePath, new Dictionary<string, object> {
                    { "learnFrom", learnFrom == DateTime.MinValue ? null : Json.Iso(learnFrom) },
                    { "lastResetRequest", lastReset == DateTime.MinValue ? null : Json.Iso(lastReset) },
                    { "warnedAt", WarnedAt.HasValue ? Json.Iso(WarnedAt.Value) : null }, { "warnedDrop", WarnedDrop }, { "warning", WarningText },
                    { "normal", normal.ToDictionary(kv => kv.Key, kv => (object)Math.Round(kv.Value, 1)) },
                    { "normalUntil", normalUntil == DateTime.MinValue ? null : Json.Iso(normalUntil) } });
            }
            catch { }
        }

        static string Line(Sample s)
        {
            var bands = new Dictionary<string, object>();
            foreach (var kv in s.Bands) bands[kv.Key] = kv.Value.Select(v => double.IsNaN(v) ? (object)null : Math.Round(v, 1)).ToArray();
            return Json.Ser.Serialize(new Dictionary<string, object> { { "at", Json.Iso(s.At) }, { "bands", bands } });
        }
        public static double Median(List<double> v)
        {
            var s = v.OrderBy(x => x).ToList();
            int n = s.Count;
            return n == 0 ? double.NaN : n % 2 == 1 ? s[n / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
        }
        static string Pct(double f) { return Math.Round(f * 100).ToString("0", CultureInfo.InvariantCulture) + "%"; }
        static string F(double v) { return v.ToString("0.#", CultureInfo.InvariantCulture); }
        static string Cap(string s) { return s.Length == 0 ? s : char.ToUpperInvariant(s[0]) + s.Substring(1); }
    }

    // ------------------------------------------------------------------ power-off log ("flight recorder")
    // The last ~5 minutes of readings (pump, CPU temperature, CPU load) stay in memory and are saved to flight.json
    // every 60 s - every 10 s while something looks wrong, and at once on a trip - so that after a power-off,
    // LoopMedic's own or an unexpected one, the tray can show what happened just before ("View log").
    // Saving runs on its own thread: a slow or full disk can never delay a check or a trip. Each save is a temp file
    // written straight through to the disk, then swapped in, so a power cut leaves the old file or the new one.
    // At start-up a recording from an earlier boot is moved to flight-previous.json BEFORE anything is saved.
    // Was the end of that boot unexpected? Windows itself says so: it logs event 41 (Kernel-Power) and/or 6008 at
    // the next start after a crash, a power cut, a reset or a held power button - and neither after a normal shutdown.
    class Recorder
    {
        public const int FormatVersion = 1;
        [DllImport("kernel32.dll")] static extern ulong GetTickCount64();
        // seconds since boot, counting time asleep, so a sleep shows up as a gap in the graphs
        public static double BootClock() { try { return GetTickCount64() / 1000.0; } catch { return Clock.Mono; } }

        public readonly string PathNow, PathPrev;
        readonly string bootId;
        readonly Dictionary<string, object> info;
        readonly List<double?[]> samples = new List<double?[]>();
        readonly List<double?[]> metrics = new List<double?[]>();
        Dictionary<string, object> metricsSummary;
        readonly int keep;
        Dictionary<string, object> trip;
        readonly object gate = new object(), io = new object();
        readonly AutoResetEvent wake = new AutoResetEvent(false);
        Dictionary<string, object> pending;
        public DateTime? ResumedAt;    // same boot, watchdog restarted: when the recording was last saved
        double lastSave = double.NaN;
        string failHour;
        volatile bool stopped;

        public Recorder(string root, double pollS, string bootId, Dictionary<string, object> info)
        {
            PathNow = Path.Combine(root, "flight.json");
            PathPrev = Path.Combine(root, "flight-previous.json");
            this.bootId = bootId ?? ""; this.info = info;
            keep = Math.Max(30, (int)(300 / Math.Max(1.0, pollS)) + 1);
        }

        public static string ReadBootId()
        {
            try
            {
                using (var k = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters"))
                {
                    object v = k != null ? k.GetValue("BootId") : null;
                    return v != null ? Convert.ToString(v, CultureInfo.InvariantCulture) : "";
                }
            }
            catch { return ""; }
        }

        // Once, before the first save. Returns the recording from an EARLIER boot (now flight-previous.json), or null.
        // A recording from this same boot (the watchdog was restarted) is simply continued.
        // fresh: ignore the files (after a damaged one was set aside) - reads nothing, so it can't fail on content
        public Dictionary<string, object> Start(bool fresh = false)
        {
            var old = fresh ? null : Json.ReadFile(PathNow, 256 * 1024);
            if (old != null && Json.Num(old, "v") == FormatVersion && bootId.Length > 0 && Json.Str(old, "bootId") == bootId)
            {
                object arr;
                if (old.TryGetValue("samples", out arr) && arr is object[])
                    foreach (object s in (object[])arr)
                    {
                        var row = Row(s);           // a damaged row is skipped, never trusted
                        if (row != null) samples.Add(row);
                    }
                if (samples.Count > keep) samples.RemoveRange(0, samples.Count - keep);
                object marr;
                if (old.TryGetValue("metrics", out marr) && marr is object[])
                    foreach (object m in (object[])marr)
                    {
                        var mrow = RowN(m, 6);
                        if (mrow != null) metrics.Add(mrow);
                    }
                if (metrics.Count > keep) metrics.RemoveRange(0, metrics.Count - keep);
                ResumedAt = Json.Date(old, "savedAt");
                old = null;
            }
            else if (!fresh && File.Exists(PathNow))
            {
                try { if (File.Exists(PathPrev)) File.Replace(PathNow, PathPrev, null); else File.Move(PathNow, PathPrev); }
                catch { old = null; }
            }
            if (old != null && Json.Num(old, "v") != FormatVersion) old = null;
            new Thread(Writer) { IsBackground = true, Name = "flight-recorder" }.Start();
            return old;
        }

        static double? R(double? v, int n) { return v.HasValue ? Math.Round(v.Value, n) : (double?)null; }

        public void Add(double? rpm, double? temp, double? load)
        {
            samples.Add(new double?[] { Math.Round(BootClock(), 1), R(rpm, 1), R(temp, 1), R(load, 0) });
            if (samples.Count > keep) samples.RemoveAt(0);
        }

        public void AddMetrics(double? vcore, double? v12, double? v5, double? v33, double? ramPct, Dictionary<string, object> summary)
        {
            metrics.Add(new double?[] { Math.Round(BootClock(), 1), R(vcore, 3), R(v12, 3), R(v5, 3), R(v33, 3), R(ramPct, 0) });
            if (metrics.Count > keep) metrics.RemoveAt(0);
            metricsSummary = summary;
        }

        Dictionary<string, object> Doc(bool clean)
        {
            var d = new Dictionary<string, object>(info);
            d["v"] = FormatVersion; d["version"] = Program.Version; d["bootId"] = bootId; d["savedAt"] = Json.Iso(Clock.Now);
            d["savedT"] = Math.Round(BootClock(), 1); d["trip"] = trip; d["cleanStop"] = clean; d["samples"] = samples.ToArray();
            if (metrics.Count > 0)
            {
                d["metricsCols"] = new[] { "t", "vcore", "v12", "v5", "v33", "ramPct" };
                d["metrics"] = metrics.ToArray();
            }
            if (metricsSummary != null) d["metricsSummary"] = metricsSummary;
            return d;
        }

        // every check: save when due (60 s, or 10 s while something looks wrong)
        public void Tick(bool trouble)
        {
            double t = BootClock();
            if (double.IsNaN(lastSave) || t - lastSave >= (trouble ? 10 : 60)) Save();
        }

        public void Save()
        {
            lastSave = BootClock();
            lock (gate) pending = Doc(false);
            wake.Set();
        }

        // called right AFTER the power-off is armed; the save itself happens on the writer thread
        public void MarkTrip(string kind, string reason)
        {
            trip = new Dictionary<string, object> { { "at", Json.Iso(Clock.Now) }, { "t", Math.Round(BootClock(), 1) }, { "kind", kind }, { "reason", reason } };
            Save();
        }

        // normal stop (test end): one last save, on this thread, marked clean
        public void StopClean()
        {
            if (stopped) return;
            stopped = true;
            Write(Doc(true));
        }

        // how far the CPU temperature rose over the last minute
        public double Climb60()
        {
            if (samples.Count == 0 || !samples[samples.Count - 1][2].HasValue) return 0;
            double end = samples[samples.Count - 1][0].Value, cur = samples[samples.Count - 1][2].Value, min = cur;
            foreach (var s in samples) if (end - s[0].Value <= 60 && s[2].HasValue && s[2].Value < min) min = s[2].Value;
            return cur - min;
        }

        // the readings of the last minute, about every 10 s, for the power-off email
        public string Last60sText(string what)
        {
            if (samples.Count == 0) return "";
            double end = samples[samples.Count - 1][0].Value;
            double? lastT = null;
            var sb = new StringBuilder();
            foreach (var s in samples)
            {
                double t = s[0].Value;
                if (end - t > 62 || (lastT.HasValue && t - lastT.Value < 9.5 && t != end)) continue;
                lastT = t;
                sb.Append("  " + (t - end).ToString("+0;-0;+0", CultureInfo.InvariantCulture).PadLeft(5) + " s   " + what + " " +
                          (s[1].HasValue ? s[1].Value.ToString("#,0", CultureInfo.InvariantCulture) + " rpm" : "-").PadLeft(10) + "   CPU " +
                          (s[2].HasValue ? s[2].Value.ToString("0.0", CultureInfo.InvariantCulture) + " C" : "-").PadLeft(7) + "   load " +
                          (s[3].HasValue ? s[3].Value.ToString("0", CultureInfo.InvariantCulture) + "%" : "-") + "\r\n");
            }
            return sb.Length > 0 ? "Readings from the last minute:\r\n" + sb.ToString().TrimEnd() : "";
        }

        void Writer()
        {
            while (true)
            {
                wake.WaitOne();
                Dictionary<string, object> d;
                lock (gate) { d = pending; pending = null; }
                if (d != null && !stopped) Write(d);
            }
        }

        void Write(Dictionary<string, object> d)
        {
            lock (io)
            {
                if (stopped && !Json.Bool(d, "cleanStop")) return;   // the normal-stop save already happened (or is next): never overwrite it
                try
                {
                    Json.WriteDurable(PathNow, Json.Ser.Serialize(d));
                    if (failHour != null) { failHour = null; Log.Write("Power-off log: saving works again."); }
                }
                catch (Exception e)
                {
                    string h = DateTime.Now.ToString("yyyyMMddHH", CultureInfo.InvariantCulture);
                    if (failHour != h) { failHour = h; Log.Write("Power-off log: couldn't save (" + e.Message + ") - protection is not affected."); }
                }
            }
        }

        // ---- after the restart: how did the previous boot end?
        static double?[] Row(object s) { return RowN(s, 4); }
        static double?[] RowN(object s, int n)
        {
            var a = s as object[];
            if (a == null || a.Length != n || a[0] == null) return null;
            var row = new double?[n];
            try { for (int i = 0; i < n; i++) row[i] = a[i] == null ? (double?)null : Convert.ToDouble(a[i], CultureInfo.InvariantCulture); }
            catch { return null; }
            return row;
        }

        static string N0(double v) { return v.ToString("#,0", CultureInfo.InvariantCulture); }
        static string C0(double v) { return v.ToString("0", CultureInfo.InvariantCulture); }

        // How the readings looked just before an unexpected shutdown: code + text. Honest: "likely", never "caused".
        public static string[] Verdict(Dictionary<string, object> doc)
        {
            var samples = new List<double?[]>();
            object arr;
            if (doc.TryGetValue("samples", out arr) && arr is object[]) foreach (object s in (object[])arr) { var r = Row(s); if (r != null) samples.Add(r); }
            string what = Json.Str(doc, "pumpLabel") ?? "pump";
            if (samples.Count == 0) return new[] { "nodata", "LoopMedic has no readings from just before the shutdown, so it can't tell whether heat was involved." };
            var last = samples[samples.Count - 1];
            double end = last[0].Value; double? rpm = last[1], temp = last[2];
            if (!temp.HasValue) return new[] { "nodata", "The CPU temperature wasn't readable just before the shutdown, so LoopMedic can't tell whether heat was involved." };
            double cpuMax = Json.Num(doc, "cpuMax") ?? 0; if (cpuMax <= 0) cpuMax = 95;
            bool watched = Json.Bool(doc, "pumpWatched");
            double pmin = Json.Num(doc, "pumpMin") ?? 0, pstop = Json.Num(doc, "pumpStopped") ?? 0;
            double min = temp.Value;
            foreach (var s in samples) if (end - s[0].Value <= 60 && s[2].HasValue && s[2].Value < min) min = s[2].Value;
            double climb = temp.Value - min;
            var why = new List<string>();
            if (temp.Value >= cpuMax - 5) why.Add("the CPU was at " + C0(temp.Value) + " °C (limit " + C0(cpuMax) + " °C)");
            if (watched && rpm.HasValue && rpm.Value <= pstop) why.Add("the " + what + " had stopped (" + N0(rpm.Value) + " rpm)");
            else if (watched && rpm.HasValue && rpm.Value < pmin) why.Add("the " + what + " was slow (" + N0(rpm.Value) + " rpm, warning line " + N0(pmin) + ")");
            if (climb >= 10) why.Add("the CPU climbed " + C0(climb) + " °C in the last minute");
            if (why.Count > 0) return new[] { "heat", "Heat or the cooler was the likely cause: in the last readings " + string.Join(", and ", why) + "." };
            bool pumpOk = !watched || (rpm.HasValue && rpm.Value >= pmin);
            string pTxt = watched && rpm.HasValue ? ", " + what + " " + N0(rpm.Value) + " rpm" : "";
            if (pumpOk && temp.Value <= cpuMax - 15)
                return new[] { "normal", "Cooling looked normal right up to the last reading (CPU " + C0(temp.Value) + " °C" + pTxt + "), so the cause was probably something else." };
            return new[] { "high", "Temperatures were high but under the limit (CPU " + C0(temp.Value) + " °C, limit " + C0(cpuMax) + " °C" + pTxt + ") - heat is possible but not certain." };
        }

        // Windows' own record of an unexpected end, logged during THIS boot: null = nothing (a normal shutdown).
        // Each event: id, and for 41 its BugcheckCode / PowerButtonTimestamp / SleepInProgress fields.
        public static List<Dictionary<string, object>> ReadShutdownEvents(double uptimeS)
        {
            var list = new List<Dictionary<string, object>>();
            long ms = (long)((uptimeS + 300) * 1000);
            string q = "*[System[(EventID=41 or EventID=6008 or EventID=1001) and TimeCreated[timediff(@SystemTime) <= " + ms.ToString(CultureInfo.InvariantCulture) + "]]]";
            using (var reader = new System.Diagnostics.Eventing.Reader.EventLogReader(
                       new System.Diagnostics.Eventing.Reader.EventLogQuery("System", System.Diagnostics.Eventing.Reader.PathType.LogName, q)))
            {
                for (int n = 0; n < 20; n++)
                {
                    var e = reader.ReadEvent();
                    if (e == null) break;
                    using (e)
                    {
                        string prov = e.ProviderName ?? "";
                        if (e.Id == 1001 && prov.IndexOf("WER-SystemErrorReporting", StringComparison.OrdinalIgnoreCase) < 0) continue;
                        if (e.Id == 41 && prov.IndexOf("Kernel-Power", StringComparison.OrdinalIgnoreCase) < 0) continue;
                        var d = new Dictionary<string, object> { { "id", e.Id } };
                        if (e.Id == 6008)
                        {
                            // the last time Windows was known to be alive: the 2nd SYSTEMTIME in the event's binary data (UTC;
                            // the text fields are in the PC's own date format, so they're not used)
                            var m = Regex.Match(e.ToXml(), "<Binary>([0-9A-Fa-f]+)</Binary>");
                            if (m.Success && m.Groups[1].Value.Length >= 64)
                            {
                                string hx = m.Groups[1].Value;
                                Func<int, int> u16 = delegate (int i) { return Convert.ToInt32(hx.Substring(i * 4 + 2, 2) + hx.Substring(i * 4, 2), 16); };
                                try
                                {
                                    var utc = new DateTime(u16(8), u16(9), u16(11), u16(12), u16(13), u16(14), DateTimeKind.Utc);
                                    if (utc.Year >= 2000 && utc.Year < 2200) d["lastAlive"] = Json.Iso(utc.ToLocalTime());
                                }
                                catch { }
                            }
                        }
                        if (e.Id == 41)
                        {
                            string xml = e.ToXml();
                            foreach (string f in new[] { "BugcheckCode", "PowerButtonTimestamp", "SleepInProgress" })
                            {
                                var m = Regex.Match(xml, "<Data Name=['\"]" + f + "['\"]>(\\d+)</Data>");
                                if (m.Success) d[f] = double.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture);
                            }
                        }
                        list.Add(d);
                    }
                }
            }
            return list;
        }

        // the "what kind" line, from Windows' events (null = Windows logged nothing unexpected)
        public static string KindLine(List<Dictionary<string, object>> evs)
        {
            if (evs == null || evs.Count == 0) return null;
            var k41 = evs.FirstOrDefault(e => Json.Num(e, "id") == 41);
            bool crash = evs.Any(e => Json.Num(e, "id") == 1001);
            if (k41 != null)
            {
                double bug = Json.Num(k41, "BugcheckCode") ?? 0;
                if (bug != 0) return "Windows crashed (a blue screen, stop code 0x" + ((long)bug).ToString("X8", CultureInfo.InvariantCulture) + ").";
                if (crash) return "Windows crashed (a blue screen).";
                if ((Json.Num(k41, "PowerButtonTimestamp") ?? 0) != 0) return "The power button was held down to force it off.";
                if ((Json.Num(k41, "SleepInProgress") ?? 0) != 0) return "It stopped while going to sleep or waking up.";
                return "The power was cut or the PC reset suddenly (Windows recorded no crash).";
            }
            if (crash) return "Windows crashed (a blue screen).";
            return "Windows recorded that it didn't shut down properly.";
        }

        // Windows' hardware error records (WHEA) since a moment, newest first. A serious one usually stops the PC, so
        // Windows logs it at the NEXT start, some seconds after event 41.
        public static List<Dictionary<string, object>> ReadHardwareErrors(DateTime from)
        {
            var list = new List<Dictionary<string, object>>();
            long ms = (long)Math.Max(0, (DateTime.UtcNow - from.ToUniversalTime()).TotalMilliseconds);
            string q = "*[System[Provider[@Name='Microsoft-Windows-WHEA-Logger'] and TimeCreated[timediff(@SystemTime) <= " + ms.ToString(CultureInfo.InvariantCulture) + "]]]";
            using (var reader = new System.Diagnostics.Eventing.Reader.EventLogReader(
                       new System.Diagnostics.Eventing.Reader.EventLogQuery("System", System.Diagnostics.Eventing.Reader.PathType.LogName, q) { ReverseDirection = true }))
                for (int n = 0; n < 1000; n++)   // some boards log harmless ones by the thousand
                {
                    var e = reader.ReadEvent();
                    if (e == null) break;
                    using (e) if (e.TimeCreated.HasValue) list.Add(new Dictionary<string, object> { { "id", e.Id }, { "at", Json.Iso(e.TimeCreated.Value) } });
                }
            return list;
        }
        // The event numbers, from Windows' own list of what this logger writes.
        public static readonly int[] FatalIds = { 1, 16, 18, 20, 22, 24, 26, 29, 40, 42, 44, 46, 48 }, CorrectedIds = { 2, 17, 19, 21, 23, 25, 27, 28, 41, 43, 45, 47, 49 };
        public static string Where(int id)
        {
            if (id >= 18 && id <= 21 || id == 28 || id == 29) return ", reported by the processor";
            if (id == 22 || id == 23 || id >= 46 && id <= 49) return " in the memory (RAM)";
            if (id == 16 || id == 17 || id >= 24 && id <= 27 || id >= 42 && id <= 45) return " on a PCI Express device (such as the graphics card or an SSD)";
            return "";
        }
        // What those records say about an unexpected stop: code, text, and one short line for the notification (or null).
        // hw null = they couldn't be read. stopped = the last saved reading, boot = when this boot began.
        public static string[] Hardware(List<Dictionary<string, object>> evs, List<Dictionary<string, object>> hw, DateTime stopped, DateTime boot)
        {
            const string Points = " That points to the hardware: often an overclock, undervolt or memory profile (EXPO/XMP) that isn't quite stable, sometimes a failing part.";
            Func<Dictionary<string, object>, int> id = e => (int)(Json.Num(e, "id") ?? 0);
            var recent = (hw ?? new List<Dictionary<string, object>>()).Where(e => Json.Date(e, "at").HasValue).ToList();
            var fatal = recent.Where(e => FatalIds.Contains(id(e)) && Json.Date(e, "at").Value >= stopped.AddMinutes(-5)).ToList();
            if (fatal.Count > 0)
            {
                // the most telling one: a record that names a part beats one that doesn't
                string line = "Windows recorded a serious hardware error" + Where(id(fatal.OrderBy(e => Where(id(e)).Length == 0 ? 1 : 0).First())) + ".";
                return new[] { "fatal", line + Points, line };
            }
            var k41 = (evs ?? new List<Dictionary<string, object>>()).FirstOrDefault(e => Json.Num(e, "id") == 41);
            if (k41 != null && Json.Num(k41, "BugcheckCode") == 0x124)
                return new[] { "fatal", "Windows' stop code (0x124) means a serious hardware error." + Points, "Windows' stop code (0x124) means a serious hardware error." };
            if (hw == null) return new[] { "unknown", "Windows' hardware error records couldn't be read.", null };
            var small = recent.Where(e => CorrectedIds.Contains(id(e)) && Json.Date(e, "at").Value >= stopped.AddHours(-1) && Json.Date(e, "at").Value < boot).ToList();
            if (small.Count > 0)
            {
                string w = small.GroupBy(e => Where(id(e))).OrderByDescending(g => g.Count()).First().Key;
                return new[] { "corrected", "Windows recorded no serious hardware error, but in the hour before it corrected " + (small.Count == 1 ? "a smaller one" : small.Count + " smaller ones") + w +
                                            ". That can be harmless, or an early sign of unstable hardware.", null };
            }
            return new[] { "none", "Windows recorded no hardware errors. That doesn't rule the hardware out: a failing power supply or a power cut usually leaves no record.", null };
        }

        // What the previous boot's recording says about how it ended. null = nothing to show.
        public static Dictionary<string, object> Judge(Dictionary<string, object> prev, Dictionary<string, object> lmOff, List<Dictionary<string, object>> evs)
        {
            if (prev == null || Json.Bool(prev, "cleanStop")) return null;
            if (lmOff != null)
                return new Dictionary<string, object> { { "kind", "loopmedic" }, { "at", Json.Str(lmOff, "at") }, { "reason", Json.Str(lmOff, "reason") },
                                                        { "headline", "LoopMedic powered this PC off: " + Json.Str(lmOff, "reason") } };
            string kindLine = KindLine(evs);
            if (kindLine == null) return null;   // Windows shut down normally
            string[] v = Verdict(prev);
            // readings that don't reach the end can't say what happened at the end
            var k41 = evs.FirstOrDefault(e => Json.Num(e, "id") == 41);
            var e6008 = evs.FirstOrDefault(e => Json.Num(e, "id") == 6008);
            DateTime? alive = Json.Date(e6008, "lastAlive"), saved = Json.Date(prev, "savedAt");
            if (k41 != null && (Json.Num(k41, "SleepInProgress") ?? 0) != 0)
                v = new[] { "nodata", "The PC stopped while asleep, so LoopMedic's last readings are from before it went to sleep - it can't tell whether heat was involved." };
            else if (alive.HasValue && saved.HasValue && (alive.Value - saved.Value).TotalSeconds > 180)
                v = new[] { "nodata", "LoopMedic's last readings are from " + Math.Round((alive.Value - saved.Value).TotalMinutes) + " min before the PC stopped, so it can't tell whether heat was involved." };
            return new Dictionary<string, object> { { "kind", "unexpected" }, { "at", Json.Str(prev, "savedAt") }, { "verdict", v[0] }, { "verdictText", v[1] },
                                                    { "headline", "This PC powered off unexpectedly" }, { "kindLine", kindLine } };
        }

        // the last n lines of the log, read at start-up before this run writes anything: the end of the previous run
        public static string[] LogTail(string path, int n)
        {
            try
            {
                using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                {
                    long start = Math.Max(0, fs.Length - 16384);
                    fs.Seek(start, SeekOrigin.Begin);
                    var buf = new byte[fs.Length - start];
                    int got = 0;
                    while (got < buf.Length) { int r = fs.Read(buf, got, buf.Length - got); if (r <= 0) break; got += r; }
                    var lines = Encoding.UTF8.GetString(buf, 0, got).Split(new[] { "\r\n", "\n" }, StringSplitOptions.RemoveEmptyEntries);
                    return lines.Skip(Math.Max(0, lines.Length - n)).Select(l => l.Length > 300 ? l.Substring(0, 300) : l).ToArray();
                }
            }
            catch { return new string[0]; }
        }

        // The last n log lines written up to the recording's last save (+15 s). Drops lines from a start that came
        // before this one but never got as far as the recorder, which happened after the power-off. Lines without a
        // time stamp go with the line above them.
        public static string[] TailUntil(string[] lines, DateTime? savedAt, int n)
        {
            if (savedAt == null) return lines.Skip(Math.Max(0, lines.Length - n)).ToArray();
            DateTime end = savedAt.Value.AddSeconds(15);
            var keep = new List<string>();
            bool lastOk = true;
            foreach (string ln in lines)
            {
                DateTime t;
                if (ln.Length >= 19 && DateTime.TryParseExact(ln.Substring(0, 19), "yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture, DateTimeStyles.AssumeLocal, out t))
                    lastOk = t <= end;
                if (lastOk) keep.Add(ln);
            }
            return keep.Skip(Math.Max(0, keep.Count - n)).ToArray();
        }
    }

    // ------------------------------------------------------------------ troubleshooting telemetry & disk health (2.5.5)
    // Extra diagnostics for crash/stability analysis without touching the 2s safety rules:
    //   - motherboard voltage rails (Vcore, +12V, +5V, +3.3V) & physical RAM % logged alongside flight.json
    //   - slow-polled diagnostics.json (every 5 min on a background thread): RAM, voltage min/max, WHEA counts since boot,
    //     and SMART/NVMe disk health via DiskInfoToolkit.dll (already shipped in lhm\). Never blocks the 2s loop.
    class SystemTelemetry
    {
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Auto)]
        struct MEMORYSTATUSEX
        {
            public uint dwLength, dwMemoryLoad;
            public ulong ullTotalPhys, ullAvailPhys, ullTotalPageFile, ullAvailPageFile, ullTotalVirtual, ullAvailVirtual, ullAvailExtendedVirtual;
        }
        [DllImport("kernel32.dll", CharSet = CharSet.Auto, SetLastError = true)]
        static extern bool GlobalMemoryStatusEx(ref MEMORYSTATUSEX lpBuffer);

        readonly string diagPath, bootId;
        readonly bool fakeMode;
        readonly object fakeDisks;
        readonly SensorInfo sVcore, s12, s5, s33;
        double? vcoreMin, vcoreMax, v12Min, v12Max, v5Min, v5Max, v33Min, v33Max, ramMax;
        double? lastVcore, last12, last5, last33, lastRam;
        long totalMb, availMb;
        double lastDiagMono = double.NegativeInfinity;
        volatile bool diagBusy;
        bool saveProblemLogged, diskProblemLogged;   // each said once per start: only troubleshooting data, protection never needs it
        List<Dictionary<string, object>> cachedDisks = new List<Dictionary<string, object>>();
        readonly object diskGate = new object();

        public SystemTelemetry(ISensorSource src, string diagPath, string bootId, bool fakeMode, object fakeDisks)
        {
            this.diagPath = diagPath;
            this.bootId = bootId ?? "";
            this.fakeMode = fakeMode;
            this.fakeDisks = fakeDisks;
            var volts = src.Sensors.Where(x => x.Type == "Voltage" && x.HardwareType != BoardFans.Chip).ToList();
            sVcore = Pick(volts, new[] { "vcore", "cpu vcore" }, new[] { "soc", "vdd" });
            s12 = Pick(volts, new[] { "+12v", "12v" }, new[] { "standby", "sb" });
            s5 = Pick(volts, new[] { "+5v", "5v" }, new[] { "5vsb", "standby", "sb" });
            s33 = Pick(volts, new[] { "+3.3v", "3.3v", "3vcc" }, new[] { "3vsb", "vbat", "standby", "sb" });
        }

        static SensorInfo Pick(List<SensorInfo> list, string[] want, string[] avoid)
        {
            foreach (string w in want)
            {
                var hit = list.FirstOrDefault(x =>
                {
                    string n = (x.Name ?? "").ToLowerInvariant();
                    return n.Contains(w) && !avoid.Any(a => n.Contains(a));
                });
                if (hit != null) return hit;
            }
            return null;
        }

        static void Track(double? v, ref double? min, ref double? max, ref double? last)
        {
            if (!v.HasValue) return;
            last = v;
            if (!min.HasValue || v.Value < min.Value) min = v;
            if (!max.HasValue || v.Value > max.Value) max = v;
        }

        public void Sample(Recorder recorder)
        {
            double? vc = sVcore != null ? sVcore.Read() : null;
            double? v12 = s12 != null ? s12.Read() : null;
            double? v5 = s5 != null ? s5.Read() : null;
            double? v33 = s33 != null ? s33.Read() : null;
            Track(vc, ref vcoreMin, ref vcoreMax, ref lastVcore);
            Track(v12, ref v12Min, ref v12Max, ref last12);
            Track(v5, ref v5Min, ref v5Max, ref last5);
            Track(v33, ref v33Min, ref v33Max, ref last33);

            double? ramPct = ReadMemory();
            if (ramPct.HasValue)
            {
                lastRam = ramPct;
                if (!ramMax.HasValue || ramPct.Value > ramMax.Value) ramMax = ramPct;
            }
            recorder.AddMetrics(vc, v12, v5, v33, ramPct, Summary());
        }

        double? ReadMemory()
        {
            try
            {
                var m = new MEMORYSTATUSEX { dwLength = (uint)Marshal.SizeOf(typeof(MEMORYSTATUSEX)) };
                if (!GlobalMemoryStatusEx(ref m)) return null;
                totalMb = (long)(m.ullTotalPhys / (1024UL * 1024UL));
                availMb = (long)(m.ullAvailPhys / (1024UL * 1024UL));
                return (double)m.dwMemoryLoad;
            }
            catch { return null; }
        }

        public Dictionary<string, object> Summary()
        {
            var d = new Dictionary<string, object>();
            if (vcoreMin.HasValue) { d["vcoreMin"] = vcoreMin.Value; d["vcoreMax"] = vcoreMax.Value; }
            if (v12Min.HasValue) { d["v12Min"] = v12Min.Value; d["v12Max"] = v12Max.Value; }
            if (v5Min.HasValue) { d["v5Min"] = v5Min.Value; d["v5Max"] = v5Max.Value; }
            if (v33Min.HasValue) { d["v33Min"] = v33Min.Value; d["v33Max"] = v33Max.Value; }
            if (ramMax.HasValue) d["ramMax"] = ramMax.Value;
            return d;
        }

        public void Tick(double nowMono, double elapsedSinceStart)
        {
            if (diagBusy) return;
            // First snapshot 10 s after start (after boot I/O settles), then every 5 min.
            bool due = double.IsNegativeInfinity(lastDiagMono) ? elapsedSinceStart >= 10 : nowMono - lastDiagMono >= 300;
            if (!due) return;
            lastDiagMono = nowMono;
            SaveAsync();
        }

        public void SaveAsync()
        {
            if (diagBusy) return;
            diagBusy = true;
            var voltsSnap = new Dictionary<string, object>
            {
                { "current", new Dictionary<string, object> { { "vcore", lastVcore }, { "v12", last12 }, { "v5", last5 }, { "v33", last33 } } },
                { "min", new Dictionary<string, object> { { "vcore", vcoreMin }, { "v12", v12Min }, { "v5", v5Min }, { "v33", v33Min } } },
                { "max", new Dictionary<string, object> { { "vcore", vcoreMax }, { "v12", v12Max }, { "v5", v5Max }, { "v33", v33Max } } }
            };
            var memSnap = new Dictionary<string, object> { { "usedPct", lastRam }, { "totalMb", totalMb }, { "availMb", availMb } };
            ThreadPool.QueueUserWorkItem(delegate
            {
                try
                {
                    var disks = ReadDisks();
                    lock (diskGate) cachedDisks = disks;
                    var whea = ReadWheaSinceBoot();
                    var doc = new Dictionary<string, object>
                    {
                        { "version", Program.Version },
                        { "savedAt", Json.Iso(Clock.Now) },
                        { "bootId", bootId },
                        { "uptimeS", Math.Round(Recorder.BootClock(), 1) },
                        { "memory", memSnap },
                        { "voltages", voltsSnap },
                        { "whea", whea },
                        { "disks", disks }
                    };
                    Json.WriteAtomic(diagPath, doc);
                }
                catch (Exception e)
                {
                    if (!saveProblemLogged) { saveProblemLogged = true; Log.Write("Diagnostics: couldn't save diagnostics.json (" + e.Message + "). Only troubleshooting data is missing; protection isn't affected."); }
                }
                finally { diagBusy = false; }
            });
        }

        public List<Dictionary<string, object>> CachedDisks() { lock (diskGate) return new List<Dictionary<string, object>>(cachedDisks); }

        Dictionary<string, object> ReadWheaSinceBoot()
        {
            var res = new Dictionary<string, object> { { "countSinceBoot", 0 }, { "fatalCount", 0 }, { "correctedCount", 0 }, { "recent", new List<Dictionary<string, object>>() } };
            if (fakeMode) return res;
            try
            {
                DateTime boot = Clock.Now.AddSeconds(-Recorder.BootClock());
                var list = Recorder.ReadHardwareErrors(boot);
                int fatal = 0, corrected = 0;
                var recent = new List<Dictionary<string, object>>();
                foreach (var e in list)
                {
                    int id = (int)(Json.Num(e, "id") ?? 0);
                    if (Recorder.FatalIds.Contains(id)) fatal++;
                    else if (Recorder.CorrectedIds.Contains(id)) corrected++;
                    if (recent.Count < 20)
                    {
                        var item = new Dictionary<string, object>(e);
                        string where = Recorder.Where(id).TrimStart(',', ' ');
                        if (where.Length > 0) item["where"] = where;
                        recent.Add(item);
                    }
                }
                res["countSinceBoot"] = list.Count;
                res["fatalCount"] = fatal;
                res["correctedCount"] = corrected;
                res["recent"] = recent;
            }
            catch { }
            return res;
        }

        List<Dictionary<string, object>> ReadDisks()
        {
            var list = new List<Dictionary<string, object>>();
            if (fakeMode)
            {
                if (fakeDisks is object[])
                    foreach (object d in (object[])fakeDisks) if (d is Dictionary<string, object>) list.Add((Dictionary<string, object>)d);
                return list;
            }
            try
            {
                string dll = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "lhm", "DiskInfoToolkit.dll");
                if (!File.Exists(dll)) return list;
                var asm = Assembly.LoadFrom(dll);
                var mgr = asm.GetType("DiskInfoToolkit.StorageManager");
                if (mgr == null) return list;
                mgr.GetMethod("ReloadStorages", BindingFlags.Public | BindingFlags.Static).Invoke(null, null);
                var storages = mgr.GetProperty("Storages", BindingFlags.Public | BindingFlags.Static).GetValue(null, null) as System.Collections.IEnumerable;
                if (storages == null) return list;
                foreach (object st in storages)
                {
                    var d = new Dictionary<string, object>();
                    d["driveNumber"] = Prop(st, "DriveNumber");
                    d["model"] = Convert.ToString(Prop(st, "Model"), CultureInfo.InvariantCulture) ?? "";
                    d["firmware"] = Convert.ToString(Prop(st, "Firmware"), CultureInfo.InvariantCulture) ?? "";
                    d["busType"] = Convert.ToString(Prop(st, "BusType"), CultureInfo.InvariantCulture) ?? "";
                    d["isNvme"] = Prop(st, "IsNVMe") ?? false;
                    d["isSsd"] = Prop(st, "IsSSD") ?? false;
                    object sz = Prop(st, "TotalSize");
                    if (sz != null) d["totalGb"] = Math.Round(Convert.ToDouble(sz, CultureInfo.InvariantCulture) / (1024.0 * 1024.0 * 1024.0), 1);
                    object sm = Prop(st, "Smart");
                    if (sm != null)
                    {
                        d["status"] = Convert.ToString(Prop(sm, "DiskStatus"), CultureInfo.InvariantCulture) ?? "Unknown";
                        d["lifePct"] = Prop(sm, "Life");
                        d["tempC"] = Prop(sm, "Temperature");
                        d["tempWarnC"] = Prop(sm, "TemperatureWarning");
                        d["tempCritC"] = Prop(sm, "TemperatureCritical");
                        ulong poh = Convert.ToUInt64(Prop(sm, "MeasuredPowerOnHours") ?? 0UL, CultureInfo.InvariantCulture);
                        if (poh == 0) poh = Convert.ToUInt64(Prop(sm, "DetectedPowerOnHours") ?? 0UL, CultureInfo.InvariantCulture);
                        d["powerOnHours"] = poh;
                        d["powerOnCount"] = Prop(sm, "PowerOnCount");
                        d["hostReads"] = Prop(sm, "HostReads");
                        d["hostWrites"] = Prop(sm, "HostWrites");
                        bool nvme = d["isNvme"] is bool && (bool)d["isNvme"];   // the IDs below are SATA ones: on NVMe, 05 is just "percentage used"
                        var warns = new List<Dictionary<string, object>>();
                        var attrs = Prop(sm, "SmartAttributes") as System.Collections.IEnumerable;
                        if (attrs != null)
                        {
                            foreach (object a in attrs)
                            {
                                int aid = Convert.ToInt32(Prop(a, "ID") ?? 0, CultureInfo.InvariantCulture);
                                ulong raw = Convert.ToUInt64(Prop(a, "RawValue") ?? 0UL, CultureInfo.InvariantCulture);
                                int cur = Convert.ToInt32(Prop(a, "CurrentValue") ?? 0, CultureInfo.InvariantCulture);
                                int thr = Convert.ToInt32(Prop(a, "ThresholdValue") ?? 0, CultureInfo.InvariantCulture);
                                bool critId = !nvme && (aid == 0x05 || aid == 0xC5 || aid == 0xC6);
                                if (!nvme && aid == 0xC7) { if (raw > 0) d["cableErrors"] = raw; continue; }   // transfer errors: the cable or plug, not a dying drive
                                if ((critId && raw > 0) || (cur > 0 && thr > 0 && cur <= thr))
                                    warns.Add(new Dictionary<string, object> {
                                        { "id", "0x" + aid.ToString("X2", CultureInfo.InvariantCulture) },
                                        { "name", Convert.ToString(Prop(a, "Name"), CultureInfo.InvariantCulture) ?? "" },
                                        { "raw", raw }, { "current", cur }, { "threshold", thr }
                                    });
                            }
                        }
                        if (warns.Count > 0) d["smartWarnings"] = warns;
                    }
                    list.Add(d);
                }
            }
            catch (Exception e)
            {
                Exception x = e is TargetInvocationException && e.InnerException != null ? e.InnerException : e;
                if (!diskProblemLogged) { diskProblemLogged = true; Log.Write("Diagnostics: couldn't read the disks' health data (" + x.Message + "). Only troubleshooting data is missing; protection isn't affected."); }
            }
            return list;
        }

        static object Prop(object o, string name)
        {
            if (o == null) return null;
            var p = o.GetType().GetProperty(name, BindingFlags.Public | BindingFlags.Instance);
            return p != null ? p.GetValue(o, null) : null;
        }
    }

    // ------------------------------------------------------------------ fans on an ASUS board's second sensor chip
    // Some ASUS boards have a second sensor chip, the embedded controller, which Windows itself also depends on.
    // Reading it every 2 s can make the whole PC stutter on some of them (games and sound too). It holds only a few
    // fans: the CPU_OPT header, and the small chipset and VRM fans built into the board. So:
    //   - after every start (and wake: "Shut down" with Fast Startup is one) look at it for a little while
    //   - nothing spinning there: say so in the log and leave the chip alone
    //   - something spinning: keep reading it, and let the tray ask the user once what they want:
    //       "move" = they'll move the plug   "hide" = stop reading it   "keep" = leave everything as it is
    //   - a chip with the pump or CPU sensor on it is always read: protection comes first, whatever the answer
    // Until there is an answer nothing changes. Other makes (a Framework laptop's only fans are on such a chip) are
    // read as always and never asked.
    class BoardFans
    {
        public const string Chip = "EmbeddedController";
        readonly ISensorSource src; readonly List<SensorInfo> fans; readonly string path; readonly double lookSeconds;
        readonly bool pumpOnChip, needed;
        readonly HashSet<string> seen = new HashSet<string>();
        double lookFrom, lookUntil; bool looking; string answer; DateTime? answeredAt, firstAt; string lastLog;

        // null when this board has nothing to ask about.
        public static BoardFans For(ISensorSource src, SensorInfo pump, SensorInfo cpuTemp, double now, double lookSeconds)
        {
            if (!src.Sensors.Any(x => x.HardwareType == Chip)) return null;
            if (src.Board == null || !src.Board.StartsWith("ASUS", StringComparison.OrdinalIgnoreCase)) return null;
            return new BoardFans(src, pump, cpuTemp, now, lookSeconds);
        }
        BoardFans(ISensorSource src, SensorInfo pump, SensorInfo cpuTemp, double now, double lookSeconds)
        {
            this.src = src; this.lookSeconds = lookSeconds;
            path = Path.Combine(Paths.Root, "board-fans.json");
            fans = src.Sensors.Where(x => x.HardwareType == Chip && x.Type == "Fan").ToList();
            pumpOnChip = pump != null && pump.HardwareType == Chip;
            needed = pumpOnChip || (cpuTemp != null && cpuTemp.HardwareType == Chip);
            var d = Json.ReadFile(path, 4096);
            if (d != null) { answer = Known(Json.Str(d, "answer")); answeredAt = Json.Date(d, "at"); firstAt = Json.Date(d, "firstAt") ?? answeredAt; }
            Look(now);
        }
        static string Known(string a) { return a == "move" || a == "hide" || a == "keep" ? a : null; }
        // Built into the board: nothing to unplug. The rest are headers.
        static bool Fixed(SensorInfo f) { return f.Name.IndexOf("chipset", StringComparison.OrdinalIgnoreCase) >= 0 || f.Name.IndexOf("VRM", StringComparison.OrdinalIgnoreCase) >= 0; }
        bool Hidden { get { return answer == "hide" && !needed; } }

        void Look(double now)
        {
            looking = !Hidden && fans.Count > 0;
            seen.Clear();
            lookFrom = now + Math.Min(5, lookSeconds / 3);   // right after a wake the readings can still be the ones from before
            lookUntil = now + lookSeconds;
            src.ReadController = looking || needed;
            if (!looking) Say(Hidden ? "fans on the second sensor chip are hidden (your choice)." : "no fans on the second sensor chip.");
        }
        public void Woke(double now) { Look(now); }

        // Once per check, right after the sensors were read.
        public void Update(double now, DateTime wall)
        {
            TakeAnswer(wall);
            if (!src.ReadController) return;
            if (looking && now < lookFrom) return;
            foreach (var f in fans) { double? v = f.Read(); if (v.HasValue && v.Value > 0) seen.Add(f.Id); }
            if (!looking || now < lookUntil) return;
            looking = false;
            if (answer == "move" && !pumpOnChip && !fans.Any(f => !Fixed(f) && seen.Contains(f.Id)))
            {
                Save(null, wall);   // moved (or unplugged): done. Built-in fans still spinning get their own question.
                Log.Write("Board fans: the plug on the second sensor chip was moved.");
            }
            if (seen.Count == 0 && answer != "keep" && !needed)
            {
                src.ReadController = false;
                Say("nothing is spinning on the second sensor chip, so LoopMedic doesn't read it.");
            }
            else Say("reading the second sensor chip: " + string.Join(", ", fans.Where(f => seen.Contains(f.Id)).Select(f => f.Name)) +
                     (needed ? " (your " + (pumpOnChip ? "pump" : "CPU") + " sensor is on it)" : "") + ".");
        }
        void Say(string what) { string t = "Board fans (" + src.Board + "): " + what; if (t != lastLog) { lastLog = t; Log.Write(t); } }

        // The tray's answer (control\board-fans.json). Anyone signed in can write there, so only three words count,
        // each request once, never one dated ahead - and the worst it can do is hide a fan that protects nothing.
        void TakeAnswer(DateTime wall)
        {
            var d = Control.ReadDoc("board-fans.json");
            if (d == null) return;
            string a = Known(Json.Str(d, "answer")); DateTime? at = Json.Date(d, "at");
            if (a == null || !at.HasValue || (at.Value - wall).TotalSeconds > 5) return;
            if (answeredAt.HasValue && at.Value <= answeredAt.Value) return;
            if (a == "hide" && needed) return;
            Save(a, at.Value);
            Log.Write("Board fans: answer from the tray - " + (a == "move" ? "the plug will be moved." : a == "hide" ? "hide them." : "leave them as they are."));
            if (Hidden) { looking = false; src.ReadController = false; }
        }
        void Save(string a, DateTime at)
        {
            if (a != "move" || answer != "move") firstAt = at;   // "I'll move it" again after the reminder isn't a new promise
            answer = a; answeredAt = at;
            try { Json.WriteAtomic(path, new Dictionary<string, object> { { "answer", a }, { "at", Json.Iso(at) }, { "firstAt", Json.Iso(firstAt.Value) } }); }
            catch (Exception e) { Log.Write("Couldn't save board-fans.json (" + e.Message + ") - protection is not affected."); }
        }

        public bool Shows(SensorInfo f) { return f.HardwareType != Chip || src.ReadController; }

        // For the tray: null = nothing to ask. "answer":"move" = it may remind them, once, after their next sign-in.
        public Dictionary<string, object> ForStatus()
        {
            if (looking || !src.ReadController || seen.Count == 0 || answer == "hide" || answer == "keep") return null;
            if (needed && !pumpOnChip) return null;   // the CPU sensor is on the chip: no answer would change anything
            var on = fans.Where(f => seen.Contains(f.Id)).ToList();
            bool canMove = on.Any(f => !Fixed(f));
            if (answer == "move" && !canMove) return null;
            return new Dictionary<string, object> {
                { "board", src.Board }, { "fans", on.Where(f => !Fixed(f)).Select(f => f.Name).ToArray() },
                { "builtIn", on.Where(Fixed).Select(f => f.Name).ToArray() },
                { "canMove", canMove }, { "pump", pumpOnChip }, { "answer", answer }, { "since", answer != null && firstAt.HasValue ? Json.Iso(firstAt.Value) : null } };
        }
    }

    // ------------------------------------------------------------------ dead case fan + zero-RPM learning (warning only)
    class FanWatch
    {
        public class Entry
        {
            public bool SeenSpin, Muted, ZeroWhileHot, Warned, WasIdle;
            public bool StoppedCool, StoppedWarm;   // CPU < 55 C / >= 60 C at the moment this stop began
            public double LastRpm;
            public double? ZeroSinceMono, HotZeroSinceMono, WarmSinceMono;
            public string StoppedAt;
            public int Cycles;
            public DateTime? FirstCycle;
            public string State = "";   // "", "idle", or "stopped"
        }

        readonly string path;
        readonly Dictionary<string, Entry> entries = new Dictionary<string, Entry>();
        bool dirty;
        double lastSaveMono;

        public FanWatch(string root) { path = Path.Combine(root, "fan-curves.json"); Load(); }

        void Load()
        {
            var d = Json.ReadFile(path, 128 * 1024);
            if (d == null) return;
            foreach (var kv in d)
            {
                var m = kv.Value as Dictionary<string, object>;
                if (m == null) continue;
                entries[kv.Key] = new Entry
                {
                    Muted = Json.Bool(m, "muted"),
                    Cycles = (int)(Json.Num(m, "cycles") ?? 0),
                    FirstCycle = Json.Date(m, "firstCycle"),
                    LastRpm = Json.Num(m, "lastRpm") ?? 0,
                    SeenSpin = Json.Bool(m, "seenSpin")
                };
            }
        }

        public void Save(bool force, double nowMono)
        {
            if (!dirty || (!force && nowMono - lastSaveMono < 60)) return;
            dirty = false; lastSaveMono = nowMono;
            try
            {
                var outD = new Dictionary<string, object>();
                foreach (var kv in entries)
                {
                    outD[kv.Key] = new Dictionary<string, object> {
                        { "muted", kv.Value.Muted }, { "cycles", kv.Value.Cycles },
                        { "firstCycle", kv.Value.FirstCycle.HasValue ? Json.Iso(kv.Value.FirstCycle.Value) : null },
                        { "lastRpm", kv.Value.LastRpm }, { "seenSpin", kv.Value.SeenSpin }
                    };
                }
                Json.WriteAtomic(path, outD);
            }
            catch { }
        }

        public void Mute(string id)
        {
            if (string.IsNullOrEmpty(id)) return;
            Entry e;
            if (!entries.TryGetValue(id, out e)) { e = new Entry(); entries[id] = e; }
            e.Muted = true; e.Warned = false; e.State = e.ZeroSinceMono.HasValue ? "idle" : "";
            dirty = true;
            Log.Write("Case fan muted (" + id + "): won't warn when idle.");
        }

        // Is this fan known to switch itself off (3+ clean stop/start cycles, the first one learnDays or more ago)?
        public static bool IsLearned(Entry e, DateTime nowWall, double learnDays)
        {
            return e.Cycles >= 3 && e.FirstCycle.HasValue && (nowWall - e.FirstCycle.Value).TotalDays >= learnDays;
        }

        // Rules (all warning only):
        //   1. Every fan: stopped while the CPU is >= 60 C and it stays >= 60 C for stopS (60 s). A fan still learning
        //      also counts a warm-up that comes after it stopped; a learned fan only a stop that began while warm.
        //   2. Every fan: at 0 rpm while the CPU is >= 70 C for hotStopS (2 min).
        //   3. Learning only: at 0 rpm for coolStopS (15 min) at all.
        // A stop that began below 55 C, never reached 60 C, lasted minCycleS or more (not a one-reading tach glitch)
        // and ended with the fan starting again on its own is one learning cycle - however long it lasted.
        public Entry Update(string id, string name, double? rpm, double? temp, double nowMono, DateTime nowWall,
                            int stopS, int coolStopS, int hotStopS, double learnDays)
        {
            Entry e;
            if (!entries.TryGetValue(id, out e)) { e = new Entry(); entries[id] = e; }
            if (!rpm.HasValue) return e;
            double r = rpm.Value;
            if (r > 0)
            {
                if (e.Warned) Log.Write("Case fan " + name + " spinning again (" + r.ToString("0") + " rpm).");
                double minCycleS = Math.Min(30, stopS);
                if (e.ZeroSinceMono.HasValue && e.StoppedCool && !e.ZeroWhileHot && !e.Muted && nowMono - e.ZeroSinceMono.Value >= minCycleS)
                {
                    e.Cycles++;
                    if (!e.FirstCycle.HasValue) e.FirstCycle = nowWall;
                    dirty = true;
                }
                if (!e.SeenSpin) { e.SeenSpin = true; dirty = true; }
                e.LastRpm = r; e.ZeroSinceMono = null; e.HotZeroSinceMono = null; e.WarmSinceMono = null;
                e.ZeroWhileHot = false; e.StoppedCool = false; e.StoppedWarm = false;
                e.Warned = false; e.WasIdle = false; e.StoppedAt = null; e.State = "";
                return e;
            }

            // rpm <= 0
            if (!e.SeenSpin || e.Muted) { e.State = e.SeenSpin ? "idle" : ""; return e; }
            bool warm = temp.HasValue && temp.Value >= 60;
            if (!e.ZeroSinceMono.HasValue)
            {
                e.ZeroSinceMono = nowMono;
                e.StoppedAt = nowWall.ToString("HH:mm");
                e.StoppedWarm = warm;
                e.StoppedCool = temp.HasValue && temp.Value < 55;
                e.ZeroWhileHot = false;
            }
            if (warm) { e.ZeroWhileHot = true; if (!e.WarmSinceMono.HasValue) e.WarmSinceMono = nowMono; }
            else e.WarmSinceMono = null;
            if (temp.HasValue && temp.Value >= 70) { if (!e.HotZeroSinceMono.HasValue) e.HotZeroSinceMono = nowMono; }
            else e.HotZeroSinceMono = null;

            bool learned = IsLearned(e, nowWall, learnDays);
            double held = nowMono - e.ZeroSinceMono.Value;
            bool hotRule = e.HotZeroSinceMono.HasValue && nowMono - e.HotZeroSinceMono.Value >= hotStopS;
            bool isStopped;
            if (learned)
                isStopped = hotRule || (e.StoppedWarm && e.WarmSinceMono.HasValue && nowMono - e.WarmSinceMono.Value >= stopS);
            else
                isStopped = hotRule || (e.ZeroWhileHot && held >= stopS) || held >= coolStopS;

            if (isStopped)
            {
                e.State = "stopped"; e.WasIdle = false;
                if (!e.Warned)
                {
                    e.Warned = true;
                    string msg = "Case fan " + name + " stopped at " + e.StoppedAt + " (was " + e.LastRpm.ToString("N0") + " rpm).";
                    Log.Write("WARNING: " + msg);
                    Mail.Send("Case fan stopped: " + name, msg + "\r\n\r\nThis is a warning only (LoopMedic will not power off for a case fan). " +
                              "If this fan uses a zero-RPM curve, click \"It's meant to be off\" in the tray.", false);
                }
            }
            else
            {
                e.State = "idle"; e.WasIdle = true;
            }
            return e;
        }
    }

    // ------------------------------------------------------------------ monthly checkup
    // Running totals since the last report (checkup-period.json, saved hourly and on a trip) and, right after a monthly
    // self-test, a six-line report (checkups.json keeps the last 12). Peaks come from the readings the watchdog
    // believed (glitches already filtered out). Mostly proof of life: a report arriving says LoopMedic is running
    // and email works. It never changes the protection.
    class Checkup
    {
        public const double MinDays = 20;
        readonly string path, reportsPath;
        Dictionary<string, object> p;
        double on, paused, notWatching, notRunning;
        Dictionary<string, double> warnings = new Dictionary<string, double>();
        List<object> powerOffs = new List<object>(), unexpected = new List<object>();
        double? hottestC, pumpMinRpm; string hottestAt, pumpMinAt;
        double lastSave;

        double rawGap;    // time since LoopMedic last counted (same boot) or since boot (new boot / no file yet)

        public Checkup(string root, string bootId, double uptimeS, DateTime? lastAlive, bool freshFiles = false, bool countGap = true)
        {
            path = Path.Combine(root, "checkup-period.json");
            reportsPath = Path.Combine(root, "checkups.json");
            p = freshFiles ? null : Json.ReadFile(path, 64 * 1024);
            bool fresh = p == null;    // first run (e.g. right after the update to 2.4.0): nothing to compare with
            DateTime now = Clock.Now;
            if (p == null || !Json.Date(p, "start").HasValue) p = new Dictionary<string, object> { { "start", Json.Iso(now) } };
            object o;
            var sec = p.TryGetValue("seconds", out o) ? o as Dictionary<string, object> : null;
            on = Json.Num(sec, "on") ?? 0; paused = Json.Num(sec, "paused") ?? 0; notWatching = Json.Num(sec, "notWatching") ?? 0; notRunning = Json.Num(sec, "notRunning") ?? 0;
            var w = p.TryGetValue("warnings", out o) ? o as Dictionary<string, object> : null;
            if (w != null) foreach (var kv in w) { double? v = Json.Num(w, kv.Key); if (v.HasValue) warnings[kv.Key] = v.Value; }
            if (p.TryGetValue("powerOffs", out o) && o is object[]) powerOffs.AddRange(((object[])o).OfType<Dictionary<string, object>>().Where(x => Json.Str(x, "at") != null).Cast<object>());
            if (p.TryGetValue("unexpected", out o) && o is object[]) unexpected.AddRange(((object[])o).OfType<Dictionary<string, object>>().Where(x => Json.Str(x, "at") != null).Cast<object>());
            var h = p.TryGetValue("hottest", out o) ? o as Dictionary<string, object> : null;
            if (h != null) { hottestC = Json.Num(h, "c"); hottestAt = Json.Str(h, "at"); }
            var pm = p.TryGetValue("pumpMin", out o) ? o as Dictionary<string, object> : null;
            if (pm != null) { pumpMinRpm = Json.Num(pm, "rpm"); pumpMinAt = Json.Str(pm, "at"); }
            // time LoopMedic wasn't running while the PC was on: the same boot -> since we last saw ourselves (the
            // power-off log's last save, every minute, or the hourly save here); a new boot -> from boot until now
            // (seconds normally; minutes if the task failed to start)
            DateTime? seen = Json.Date(p, "lastSeen");
            if (lastAlive.HasValue && (!seen.HasValue || lastAlive.Value > seen.Value)) seen = lastAlive;
            rawGap = !fresh && seen.HasValue && bootId.Length > 0 && Json.Str(p, "boot") == bootId ? (now - seen.Value).TotalSeconds : uptimeS;
            double gap = fresh ? 0 : rawGap;
            if (countGap && gap > 120 && gap < 40 * 86400) { notRunning += gap; on += gap; }
            p["boot"] = bootId;
            lastSave = Clock.Mono;
        }

        public void Tick(double dt, bool isPaused, bool isNotWatching, IEnumerable<string> warns, double? temp, double? rpm, bool pumpOk)
        {
            if (dt <= 0 || dt > 10) return;          // asleep (or a long stall): not "on" time
            on += dt;
            if (isPaused) paused += dt;
            else if (isNotWatching) notWatching += dt;
            foreach (string wtext in warns)
            {
                string key = wtext.Split(':')[0];
                int dash = key.IndexOf(" - ", StringComparison.Ordinal);
                if (dash >= 0) key = key.Substring(0, dash);
                key = key.Trim(); if (key.Length > 80) key = key.Substring(0, 80);
                double v; warnings.TryGetValue(key, out v); warnings[key] = v + dt;
            }
            if (temp.HasValue && (!hottestC.HasValue || temp.Value > hottestC.Value)) { hottestC = Math.Round(temp.Value, 1); hottestAt = Json.Iso(Clock.Now); }
            if (pumpOk && rpm.HasValue && (!pumpMinRpm.HasValue || rpm.Value < pumpMinRpm.Value)) { pumpMinRpm = Math.Round(rpm.Value); pumpMinAt = Json.Iso(Clock.Now); }
        }

        public void PowerOff(string reason)
        {
            powerOffs.Add(new Dictionary<string, object> { { "at", Json.Iso(Clock.Now) }, { "reason", reason.Length > 200 ? reason.Substring(0, 200) : reason } });
            if (powerOffs.Count > 20) powerOffs.RemoveRange(0, powerOffs.Count - 20);
            Save();
        }

        public void UnexpectedShutdown(string at)
        {
            unexpected.Add(new Dictionary<string, object> { { "at", at } });
            if (unexpected.Count > 20) unexpected.RemoveRange(0, unexpected.Count - 20);
        }

        Dictionary<string, object> Doc()
        {
            p["lastSeen"] = Json.Iso(Clock.Now);
            p["seconds"] = new Dictionary<string, object> { { "on", Math.Round(on) }, { "paused", Math.Round(paused) }, { "notWatching", Math.Round(notWatching) }, { "notRunning", Math.Round(notRunning) } };
            p["warnings"] = warnings.ToDictionary(kv => kv.Key, kv => (object)Math.Round(kv.Value));
            p["powerOffs"] = powerOffs.ToArray(); p["unexpected"] = unexpected.ToArray();
            p["hottest"] = hottestC.HasValue ? new Dictionary<string, object> { { "c", hottestC }, { "at", hottestAt } } : null;
            p["pumpMin"] = pumpMinRpm.HasValue ? new Dictionary<string, object> { { "rpm", pumpMinRpm }, { "at", pumpMinAt } } : null;
            return p;
        }

        public void Save()
        {
            lastSave = Clock.Mono;
            try { Json.WriteDurable(path, Json.Ser.Serialize(Doc())); } catch { }
        }

        public void MaybeSave(double mono) { if (mono - lastSave >= 3600) Save(); }

        public bool Due(double minDays)
        {
            DateTime? start = Json.Date(p, "start");
            return start.HasValue && (Clock.Now - start.Value).TotalSeconds >= minDays * 86400;
        }

        public static string Dur(double s)
        {
            long t = (long)Math.Max(0, s);
            if (t < 60) return t + " s";
            long h = t / 3600, m = (t / 60) % 60;
            return h > 0 && m > 0 ? h + " h " + m + " min" : h > 0 ? h + " h" : m + " min";
        }

        static string Md(DateTime d) { return d.ToString("MMM dd", CultureInfo.InvariantCulture); }

        // make the report, start a new period, return it
        public Dictionary<string, object> Report(Dictionary<string, object> selfTest, double cpuMax, double pumpMin, string what, bool pumpWatched)
        {
            double onS = Math.Max(1, on), offS = paused + notWatching + notRunning;
            double pct = Math.Max(0, 100 * (1 - offS / onS));
            string l1;
            if (offS < 60) l1 = "Protected the whole time this PC was on (" + Dur(onS) + ").";
            else
            {
                var parts = new List<string>();
                if (paused >= 60) parts.Add("paused " + Dur(paused));
                if (notWatching >= 60) parts.Add("not watching " + Dur(notWatching));
                if (notRunning >= 60) parts.Add("LoopMedic not running " + Dur(notRunning));
                l1 = "Protected " + pct.ToString("0", CultureInfo.InvariantCulture) + "% of the time this PC was on (" + Dur(onS) + "): " + string.Join(" · ", parts) + ".";
            }
            string l2;
            if (powerOffs.Count == 0 && unexpected.Count == 0) l2 = "Power-offs: none.";
            else
            {
                var bits = new List<string>();
                if (powerOffs.Count > 0)
                {
                    var last = powerOffs[powerOffs.Count - 1] as Dictionary<string, object>;
                    DateTime? at = Json.Date(last, "at");
                    bits.Add(powerOffs.Count + " by LoopMedic" + (at.HasValue ? " (last " + at.Value.ToString("MMM dd, HH:mm", CultureInfo.InvariantCulture) + ": " + Json.Str(last, "reason") + ")" : ""));
                }
                if (unexpected.Count > 0) bits.Add(unexpected.Count + " unexpected");
                l2 = "Power-offs: " + string.Join("; ", bits) + ".";
            }
            var warns = warnings.Where(kv => kv.Value >= 60).OrderByDescending(kv => kv.Value).ToList();
            string l3 = warns.Count == 0 ? "Warnings: none." : "Warnings: " + string.Join(", ", warns.Take(4).Select(kv => kv.Key + " (" + Dur(kv.Value) + ")")) + ".";
            DateTime? stAt = Json.Date(selfTest, "at");
            bool stOk = Json.Str(selfTest, "ok") == "True";
            string l4 = !stAt.HasValue ? "Self-test: not run yet." : stOk ? "Self-test: passed (" + Md(stAt.Value) + ")." : "Self-test: FAILED (" + Md(stAt.Value) + ") - " + Json.Str(selfTest, "detail") + ".";
            string l5 = hottestC.HasValue ? "Hottest CPU: " + hottestC.Value.ToString("0", CultureInfo.InvariantCulture) + " °C (limit " + cpuMax.ToString("0", CultureInfo.InvariantCulture) + " °C, " +
                        Math.Max(0, cpuMax - hottestC.Value).ToString("0", CultureInfo.InvariantCulture) + " °C to spare)." : "Hottest CPU: no readings.";
            string cap = what.Length > 0 ? char.ToUpperInvariant(what[0]) + what.Substring(1) : what;
            string l6 = !pumpWatched ? cap + ": not watched (temperature-only protection)."
                      : pumpMinRpm.HasValue ? cap + " never below " + pumpMinRpm.Value.ToString("#,0", CultureInfo.InvariantCulture) + " rpm (warning line " + pumpMin.ToString("#,0", CultureInfo.InvariantCulture) + " rpm)."
                      : cap + ": no readings.";
            bool good = powerOffs.Count == 0 && unexpected.Count == 0 && notWatching + notRunning < 3600 && warns.Count == 0 && stOk;
            DateTime? start = Json.Date(p, "start");
            // named for the month it covers (the middle of the period), not the day it was made
            DateTime covered = start.HasValue && start.Value < Clock.Now ? start.Value.AddTicks((Clock.Now - start.Value).Ticks / 2) : Clock.Now;
            var rep = new Dictionary<string, object> { { "at", Json.Iso(Clock.Now) }, { "from", Json.Str(p, "start") }, { "good", good },
                { "title", "Checkup (" + covered.ToString("MMMM", CultureInfo.InvariantCulture) + ")" },
                { "lines", new[] { l1, l2, l3, l4, l5, l6 } } };
            var hist = Json.ReadFile(reportsPath, 128 * 1024);
            var lst = new List<object>();
            object o;
            if (hist != null && hist.TryGetValue("reports", out o) && o is object[]) lst.AddRange(((object[])o).Where(x => x is Dictionary<string, object>));
            if (lst.Count > 11) lst.RemoveRange(0, lst.Count - 11);
            lst.Add(rep);
            try { Json.WriteDurable(reportsPath, Json.Ser.Serialize(new Dictionary<string, object> { { "reports", lst.ToArray() } })); } catch { }
            string boot = Json.Str(p, "boot") ?? "";
            p = new Dictionary<string, object> { { "start", Json.Iso(Clock.Now) }, { "boot", boot } };
            on = paused = notWatching = notRunning = 0; warnings.Clear(); powerOffs.Clear(); unexpected.Clear();
            hottestC = null; pumpMinRpm = null; hottestAt = pumpMinAt = null;
            Save();
            return rep;
        }

        public static Dictionary<string, object> Latest(string root)
        {
            var d = Json.ReadFile(Path.Combine(root, "checkups.json"), 128 * 1024);
            object o;
            if (d == null || !d.TryGetValue("reports", out o) || !(o is object[])) return null;
            var r = ((object[])o).OfType<Dictionary<string, object>>().LastOrDefault();
            object lines;
            if (r == null || Json.Str(r, "title") == null || !r.TryGetValue("lines", out lines) || !(lines is object[])) return null;
            var copy = new Dictionary<string, object>(r);
            copy["lines"] = ((object[])lines).Take(12).Select(x => { string t = Convert.ToString(x, CultureInfo.InvariantCulture) ?? ""; return t.Length > 300 ? t.Substring(0, 300) : t; }).ToArray();
            return copy;
        }

        // LoopMedic is running but can't protect (no sensors, broken settings): add the time since it last counted
        // (same boot) or since boot (new boot) to "not watching", so the next checkup can't say "protected the whole
        // time". Called each time the watchdog stops for that reason (the supervisor retries). Never throws.
        public static void CountNotProtecting(string root, string bootId, double uptimeS)
        {
            try
            {
                var c = new Checkup(root, bootId, uptimeS, null, false, false);
                if (c.rawGap > 0 && c.rawGap < 40 * 86400) { c.notWatching += c.rawGap; c.on += c.rawGap; }
                c.Save();
            }
            catch { }
        }
    }

    // ------------------------------------------------------------------ the watchdog
    class Trip
    {
        public string Kind, Reason, Id;   // Id: random per trip; cancel / power-off-now requests must name it
        public DateTime StartedWall;
        public double StartedMono, DeadlineMono;
        public int Delay;
        public double? HotSince;
        public bool HotFastSent;
        public Process Helper;   // its power-off helper (a test's is a dry run, stopped if a real trip takes over)
    }

    static class Watchdog
    {
        static Options opt;
        static Dictionary<string, object> cfg;
        static Recorder recorder;
        static Checkup checkup;
        static string pw0 = "pump";
        static volatile Dictionary<string, object> lastShutdown;

        static double Cfg(string name, double def)
        {
            double? v = Json.Num(cfg, name);
            return v ?? def;
        }

        static double Limit(string name, double value, double hi, double? lo = null)
        {
            double v = Math.Min(value, hi);
            if (lo.HasValue) v = Math.Max(v, lo.Value);
            if (v != value) Log.Write(name + " = " + F(value) + " is outside the safe range - using " + F(v) + ".");
            return v;
        }

        static void WriteStatus(Dictionary<string, object> st)
        {
            try { Json.WriteAtomic(Paths.Status, st); } catch { }
        }
        // The supervisor retries every 30 s while this lasts: the log line and the Event Viewer error are written
        // once an hour per problem (same boot), not 120 times. The tray status is still written every time.
        static void Fatal(string logText, string degradedText, int code)
        {
            string bid = CurrentBootId();
            if (FatalIsNew(bid, logText))
            {
                Log.Write("ERROR: " + logText);
                Events.Error(Events.Degraded, "LoopMedic is NOT protecting this PC: " + degradedText);
            }
            Checkup.CountNotProtecting(Paths.Root, bid, Recorder.BootClock());   // for the monthly checkup
            WriteStatus(new Dictionary<string, object> {
                { "at", Json.Iso(Clock.Now) }, { "state", "DEGRADED" }, { "version", Program.Version },
                { "degraded", new[] { degradedText } }, { "fans", new object[0] } });
            Mail.SendNotProtecting(Paths.Root, bid, degradedText);
        }

        static bool FatalIsNew(string bootId, string text)
        {
            string mark = Path.Combine(Paths.Root, "last-error.json");
            try
            {
                var d = Json.ReadFile(mark, 16 * 1024);
                DateTime? at = d != null ? Json.Date(d, "at") : null;
                if (d != null && Json.Str(d, "boot") == bootId && Json.Str(d, "text") == text && at.HasValue
                    && Clock.Now >= at.Value && Clock.Now - at.Value < TimeSpan.FromHours(1)) return false;
                Json.WriteAtomic(mark, new Dictionary<string, object> { { "boot", bootId }, { "text", text }, { "at", Json.Iso(Clock.Now) } });
            }
            catch { }
            return true;
        }

        public static int Run(Options o)
        {
            opt = o;
            string[] prevTail = Recorder.LogTail(Paths.Log, 60);   // the end of the previous run, before this run logs anything
            // One watchdog per install folder.
            bool created;
            var mutex = new Mutex(false, "Global\\LoopMedicWorker-" + (Paths.Root.ToLowerInvariant().GetHashCode() & 0x7fffffff), out created);
            try { if (!mutex.WaitOne(TimeSpan.FromSeconds(10))) { Log.Write("Another watchdog is already running here - exiting."); return 0; } }
            catch (AbandonedMutexException) { }
            Control.EnsureFolder();

            // ---- config (a broken config must show up in the tray, not just crash) ----
            cfg = Json.ReadFile(Paths.Config, 256 * 1024);
            if (cfg == null) { Fatal("config.json can't be read. NOT PROTECTING. Fix it and reinstall.", "config.json is broken - NOT PROTECTING. Re-run setup.", 4); return 4; }
            CpuLimits.Load(Paths.CpuLimits);

            double pumpMinRpm = Cfg("PumpMinRpm", 500);              // below this = "slow" warning
            double pumpStoppedRpm = Cfg("PumpStoppedRpm", 150);      // at or below this = stopped -> trip
            double pumpFailSeconds = Cfg("PumpFailSeconds", 10);
            double pumpFailCool = Cfg("PumpFailSecondsCool", 60);   // pump stopped but CPU cool: allow this long (firmware flash, calibration)
            double coolCpuTempC = Cfg("CoolCpuTempC", 60);
            double cpuMaxTempC = Cfg("CpuMaxTempC", 0);
            const double CpuMinTripC = 60, CpuMaxUnknownC = 105;
            double cpuHotSeconds = Cfg("CpuHotSeconds", 30);
            double pollSeconds = Math.Max(1, Cfg("PollSeconds", 2));
            double graceSeconds = Cfg("StartupGraceSeconds", 20);
            int delaySeconds = (int)Cfg("ShutdownDelaySeconds", 30);
            int hotDelaySeconds = (int)Cfg("HotShutdownDelaySeconds", 5);
            double rearmSeconds = Cfg("RearmSeconds", 120);
            double heartbeatMinutes = Cfg("HeartbeatMinutes", 60);
            double healthWarmup = Cfg("HealthWarmupSeconds", 300);    // no health samples for 5 min after start / wake
            if (pumpStoppedRpm >= pumpMinRpm) pumpStoppedRpm = Math.Max(0, pumpMinRpm - 1);
            // Air cooler mode: the CPU fan takes the pump's place. Same rules, only the wording changes.
            bool air = (Json.Str(cfg, "CoolerType") ?? "").Trim().ToLowerInvariant() == "air";
            string Pw = air ? "CPU fan" : "Pump", pw = air ? "CPU fan" : "pump";
            pw0 = pw;

            // ---- sensors ----
            ISensorSource src;
            try
            {
                if (opt.FakeSensors != null) src = new FakeSensors(opt.FakeSensors);
                else
                {
                    if (!File.Exists(Path.Combine(Path.GetDirectoryName(Paths.Exe), "lhm", "LibreHardwareMonitorLib.dll")))
                    { Fatal("lhm\\LibreHardwareMonitorLib.dll is missing. NOT PROTECTING.", "Sensor library missing - NOT PROTECTING. Reinstall.", 3); return 3; }
                    src = OpenLhm();
                }
            }
            catch (Exception e) { Fatal("sensors can't be opened (" + e.Message + "). NOT PROTECTING.", "Sensors can't be read - NOT PROTECTING. Is the PawnIO driver installed?", 3); return 3; }

            var startupProblems = new List<string>();
            string pumpId = Json.Str(cfg, "PumpSensorId") ?? "";
            SensorInfo pump = null;
            if (pumpId.Length > 0)
            {
                pump = src.Sensors.FirstOrDefault(s => s.Id == pumpId);
                if (pump == null)
                {
                    Log.Write("WARNING: " + pw + " sensor '" + pumpId + "' not found - " + pw + " check OFF.");
                    startupProblems.Add(Pw + " sensor not found (BIOS/driver/hardware change?) - " + pw + " NOT watched. Re-run setup.");
                }
            }
            else Log.Write("No " + pw + " sensor in config.json (no speed wire on a motherboard header) - temperature-only protection.");

            string tempId = Json.Str(cfg, "CpuTempSensorId") ?? "";
            SensorInfo cpuTemp = tempId.Length > 0 ? src.Sensors.FirstOrDefault(s => s.Id == tempId) : null;
            if (cpuTemp == null) cpuTemp = src.Sensors.FirstOrDefault(s => s.Type == "Temperature" && s.HardwareType == "Cpu" && Regex.IsMatch(s.Name, "Tctl|Tdie"));
            if (cpuTemp == null) cpuTemp = src.Sensors.FirstOrDefault(s => s.Type == "Temperature" && s.HardwareType == "Cpu" && s.Name.Contains("Package"));
            string cpuNow = cpuTemp != null ? cpuTemp.HardwareName : "";
            if (cpuTemp == null)
            {
                Log.Write("WARNING: no CPU temperature sensor found - temperature check OFF.");
                startupProblems.Add("CPU temperature sensor not found - temperature NOT watched.");
            }

            // ---- temperature limit: can't be switched off any more ----
            string cfgCpu = Json.Str(cfg, "CpuName") ?? "";
            CpuLimit known = CpuLimits.Lookup(cpuNow);
            string limitSource = "config.json";
            if (cfgCpu.Length > 0 && cpuNow.Length > 0 && cpuNow != cfgCpu)
            {
                // A different CPU than setup saw: use its own safe limit.
                cpuMaxTempC = known != null ? known.Trip : CpuLimits.Fallback;
                if (known != null && known.HotSeconds.HasValue) cpuHotSeconds = known.HotSeconds.Value;
                limitSource = known != null ? known.Family + " table" : "fallback";
                Log.Write("WARNING: CPU changed ('" + cfgCpu + "' -> '" + cpuNow + "') - temperature trip now " + F(cpuMaxTempC) + " C (" + limitSource + "). Re-run setup to confirm.");
                startupProblems.Add("CPU changed to " + cpuNow + " - temperature trip set to " + F(cpuMaxTempC) + " C (" + limitSource + "). Re-run setup to confirm.");
            }
            else if (cpuMaxTempC <= 0 || cpuMaxTempC > 110)
            {
                cpuMaxTempC = known != null ? known.Trip : CpuLimits.Fallback;
                if (known != null && known.HotSeconds.HasValue) cpuHotSeconds = known.HotSeconds.Value;
                limitSource = known != null ? known.Family + " table" : "fallback";
                Log.Write("CpuMaxTempC was off or out of range - the temperature trip can't be turned off; using " + F(cpuMaxTempC) + " C (" + limitSource + ").");
            }
            else
            {
                // A hand-edited limit stays between 60 C and this CPU's own max (TjMax; 105 C if the CPU isn't in
                // the table). Above TjMax the CPU throttles before it gets there, so the trip would never fire;
                // below 60 an idle CPU would trip it at every boot (a power-off loop).
                double hi = known != null ? known.TjMax : CpuMaxUnknownC;
                if (cpuMaxTempC > hi)
                {
                    Log.Write("CpuMaxTempC " + F(cpuMaxTempC) + " C is above this CPU's max (" + F(hi) + " C" + (known != null ? ", " + known.Family : ", unknown CPU") + ") - it would never be reached; using " + F(hi) + " C.");
                    cpuMaxTempC = hi;
                }
                else if (cpuMaxTempC < CpuMinTripC)
                {
                    Log.Write("CpuMaxTempC " + F(cpuMaxTempC) + " C is below " + F(CpuMinTripC) + " C - that would power off an idle PC; using " + F(CpuMinTripC) + " C.");
                    cpuMaxTempC = CpuMinTripC;
                }
            }
            // Pause turns off the PUMP checks only (cooler firmware/software updates stop the pump on purpose). A CPU
            // backstop stays armed at the chip's own max (TjMax; for an unknown CPU the higher of the limit and the
            // fallback), never below the normal limit.
            double pauseCpuLimit = Math.Max(cpuMaxTempC, known != null ? known.TjMax : CpuLimits.Fallback);
            // Timing limits: the ranges setup accepts, enforced here too, so a hand edit (CpuHotSeconds: 999999)
            // can't quietly switch a trip off. Only the slow end is limited - a quicker trip is never changed.
            pumpFailSeconds = Limit("PumpFailSeconds", pumpFailSeconds, 120);
            pumpFailCool = Limit("PumpFailSecondsCool", pumpFailCool, 600);
            cpuHotSeconds = Limit("CpuHotSeconds", cpuHotSeconds, 300);
            coolCpuTempC = Limit("CoolCpuTempC", coolCpuTempC, Math.Min(90, cpuMaxTempC - 5));
            pumpStoppedRpm = Limit("PumpStoppedRpm", pumpStoppedRpm, 1000, 0);
            pollSeconds = Limit("PollSeconds", pollSeconds, 10);
            graceSeconds = Limit("StartupGraceSeconds", graceSeconds, 120);
            delaySeconds = (int)Limit("ShutdownDelaySeconds", delaySeconds, 120);
            hotDelaySeconds = (int)Limit("HotShutdownDelaySeconds", hotDelaySeconds, Math.Min(60, delaySeconds));
            rearmSeconds = Limit("RearmSeconds", rearmSeconds, 3600);
            bool tempCheckOn = cpuTemp != null;
            // A pump that has read "stopped" since boot isn't trusted (a misplugged speed cable reads 0 too), so the
            // normal pump trip waits for one good reading. Second path: it trips anyway if the CPU confirms the cooler
            // is dead - warm (NeverSpunTripC, 0 = the limit minus 15) while lightly loaded (<= NeverSpunMaxLoad %),
            // for CpuHotSeconds. Never below CoolCpuTempC. A busy CPU (gaming) is left to the normal CPU trip.
            double neverSpunC = Cfg("NeverSpunTripC", 0);
            if (neverSpunC <= 0) neverSpunC = cpuMaxTempC - 15;
            neverSpunC = Math.Max(neverSpunC, coolCpuTempC);
            double neverSpunMaxLoad = Cfg("NeverSpunMaxLoad", 25);

            var fanSensors = src.Sensors.Where(s => s.Type == "Fan" && s.HardwareType != "Cpu").ToList();
            SensorInfo cpuLoad = src.Sensors.FirstOrDefault(s => s.Type == "Load" && s.HardwareType == "Cpu" && s.Name == "CPU Total");
            bool simulating = opt.SimulatePump >= 0;

            if (pump == null && !tempCheckOn && !simulating)
            {
                Fatal("no " + pw + " sensor and no CPU temperature; nothing to guard. Exiting (it will retry).", "Nothing can be watched - NOT PROTECTING.", 2);
                src.Close();
                return 2;
            }

            // ---- boot self-test ----
            src.Update();
            double? t0 = cpuTemp != null ? cpuTemp.Read() : null;
            if (cpuTemp != null && (!t0.HasValue || t0.Value < 10 || t0.Value > 100))
                startupProblems.Add("CPU temperature reads " + (t0.HasValue ? F(t0.Value) + " C" : "nothing") + " - that looks wrong, the temperature trip may not work.");
            int priv = Native.CheckShutdownPrivilege();
            if (priv != 0)
                startupProblems.Add("No permission to power off (0x" + priv.ToString("X8") + ") - LoopMedic could NOT protect this PC. Reinstall it (it must run as SYSTEM).");
            Log.Write("Start-up self-check: " + (startupProblems.Count == 0 ? "OK (sensors present, CPU " + F(t0) + " C, power-off permission granted)." : string.Join(" | ", startupProblems)));

            string pumpDesc = pump != null ? pump.Name + " [" + pump.Id + "]" : "none";
            string tempDesc = cpuTemp != null ? cpuTemp.Name + " [" + cpuTemp.Id + "]" : "none";
            string mode = opt.DryRun ? "DRY RUN" : "ARMED";
            string startLine = "LoopMedic " + Program.Version + " started (" + mode + (air ? ", air cooler" : "") + "). " + Pw + ": " + pumpDesc + ", trips if stopped (<= " + F(pumpStoppedRpm) +
                " rpm) for " + F(pumpFailSeconds) + "s (" + F(pumpFailCool) + "s while CPU < " + F(coolCpuTempC) + " C), slow warning below " + F(pumpMinRpm) +
                " rpm. CPU: " + tempDesc + ", max " + F(cpuMaxTempC) + " C for " + F(cpuHotSeconds) + "s. Fans: " + fanSensors.Count + ". Power-off after " + delaySeconds +
                "s (" + hotDelaySeconds + "s if the CPU is already hot).";
            Log.Write(startLine);
            Events.Info(Events.Started, startLine);

            if (opt.Once)
            {
                src.Update();
                double? r = pump != null ? pump.Read() : null;
                if (simulating) r = opt.SimulatePump;
                Log.Write(Pw + " rpm: " + F(r) + "   CPU temp: " + F(cpuTemp != null ? cpuTemp.Read() : null) + " C");
                foreach (var f in fanSensors) Log.Write("  " + f.Name.PadRight(20) + " " + F(f.Read()) + " rpm   [" + f.Id + "]");
                src.Close();
                return 0;
            }

            // ---- email alerts (optional: mail.json) ----
            Mail.Start(Paths.Root);
            // ("Protecting again" for an earlier NOT PROTECTING email is sent from the loop, once protection has
            //  been fine for a while.)

            // ---- why did the PC turn off last time? ----
            Dictionary<string, object> lastOff = Json.ReadFile(Paths.LastPowerOff, 16 * 1024);
            Dictionary<string, object> freshOff = lastOff != null && !Json.Bool(lastOff, "reported") ? new Dictionary<string, object>(lastOff) : null;
            if (lastOff != null && !Json.Bool(lastOff, "reported"))
            {
                string msg = "Last power-off by LoopMedic: " + Json.Str(lastOff, "at") + " - " + Json.Str(lastOff, "reason");
                Log.Write(msg);
                Events.Warn(Events.LastPowerOff, msg);
                Mail.Send("PC back on after a power-off", "This PC is running again after LoopMedic powered it off.\r\n\r\n" + msg +
                          "\r\n\r\nFind out why before running anything heavy. The log is C:\\ProgramData\\LoopMedic\\loopmedic.log.", true);
                lastOff["reported"] = true;
                try { Json.WriteAtomic(Paths.LastPowerOff, lastOff); } catch { }
            }

            // Boot-loop guard: the last power-off was this never-spun rule and the pump hasn't spun since -> this
            // boot only warns for it. Cleared (in last-poweroff.json) the first time the pump reads OK.
            bool neverSpunGuard = lastOff != null && Json.Str(lastOff, "kind") == "neverspun" && !Json.Bool(lastOff, "cleared");
            if (neverSpunGuard) Log.Write("Last power-off was for a " + pw + " that never spun. Not powering off again for that until the " + pw + " spins (the CPU trip still works).");

            // ---- power-off log: move the previous boot's recording aside FIRST; judge how that boot ended on a
            // background thread (reading Windows' event log must never hold up the start of protection)
            Dictionary<string, object> fakeEnv = opt.FakeSensors != null ? Json.ReadFile(opt.FakeSensors, 1024 * 1024) : null;
            string bootId = fakeEnv != null ? (Json.Str(fakeEnv, "bootId") ?? "") : Recorder.ReadBootId();
            var flightInfo = new Dictionary<string, object> {
                { "pumpLabel", pw }, { "pumpWatched", pump != null || simulating }, { "pumpMin", pumpMinRpm }, { "pumpStopped", pumpStoppedRpm },
                { "cpuMax", tempCheckOn ? cpuMaxTempC : 0 } };
            Dictionary<string, object> prevFlight;
            try
            {
                recorder = new Recorder(Paths.Root, pollSeconds, bootId, flightInfo);
                prevFlight = recorder.Start();
            }
            catch (Exception e)   // a damaged file must never stop protection: set it aside, start fresh
            {
                Log.Write("Power-off log: flight.json was damaged (" + e.Message + ") - kept as flight.json.bad, starting a new one. Protection is not affected.");
                SetAside(recorder != null ? recorder.PathNow : Path.Combine(Paths.Root, "flight.json"));
                recorder = new Recorder(Paths.Root, pollSeconds, bootId, flightInfo);
                prevFlight = recorder.Start(true);
            }
            try { checkup = new Checkup(Paths.Root, bootId, Recorder.BootClock(), recorder.ResumedAt); }
            catch (Exception e)
            {
                Log.Write("Monthly checkup: checkup-period.json was damaged (" + e.Message + ") - kept as .bad, starting a new period. Protection is not affected.");
                SetAside(Path.Combine(Paths.Root, "checkup-period.json"));
                checkup = new Checkup(Paths.Root, bootId, Recorder.BootClock(), recorder.ResumedAt, true);
            }
            if (prevFlight == null)
            {
                var kept = Json.ReadFile(recorder.PathPrev, 256 * 1024);
                object ks;
                lastShutdown = kept != null && kept.TryGetValue("shutdown", out ks) ? ks as Dictionary<string, object> : null;
                if (lastShutdown != null && Json.Str(lastShutdown, "kind") == null) lastShutdown = null;
                checkup.Save();
            }
            else
            {
                var judgeThread = new Thread(delegate ()
                {
                    try
                    {
                        List<Dictionary<string, object>> evs = new List<Dictionary<string, object>>();
                        if (freshOff == null && !Json.Bool(prevFlight, "cleanStop"))
                        {
                            if (fakeEnv != null)
                            {
                                object fe;
                                if (fakeEnv.TryGetValue("shutdownEvents", out fe) && fe is object[]) evs.AddRange(((object[])fe).OfType<Dictionary<string, object>>());
                            }
                            else
                            {
                                try { evs = Recorder.ReadShutdownEvents(Recorder.BootClock()); }
                                catch (Exception e) { Log.Write("Couldn't read Windows' shutdown events (" + e.Message + ")."); }
                            }
                        }
                        var js = Recorder.Judge(prevFlight, freshOff, evs);
                        if (js != null)
                        {
                            prevFlight["shutdown"] = js;
                            prevFlight["logTail"] = Recorder.TailUntil(prevTail, Json.Date(prevFlight, "savedAt"), 15);
                            try { Json.WriteDurable(recorder.PathPrev, Json.Ser.Serialize(prevFlight)); } catch { }
                            if (Json.Str(js, "kind") == "unexpected")
                            {
                                Log.Write("The PC powered off unexpectedly last time (" + Json.Str(js, "kindLine") + " Last reading " + Json.Str(prevFlight, "savedAt") + "). " + Json.Str(js, "verdictText"));
                                lock (checkup) checkup.UnexpectedShutdown(Json.Str(js, "at"));
                                // Hardware errors too. Windows can log one a little after LoopMedic starts, so before saying
                                // "nothing recorded" look once more when the PC has been up for 2 minutes. The verdict
                                // above is already saved, so a restart in between doesn't lose it.
                                DateTime stopped = Json.Date(prevFlight, "savedAt") ?? Clock.Now;
                                double up = fakeEnv != null ? Json.Num(fakeEnv, "bootSeconds") ?? 1e6 : Recorder.BootClock();
                                DateTime boot = fakeEnv != null ? stopped.AddMinutes(2) : Clock.Now.AddSeconds(-up);
                                string[] hw = Recorder.Hardware(evs, HardwareErrors(stopped), stopped, boot);
                                if (hw[0] != "fatal" && up < 120)
                                {
                                    Thread.Sleep((int)((120 - up) * 1000));
                                    hw = Recorder.Hardware(evs, HardwareErrors(stopped), stopped, boot);
                                }
                                js["hardware"] = hw[0]; js["hardwareText"] = hw[1]; js["hardwareShort"] = hw[2];
                                Log.Write("About that power-off: " + hw[1]);
                                try { Json.WriteDurable(recorder.PathPrev, Json.Ser.Serialize(prevFlight)); } catch { }
                            }
                        }
                        lastShutdown = js;
                    }
                    catch (Exception e) { Log.Write("Power-off log: couldn't judge the last shutdown (" + e.Message + ")."); }
                    lock (checkup) checkup.Save();
                }) { IsBackground = true, Name = "last-shutdown" };
                judgeThread.Start();
            }
            Dictionary<string, object> latestRep = Checkup.Latest(Paths.Root);
            bool recorderErr = false;
            object fakeDisks = null;
            if (fakeEnv != null) fakeEnv.TryGetValue("disks", out fakeDisks);
            var telemetry = new SystemTelemetry(src, Paths.Diagnostics, bootId, opt.FakeSensors != null, fakeDisks);

            // ---- state ----
            double started = Clock.Mono;
            double? pumpBadSince = null, hotSince = null, pumpNullSince = null, tempNullSince = null, pumpSlowSince = null, neverSpunSince = null, lightHotSince = null;
            bool neverSpunHeld = false;   // the guard stopped a never-spun trip this boot
            bool pumpEverOk = false, pumpSlowReported = false, lightHotLogged = false, pumpStuckLogged = false;
            double? stuckTempVal = null, stuckTempSince = null, stuckLoadMin = null, stuckLoadMax = null, stuckRpmVal = null, stuckRpmSince = null;
            // "The pump has spun this boot" survives a watchdog restart (crash, hang, update): pump-seen.json, keyed
            // on the boot ID and the pump sensor. Without it, after any restart a pump that had already died would
            // be held as "never spun since boot" and the normal pump trip wouldn't come back.
            string seenPath = Path.Combine(Paths.Root, "pump-seen.json"), seenBoot = CurrentBootId();
            if (!simulating && pump != null && seenBoot.Length > 0)
            {
                var seen = Json.ReadFile(seenPath, 4096);
                if (seen != null && Json.Str(seen, "boot") == seenBoot && Json.Str(seen, "sensor") == pump.Id)
                {
                    pumpEverOk = true;
                    Log.Write(Pw + " already spun earlier this boot (before the restart) - the normal " + pw + " trip is armed.");
                }
            }
            bool seenSaved = pumpEverOk;
            double lastHeartbeat = Clock.Mono, cooldownUntil = 0, lastCheck = Clock.Mono;
            double lastAsleepTotal = Clock.AsleepTotal;
            double? maxTemp = null, minRpm = null, maxRpm = null;
            double? accepted = null, pending = null;          // pump reading the watchdog believes / a jump waiting for confirmation
            int jumpHour = -1, jumpCount = 0, stallHour = -1, stallCount = 0, glitches = 0;
            DateTime day = Clock.Now.Date;
            double? dayMaxTemp = null, dayMinPump = null;
            Trip trip = null;   // a REAL trip only. Every real check runs while it's null.
            // A test from the tray lives apart from real trips, so the real checks keep running during it, and a
            // real trip ends a running test. At most one test every 5 minutes (any local user can ask for one).
            Trip test = null;
            const double TestEverySeconds = 300;
            double lastTestStartMono = double.NegativeInfinity;
            DateTime lastTestHandled = Clock.Now;
            bool wasPaused = false, stallSimDone = false, busySimDone = false;
            double pauseEndMono = 0; DateTime pauseFileWritten = DateTime.MinValue; DateTime? pauseUntilWall = null;
            string lastDegradedText = "", lastDegradedMail = "";
            // monthly self-test
            Process selfTestProc = null; double selfTestStarted = 0;
            Dictionary<string, object> selfTest = Json.ReadFile(Paths.SelfTest, 16 * 1024);
            string selfTestProblem = null;
            if (selfTest != null && Json.Str(selfTest, "ok") == "False") selfTestProblem = "Monthly self-test FAILED: " + Json.Str(selfTest, "detail");
            double nextSelfTestMono = started + SelfTestDue(selfTest, o);
            // early warning (a pump slowing down over days): EXPERIMENTAL, off unless setup switched it on
            // ("EarlyWarning": true). Only with a real pump/fan sensor, never in simulations.
            HealthTracker health = pump != null && !simulating && Json.Bool(cfg, "EarlyWarning")
                ? new HealthTracker(Paths.Root, pw, Cfg("HealthSampleMinutes", 20), Cfg("HealthLearnDays", 5), Cfg("HealthRecentDays", 3),
                                    Cfg("HealthWarnPercent", 12), (int)Cfg("HealthMinReadings", 60),
                                    (kind, text) => Mail.Send(kind == "warn" ? "Early warning: " + pw + " slowing down" : pw + " speed back to normal", text, false))
                : null;
            if (health != null) health.Analyze(Clock.Now);
            double lastWakeMono = started;
            double lastReadProblemLog = double.NegativeInfinity; string lastReadProblem = null;
            var boardFans = BoardFans.For(src, pump, cpuTemp, started, o.BoardLookSeconds);
            // NOT PROTECTING while running: nothing at all is being read (pump and CPU temperature both not
            // responding for 30 s). "Protecting again" waits until protection has been fine for NpClearSeconds,
            // so a crash/restart loop can't send "NOT PROTECTING" / "Protecting again" back and forth.
            double healthySince = started, lastNpTry = double.NegativeInfinity; bool npCheck = true; int npSending = 0;
            // After a sleep, no trip for WakeGraceSeconds and every trip timer starts again: Windows' monotonic clock
            // keeps counting while asleep, so a timer started just before the sleep would otherwise look "long
            // enough" on the first reading after waking (fans can read 0 for a moment while waking up).
            const double WakeGraceSeconds = 20;
            double wakeGraceUntil = 0;
            bool sleepSimDone = false;
            DateTime lastMailTest = Clock.Now, lastFanMute = Clock.Now, lastReport = Clock.Now;   // only requests made after this start count
            var fanWatch = new FanWatch(Paths.Root);
            string trayMismatchLogged = null;

            while (true)
            {
                Thread.Sleep(TimeSpan.FromSeconds(pollSeconds));
                if (o.SimulateSleep > 0 && !sleepSimDone && Clock.Mono - started >= o.SimulateSleepAt)
                {
                    sleepSimDone = true; Thread.Sleep(TimeSpan.FromSeconds(o.SimulateSleep));
                    Clock.SimulatedSleepSeconds += o.SimulateSleep;
                }
                if (o.SimulateBusy > 0 && !busySimDone && Clock.Mono - started >= o.SimulateBusyAt) { busySimDone = true; Thread.Sleep(TimeSpan.FromSeconds(o.SimulateBusy)); }
                double readStart = Clock.Mono;
                if (o.SimulateStall > 0 && !stallSimDone && readStart - started >= 4) { stallSimDone = true; Thread.Sleep(TimeSpan.FromSeconds(o.SimulateStall)); }
                if (o.CrashAfter > 0 && readStart - started >= o.CrashAfter) { Log.Write("TEST: simulated crash."); Environment.Exit(1); }
                if (o.HangAfter > 0 && readStart - started >= o.HangAfter) { Log.Write("TEST: simulated hang."); Thread.Sleep(Timeout.Infinite); }
                if (o.Parent > 0 && !ParentAlive(o.Parent)) { Log.Write("Supervisor is gone - exiting (it will be restarted)."); recorder.StopClean(); lock (checkup) checkup.Save(); src.Close(); return 0; }
                // A failed update must never skip the rest of the loop: status.json would go stale, the supervisor
                // would restart this worker over and over, and nobody would be told. Instead the readings count as
                // "unknown" for this check (the not-responding rules and the NOT PROTECTING email take it from there).
                bool readFailed = false;
                string readProblem = null;
                try { src.Update(); var lhm = src as LhmSensors; if (lhm != null) readProblem = lhm.Problem; }
                catch (Exception e) { readFailed = true; readProblem = e.Message; }
                if (readProblem != null && (Clock.Mono - lastReadProblemLog >= 300 || readProblem != lastReadProblem))
                {
                    Log.Write("Sensor update failed" + (readFailed ? "" : " (one device)") + ": " + readProblem);
                    lastReadProblemLog = Clock.Mono; lastReadProblem = readProblem;
                }
                double now = Clock.Mono;
                DateTime wall = Clock.Now;

                // Stalls: a check should land every PollSeconds; log when 10 s or more go by without one.
                double gap = now - lastCheck;
                double asleepNow = Clock.AsleepTotal;
                double slept = asleepNow - lastAsleepTotal;
                lastAsleepTotal = asleepNow;
                if (gap >= 10 || slept >= 10)
                {
                    lastWakeMono = now;   // after a sleep or a long stall, readings settle before health sampling resumes
                    if (slept >= 10)
                    {
                        // A real sleep (Windows counted it as time asleep): every trip timer starts again.
                        Log.Write("Woke up from sleep (" + slept.ToString("0", CultureInfo.InvariantCulture) + " s)" +
                            (pumpBadSince.HasValue || hotSince.HasValue || neverSpunSince.HasValue ? " while watching - the watch starts again" : "") +
                            "; " + F(WakeGraceSeconds) + " s to settle.");
                        pumpBadSince = null; hotSince = null; neverSpunSince = null;
                        pumpNullSince = null; tempNullSince = null; pumpSlowSince = null;
                        wakeGraceUntil = now + WakeGraceSeconds;
                        if (boardFans != null) boardFans.Woke(now);
                    }
                    else
                    {
                        // Awake the whole time: the PC was too busy to run LoopMedic, or the sensor read was slow.
                        // The trip timers keep running - resetting them could hold off a real trip.
                        if (stallHour != wall.Hour) { stallHour = wall.Hour; stallCount = 0; }
                        stallCount++;
                        double read = now - readStart;
                        string why = read >= gap / 2 ? "the sensor read itself took " + read.ToString("0.0", CultureInfo.InvariantCulture) + " s"
                                                     : "the PC was too busy to run LoopMedic";
                        if (stallCount <= 20) Log.Write("Stalled: no check for " + gap.ToString("0", CultureInfo.InvariantCulture) + " s (" + why + ").");
                        else if (stallCount == 21) Log.Write("Stalled: more than 20 this hour - not logging the rest until the next hour.");
                    }
                }
                lastCheck = now;
                double elapsed = now - started;

                // ---- pump reading + the jump rule ----
                double? raw = pump != null && !readFailed ? pump.Read() : null;
                if (simulating) raw = elapsed < o.SimulateHealthy ? 2400 : o.SimulatePump;
                double? temp = cpuTemp != null && !readFailed ? cpuTemp.Read() : null;
                // Another program is holding the lock on the sensors, so these are old values. A healthy old value
                // proves nothing: it counts as unknown. A bad one (pump stopped, CPU hot) still stands, so a blocked
                // lock can never hold off a power-off that was already on its way.
                bool pumpBlocked = !simulating && pump != null && pump.Blocked && raw.HasValue && raw.Value > pumpStoppedRpm;
                bool tempBlocked = cpuTemp != null && cpuTemp.Blocked && temp.HasValue
                                   && temp.Value < (pump == null || pumpEverOk ? cpuMaxTempC - 1 : Math.Min(cpuMaxTempC - 1, neverSpunC));
                if (pumpBlocked) raw = null;
                if (tempBlocked) temp = null;
                double? rpm;
                if (!raw.HasValue) { rpm = null; pending = null; }
                else if (!accepted.HasValue) { rpm = raw; }
                else if (raw.Value > accepted.Value * 1.4 && raw.Value - accepted.Value > 100)
                {
                    // Sudden rise: a pump can't nearly double its speed in one check, so wait for the next
                    // reading to confirm. Rises are never dangerous, so holding one costs nothing.
                    if (pending.HasValue && Math.Abs(raw.Value - pending.Value) <= pending.Value * 0.25)
                    {
                        if (!simulating) JumpLog(Pw, ref jumpHour, ref jumpCount, wall, F(accepted) + " -> " + F(raw) + " rpm (confirmed by the next reading) (CPU " + F(temp) + " C)");
                        rpm = raw; pending = null;
                    }
                    else { pending = raw; rpm = accepted; }
                }
                else
                {
                    if (pending.HasValue)
                    {
                        // One wild reading that came straight back: tach noise. Counted in the hourly line, not logged one by one.
                        if (!simulating) glitches++;
                        pending = null;
                    }
                    else if (!simulating && accepted.Value > 0 && Math.Abs(raw.Value - accepted.Value) / accepted.Value > 0.15)
                        JumpLog(Pw, ref jumpHour, ref jumpCount, wall, F(accepted) + " -> " + F(raw) + " rpm (CPU " + F(temp) + " C)");
                    rpm = raw;   // drops always count, straight away
                }
                if (rpm.HasValue) accepted = rpm;

                if (temp.HasValue && (!maxTemp.HasValue || temp > maxTemp)) maxTemp = temp;
                if (rpm.HasValue && (!minRpm.HasValue || rpm < minRpm)) minRpm = rpm;
                if (rpm.HasValue && (!maxRpm.HasValue || rpm > maxRpm)) maxRpm = rpm;
                if (wall.Date != day) { day = wall.Date; dayMaxTemp = null; dayMinPump = null; }
                if (temp.HasValue && (!dayMaxTemp.HasValue || temp > dayMaxTemp)) dayMaxTemp = temp;
                if (rpm.HasValue && (!dayMinPump.HasValue || rpm < dayMinPump)) dayMinPump = rpm;
                if (rpm.HasValue && rpm.Value > pumpStoppedRpm)
                {
                    pumpEverOk = true;
                    if (!seenSaved && !simulating && pump != null && seenBoot.Length > 0)
                    {
                        seenSaved = true;
                        try { Json.WriteAtomic(seenPath, new Dictionary<string, object> { { "boot", seenBoot }, { "sensor", pump.Id }, { "at", Json.Iso(wall) } }); }
                        catch (Exception e) { Log.Write("Couldn't save pump-seen.json (" + e.Message + ") - protection is not affected."); }
                    }
                    if (neverSpunGuard)
                    {
                        neverSpunGuard = neverSpunHeld = false;
                        lastOff["cleared"] = true;
                        try { Json.WriteAtomic(Paths.LastPowerOff, lastOff); } catch { }
                        Log.Write(Pw + " is spinning (" + F(rpm) + " rpm) - the never-spun power-off is armed again.");
                    }
                }
                double? load = cpuLoad != null && !readFailed ? cpuLoad.Read() : null;
                if (!rpm.HasValue && (pump != null || simulating)) { if (!pumpNullSince.HasValue) pumpNullSince = now; } else pumpNullSince = null;
                if (!temp.HasValue && cpuTemp != null) { if (!tempNullSince.HasValue) tempNullSince = now; } else tempNullSince = null;

                bool endNow = o.Duration > 0 && elapsed >= o.Duration;
                if (endNow || (now - lastHeartbeat) / 60 >= heartbeatMinutes)
                {
                    Log.Write("OK  " + pw + " " + F(rpm) + " rpm, CPU " + F(temp) + " C  (since last line: CPU max " + F(maxTemp) + " C, " + pw + " min " + F(minRpm) + " / max " + F(maxRpm) + " rpm" +
                        (glitches > 0 ? ", " + glitches + " one-reading " + pw + " glitch" + (glitches == 1 ? "" : "es") + " ignored" : "") + ")");
                    lastHeartbeat = now; maxTemp = null; minRpm = null; maxRpm = null; glitches = 0;
                }
                if (endNow) { Log.Write("Test duration reached - exiting."); recorder.StopClean(); lock (checkup) checkup.Save(); src.Close(); return 0; }

                // ---- requests from the tray app ----
                // Pause: read once per new request and turned into a monotonic deadline, at most 30 min from when
                // the request was WRITTEN, never from a file dated in the future. Clock changes can't stretch it.
                DateTime pauseW;
                DateTime? pv = Control.Read("pause.json", "until", out pauseW);
                if (pv.HasValue && pauseW != pauseFileWritten)
                {
                    pauseFileWritten = pauseW;
                    if (pauseW <= wall.AddMinutes(5))
                    {
                        DateTime limit = pauseW.AddMinutes(30);
                        DateTime until = pv.Value < limit ? pv.Value : limit;
                        double remaining = (until - wall).TotalSeconds;
                        pauseEndMono = remaining > 0 ? now + remaining : 0;
                        pauseUntilWall = remaining > 0 ? (DateTime?)until : null;
                    }
                }
                bool paused = now < pauseEndMono;
                if (paused && !wasPaused) Log.Write("PAUSED by the tray app until " + pauseUntilWall.Value.ToString("HH:mm", CultureInfo.InvariantCulture) + " - " + pw + " checks off" + (tempCheckOn ? ", CPU backstop on at " + F(pauseCpuLimit) + " C." : "."));
                if (!paused && wasPaused) Log.Write("Pause ended - ARMED again.");
                if (paused != wasPaused) { pumpBadSince = null; neverSpunSince = null; hotSince = null; }   // each mode starts its own watch
                wasPaused = paused;

                DateTime? testAt = Control.Read("test.json", "requested");
                if (testAt.HasValue && testAt.Value > lastTestHandled && (wall - testAt.Value).TotalSeconds < 60 && (testAt.Value - wall).TotalSeconds <= 5)
                {
                    lastTestHandled = testAt.Value;
                    if (trip != null) Log.Write("Test request ignored: a real power-off countdown is running.");
                    else if (test != null) Log.Write("Test request ignored: a test is already running.");
                    else if (now - lastTestStartMono < TestEverySeconds)
                        Log.Write("Test request ignored: one test every 5 minutes (next one in " + Math.Ceiling(TestEverySeconds - (now - lastTestStartMono)) + " s).");
                    else
                    {
                        lastTestStartMono = now;
                        test = Protect("test", "TEST - simulated " + pw + " failure (nothing will power off)", delaySeconds, now, wall);
                    }
                }
                if (test != null && Control.ForTrip("cancel.json", test.Id)) { Log.Write("Test closed from the tray pop-up."); test = null; }
                if (test != null && now > test.DeadlineMono + 10) test = null;

                if (trip != null && Control.ForTrip("cancel.json", trip.Id))
                {
                    if (!o.DryRun) Run("shutdown.exe", "/a");   // also stop the backup shutdown
                    Log.Write("Power-off CANCELLED from the tray pop-up (" + trip.Reason + "). Re-arming in " + F(rearmSeconds) + "s.");
                    Events.Info(Events.Cancelled, "Power-off cancelled by the user (" + trip.Reason + ").");
                    Mail.Send("Power-off cancelled", "Someone at the PC cancelled the power-off (" + trip.Reason + "). LoopMedic re-arms shortly.", true);
                    trip = null;
                    cooldownUntil = now + rearmSeconds;
                }
                if (trip != null && now > trip.DeadlineMono + 10)
                {
                    if (!o.DryRun) Log.Write("Still running after the deadline (cancelled with shutdown /a?). Re-arming.");
                    trip = null;
                }

                // ---- hotter, faster: a countdown that's already running gets cut short if the CPU is hot ----
                if (trip != null && !trip.HotFastSent && temp.HasValue && tempCheckOn)
                {
                    bool hotNow = trip.Kind == "pump" ? temp.Value >= cpuMaxTempC : temp.Value >= cpuMaxTempC + 5;
                    if (hotNow)
                    {
                        if (!trip.HotSince.HasValue) trip.HotSince = now;
                        else if (now - trip.HotSince.Value >= hotDelaySeconds && trip.DeadlineMono - now > hotDelaySeconds)
                        {
                            trip.HotFastSent = true;
                            Log.Write("CPU at " + F(temp) + " C during the countdown - powering off now (hotter, faster).");
                            Control.WriteNow(wall, trip.Id);
                        }
                    }
                    else trip.HotSince = null;
                }

                // ---- health: things that make the protection weaker ----
                var degraded = new List<string>(startupProblems);
                if (selfTestProblem != null) degraded.Add(selfTestProblem);
                if (pumpNullSince.HasValue && now - pumpNullSince.Value >= 30)
                    degraded.Add(pumpBlocked ? Pw + " sensor blocked: another program isn't letting go of the motherboard sensors - " + pw + " NOT watched right now. " + BlockedHelp
                                             : Pw + " sensor not responding - " + pw + " NOT watched right now.");
                if (tempNullSince.HasValue && now - tempNullSince.Value >= 30)
                    degraded.Add(tempBlocked ? "CPU temperature blocked: another program isn't letting go of the CPU sensor. " + BlockedHelp
                                             : "CPU temperature not responding.");
                bool inGrace = elapsed < graceSeconds || now < wakeGraceUntil;
                bool pumpNeverSpun = (pump != null || simulating) && !pumpEverOk && !inGrace && rpm.HasValue;
                string neverSpunLine = Pw + " has read " + F(rpm) + " rpm since boot - cable moved? " + Pw + " trip held until it spins; the CPU trip and a hot-at-idle check still work.";
                if (pumpNeverSpun) degraded.Add(neverSpunLine);
                // the guard's warning: tray notification + log only - no email (whoever powers the PC back on is at it)
                string heldLine = Pw + " hasn't spun since boot and the CPU got hot at light load. LoopMedic already powered off once for this, so it won't again until the " + pw + " spins - check the " + pw + ".";
                if (neverSpunHeld) degraded.Add(heldLine);
                // Slow but spinning: warn, don't power off (eco modes, or a pump that reports a different pulse
                // count, can read low). The CPU temperature trip still covers a pump that's really failing.
                if (pumpEverOk && rpm.HasValue && rpm.Value > pumpStoppedRpm && rpm.Value < pumpMinRpm)
                {
                    if (!pumpSlowSince.HasValue) pumpSlowSince = now;
                    if (now - pumpSlowSince.Value >= pumpFailSeconds)
                    {
                        degraded.Add(Pw + " slower than usual: " + F(rpm) + " rpm (warning below " + F(pumpMinRpm) + "). Not powering off for this alone; the CPU temperature trip is still armed.");
                        if (!pumpSlowReported) { pumpSlowReported = true; Events.Warn(Events.PumpSlow, Pw + " slower than usual: " + F(rpm) + " rpm."); }
                    }
                }
                else { pumpSlowSince = null; pumpSlowReported = false; }
                // Hot while nearly idle (within 10 C of the limit at <= 10 % load) with the pump reading normal, or no
                // pump sensor: an air lock, low coolant or a blocked cold plate can look like this. A QUIET note: the
                // log, the tray panel and the monthly checkup - no pop-up, no email, no DEGRADED state (games can run a
                // CPU warm at low total load; this must never interrupt one). Never a power-off: the CPU trip is.
                // No load reading -> no note. A pump that hasn't spun has its own rule (never spun).
                bool lightHot = tempCheckOn && !inGrace && temp.HasValue && load.HasValue && temp.Value >= cpuMaxTempC - 10
                                && load.Value <= 10 && !((pump != null || simulating) && !pumpEverOk);
                string lightHotNote = null;
                if (lightHot)
                {
                    if (!lightHotSince.HasValue) lightHotSince = now;
                    if (now - lightHotSince.Value >= 30)
                    {
                        lightHotNote = "CPU " + F(temp) + " C at only " + F(load) + "% load - warm for a nearly idle CPU. Worth checking the cooler (air in the loop, low coolant, a blocked cold plate, the mount).";
                        if (!lightHotLogged) { lightHotLogged = true; Log.Write("Note: " + lightHotNote + " (No power-off for this; the CPU trip is still armed.)"); }
                    }
                }
                else
                {
                    if (lightHotLogged) Log.Write("Note cleared: CPU " + F(temp) + " C at " + F(load) + "% load.");
                    lightHotSince = null; lightHotLogged = false;
                }
                // Stuck sensors (never a trip). CPU temperature: exactly the same value for StuckSeconds while the CPU
                // load swung by 30+ points - a working sensor would have moved - is a DEGRADED warning. (Only "the same
                // value" isn't enough: whole-degree sensors can sit still at idle.) Pump: exactly the same rpm for 3x
                // as long is a quiet note only - some coolers report a fixed value.
                if (temp.HasValue && !readFailed)
                {
                    if (!stuckTempVal.HasValue || temp.Value != stuckTempVal.Value) { stuckTempVal = temp; stuckTempSince = now; stuckLoadMin = stuckLoadMax = load; }
                    else if (load.HasValue)
                    {
                        if (!stuckLoadMin.HasValue || load.Value < stuckLoadMin.Value) stuckLoadMin = load;
                        if (!stuckLoadMax.HasValue || load.Value > stuckLoadMax.Value) stuckLoadMax = load;
                    }
                    if (now - stuckTempSince.Value >= o.StuckSeconds && stuckLoadMin.HasValue && stuckLoadMax.Value - stuckLoadMin.Value >= 30)
                        degraded.Add("CPU temperature has read exactly " + F(temp) + " C for " + (int)((now - stuckTempSince.Value) / 60) + " min although the CPU load changed - the sensor may be stuck. The CPU trip relies on it: restart the PC, and check the sensor if it stays like this.");
                }
                else stuckTempVal = null;
                string pumpStuckNote = null;
                if ((pump != null || simulating) && rpm.HasValue && rpm.Value > pumpStoppedRpm && !readFailed)
                {
                    if (!stuckRpmVal.HasValue || rpm.Value != stuckRpmVal.Value)
                    {
                        if (pumpStuckLogged) Log.Write(Pw + " reading is changing again (" + F(rpm) + " rpm).");
                        stuckRpmVal = rpm; stuckRpmSince = now; pumpStuckLogged = false;
                    }
                    else if (now - stuckRpmSince.Value >= 3.0 * o.StuckSeconds)
                    {
                        pumpStuckNote = Pw + " has read exactly " + F(rpm) + " rpm for " + (int)((now - stuckRpmSince.Value) / 60) + " min. Normal for coolers that report a fixed value; otherwise the reading may be stuck (a stuck reading would hide a stopped " + pw + ").";
                        if (!pumpStuckLogged) { pumpStuckLogged = true; Log.Write("Note: " + pumpStuckNote); }
                    }
                }
                else { stuckRpmVal = null; pumpStuckLogged = false; }
                var notes = new List<string>();
                if (lightHotNote != null) notes.Add(lightHotNote);
                if (pumpStuckNote != null) notes.Add(pumpStuckNote);
                bool nothingWatched = (pump == null || (pumpNullSince.HasValue && now - pumpNullSince.Value >= 30)) &&
                                      (cpuTemp == null || (tempNullSince.HasValue && now - tempNullSince.Value >= 30)) &&
                                      (pump != null || cpuTemp != null);
                if (nothingWatched)
                {
                    healthySince = now;
                    if (now - lastNpTry >= 30 && Interlocked.CompareExchange(ref npSending, 1, 0) == 0)   // one email per boot (the mark file); this only retries
                    {
                        npCheck = true; lastNpTry = now;
                        string bid = CurrentBootId(), why = "No sensor is responding (" + (readProblem ?? "no readings") + ") - nothing is being watched.";
                        ThreadPool.QueueUserWorkItem(delegate { try { Mail.SendNotProtecting(Paths.Root, bid, why); } finally { Interlocked.Exchange(ref npSending, 0); } });
                    }
                }
                else if (npCheck && !simulating && now - healthySince >= o.NpClearSeconds)
                {
                    npCheck = false;
                    Mail.ProtectingAgain(Paths.Root);
                }
                string degradedText = string.Join(" | ", degraded);
                if (degradedText != lastDegradedText)
                {
                    if (degradedText.Length > 0) { Log.Write("DEGRADED: " + degradedText); Events.Warn(Events.Degraded, "Protection reduced: " + degradedText); }
                    else if (lastDegradedText.Length > 0) { Log.Write("Protection back to normal."); Events.Info(Events.Normal, "Protection back to normal."); }
                    lastDegradedText = degradedText;
                }
                // email: everything except the guard's line; the never-spun warning is important (retried)
                var mailLines = degraded.Where(d => d != heldLine).ToList();
                string mailText = string.Join(" | ", mailLines);
                if (mailText != lastDegradedMail)
                {
                    if (mailText.Length > 0)
                        Mail.Send("Warning - " + mailLines[0].Split(':')[0], "LoopMedic warning on this PC:\r\n\r\n" + string.Join("\r\n", mailLines) +
                                  "\r\n\r\nNothing has been powered off. You'll get another email when this clears.", mailLines.Contains(neverSpunLine));
                    else if (lastDegradedMail.Length > 0)
                        Mail.Send("Back to normal", "The earlier LoopMedic warning has cleared. Protection is back to normal.", false);
                    lastDegradedMail = mailText;
                }

                // ---- checks ----
                if (!inGrace && trip == null && now >= cooldownUntil)
                {
                    // Once a stall has started, a failed read counts as still stopped: a dying tach that
                    // alternates 0 / no reading must not keep restarting the window. Only a real reading above
                    // the stopped line clears it. (pumpBadSince empty here means rpm has a value.)
                    if (!paused && (pump != null || simulating) && pumpEverOk && (rpm.HasValue || pumpBadSince.HasValue))
                    {
                        if (!rpm.HasValue || rpm.Value <= pumpStoppedRpm)
                        {
                            // CPU cool -> allow longer (a firmware flash or fan calibration stops the pump briefly).
                            // Once the CPU warms past CoolCpuTempC the normal short window applies.
                            bool cool = !simulating && temp.HasValue && temp.Value < coolCpuTempC;
                            double window = cool ? pumpFailCool : pumpFailSeconds;
                            if (!pumpBadSince.HasValue)
                            {
                                pumpBadSince = now;
                                Log.Write(Pw + " stopped: " + F(rpm) + " rpm - watching" + (cool ? " (CPU cool at " + F(temp) + " C: allowing " + F(pumpFailCool) + "s, e.g. for a firmware update)" : "") + ".");
                            }
                            else if (now - pumpBadSince.Value >= window)
                            {
                                bool hot = tempCheckOn && temp.HasValue && temp.Value >= cpuMaxTempC;
                                trip = Protect("pump", pw + " at " + F(rpm) + " rpm for " + (int)(now - pumpBadSince.Value) + "s (CPU " + F(temp) + " C)", hot ? hotDelaySeconds : delaySeconds, now, wall);
                                pumpBadSince = null; hotSince = null;
                                cooldownUntil = now + rearmSeconds;
                            }
                        }
                        else if (pumpBadSince.HasValue)
                        {
                            Log.Write(Pw + " recovered: " + F(rpm) + " rpm.");
                            pumpBadSince = null;
                        }
                    }
                    else pumpBadSince = null;

                    // never spun since boot + CPU hot at light load = the cooler really is dead
                    bool neverSpunHot = !paused && (pump != null || simulating) && !pumpEverOk && rpm.HasValue && rpm.Value <= pumpStoppedRpm
                                        && temp.HasValue && temp.Value >= neverSpunC && load.HasValue && load.Value <= neverSpunMaxLoad;
                    if (neverSpunHot && !neverSpunHeld)
                    {
                        if (!neverSpunSince.HasValue)
                        {
                            neverSpunSince = now;
                            Log.Write(Pw + " hasn't spun since boot and the CPU is " + F(temp) + " C at " + F(load) + "% load - watching.");
                        }
                        else if (now - neverSpunSince.Value >= cpuHotSeconds)
                        {
                            if (neverSpunGuard)
                            {
                                neverSpunHeld = true;
                                Log.Write("NOT powering off: " + pw + " hasn't spun since boot, CPU " + F(temp) + " C at " + F(load) + "% load - already powered off once for this (boot-loop guard).");
                            }
                            else
                            {
                                trip = Protect("neverspun", pw + " hasn't spun since boot, CPU " + F(temp) + " C at " + F(load) + "% load", delaySeconds, now, wall);
                                pumpBadSince = null; hotSince = null;
                                cooldownUntil = now + rearmSeconds;
                            }
                            neverSpunSince = null;
                        }
                    }
                    else if (neverSpunSince.HasValue && !neverSpunHot)
                    {
                        Log.Write("No longer hot at light load (CPU " + F(temp) + " C, " + F(load) + "% load).");
                        neverSpunSince = null;
                    }

                    if (tempCheckOn && trip == null && temp.HasValue)
                    {
                        double limitNow = paused ? pauseCpuLimit : cpuMaxTempC;
                        string during = paused ? " during a pause (backstop " + F(pauseCpuLimit) + " C)" : "";
                        // Hysteresis: once watching, it keeps counting while the CPU stays within 1 C of the limit, so a
                        // failure hovering right at the limit (94.9 / 95.1) can't keep restarting the hold time.
                        if (temp.Value >= limitNow || (hotSince.HasValue && temp.Value >= limitNow - 1))
                        {
                            if (!hotSince.HasValue) { hotSince = now; Log.Write("CPU hot: " + F(temp) + " C" + during + " - watching."); }
                            else if (now - hotSince.Value >= cpuHotSeconds)
                            {
                                trip = Protect("cpu", "CPU at " + F(temp) + " C for " + (int)(now - hotSince.Value) + "s" + during + " (" + pw + " " + F(rpm) + " rpm)", delaySeconds, now, wall);
                                pumpBadSince = null; hotSince = null;
                                cooldownUntil = now + rearmSeconds;
                            }
                        }
                        else if (hotSince.HasValue)
                        {
                            Log.Write("CPU cooled: " + F(temp) + " C.");
                            hotSince = null;
                        }
                    }
                }

                // ---- monthly self-test: the whole power-off path in dry-run mode (nothing turns off) ----
                if (selfTestProc == null && now >= nextSelfTestMono && trip == null && !paused && now - started >= o.SelfTestMinUptime)
                {
                    selfTestProc = StartHelper("selftest", "monthly self-test", 2, wall, true, true, null);
                    selfTestStarted = now;
                    if (selfTestProc == null) { FinishSelfTest(false, "the power-off helper wouldn't start", out selfTestProblem); nextSelfTestMono = now + 24 * 3600; }
                }
                else if (selfTestProc != null)
                {
                    bool exited = false;
                    try { exited = selfTestProc.HasExited; } catch { exited = true; }
                    if (exited || now - selfTestStarted > 30)
                    {
                        int code = -1;
                        try { if (exited) code = selfTestProc.ExitCode; else selfTestProc.Kill(); } catch { }
                        bool ok = code == 0;
                        FinishSelfTest(ok, ok ? "power-off path works (permission granted)" : (code == 5 ? "no permission to power off" : (exited ? "helper exit code " + code : "helper didn't finish in 30 s")), out selfTestProblem);
                        nextSelfTestMono = now + (ok ? o.SelfTestIntervalHours * 3600 : Math.Min(24 * 3600, o.SelfTestIntervalHours * 3600));
                        selfTestProc = null;
                        // monthly checkup, right after the self-test so it always carries a fresh result
                        try
                        {
                            Dictionary<string, object> rep = null;
                            lock (checkup) if (checkup.Due(o.CheckupMinDays)) rep = checkup.Report(Json.ReadFile(Paths.SelfTest, 16 * 1024), cpuMaxTempC, pumpMinRpm, pw, pump != null || simulating);
                            if (rep != null)
                            {
                                latestRep = rep;
                                bool good = Json.Bool(rep, "good");
                                string[] lines = (string[])rep["lines"];
                                string verdict = good ? "all good" : "needs a look";
                                Log.Write("Monthly checkup: " + verdict + ". " + string.Join(" ", lines));
                                if (Mail.MonthlyOn)
                                    Mail.Send("Monthly checkup: " + verdict, string.Join("\r\n", lines) + "\r\n\r\nLoopMedic is running on this PC. This email comes once a month (\"MonthlyCheckup\" in mail.json).", !good);
                            }
                        }
                        catch (Exception e) { Log.Write("Monthly checkup error (protection not affected): " + e.Message); }
                    }
                }

                Mail.Poll(now);   // mail.json changed? (cheap: a flag set by the file watcher)
                // A tray of another version than this watchdog (an update replaced the files, but that copy kept
                // running) counts as missing for the trip pop-up - it may not know this version's requests - and
                // restarts itself on the new file. Logged once per version seen.
                DateTime? trayAt = Control.Read("tray.json", "at");
                if (trayAt.HasValue && Math.Abs((wall - trayAt.Value).TotalSeconds) < 15)
                {
                    string tv = Control.TrayVersion() ?? "unknown";
                    if (tv == Program.Version) trayMismatchLogged = null;
                    else if (tv != trayMismatchLogged)
                    {
                        trayMismatchLogged = tv;
                        Log.Write("Tray app is version " + tv + ", the watchdog " + Program.Version + " - the tray restarts itself on the new version; until then a power-off also shows the plain Windows message.");
                    }
                }
                DateTime? mailTest = Control.Read("mail-test.json", "at");
                if (mailTest.HasValue && mailTest.Value > lastMailTest && mailTest.Value <= wall.AddMinutes(5) && (wall - mailTest.Value).TotalMinutes < 5)
                {
                    lastMailTest = mailTest.Value;
                    if (Mail.On) { Log.Write("Test email requested from the tray."); Mail.SendTest(); }
                    else Log.Write("Test email requested, but email alerts are off (mail.json).");
                }
                var muteDoc = Control.ReadDoc("fan-mute.json");
                DateTime? muteAt = muteDoc != null ? Json.Date(muteDoc, "at") : null;
                if (muteAt.HasValue && muteAt.Value > lastFanMute && muteAt.Value <= wall.AddMinutes(5) && (wall - muteAt.Value).TotalMinutes < 5)
                {
                    lastFanMute = muteAt.Value;
                    // Only a real case-fan sensor ID is taken, so nothing typed into the control file reaches the log.
                    string muteId = Json.Str(muteDoc, "id");
                    if (muteId != null && fanSensors.Any(f => f.Id == muteId && (pump == null || f.Id != pump.Id)))
                    {
                        fanWatch.Mute(muteId);
                        fanWatch.Save(true, now);
                    }
                    else Log.Write("Fan mute request ignored: not a case fan on this PC.");
                }

                // ---- early warning: health samples (warning only, never a trip) ----
                if (health != null)
                {
                    try
                    {
                        bool settled = elapsed >= healthWarmup && now - lastWakeMono >= healthWarmup;
                        if (settled && !paused && trip == null && pumpEverOk && !pumpBadSince.HasValue && rpm.HasValue && rpm.Value > pumpStoppedRpm)
                            health.Add(rpm.Value, temp, load);
                        health.Tick(wall, now);
                    }
                    catch (Exception e)
                    {
                        Log.Write("Early warning error - switched off until LoopMedic restarts (" + e.Message + "). Protection is not affected.");
                        health = null;
                    }
                }

                // ---- power-off log + monthly checkup (they only record and never change the protection; a problem in
                // them can't stop this loop: the checks above have already run, the status below still runs)
                try
                {
                    recorder.Add(rpm, temp, load);
                    telemetry.Sample(recorder);
                    telemetry.Tick(now, elapsed);
                    bool nearLimit = tempCheckOn && temp.HasValue && temp.Value >= cpuMaxTempC - 10;
                    bool slow = (pump != null || simulating) && pumpEverOk && rpm.HasValue && rpm.Value < pumpMinRpm;
                    bool trouble = trip != null || pumpBadSince.HasValue || hotSince.HasValue || neverSpunSince.HasValue || nearLimit || slow || recorder.Climb60() >= 10;
                    recorder.Tick(trouble);
                    bool notWatching = degraded.Any(d => d.Contains("NOT watched") || d.Contains("not responding") || d.Contains("could NOT protect") || d.Contains("self-test FAILED"));
                    lock (checkup)
                    {
                        checkup.Tick(gap, paused, notWatching, degraded.Concat(notes), temp, rpm, pumpEverOk && trip == null);
                        checkup.MaybeSave(now);
                    }
                }
                catch (Exception e)
                {
                    if (!recorderErr) { recorderErr = true; Log.Write("Power-off log / checkup error (protection not affected): " + e.Message); }
                }

                // A real trip ends a running test: stop the test's dry-run helper so the real one takes over.
                if (trip != null && test != null)
                {
                    Log.Write("Test ended: a real trip takes over.");
                    try { if (test.Helper != null && !test.Helper.HasExited) test.Helper.Kill(); } catch { }
                    test = null;
                }

                // ---- status for the tray app ----
                // A test shows as TEST only when nothing real is going on: TRIPPED, PAUSED and WATCHING come first.
                // The trip fields describe the real trip, else the test (the tray's pop-up follows them).
                string state = "ARMED";
                if (inGrace) state = "STARTING";
                if (degraded.Count > 0) state = "DEGRADED";
                if (test != null) state = "TEST";
                if (pumpBadSince.HasValue || hotSince.HasValue) state = "WATCHING";
                if (paused) state = "PAUSED";
                if (trip != null) state = "TRIPPED";
                Trip shown = trip ?? test;
                double testIn = Math.Max(0, Math.Ceiling(TestEverySeconds - (now - lastTestStartMono)));
                if (boardFans != null)
                {
                    try { boardFans.Update(now, wall); }
                    catch (Exception e) { Log.Write("Board fans: " + e.Message + " - not asking about them. Protection is not affected."); src.ReadController = true; boardFans = null; }
                }
                var fans = new List<object>();
                foreach (var f in fanSensors)
                {
                    if (boardFans != null && !boardFans.Shows(f)) continue;
                    bool isPump = pump != null && f.Id == pump.Id;
                    double? fr = isPump ? rpm : f.Read();
                    var fw = !isPump ? fanWatch.Update(f.Id, f.Name, fr, temp, now, wall, opt.FanStopSeconds, opt.FanCoolStopSeconds, opt.FanHotStopSeconds, opt.FanLearnDays) : null;
                    var fd = new Dictionary<string, object> { { "id", f.Id }, { "name", f.Name }, { "rpm", fr }, { "pump", isPump } };
                    if (fw != null && fw.State.Length > 0)
                    {
                        fd["state"] = fw.State;
                        fd["lastRpm"] = fw.LastRpm;
                        if (fw.StoppedAt != null) fd["stoppedAt"] = fw.StoppedAt;
                    }
                    fans.Add(fd);
                }
                fanWatch.Save(false, now);
                Dictionary<string, object> lastOffStatus = null;
                if (lastOff != null)
                {
                    DateTime? lat = Json.Date(lastOff, "at");
                    if (lat.HasValue && (wall - lat.Value).TotalHours < 24)   // tray shows it for a day
                        lastOffStatus = new Dictionary<string, object> { { "at", Json.Iso(lat.Value) }, { "reason", Json.Str(lastOff, "reason") } };
                }
                WriteStatus(new Dictionary<string, object> {
                    { "at", Json.Iso(wall) }, { "version", Program.Version }, { "state", state }, { "dryRun", o.DryRun }, { "coolerType", air ? "air" : "aio" },
                    { "degraded", degraded.ToArray() }, { "notes", notes.ToArray() }, { "pumpRpm", rpm }, { "cpuTemp", temp }, { "cpuName", cpuNow },
                    { "pumpMinRpm", pumpMinRpm }, { "pumpStoppedRpm", pumpStoppedRpm }, { "cpuMaxTemp", tempCheckOn ? cpuMaxTempC : 0 },
                    { "dayMaxTemp", dayMaxTemp }, { "dayMinPump", dayMinPump },
                    { "pausedUntil", paused && pauseUntilWall.HasValue ? Json.Iso(pauseUntilWall.Value) : null },
                    { "pauseCpuLimit", paused && tempCheckOn ? (object)pauseCpuLimit : null },
                    { "tripKind", shown != null ? shown.Kind : null }, { "tripReason", shown != null ? shown.Reason : null }, { "tripId", shown != null ? shown.Id : null },
                    { "tripDeadline", shown != null ? Json.Iso(wall.AddSeconds(shown.DeadlineMono - now)) : null },
                    { "testAvailableIn", testIn },
                    { "lastPowerOff", lastOffStatus },
                    // power-off log: the tray shows it for a day after the shutdown ("View log")
                    { "lastShutdown", ShutdownForStatus(lastShutdown, wall) },
                    { "checkup", latestRep != null ? new Dictionary<string, object> { { "at", Json.Str(latestRep, "at") }, { "title", Json.Str(latestRep, "title") },
                                                                                       { "good", Json.Bool(latestRep, "good") }, { "lines", latestRep["lines"] } } : null },
                    { "mail", Mail.On },
                    { "boardFans", boardFans != null ? boardFans.ForStatus() : null },   // ASUS second sensor chip: a question for the user
                    { "earlyWarning", health != null },
                    // early warning: the tray shows it once as a Windows notification (never in the panel)
                    { "healthWarning", health != null && health.WarningText != null ? new Dictionary<string, object> { { "id", Json.Iso(health.WarnedAt.Value) }, { "text", health.WarningText } } : null },
                    { "selfTest", selfTest != null ? new Dictionary<string, object> { { "at", Json.Str(selfTest, "at") }, { "ok", Json.Str(selfTest, "ok") == "True" } } : null },
                    { "fans", fans.ToArray() } });
                // "Save sensor report" in the tray. It goes in the admin-only folder, never in control\; the tray copies it to
                // the user's desktop. Written on its own thread, so a slow disk can't hold up the next check.
                DateTime? reportAt = Control.Read("sensor-report.json", "at");
                if (reportAt.HasValue && reportAt.Value > lastReport && reportAt.Value <= wall.AddSeconds(5) && (wall - reportAt.Value).TotalMinutes < 5)
                {
                    lastReport = reportAt.Value;
                    try
                    {
                        var doc = new Dictionary<string, object> { { "at", Json.Iso(reportAt.Value) }, { "text", SensorReport(src, pump, cpuTemp, cpuNow, state, air, wall, degraded.Concat(notes), lastShutdown, telemetry) } };
                        ThreadPool.QueueUserWorkItem(delegate
                        {
                            try { Json.WriteAtomic(Path.Combine(Paths.Root, "sensor-report.json"), doc); Log.Write("Sensor report made for the tray."); }
                            catch (Exception e) { Log.Write("Couldn't save the sensor report (" + e.Message + ")."); }
                        });
                    }
                    catch (Exception e) { Log.Write("Couldn't make the sensor report (" + e.Message + ")."); }
                }
                if (File.Exists(Paths.SelfTest) && (selfTest == null || selfTestProc == null)) selfTest = Json.ReadFile(Paths.SelfTest, 16 * 1024) ?? selfTest;
            }
        }

        static LhmSensors OpenLhm() { return new LhmSensors(); }

        // Windows' hardware error records around an unexpected stop; null = couldn't be read.
        static List<Dictionary<string, object>> HardwareErrors(DateTime stopped)
        {
            try
            {
                if (opt.FakeSensors == null) return Recorder.ReadHardwareErrors(stopped.AddHours(-1));
                var fe = Json.ReadFile(opt.FakeSensors, 1024 * 1024); object o;
                return fe != null && fe.TryGetValue("hardwareErrors", out o) && o is object[] ? ((object[])o).OfType<Dictionary<string, object>>().ToList() : new List<Dictionary<string, object>>();
            }
            catch (Exception e) { Log.Write("Couldn't read Windows' hardware error records (" + e.Message + ")."); return null; }
        }

        // The tray's "Save sensor report": every reading, as text, for troubleshooting or a bug report. Made from what the
        // last check already read. No PC name, user name or serial number goes in.
        static string SensorReport(ISensorSource src, SensorInfo pump, SensorInfo cpuTemp, string cpu, string state, bool air, DateTime wall,
                                   IEnumerable<string> problems, Dictionary<string, object> shutdown, SystemTelemetry telemetry)
        {
            var b = new StringBuilder();
            Action<string> L = t => b.Append(t).Append("\r\n");
            L("LoopMedic sensor report");
            L("Made " + wall.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) + " by LoopMedic " + Program.Version + ". It has no user name, PC name or serial numbers in it.");
            L("");
            L("Windows:      " + WindowsVersion());
            L("Motherboard:  " + (string.IsNullOrEmpty(src.Board) ? "unknown" : src.Board));
            L("CPU:          " + (string.IsNullOrEmpty(cpu) ? "unknown" : cpu));
            L("LoopMedic:    " + state + ", " + (air ? "air cooler" : "AIO / water loop"));
            L("Watching:     " + (pump != null ? pump.Name + " [" + pump.Id + "]" : "no pump or fan sensor") + "; " + (cpuTemp != null ? cpuTemp.Name + " [" + cpuTemp.Id + "]" : "no CPU temperature"));
            foreach (string t in problems) L("Problem:      " + t);
            if (shutdown != null && Json.Str(shutdown, "kind") == "unexpected")
            {
                DateTime? off = Json.Date(shutdown, "at");
                L(""); L("Last unexpected power-off" + (off.HasValue ? " (" + off.Value.ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture) + ")" : "") + ":");
                foreach (string k in new[] { "kindLine", "verdictText", "hardwareText" }) if (!string.IsNullOrEmpty(Json.Str(shutdown, k))) L("  " + Json.Str(shutdown, k));
            }
            if (telemetry != null)
            {
                var disks = telemetry.CachedDisks();
                if (disks.Count > 0)
                {
                    L(""); L("== Disks (SMART) ==");
                    foreach (var d in disks)
                    {
                        string line = "  " + (Json.Str(d, "model") ?? "Drive") + " (" + (Json.Str(d, "status") ?? "?") + ")";
                        double? life = Json.Num(d, "lifePct"), tc = Json.Num(d, "tempC"), poh = Json.Num(d, "powerOnHours");
                        if (life.HasValue) line += ", life " + life.Value.ToString("0", CultureInfo.InvariantCulture) + "%";
                        if (tc.HasValue) line += ", " + tc.Value.ToString("0", CultureInfo.InvariantCulture) + " \u00B0C";
                        if (poh.HasValue && poh.Value > 0) line += ", " + poh.Value.ToString("0", CultureInfo.InvariantCulture) + " h";
                        L(line);
                    }
                }
            }
            foreach (var chip in src.Sensors.GroupBy(x => x.HardwareType + "|" + x.HardwareName))
            {
                bool left = chip.First().HardwareType == BoardFans.Chip && !src.ReadController;
                L(""); L("== " + chip.First().HardwareName + " (" + chip.First().HardwareType + ") ==");
                if (left) { L("  not read: nothing on it is needed, and reading it can cause stutter on some ASUS boards"); continue; }
                foreach (var kind in chip.GroupBy(x => x.Type))
                {
                    L("  " + kind.Key);
                    foreach (var x in kind)
                    {
                        double? v = x.Read();
                        L("    " + x.Name.PadRight(28) + " " + (v.HasValue ? v.Value.ToString("0.###", CultureInfo.InvariantCulture) + Unit(x.Type) : "no reading").PadLeft(14) + "   " + x.Id +
                          (pump != null && x.Id == pump.Id ? "   <- watched" : cpuTemp != null && x.Id == cpuTemp.Id ? "   <- watched" : "") + (x.Blocked ? "   (old: another program is blocking this sensor)" : ""));
                    }
                }
            }
            return b.ToString();
        }
        static string Unit(string type)
        {
            switch (type)
            {
                case "Fan": return " rpm"; case "Temperature": return " \u00B0C"; case "Voltage": return " V"; case "Current": return " A"; case "Power": return " W";
                case "Clock": return " MHz"; case "Load": case "Control": case "Level": return " %"; case "Flow": return " L/h";
            }
            return "";
        }
        static string WindowsVersion()
        {
            try
            {
                using (var k = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion"))
                    return "build " + k.GetValue("CurrentBuildNumber") + "." + k.GetValue("UBR") + " (" + k.GetValue("DisplayVersion") + ")";   // "ProductName" still says Windows 10 on 11
            }
            catch { return "unknown"; }
        }
        const string BlockedHelp = "Close other monitoring or fan-control apps (HWiNFO, AIDA64, FanControl...), or restart the PC.";

        static string CurrentBootId() { return BootIdFor(opt); }
        public static string BootIdFor(Options o)
        {
            try
            {
                var fe = o != null && o.FakeSensors != null ? Json.ReadFile(o.FakeSensors, 1024 * 1024) : null;
                return fe != null ? (Json.Str(fe, "bootId") ?? "") : Recorder.ReadBootId();
            }
            catch { return ""; }
        }

        static void SetAside(string path)
        {
            try { if (File.Exists(path)) { if (File.Exists(path + ".bad")) File.Delete(path + ".bad"); File.Move(path, path + ".bad"); } } catch { }
        }

        static Dictionary<string, object> ShutdownForStatus(Dictionary<string, object> js, DateTime wall)
        {
            if (js == null) return null;
            DateTime? at = Json.Date(js, "at");
            return at.HasValue && (wall - at.Value).TotalHours < 24 ? js : null;
        }

        static double SelfTestDue(Dictionary<string, object> st, Options o)
        {
            if (st == null) return o.SelfTestMinUptime;              // never run: first one soon after install
            DateTime? at = Json.Date(st, "at");
            if (!at.HasValue) return o.SelfTestMinUptime;
            bool ok = Json.Str(st, "ok") == "True";
            double interval = ok ? o.SelfTestIntervalHours * 3600 : Math.Min(24 * 3600, o.SelfTestIntervalHours * 3600);
            double left = interval - (Clock.Now - at.Value).TotalSeconds;
            return Math.Max(o.SelfTestMinUptime, left);
        }

        static void FinishSelfTest(bool ok, string detail, out string problem)
        {
            try
            {
                Json.WriteAtomic(Paths.SelfTest, new Dictionary<string, object> { { "at", Json.Iso(Clock.Now) }, { "ok", ok ? "True" : "False" }, { "detail", detail } });
            }
            catch { }
            if (ok) { Log.Write("Monthly self-test OK: " + detail + "."); Events.Info(Events.SelfTestOk, "Monthly self-test OK: " + detail + "."); problem = null; }
            else { Log.Write("Monthly self-test FAILED: " + detail + "."); Mail.Send("Self-test FAILED", "The monthly LoopMedic self-test failed: " + detail + ".\r\n\r\nLoopMedic may not be able to power this PC off. Reinstall it.", true); Events.Error(Events.SelfTestFailed, "Monthly self-test FAILED: " + detail + ". LoopMedic may not be able to power off this PC."); problem = "Monthly self-test FAILED: " + detail + ". LoopMedic may not be able to power off. Reinstall."; }
        }

        static void JumpLog(string who, ref int hour, ref int count, DateTime wall, string text)
        {
            if (hour != wall.Hour) { hour = wall.Hour; count = 0; }
            count++;
            if (count <= 20) Log.Write(who + " jump: " + text);
            else if (count == 21) Log.Write(who + " jump: more than 20 this hour - not logging the rest until the next hour.");
        }

        static bool ParentAlive(int pid)
        {
            try { var p = Process.GetProcessById(pid); return !p.HasExited; } catch { return false; }
        }

        static Process StartHelper(string kind, string reason, int delay, DateTime startedWall, bool dry, bool selfTest, string tripId)
        {
            var args = new List<string> { "--poweroff", "--kind", kind, "--delay", delay.ToString(CultureInfo.InvariantCulture),
                                          "--trip-started", Json.Iso(startedWall), "--reason", reason, "--root", Paths.Root };
            if (!string.IsNullOrEmpty(tripId)) { args.Add("--trip-id"); args.Add(tripId); }
            if (dry) args.Add("--dry-run");
            if (selfTest) args.Add("--self-test");
            if (opt.FakeSensors != null) { args.Add("--fake-sensors"); args.Add(opt.FakeSensors); }
            if (opt.NoEventLog) args.Add("--no-eventlog");
            try
            {
                var psi = new ProcessStartInfo(Paths.Exe, string.Join(" ", args.Select(Quote))) { UseShellExecute = false, CreateNoWindow = true };
                return Process.Start(psi);
            }
            catch (Exception e) { Log.Write("Couldn't start the power-off helper: " + e.Message); return null; }
        }

        static Trip Protect(string kind, string reason, int delay, double now, DateTime wall)
        {
            var t = new Trip { Kind = kind, Reason = reason, StartedWall = wall, StartedMono = now, DeadlineMono = now + delay, Delay = delay,
                               Id = Guid.NewGuid().ToString("N").Substring(0, 16) };
            bool dry = opt.DryRun || kind == "test";
            if (dry) Log.Write((kind == "test" ? "TEST" : "DRY RUN") + " - trip: " + reason + " - would power off in " + delay + "s (power-off helper runs in dry-run mode)");
            else Log.Write("TRIPPED: " + reason + " - powering off in " + delay + "s unless cancelled.");
            if (kind == "test") Events.Info(Events.TestTrip, "Test trip from the tray (nothing powers off).");
            else
            {
                Events.Warn(Events.Tripped, (dry ? "DRY RUN - " : "") + "LoopMedic tripped: " + reason + ". Powering off in " + delay + " s unless cancelled.");
            }

            // The countdown + forced power-off run in their own process (keeps going even if this loop stalls).
            t.Helper = StartHelper(kind, reason, delay, wall, dry, false, t.Id);
            if (kind != "test")
            {
                // all of this AFTER the power-off has started: the saves happen on the recorder's thread, the email
                // is sent in the background - nothing here can hold up the countdown
                string minute = "";
                try { recorder.MarkTrip(kind, reason); lock (checkup) { if (!opt.DryRun) checkup.PowerOff(reason); } }
                catch (Exception e) { Log.Write("Power-off log error (the power-off is still armed): " + e.Message); }
                try { minute = recorder.Last60sText(pw0); } catch { }
                Mail.Send((dry ? "DRY RUN - " : "") + "POWERING OFF", "LoopMedic tripped: " + reason + ".\r\n\r\nThe PC powers off in " + delay +
                          " s unless someone cancels it at the PC (" + wall.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) + ")." + (minute.Length > 0 ? "\r\n\r\n" + minute : ""), true);
            }

            if (!dry)
            {
                // Backup in case the helper dies: a normal forced shutdown 60 s after the deadline.
                string msg = "LoopMedic: " + reason + ". The PC will power off to protect the hardware.";
                Run("shutdown.exe", "/s /f /t " + (delay + 60) + " /c " + Quote(msg));
                // The tray app shows its own pop-up; fall back to msg.exe (Pro/Enterprise only) when it isn't running.
                DateTime? tray = Control.Read("tray.json", "at");
                if (!(tray.HasValue && (wall - tray.Value).TotalSeconds < 15 && Control.TrayVersion() == Program.Version))
                    Run("msg.exe", "* /TIME:" + delay + " " + Quote(msg + " Powering off in " + delay + " seconds. To cancel the backup: shutdown /a"));
            }
            return t;
        }

        public static void Run(string exe, string args)
        {
            try { var p = Process.Start(new ProcessStartInfo(exe, args) { UseShellExecute = false, CreateNoWindow = true }); if (p != null) p.WaitForExit(5000); }
            catch { }
        }

        public static string Quote(string s)
        {
            if (s.Length > 0 && s.IndexOfAny(new[] { ' ', '"', '\t' }) < 0) return s;
            return "\"" + s.Replace("\\\"", "\\\\\"").Replace("\"", "'") + "\"";
        }

        public static string F(double? v)
        {
            if (!v.HasValue) return "-";
            return Math.Round(v.Value, 1).ToString("0.#", CultureInfo.InvariantCulture);
        }
    }

    // ------------------------------------------------------------------ update: the elevated step
    // The tray downloads + checks the release in the user's %TEMP% (a fast pre-filter), then runs THIS - the
    // installed copy in C:\ProgramData\LoopMedic, which only admins can change - as admin:
    //   LoopMedic.exe --apply-update --package <zip> --sig <sig> [--allow-downgrade]
    // Anything in %TEMP% could be swapped by other programs running as the user before the admin prompt, so
    // nothing from there is trusted: the package is copied into an admin-only staging folder, its signature is
    // checked again there with the key built into this exe, it must be newer than this exe, and only then is
    // its Update-LoopMedic.ps1 started - from staging. --apply-dry-run (tests) does everything except start it.
    static class ApplyUpdate
    {
        const string KeyModulus = "90PksaPHuTI9JIRU4CFL7dWDKaUDSGOrGCzGP8uwaAW8UqZsEfGJY9aeQY9cI1NcPOrwDWSBJZgkYC3brpgKLwzt1RCtwGS4+cuB/bEsYfFj7y5wUv58k/iXxSwJhYZhrVBhnoU48g/FEL/oZyQrqJsLw139aAW54AxxFS4Q2fehI2nFuTiB6vRvOQILXvW756vnuccAILq1Duxfn+pZpfZq5111pfFopqaJaE1y9nEZ98trjDCgJuXI9WSIS2enYprBs3Wh34tkbjrOV/pPjzHxiuZUD7i+xfS2UhMmUwTQ5ifyL3kmNO7mVnoKxshSen5JhEhhnN5XQCNa3Y3PcGEV+CTrZn4hs1aNp4PX7HZyA1nu6XFOMVn8G5Sy+Meq4YxrvwZuQ1KPpReTIsyCv4gHhOfZJVgiNvHIvmH7L5TywQnYhV5EMc0rt/VJNw+fCOCjAeHdHWUpiaGb5WpAqziWP3ExDppYTjpGo7cmf38wHBxSNomRqOl6WXpjLZnF";
        // Backup release key (RSA-3072, kept offline). Never used unless the main key is lost or leaked: then a
        // release signed with this one still installs, and the release after it can drop the old key.
        const string BackupKeyModulus = "qoY8xV58p7vch/+PdTMyJxKZCqd3N2gsmgRo9NCIJN08aDLwBJbqEGw+v+wfJhXGDBCTQC8rueyzGDYo0pgbpt0niYGlWcVGZ4gelHlJzyr1S77JlwMBWeW9bUPljL4N0LSrGd7FpXaUvaSqeWMntJdxeGMaRBPQ8zRvjvYeR+KoS85Bn/UyJb8do2hKmMG77Kuccy+R6Lk19hizZpxc8vG3NkajmzGqXz4WdnWtan3xqbyCSh53/xzlQLELOFej352bBd+9RAGXZiC16ErR1cgfCdM1VPyl/Ivtu7Iypd3h6GhrQ4zBuJtiAfSU3NO8dvrlImZSIk2okj5qoo+NmWZJGvHAQGDadCSLatQmO7+M4GM5s82He7cCk7jz3Vx5dTBcKYd8hqHmdRGDLlUC22wbawYx1O4GE2Ku72lS6AEAm5aGMiGbnijAd3NrBq5SN/E4iwV/OzKp6qpaOtP8IfCPk5QOtn5RbgCRiK042YYCcU0YWiOkceGAJ69475F5";
        const string KeyExponent = "AQAB";
        const long MaxPackage = 64L * 1024 * 1024;

        class Refused : Exception { public int Code; public Refused(int code, string msg) : base(msg) { Code = code; } }

        public static int Run(Options o)
        {
            bool dry = o.ApplyDryRun;
            try
            {
                if (!dry)
                {
                    if (o.RootGiven || o.TestKey != null) throw new Refused(6, "--root / --test-key can't be used for a real update.");
                    if (!new System.Security.Principal.WindowsPrincipal(System.Security.Principal.WindowsIdentity.GetCurrent())
                            .IsInRole(System.Security.Principal.WindowsBuiltInRole.Administrator))
                        throw new Refused(5, "This needs to run as administrator.");
                    string installed = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "LoopMedic");
                    if (!string.Equals(Path.GetFullPath(Paths.Root).TrimEnd('\\'), Path.GetFullPath(installed).TrimEnd('\\'), StringComparison.OrdinalIgnoreCase))
                        throw new Refused(6, "Updates only run from the installed copy in " + installed + ".");
                }
                if (string.IsNullOrEmpty(o.Package) || string.IsNullOrEmpty(o.Signature)) throw new Refused(6, "--package and --sig are needed.");
                var fi = new FileInfo(o.Package);
                if (!fi.Exists || fi.Length > MaxPackage || !File.Exists(o.Signature) || new FileInfo(o.Signature).Length > 64 * 1024)
                    throw new Refused(4, "The downloaded package is missing or too big - not installing.");

                Say("Checking the update in a protected folder...");
                string stage = Path.Combine(Paths.Root, "staging");
                MakeStaging(stage, dry);
                string zip = Path.Combine(stage, "LoopMedic.zip"), sig = Path.Combine(stage, "LoopMedic.zip.sig");
                File.Copy(o.Package, zip);
                File.Copy(o.Signature, sig);
                // from here on, only the staged copies are read
                byte[] data = File.ReadAllBytes(zip), s;
                try { s = Convert.FromBase64String(File.ReadAllText(sig).Trim()); }
                catch { throw new Refused(2, "The signature file is damaged - not installing."); }
                if (!Verify(data, s, dry ? o.TestKey : null))
                    throw new Refused(2, "The package FAILED the signature check in the protected folder - not installing. Please tell the author.");

                string x = Path.Combine(stage, "x");
                Extract(zip, x);
                string pkgDir = Path.Combine(x, "LoopMedic");
                string src = Path.Combine(pkgDir, "src", "LoopMedic.cs"), script = Path.Combine(pkgDir, "Update-LoopMedic.ps1");
                if (!File.Exists(src) || !File.Exists(script)) throw new Refused(4, "The package has no updater - download it from GitHub and run Install.bat.");
                var m = Regex.Match(File.ReadAllText(src), "public const string Version = \"(\\d+\\.\\d+\\.\\d+)\";");
                Version vNew, vNow;
                if (!m.Success || !Version.TryParse(m.Groups[1].Value, out vNew) || !Version.TryParse(Program.Version, out vNow))
                    throw new Refused(4, "Can't read the package's version - not installing.");
                if (vNew <= vNow && !o.AllowDowngrade)
                    throw new Refused(3, "The package is LoopMedic " + vNew + ", not newer than the installed " + vNow +
                                         " - not installing. (Going back on purpose? Run Install.bat from the older release.)");
                Say("Signature OK. LoopMedic " + vNow + " -> " + vNew + ".");

                // Full path to Windows PowerShell, and only Windows' own module folders: the user's Documents
                // module folder is user-writable and would otherwise be searched first by this admin PowerShell.
                string psDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "WindowsPowerShell", "v1.0");
                string ps = Path.Combine(psDir, "powershell.exe");
                string args = "-NoProfile -ExecutionPolicy Bypass -File " + Watchdog.Quote(script) + (o.AllowDowngrade ? " -AllowDowngrade" : "");
                var psi = new ProcessStartInfo(ps, args) { UseShellExecute = false, WorkingDirectory = pkgDir };
                CleanEnvironment(psi.EnvironmentVariables, psDir);
                if (dry)
                {
                    Say("DRY RUN - would run: " + ps + " " + args);
                    foreach (System.Collections.DictionaryEntry v in psi.EnvironmentVariables) Say("DRY RUN - env " + v.Key + "=" + v.Value);
                    return 0;
                }
                Process.Start(psi);   // shares this console window; this exe exits so the installer can replace it
                return 0;
            }
            catch (Refused r) { Fail(r.Message, dry); return r.Code; }
            catch (Exception e) { Fail("Update failed: " + e.Message, dry); return 6; }
        }

        // Any program running as the user can set that user's environment variables, and an admin process started
        // from the tray gets them too: WINDIR pointing at another "Windows" folder, PATH, a .NET profiler DLL
        // (COR_PROFILER). So the admin PowerShell gets a fresh set, with folders asked from Windows itself.
        static void CleanEnvironment(System.Collections.Specialized.StringDictionary env, string psDir)
        {
            string arch = env["PROCESSOR_ARCHITECTURE"];
            string sys = Environment.GetFolderPath(Environment.SpecialFolder.System);
            string win = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string data = Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData);
            string temp = Path.Combine(local, "Temp");
            env.Clear();
            env["SystemRoot"] = win;
            env["windir"] = win;
            env["SystemDrive"] = Path.GetPathRoot(win).TrimEnd('\\');
            env["ComSpec"] = Path.Combine(sys, "cmd.exe");
            env["PATH"] = string.Join(";", new[] { sys, win, Path.Combine(sys, "Wbem"), psDir });
            env["PATHEXT"] = ".COM;.EXE;.BAT;.CMD";
            env["PSModulePath"] = Path.Combine(psDir, "Modules");
            env["ProgramData"] = data;
            env["ALLUSERSPROFILE"] = data;
            env["ProgramFiles"] = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            env["CommonProgramFiles"] = Environment.GetFolderPath(Environment.SpecialFolder.CommonProgramFiles);
            env["USERPROFILE"] = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            env["APPDATA"] = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
            env["LOCALAPPDATA"] = local;
            env["TEMP"] = temp;
            env["TMP"] = temp;
            env["USERNAME"] = Environment.UserName;
            env["USERDOMAIN"] = Environment.UserDomainName;
            env["COMPUTERNAME"] = Environment.MachineName;
            env["OS"] = "Windows_NT";
            if (!string.IsNullOrEmpty(arch)) env["PROCESSOR_ARCHITECTURE"] = arch;
        }

        static void Say(string text) { Log.Write(text, "[update] "); try { Console.WriteLine(text); } catch { } }

        static void Fail(string text, bool dry)
        {
            Log.Write("UPDATE REFUSED: " + text, "[update] ");
            try
            {
                Console.ForegroundColor = ConsoleColor.Red;
                Console.WriteLine("UPDATE REFUSED: " + text);
                Console.ResetColor();
                Console.WriteLine("Your current LoopMedic keeps running.");
                if (!dry) { Console.WriteLine("Press Enter to close."); Console.ReadLine(); }
            }
            catch { }
        }

        // Admin-only (SYSTEM + Administrators, nothing inherited), created with that security from the start.
        static void MakeStaging(string stage, bool dry)
        {
            if (Directory.Exists(stage))
            {
                if ((File.GetAttributes(stage) & FileAttributes.ReparsePoint) != 0) Directory.Delete(stage, false);   // a link: remove the link only
                else Directory.Delete(stage, true);
            }
            if (dry) { Directory.CreateDirectory(stage); return; }
            var ds = new System.Security.AccessControl.DirectorySecurity();
            ds.SetAccessRuleProtection(true, false);
            foreach (var sid in new[] { System.Security.Principal.WellKnownSidType.LocalSystemSid, System.Security.Principal.WellKnownSidType.BuiltinAdministratorsSid })
                ds.AddAccessRule(new System.Security.AccessControl.FileSystemAccessRule(new System.Security.Principal.SecurityIdentifier(sid, null),
                    System.Security.AccessControl.FileSystemRights.FullControl,
                    System.Security.AccessControl.InheritanceFlags.ContainerInherit | System.Security.AccessControl.InheritanceFlags.ObjectInherit,
                    System.Security.AccessControl.PropagationFlags.None, System.Security.AccessControl.AccessControlType.Allow));
            Directory.CreateDirectory(stage, ds);
        }

        // Unzip, refusing anything that would land outside the folder.
        static void Extract(string zip, string dest)
        {
            string root = Path.GetFullPath(dest).TrimEnd('\\') + "\\";
            using (var z = System.IO.Compression.ZipFile.OpenRead(zip))
                foreach (var e in z.Entries)
                {
                    string target = Path.GetFullPath(Path.Combine(root, e.FullName));
                    if (!target.StartsWith(root, StringComparison.OrdinalIgnoreCase) || Path.IsPathRooted(e.FullName))
                        throw new Refused(4, "The package has an unexpected file in it (" + e.FullName + ") - not installing.");
                    if (e.FullName.EndsWith("/") || e.FullName.EndsWith("\\")) { Directory.CreateDirectory(target); continue; }
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    System.IO.Compression.ZipFileExtensions.ExtractToFile(e, target, false);
                }
        }

        // RSA PKCS#1 v1.5 / SHA-256: signed by the main OR the backup release key built into this exe. testKey
        // (tests only, dry runs only): a JSON file {"n": base64, "e": base64, "n2": optional second modulus}.
        static bool Verify(byte[] data, byte[] sig, string testKey)
        {
            var keys = new List<string[]>();
            if (testKey == null) { keys.Add(new[] { KeyModulus, KeyExponent }); keys.Add(new[] { BackupKeyModulus, KeyExponent }); }
            else
            {
                try
                {
                    var k = Json.ReadFile(testKey, 16 * 1024);
                    keys.Add(new[] { Json.Str(k, "n"), Json.Str(k, "e") });
                    if (Json.Str(k, "n2") != null) keys.Add(new[] { Json.Str(k, "n2"), Json.Str(k, "e") });
                }
                catch { return false; }
            }
            foreach (var key in keys) if (VerifyWith(data, sig, key[0], key[1])) return true;
            return false;
        }

        static bool VerifyWith(byte[] data, byte[] sig, string n, string e)
        {
            try
            {
                using (var rsa = new System.Security.Cryptography.RSACryptoServiceProvider())
                using (var sha = System.Security.Cryptography.SHA256.Create())
                {
                    rsa.ImportParameters(new System.Security.Cryptography.RSAParameters { Modulus = Convert.FromBase64String(n), Exponent = Convert.FromBase64String(e) });
                    return rsa.VerifyHash(sha.ComputeHash(data), System.Security.Cryptography.CryptoConfig.MapNameToOID("SHA256"), sig);
                }
            }
            catch { return false; }
        }
    }

    // ------------------------------------------------------------------ power-off helper
    static class PowerOff
    {
        public static int Run(Options o)
        {
            if (o.FakeSensors != null) new FakeSensors(o.FakeSensors);   // tests: fake privilege + clock
            string p = "[power-off] ";
            DateTime started = Clock.Now;
            DateTime t;
            if (!string.IsNullOrEmpty(o.TripStarted) && DateTime.TryParse(o.TripStarted, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out t)) started = t.ToLocalTime();
            var sw = Stopwatch.StartNew();
            string tag = o.SelfTestRun ? " (SELF-TEST, nothing turns off)" : (o.DryRun ? " (DRY RUN)" : "");
            Log.Write("armed: powering off in " + o.Delay + " s" + tag, p);

            bool nowPressed = false;
            while (sw.Elapsed.TotalSeconds < o.Delay && !o.SelfTestRun)
            {
                if (Control.ForTrip("cancel.json", o.TripId)) { Log.Write("cancelled from the tray - not powering off.", p); return 0; }
                if (Control.ForTrip("poweroff.json", o.TripId) || Control.ForTripAt(Control.NowPath, o.TripId)) { Log.Write("\"Power off now\" requested.", p); nowPressed = true; break; }
                Thread.Sleep(250);
            }
            if (o.SelfTestRun) Thread.Sleep(TimeSpan.FromSeconds(Math.Min(o.Delay, 5)));

            bool was = false;
            int priv;
            if (FakeSensors.Active) priv = FakeSensors.PrivilegeFail ? unchecked((int)0xC0000061) : 0;
            else priv = Native.RtlAdjustPrivilege(Native.SeShutdownPrivilege, true, false, out was);
            if (o.DryRun || o.SelfTestRun)
            {
                Log.Write((o.SelfTestRun ? "SELF-TEST" : "DRY RUN") + " - WOULD POWER OFF NOW" + (nowPressed ? " (power off now)" : "") +
                          " (forced, skips Windows Update). Shutdown privilege status 0x" + priv.ToString("X8") + ".", p);
                return priv == 0 ? 0 : 5;
            }

            // Record why, for the "why did my PC turn off?" notice after the restart and for Event Viewer.
            try
            {
                string json = Json.Ser.Serialize(new Dictionary<string, object> { { "at", Json.Iso(Clock.Now) }, { "reason", o.Reason }, { "kind", o.Kind }, { "reported", false } });
                using (var fs = new FileStream(Paths.LastPowerOff, FileMode.Create, FileAccess.Write, FileShare.None, 4096, FileOptions.WriteThrough))
                using (var w = new StreamWriter(fs)) { w.Write(json); w.Flush(); fs.Flush(true); }
            }
            catch { }
            Events.Error(Events.PoweringOff, "LoopMedic is powering off this PC now to protect the hardware: " + o.Reason + ".");
            Log.Write("POWERING OFF NOW (forced, skips Windows Update): " + o.Reason, p);
            // Give the log file a moment to reach the disk. Event Viewer keeps its newest entries in the event log
            // service's own memory, so the trip / power-off entries written in the last ~30-60 s are usually lost
            // in the cut - flushing the drive doesn't help (tested 25 Nov 2026). The record that survives is
            // last-poweroff.json -> event 1050 + the tray notice after the restart.
            Thread.Sleep(1000);
            int r = Native.NtShutdownSystem(2);
            // Only reached if the forced power-off failed.
            Log.Write("NtShutdownSystem failed (0x" + r.ToString("X8") + ", privilege 0x" + priv.ToString("X8") + ") - falling back to shutdown /p /f.", p);
            Watchdog.Run("shutdown.exe", "/p /f");
            return 1;
        }
    }

    // ------------------------------------------------------------------ supervisor
    // Keeps the watchdog running: restarts it 2 s after it exits, and kills + restarts it if status.json
    // stops changing for 30 s (hung). The scheduled task restarts the supervisor itself (second line).
    static class Supervisor
    {
        public static int Run(Options o)
        {
            bool created;
            var mutex = new Mutex(false, "Global\\LoopMedicSupervisor-" + (Paths.Root.ToLowerInvariant().GetHashCode() & 0x7fffffff), out created);
            try { if (!mutex.WaitOne(TimeSpan.FromSeconds(5))) return 0; } catch (AbandonedMutexException) { }

            var recent = new Queue<double>();
            var lastHour = new Queue<double>();   // restarts in the last hour: 5 or more = NOT PROTECTING email
            int npSending = 0;
            int myPid = Process.GetCurrentProcess().Id;
            while (true)
            {
                var args = new List<string>(o.PassThrough) { "--worker", "--parent", myPid.ToString(CultureInfo.InvariantCulture) };
                Process w;
                try { w = Process.Start(new ProcessStartInfo(Paths.Exe, string.Join(" ", args.Select(Watchdog.Quote))) { UseShellExecute = false, CreateNoWindow = true }); }
                catch (Exception e) { Log.Write("Supervisor: couldn't start the watchdog (" + e.Message + ") - retrying in 10 s."); Thread.Sleep(10000); continue; }
                double startedAt = Clock.Mono, lastChange = Clock.Mono, lastTick = Clock.Mono, lastAsleep = Clock.AsleepTotal;
                DateTime lastStamp = StatusStamp();
                bool hung = false;
                while (!w.WaitForExit(1000))
                {
                    // This loop ticks every second. A much longer gap means the PC was asleep, or too busy to run
                    // us: give the watchdog a fresh 30 s instead of calling it hung (it was held up too).
                    double tick = Clock.Mono, asleep = Clock.AsleepTotal;
                    if (tick - lastTick > 10)
                    {
                        string secs = (tick - lastTick).ToString("0", CultureInfo.InvariantCulture);
                        Log.Write(asleep - lastAsleep >= 10
                            ? "Supervisor: PC was asleep for about " + secs + " s - giving the watchdog a fresh 30 s."
                            : "Supervisor: held up for " + secs + " s (the PC was too busy) - giving the watchdog a fresh 30 s.");
                        lastChange = tick;
                    }
                    lastTick = tick; lastAsleep = asleep;
                    DateTime s = StatusStamp();
                    if (s != lastStamp) { lastStamp = s; lastChange = Clock.Mono; }
                    if (Clock.Mono - startedAt > 60 && Clock.Mono - lastChange > 30)
                    {
                        hung = true;
                        Log.Write("Supervisor: the watchdog stopped responding for 30 s - restarting it.");
                        Events.Warn(Events.Restarted, "The LoopMedic watchdog stopped responding for 30 s and was restarted.");
                        try { w.Kill(); w.WaitForExit(5000); } catch { }
                        break;
                    }
                }
                int code = -1;
                try { code = w.ExitCode; } catch { }
                if (!hung && code == 0 && o.Duration > 0) return 0;   // test run finished
                double wait = (code >= 2 && code <= 4) ? 30 : 2;      // config/sensors broken: don't spin
                recent.Enqueue(Clock.Mono);
                while (recent.Count > 0 && Clock.Mono - recent.Peek() > 120) recent.Dequeue();
                if (recent.Count > 5) wait = 30;
                if (hung || (code != 2 && code != 3 && code != 4))   // 2-4 email for themselves (config / sensors broken)
                {
                    lastHour.Enqueue(Clock.Mono);
                    while (lastHour.Count > 0 && Clock.Mono - lastHour.Peek() > 3600) lastHour.Dequeue();
                    if (lastHour.Count >= 5 && Interlocked.CompareExchange(ref npSending, 1, 0) == 0)
                    {
                        string why = "The LoopMedic watchdog keeps " + (hung ? "freezing" : "stopping") + " (" + lastHour.Count +
                                     " restarts in the last hour), so protection has gaps. See loopmedic.log.";
                        if (lastHour.Count == 5) Log.Write("Supervisor: 5 restarts in an hour - NOT PROTECTING properly.");
                        string bid = Watchdog.BootIdFor(o);
                        ThreadPool.QueueUserWorkItem(delegate { try { Mail.SendNotProtecting(Paths.Root, bid, why); } finally { Interlocked.Exchange(ref npSending, 0); } });
                    }
                }
                if (!hung)
                {
                    Log.Write("Supervisor: the watchdog exited (code " + code + ") - restarting in " + wait + " s.");
                    if (code != 2 && code != 3 && code != 4) Events.Warn(Events.Restarted, "The LoopMedic watchdog exited (code " + code + ") and was restarted.");
                }
                Thread.Sleep(TimeSpan.FromSeconds(hung ? 1 : wait));
            }
        }

        static DateTime StatusStamp()
        {
            try { return File.GetLastWriteTimeUtc(Paths.Status); } catch { return DateTime.MinValue; }
        }
    }
}
