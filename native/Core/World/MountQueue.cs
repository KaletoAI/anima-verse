using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Threading.Tasks;

namespace AnimaNative.World;

/// <summary>
/// The main thread's share of a model mount (generating the scene, duplicating it, its materials) after the boot: at most
/// <see cref="BudgetMs"/> per frame, the nearest first. Loads that finish together used to resume in one frame, however
/// many they were (16 models = 82.6 ms, review 2026-12-25). A mount awaits its <see cref="Turn"/> and does its work right
/// after; <see cref="Pump"/> hands the turns out once a frame. While the queue is not <see cref="Active"/> (the boot's
/// loading screen, the offline checks) nobody waits. Main thread only. Hand derivations: tests/MountQueueTests.cs.
/// </summary>
public sealed class MountQueue
{
    public const double BudgetMs = 5;

    private sealed class Entry
    {
        public required Func<double> At { get; init; }
        public double Distance;
        // Continuations run inside SetResult: the work belongs to the pump that measures it.
        public readonly TaskCompletionSource Granted = new();
    }

    private readonly List<Entry> _waiting = new();
    private readonly Func<double> _nowMs;

    /// <param name="nowMs">The clock (ms); default the system's.</param>
    public MountQueue(Func<double>? nowMs = null)
        => _nowMs = nowMs ?? (() => Stopwatch.GetTimestamp() * 1000.0 / Stopwatch.Frequency);

    /// <summary>The frames are being pumped: a mount waits for its turn.</summary>
    public bool Active { get; set; }
    public int Waiting => _waiting.Count;

    /// <summary>Ends when it is this mount's turn. Whoever waited checks afterwards whether its mount is still wanted.</summary>
    /// <param name="distance">Metres to the camera, asked again every frame.</param>
    public Task Turn(Func<double> distance)
    {
        if (!Active) return Task.CompletedTask;
        var entry = new Entry { At = distance, Distance = distance() };
        _waiting.Add(entry);
        return entry.Granted.Task;
    }

    /// <summary>One frame: turns until the budget is spent, at least one.</summary>
    public void Pump()
    {
        if (_waiting.Count == 0) return;
        double start = _nowMs();
        foreach (var entry in _waiting) entry.Distance = entry.At();
        do
        {
            int next = 0;
            for (int i = 1; i < _waiting.Count; i++)
                if (_waiting[i].Distance < _waiting[next].Distance) next = i;
            var entry = _waiting[next];
            _waiting.RemoveAt(next);
            entry.Granted.SetResult();
        }
        while (_waiting.Count > 0 && _nowMs() - start < BudgetMs);
    }

    /// <summary>The world goes: everyone waiting resumes now (and finds its mount no longer wanted), nobody waits again.</summary>
    public void Close()
    {
        Active = false;
        var waiting = _waiting.ToArray();
        _waiting.Clear();
        foreach (var entry in waiting) entry.Granted.SetResult();
    }
}
