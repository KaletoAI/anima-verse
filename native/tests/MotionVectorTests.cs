using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using AnimaNative.Scene;
using AnimaNative.Tests.Vectors;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>shared/test-vectors/motion.json (Paket 6, hand numbers: scripts/smoke_motion_math.py) against <see cref="MotionMath"/>.</summary>
public class MotionVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("motion"));

    private static double N(JsonNode? m, string key) => VectorCompare.Num(m![key]);
    private static string S(JsonNode? m, string key) => m![key]!.GetValue<string>();

    private static readonly Dictionary<string, Func<JsonArray, JsonNode?>> Dispatch = new()
    {
        ["screen"] = a =>
        {
            var m = a[0];
            var s = MotionMath.Screen(new ScreenMotion((int)N(m, "frames"), S(m, "mode"), N(m, "interval_s"), S(m, "transition") == "fade",
                N(m, "speed_mps"), N(m, "run_m"), S(m, "glitch"),
                ((JsonArray)m!["colors"]!).Select(c => c!.GetValue<string>()).ToArray(), (int)N(m, "seed")), VectorCompare.Num(a[1]));
            return new JsonObject { ["frame"] = s.Frame, ["next"] = s.Next, ["mix"] = s.Mix, ["offset"] = s.Offset, ["gain"] = s.Gain,
                                    ["glitch"] = s.Glitch, ["color"] = new JsonArray(s.R, s.G, s.B) };
        },
        ["hologram"] = a =>
        {
            var m = a[0];
            var s = MotionMath.Hologram(new HologramMotion(S(m, "mode"), N(m, "period_s"), N(m, "amplitude_m"),
                m!["flicker"]!.GetValue<bool>(), (int)N(m, "seed")), VectorCompare.Num(a[1]));
            return new JsonObject { ["yaw_deg"] = s.YawDeg, ["lift_m"] = s.LiftM, ["gain"] = s.Gain };
        },
        ["spin"] = a => MotionMath.SpinDeg(new SpinMotion(S(a[0], "axis")[0], N(a[0], "rpm"), a[0]!["reverse"]!.GetValue<bool>(),
            Array.Empty<string>(), (int)N(a[0], "seed")), VectorCompare.Num(a[1])),
        ["sway"] = a => MotionMath.SwayDeg(new SwayMotion(true, S(a[0], "axis")[0], N(a[0], "amplitude_deg"), N(a[0], "period_s"),
            Array.Empty<string>(), (int)N(a[0], "seed")), VectorCompare.Num(a[1]), VectorCompare.Num(a[2]), VectorCompare.Num(a[3])),
        ["blink"] = a =>
        {
            var m = a[0];
            bool turns = S(m, "pattern") == "sequence";
            var (on, part) = MotionMath.Blink(new BlinkMotion(S(m, "pattern"), turns ? 0 : N(m, "period_s"), turns ? 0 : N(m, "on_share"),
                turns ? 0 : N(m, "phase"), turns ? ((JsonArray)m!["seconds"]!).Select(VectorCompare.Num).ToArray() : Array.Empty<double>(),
                Array.Empty<string>()), VectorCompare.Num(a[1]));
            return new JsonObject { ["on"] = on, ["part"] = part };
        },
        ["steam"] = a =>
        {
            var (puffs, age, alpha) = MotionMath.Steam(new SteamMotion(0, 0, 0, N(a[0], "size_m"), N(a[0], "height_m"), S(a[0], "amount"),
                S(a[0], "color"), (int)N(a[0], "seed")), VectorCompare.Num(a[1]), VectorCompare.Num(a[2]));
            return new JsonObject { ["puffs"] = puffs, ["age"] = age, ["alpha"] = alpha };
        },
        ["flight"] = a =>
        {
            var m = new FlightMotion(S(a[0], "route"), (int)N(a[0], "count"), N(a[0], "speed_mps"), (int)N(a[0], "seed"),
                N(a[0]!["searchlight"], "sweep_m"), N(a[0]!["searchlight"], "period_s"));
            double t = VectorCompare.Num(a[2]);
            return new JsonArray(Enumerable.Range(0, m.Count).Select(i =>
            {
                var s = MotionMath.Flight(m, VectorCompare.Num(a[1]), t, i);
                var (x, z) = MotionMath.SearchAim(m, t, i);
                return (JsonNode)new JsonObject { ["s"] = s.S, ["turn_deg"] = s.TurnDeg, ["keep"] = s.Keep, ["aim"] = new JsonArray(x, z) };
            }).ToArray());
        },
        ["train"] = a =>
        {
            var m = new TrainMotion("", 0, false, N(a[0], "interval_s"), N(a[0], "offset_s"), N(a[0], "speed_mps"), (int)N(a[0], "cars"),
                N(a[0], "car_m"), true, true, true, "#ffffff", (int)N(a[0], "seed"));
            double t = VectorCompare.Num(a[2]);
            return new JsonObject
            {
                ["runs"] = new JsonArray(MotionMath.TrainRuns(m, VectorCompare.Num(a[1]), t)
                    .Select(r => (JsonNode)new JsonObject { ["run"] = r.Run, ["head_m"] = r.HeadM }).ToArray()),
                ["spark"] = MotionMath.TrainSpark(m, t), ["shake"] = MotionMath.TrainShake(m, t, VectorCompare.Num(a[3])),
            };
        },
    };

    public static TheoryData<string> Cases => VectorFile.Labels("motion");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(Dispatch));
}
