using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using AnimaNative.World;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// <see cref="MountQueue"/>: 5 ms of model mounts per frame, nearest first. The clock is the test's own; a piece of work
/// moves it by its cost. Derived by hand:
/// <code>
///   four mounts of 2 ms at 40, 10, 30, 20 m: 10 (2 ms), 20 (4 ms), 30 (6 ms ≥ 5) → frame 1 = 10, 20, 30; frame 2 = 40.
///   one mount of 82 ms: it runs (a frame always moves one on), the next one waits for the next frame.
/// </code>
/// </summary>
public class MountQueueTests
{
    private double _now;
    private readonly List<string> _done = new();

    public MountQueueTests() => SynchronizationContext.SetSynchronizationContext(null);

    private MountQueue Queue(bool active = true) => new(() => _now) { Active = active };

    private async Task Mount(MountQueue queue, string name, Func<double> distance, double costMs)
    {
        await queue.Turn(distance);
        _now += costMs;
        _done.Add(name);
    }

    [Fact]
    public void AFrameSpendsFiveMillisecondsNearestFirst()
    {
        var queue = Queue();
        foreach (int d in new[] { 40, 10, 30, 20 }) _ = Mount(queue, $"{d}", () => d, 2);
        Assert.Empty(_done);
        queue.Pump();
        Assert.Equal(new[] { "10", "20", "30" }, _done);
        Assert.Equal(1, queue.Waiting);
        queue.Pump();
        Assert.Equal("40", _done.Last());
        Assert.Equal(0, queue.Waiting);
    }

    [Fact]
    public void AFrameMovesAtLeastOneMountOn()
    {
        var queue = Queue();
        _ = Mount(queue, "a", () => 1, 82);
        _ = Mount(queue, "b", () => 2, 82);
        queue.Pump();
        Assert.Equal(new[] { "a" }, _done);
        queue.Pump();
        Assert.Equal(new[] { "a", "b" }, _done);
    }

    [Fact]
    public void EqualDistancesKeepTheirOrder()
    {
        var queue = Queue();
        foreach (var name in new[] { "a", "b", "c" }) _ = Mount(queue, name, () => 7, 0);
        queue.Pump();
        Assert.Equal(new[] { "a", "b", "c" }, _done);
    }

    [Fact]
    public void TheDistanceIsTheOneOfTheFrame()
    {
        var queue = Queue();
        double a = 1, b = 2;
        _ = Mount(queue, "a", () => a, 9);
        _ = Mount(queue, "b", () => b, 9);
        (a, b) = (50, 3);   // the camera went on
        queue.Pump();
        Assert.Equal(new[] { "b" }, _done);
    }

    [Fact]
    public void WhatAMountAsksForNextRunsInTheSameFrame()
    {
        // Generating a model (1 ms) lets its placements ask for their own turns: 1 + 1 + 1 ms are one frame.
        var queue = Queue();
        async Task Model()
        {
            await Mount(queue, "generate", () => 5, 1);
            await Mount(queue, "place 1", () => 5, 1);
            await Mount(queue, "place 2", () => 5, 1);
        }
        _ = Model();
        queue.Pump();
        Assert.Equal(new[] { "generate", "place 1", "place 2" }, _done);
    }

    [Fact]
    public void AnInactiveQueueHoldsNothingBack()
    {
        var queue = Queue(active: false);
        Assert.True(queue.Turn(() => throw new InvalidOperationException("not asked")).IsCompletedSuccessfully);
        Assert.Equal(0, queue.Waiting);
    }

    [Fact]
    public void ClosingLetsEveryoneGoAndHoldsNobodyAnyMore()
    {
        var queue = Queue();
        var waiting = Enumerable.Range(0, 3).Select(i => queue.Turn(() => i)).ToList();
        queue.Close();
        Assert.All(waiting, t => Assert.True(t.IsCompletedSuccessfully));
        Assert.Equal(0, queue.Waiting);
        Assert.True(queue.Turn(() => 1).IsCompleted);
        queue.Pump();
    }
}
