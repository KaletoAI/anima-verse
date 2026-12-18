using System.Collections.Generic;
using AnimaNative.Embody;
using AnimaNative.Figures;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using AnimaNative.Water;
using System.Linq;
using System.Text.Json;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Shift runs the avatar — the C# half of the browser scene's deleted smoke_locomotion_clip.mjs [4], the same hand-derived numbers.
/// <c>SprintHeld</c>: true only for 'shift' held AND a key direction. <c>NpcWalk.Step(..., sprint)</c> on a goal 1 m away
/// (dist 1 &lt; RunDistance 6) at dt 0.1, pace 1: walk 1.5 × 0.1 = 0.15 m, run 3.5 × 0.1 = 0.35 m (WalkSpeed 1.5 and
/// RunSpeed 3.5 since 2026-12-17; 1.4 and 1.4 × 1.8 = 2.52 before); with the 2.5× avatar factor 3.5 × 0.1 × 2.5 =
/// 0.875 m, under the 1 m goal, so not capped. The cap itself: at pace 5 the step would be 3.5 × 0.1 × 5 = 1.75 m &gt; 1
/// → 1. Swim and walk-only ground and reckoning ignore the key (0.15), and the default (no sprint argument) is the walk.
/// </summary>
public class SprintTests
{
    private static readonly P2 North = new(0, -1);

    [Fact]
    public void SprintNeedsShiftAndADirection()
    {
        Assert.True(Walk.SprintHeld(new HashSet<string> { "shift", "w" }, North));
        Assert.False(Walk.SprintHeld(new HashSet<string> { "w" }, North));
        Assert.False(Walk.SprintHeld(new HashSet<string> { "shift" }, null));
    }

    private static (bool Running, double Step) At(string movement, bool reckoning, double pace, bool sprint)
    {
        var plan = NpcWalk.Goal(new Vec3(0, 0, 0), new Vec3(1, 0, 0), new List<Vec3>());
        var r = NpcWalk.Step(plan, movement, reckoning, .1, pace, 1, null, sprint);
        return (r.Running, System.Math.Round(r.Step, 6));
    }

    [Fact]
    public void TheKeyRunsInsideRunDistanceWhereTheGroundAllows()
    {
        Assert.Equal(1.5, NpcWalk.WalkSpeed);
        Assert.Equal(3.5, NpcWalk.RunSpeed);
        Assert.Equal((false, .15), At("walk_run", false, 1, false));
        Assert.Equal((true, .35), At("walk_run", false, 1, true));
        Assert.Equal((true, .875), At("walk_run", false, 2.5, true));
        Assert.Equal((true, 1.0), At("walk_run", false, 5, true));
        Assert.Equal((false, .15), At("swim", false, 1, true));
        Assert.Equal((false, .15), At("walk", false, 1, true));
        Assert.Equal((false, .15), At("walk_run", true, 1, true));
        var plan = NpcWalk.Goal(new Vec3(0, 0, 0), new Vec3(1, 0, 0), new List<Vec3>());
        var d = NpcWalk.Step(plan, "walk_run", false, .1, 1, 1);
        Assert.Equal((false, .15), (d.Running, System.Math.Round(d.Step, 6)));
    }

    /// <summary>
    /// The avatar's <c>travel_speed_factor</c> (§ A12, user report 2026-12-19): the row's number reaches the step. Parsed from
    /// the row (absent → null); <c>NpcWalk.SpeedFactor</c>: null, NaN, 0 and −1 → 1; 0.7 stays; 0.05 → 0.1, 9 → 5. Exhausted
    /// (0.7) on a road of 1.2, running at dt 0.1: 3.5 × 0.1 × 1.2 × 0.7 = 0.294 m (under the 1 m goal); walking 1.5 × 0.1 ×
    /// 1.2 × 0.7 = 0.126 m.
    /// </summary>
    [Fact]
    public void TheAvatarsTravelSpeedFactorScalesWalkAndRun()
    {
        using var map = JsonDocument.Parse("""{"characters":[{"name":"Ada","travel_speed_factor":0.7},{"name":"Ben","travel_speed_factor":null},{"name":"Cy"}]}""");
        var rows = CharacterRow.ParseList(map.RootElement);
        Assert.Equal(0.7, rows.Single(r => r.Name == "Ada").TravelSpeedFactor);
        Assert.Null(rows.Single(r => r.Name == "Ben").TravelSpeedFactor);
        Assert.Null(rows.Single(r => r.Name == "Cy").TravelSpeedFactor);
        Assert.Equal(1, NpcWalk.SpeedFactor(null));
        Assert.Equal(1, NpcWalk.SpeedFactor(double.NaN));
        Assert.Equal(1, NpcWalk.SpeedFactor(0));
        Assert.Equal(1, NpcWalk.SpeedFactor(-1));
        Assert.Equal(0.7, NpcWalk.SpeedFactor(0.7));
        Assert.Equal(0.1, NpcWalk.SpeedFactor(0.05));
        Assert.Equal(5, NpcWalk.SpeedFactor(9));
        double pace = WalkGround.TerrainPace(1.2, GroundScope.Open) * NpcWalk.SpeedFactor(0.7);
        Assert.Equal((true, .294), At("walk_run", false, pace, true));
        Assert.Equal((false, .126), At("walk_run", false, pace, false));
    }
}
