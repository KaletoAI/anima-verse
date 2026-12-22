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
    };

    public static TheoryData<string> Cases => VectorFile.Labels("motion");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(Dispatch));
}
