// Checks LoopMedic's real sensor class (LhmSensors) against the real LibreHardwareMonitorLib.dll, with made-up
// chips and stand-in locks: no driver, no hardware, and never the locks real monitoring programs share.
// run-tests.py compiles it together with src\LoopMedic.cs. Prints one "PASS ..." / "FAIL ..." line per check.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Reflection;
using System.Runtime.Remoting.Messaging;
using System.Runtime.Remoting.Proxies;
using System.Runtime.Serialization;
using System.Threading;
using LibreHardwareMonitor.Hardware;

// Any interface, answered by one function (member name -> result).
class Stub : RealProxy
{
    readonly Func<string, object> answer;
    Stub(Type t, Func<string, object> f) : base(t) { answer = f; }
    public static T Make<T>(Func<string, object> f) { return (T)Make(typeof(T), f); }
    public static object Make(Type t, Func<string, object> f) { return new Stub(t, f).GetTransparentProxy(); }
    public override IMessage Invoke(IMessage msg)
    {
        var call = (IMethodCallMessage)msg;
        object r;
        if (call.MethodName == "GetHashCode") r = System.Runtime.CompilerServices.RuntimeHelpers.GetHashCode(this);
        else if (call.MethodName == "Equals") r = ReferenceEquals(call.InArgs[0] == null ? null : RealOrNull(call.InArgs[0]), this);
        else r = answer(call.MethodName);
        return new ReturnMessage(r, null, 0, call.LogicalCallContext, call);
    }
    static object RealOrNull(object o) { return System.Runtime.Remoting.RemotingServices.IsTransparentProxy(o) ? System.Runtime.Remoting.RemotingServices.GetRealProxy(o) : null; }
}

class Chip
{
    public IHardware Hw; public ISensor Sensor; public float Real, Shown; public int Reads; public Func<bool> LibraryLock; public Action LibraryUnlock;
    public Chip(HardwareType type, string id, SensorType st, IHardware[] subs)
    {
        Sensor = Stub.Make<ISensor>(m => m == "get_Identifier" ? new Identifier(id, "fan", "0") : m == "get_Name" ? (object)"Fan" : m == "get_SensorType" ? (object)st
                                         : m == "get_Hardware" ? Hw : m == "get_Value" ? (object)(float?)Shown : null);
        Hw = Stub.Make<IHardware>(m =>
        {
            if (m == "Update") { Reads++; if (LibraryLock == null) Shown = Real; else if (LibraryLock()) { Shown = Real; LibraryUnlock(); } return null; }   // busy: keeps the old value, no error
            return m == "get_HardwareType" ? (object)type : m == "get_Identifier" ? new Identifier(id) : m == "get_Name" ? (object)id
                 : m == "get_Sensors" ? (object)(type == HardwareType.Motherboard ? new ISensor[0] : new[] { Sensor }) : m == "get_SubHardware" ? subs : null;
        });
    }
}

static class SensorLockCheck
{
    const BindingFlags All = BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
    static int failed;
    static void Check(bool ok, string what) { Console.WriteLine((ok ? "PASS " : "FAIL ") + what); if (!ok) failed++; }
    static void Set(object o, string f, object v) { o.GetType().GetField(f, All).SetValue(o, v); }

    // "Another program": holds the lock on its own thread until told to let go.
    class Holder
    {
        readonly ManualResetEvent go = new ManualResetEvent(false), have = new ManualResetEvent(false); readonly Thread t;
        public Holder(string name) { t = new Thread(() => { using (var m = new Mutex(false, name)) { m.WaitOne(); have.Set(); go.WaitOne(); m.ReleaseMutex(); } }); t.Start(); have.WaitOne(); }
        public void LetGo() { go.Set(); t.Join(); }
    }

