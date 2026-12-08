using AnimaNative.Orders;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// <see cref="SceneClock"/> on the hand derivation native/tests/Derivations/scene_clock.md (plan E5 decision 3: the start
/// value is read once at the accept; decision 6: a tempo change is a revision and opens a new section of the clock).
/// </summary>
public class SceneClockTests
{
    private static OrderScene S(string clipKey, double tempo, double clipS = 0, double clipAtS = 0)
        => new("sc-1", clipKey, tempo, clipS, clipAtS, System.Array.Empty<OrderFinale>());

    [Fact]
    public void TempoSegments()
    {
        // [1] 0.2 * 20 + 0.264 * 10 = 4 + 2.64 = 6.64
        var c = SceneClock.Accept(S("k", 0.2), 0, 0, frozen: false, running: false);
        c.StartAt(0);
        Assert.Equal(4.0, c.ClipT(20), 9);
        c.Revise(S("k", 0.264), 20);
        Assert.Equal(4.0, c.ClipT(20), 9);
        Assert.Equal(6.64, c.ClipT(30), 9);
        Assert.Equal(0.264, c.Tempo, 9);
    }

    [Fact]
    public void FreezeHolds()
    {
        // [2] frozen 22..27 inside the second section: 0.2 * 20 + 0.264 * (10 - 5) = 4 + 1.32 = 5.32
        var c = SceneClock.Accept(S("k", 0.2), 0, 0, frozen: false, running: false);
        c.StartAt(0);
        c.Revise(S("k", 0.264), 20);
        c.SetFrozen(true, 22);
        Assert.Equal(4.528, c.ClipT(25), 9); // stands at 4 + 0.264 * 2 while frozen
        c.SetFrozen(false, 27);
        Assert.Equal(5.32, c.ClipT(30), 9);
    }

    [Fact]
    public void LateAcceptSeeksOnce()
    {
        // [3] clip_s 12 at motion 100, accepted at motion 104 with tempo 0.5: 12 + 4 * 0.5 = 14; a revision carrying
        // clip_s 30 (same clip key, same tempo) is not read: 14 + 2 * 0.5 = 15 two seconds later.
        const double acc = 50;
        var c = SceneClock.Accept(S("k", 0.5, 12, 100), acc, 104, frozen: false, running: true);
        Assert.Equal(14.0, c.ClipT(acc), 9);
        c.Revise(S("k", 0.5, 30, 105), acc + 1);
        Assert.Equal(15.0, c.ClipT(acc + 2), 9);
    }

    [Fact]
    public void NewClipKeyRestarts()
    {
        // [4] started at 0 with tempo 0.5: at 14.6 the clock is 7.3; a new clip key restarts it at 0 there.
        var c = SceneClock.Accept(S("k", 0.5), 0, 0, frozen: false, running: false);
        c.StartAt(0);
        Assert.Equal(7.3, c.ClipT(14.6), 9);
        c.Revise(S("k2", 0.5, 99, 0), 14.6);
        Assert.Equal(0.0, c.ClipT(14.6), 9);
        Assert.Equal(0.5, c.ClipT(15.6), 9);
        Assert.Equal("k2", c.ClipKey);
    }

    [Fact]
    public void NotStartedIsZero()
    {
        // [5] not running at the accept: 0 until StartAt(5); at 6.0 one second at tempo 0.5 = 0.5. A new clip key before
        // the start does not start the clock.
        var c = SceneClock.Accept(S("k", 0.5, 40, 0), 0, 100, frozen: false, running: false);
        Assert.False(c.Running);
        Assert.Equal(0.0, c.ClipT(3), 9);
        c.Revise(S("k2", 0.5), 2);
        Assert.Equal(0.0, c.ClipT(4), 9);
        c.StartAt(5.0);
        Assert.True(c.Running);
        Assert.Equal(0.0, c.ClipT(4.9), 9);
        Assert.Equal(1.0 * 0.5, c.ClipT(6.0), 9);
    }

    [Fact]
    public void AcceptedFrozenHolds()
    {
        // [8] case [3] accepted at 50 in a frozen world: it stands at 14 until the thaw at 55, then 14 + (57 - 55) * 0.5 = 15.
        var c = SceneClock.Accept(S("k", 0.5, 12, 100), 50, 104, frozen: true, running: true);
        Assert.Equal(14.0, c.ClipT(53), 9);
        c.SetFrozen(false, 55);
        Assert.Equal(14.0, c.ClipT(55), 9);
        Assert.Equal(15.0, c.ClipT(57), 9);
    }

    [Fact]
    public void NewSceneIdRestarts()
    {
        // [9] another scene id with the same clip key is another scene: started at 0 with tempo 0.5 the clock is 2 at 4;
        // the revision to scene sc-2 restarts it there, 2 s later 2 * 0.5 = 1.
        var c = SceneClock.Accept(S("k", 0.5), 0, 0, frozen: false, running: false);
        c.StartAt(0);
        Assert.Equal(2.0, c.ClipT(4), 9);
        c.Revise(new OrderScene("sc-2", "k", 0.5, 0, 0, System.Array.Empty<OrderFinale>()), 4);
        Assert.Equal(0.0, c.ClipT(4), 9);
        Assert.Equal(1.0, c.ClipT(6), 9);
        Assert.Equal("sc-2", c.SceneId);
    }

    [Fact]
    public void PhaseOf()
    {
        // [6] = case [3] of Derivations/pair_realtime.md: a one-shot of 2.533 s clamps, a loop wraps 10 - 3 * 2.533.
        Assert.Equal(2.533, SceneClock.PhaseOf(10, false, 2.533), 9);
        Assert.Equal(2.0, SceneClock.PhaseOf(2.0, false, 2.533), 9);
        Assert.Equal(2.533, SceneClock.PhaseOf(2.533, false, 2.533), 9);
        Assert.Equal(2.401, SceneClock.PhaseOf(10, true, 2.533), 9);
        Assert.Equal(10.0, SceneClock.PhaseOf(10, true, 0), 9); // no length: the clock itself
    }
}
