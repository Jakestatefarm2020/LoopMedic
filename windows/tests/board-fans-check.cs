// What the tray says about fans on an ASUS board's second sensor chip, and how often (no window, no notification).
// Compiled together with tray\LoopMedicTray.cs by run-tests.py (t_board_tray_words). It also prints every text as
// "SAY|case|line", which the test compares with setup's.
using System;
using System.Collections.Generic;
using System.Linq;

namespace LoopMedicTray
{
    static class BoardFansCheck
    {
        static int failed;
        static void Check(bool ok, string what) { Console.WriteLine((ok ? "PASS " : "FAIL ") + what); if (!ok) failed++; }
        static BoardFanAsk Ask(string[] fans, string[] builtIn, bool pump = false, string answer = null, DateTime? since = null)
        {
            return new BoardFanAsk { Board = "ASUS TEST", Fans = fans.ToList(), BuiltIn = builtIn.ToList(), CanMove = fans.Length > 0, Pump = pump, Answer = answer, Since = since };
        }
        static void Say(string name, BoardFanAsk a)
        {
            foreach (string l in new[] { a.Title, a.Text, a.More ?? "" }.Concat(a.Steps)) Console.WriteLine("SAY|" + name + "|" + l);
            if (!a.Pump) Console.WriteLine("SAY|" + name + "|" + a.HideText);
        }
        static int Main()
        {
            string[] opt = { "CPU Optional Fan" }, none = { }, chip = { "Chipset Fan" }, two = { "Chipset Fan", "VRM Heat Sink Fan" };
            DateTime day1 = new DateTime(2026, 1, 1, 8, 0, 0), day2 = day1.AddDays(1), day3 = day1.AddDays(2), day4 = day1.AddDays(3);

            var seen = new List<string>();
            var a = Ask(opt, none);
            Check(a.Next(seen, day1) == "ask", "first sign-in: asks");
            Check(a.Next(seen, day1) == null, "same sign-in: not again (nor after the tray restarts)");
            Check(a.Next(seen, day2) == "ask", "second sign-in: asks once more");
            Check(a.Next(seen, day3) == null && a.Next(seen, day4) == null, "after two warnings: quiet for good");

            seen.Clear();
            Check(a.Next(seen, day1) == "ask", "asks");
            var m = Ask(opt, none, false, "move", day1.AddMinutes(5));
            Check(m.Next(seen, day1) == null, "\"I'll move it\": no reminder before the PC was off");
            Check(m.Next(seen, day2) == "remind", "still there after the next start: one reminder");
            Check(m.Next(seen, day2) == null && m.Next(seen, day3) == null && m.Next(seen, day4) == null, "after the reminder: quiet for good");
            Check(m.Text.StartsWith("You said you'd move the plug on CPU_OPT, but a fan is still on it."), "the reminder says what they said: " + m.Text);

            Say("header", a);
            Say("header+chipset", Ask(opt, chip));
            Say("pump", Ask(opt, none, true));
            Say("chipset", Ask(none, chip));
            Say("chipset+vrm", Ask(none, two));
            return failed;
        }
    }
}