    static int Main()
    {
        string lockName = "Local\\LoopMedicTest-" + Guid.NewGuid().ToString("N");
        var standIn = new Mutex(false, lockName);
        // the library's own lock code, pointed at the stand-in
        var mx = typeof(Computer).Assembly.GetType("LibreHardwareMonitor.Hardware.Mutexes");
        mx.GetField("_isaBusMutex", All).SetValue(null, standIn);
        Func<bool> wait = () => (bool)mx.GetMethod("WaitIsaBus").Invoke(null, new object[] { 10 });
        Action release = () => mx.GetMethod("ReleaseIsaBus").Invoke(null, null);

        var board = new Chip(HardwareType.SuperIO, "lpc", SensorType.Fan, new IHardware[0]) { Real = 2400, LibraryLock = wait, LibraryUnlock = release };
        var ec = new Chip(HardwareType.EmbeddedController, "ec", SensorType.Fan, new IHardware[0]) { Real = 900 };
        var mb = new Chip(HardwareType.Motherboard, "motherboard", SensorType.Fan, new[] { board.Hw, ec.Hw });
        var group = Stub.Make(typeof(Computer).Assembly.GetType("LibreHardwareMonitor.Hardware.IGroup"), m => m == "get_Hardware" ? (object)new List<IHardware> { mb.Hw } : null);

        var computer = new Computer();
        ((System.Collections.IList)typeof(Computer).GetField("_groups", All).GetValue(computer)).Add(group);
        var src = (LoopMedic.LhmSensors)FormatterServices.GetUninitializedObject(typeof(LoopMedic.LhmSensors));
        Set(src, "computer", computer); Set(src, "sensors", new List<LoopMedic.SensorInfo>());
        Set(src, "failed", new HashSet<IHardware>());
        Set(src, "boardLock", LoopMedic.SharedLock.Open(lockName));
        var add = typeof(LoopMedic.LhmSensors).GetMethod("Add", All);
        src.Update(); add.Invoke(src, new object[] { board.Hw }); add.Invoke(src, new object[] { ec.Hw });
        var pump = src.Sensors.First(s => s.Id.StartsWith("/lpc")); var ecFan = src.Sensors.First(s => s.Id.StartsWith("/ec"));

        Check(pump.Read() == 2400 && !pump.Blocked, "free lock: the real value is read");
        board.Real = 2300; src.Update();
        Check(pump.Read() == 2300, "the library gets in while LoopMedic holds the lock");
        var other = new Mutex(false, lockName); bool free = false;
        var ft = new Thread(() => { free = other.WaitOne(0); if (free) other.ReleaseMutex(); }); ft.Start(); ft.Join();
        Check(free, "the lock is let go after the read");

        var h = new Holder(lockName);
        board.Real = 0; var sw = Stopwatch.StartNew(); src.Update(); double ms = sw.Elapsed.TotalMilliseconds;
        Check(pump.Read() == 2300 && src.Problem == null, "THE BUG: lock busy, pump stopped, the library still shows 2300 and reports no error");
        Check(pump.Lock.BusyFor > 0 && ms < 600, "LoopMedic notices the miss, and waits only briefly (" + (int)ms + " ms)");
        Check(!pump.Blocked, "one miss isn't 'blocked' yet");
        h.LetGo(); src.Update();
        Check(pump.Read() == 0 && pump.Lock.BusyFor == 0, "lock free again: the stopped pump is seen at the next read");

        src.ReadController = true; int before = ec.Reads; src.Update();
        Check(ec.Reads == before + 1 && src.Sensors.Contains(ecFan), "the board's second sensor chip is read while it's wanted");
        src.ReadController = false; before = ec.Reads; int b0 = board.Reads; src.Update(); src.Update();
        Check(ec.Reads == before, "switched off: the chip isn't touched at all");
        Check(board.Reads == b0 + 2 && pump.Read() == 0, "the motherboard chip still is");
        src.ReadController = true; src.Update();
        Check(ec.Reads == before + 1, "switched on again: read again");
        Check(LoopMedic.SharedLock.Open(lockName + "-nope") == null, "a lock that doesn't exist is simply not used");
        return failed;
    }
}
