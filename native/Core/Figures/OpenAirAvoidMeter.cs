using System;
using System.Globalization;

namespace AnimaNative.Figures;

/// <summary>
/// The cost of the open-air avoidance for the measurement (plan E7 Task 9, E6 hand-over "measure the cost"): every frame
/// adds its client time, the number of agents on the open-air map and the wall time of the avoidance sync; once per
/// <see cref="IntervalS"/> of client time it returns the log line
/// <c>[native] open_avoid agents_max=&lt;most agents in the interval&gt; ms=&lt;summed sync wall time, one decimal&gt;</c> —
/// only when an agent lived on the open-air map in that interval — and starts a fresh interval (the clock's remainder
/// carries over; a pause longer than one interval does not report several).
/// </summary>
public sealed class OpenAirAvoidMeter
{
    public const double IntervalS = 60.0;
    private double _clockS, _ms;
    private int _agentsMax;

    /// <summary>One frame: <paramref name="dt"/> s of client time, <paramref name="agents"/> open-air agents after the
    /// sync, <paramref name="ms"/> wall time of the sync. The log line when the interval ends with an agent in it, else null.</summary>
    public string? Add(double dt, int agents, double ms)
    {
        _clockS += Math.Max(dt, 0);
        _ms += Math.Max(ms, 0);
        _agentsMax = Math.Max(_agentsMax, agents);
        if (_clockS < IntervalS) return null;
        string? line = _agentsMax > 0
            ? $"[native] open_avoid agents_max={_agentsMax.ToString(CultureInfo.InvariantCulture)} ms={_ms.ToString("0.0", CultureInfo.InvariantCulture)}"
            : null;
        _clockS -= IntervalS;
        if (_clockS >= IntervalS) _clockS = 0;
        _ms = 0;
        _agentsMax = 0;
        return line;
    }
}
