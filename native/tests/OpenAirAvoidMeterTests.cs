using AnimaNative.Figures;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// The open-air avoidance log line (plan E7 Task 9): <see cref="OpenAirAvoidMeter"/> sums client time, keeps the most
/// open-air agents and sums the sync's wall time, and reports once per <see cref="OpenAirAvoidMeter.IntervalS"/> = 60 s.
/// Hand derivation:
/// [A1] 59 frames of dt 1.0 s with 2 agents and 0.25 ms each: 59 s &lt; 60 s → no line. The 60th frame (dt 1.0, 3 agents,
///      0.25 ms) brings the clock to 60 s → "[native] open_avoid agents_max=3 ms=15.0" (60 · 0.25 = 15.0 ms; the max of
///      2 and 3 is 3). The next interval starts empty: 60 more frames of 1 agent, 0.5 ms → agents_max=1 ms=30.0 (the
///      3 of the first interval is not carried).
/// [A2] an interval in which no agent lived (60 frames, 0 agents, 0.1 ms) gives no line; the interval still ends, so a
///      following interval with 4 agents for one frame of 0.04 ms and 59 empty frames of 0 ms reports
///      agents_max=4 ms=0.0 (0.04 rounds to 0.0 at one decimal).
/// [A3] the clock carries over: two frames of 35 s (2 agents, 1.0 ms) → after the second the clock is 70 s ≥ 60 →
///      "agents_max=2 ms=2.0", 10 s carry over; one more frame of 50 s (1 agent, 1.26 ms) reaches 60 s again →
///      "agents_max=1 ms=1.3" (1.26 → 1.3, invariant culture: a dot, never a comma).
/// </summary>
public class OpenAirAvoidMeterTests
{
    [Fact]
    public void A1_OneLinePerSixtySecondsAndAFreshInterval()
    {
        var m = new OpenAirAvoidMeter();
        for (int i = 0; i < 59; i++) Assert.Null(m.Add(1.0, 2, 0.25));
        Assert.Equal("[native] open_avoid agents_max=3 ms=15.0", m.Add(1.0, 3, 0.25));
        string? line = null;
        for (int i = 0; i < 60; i++) line = m.Add(1.0, 1, 0.5) ?? line;
        Assert.Equal("[native] open_avoid agents_max=1 ms=30.0", line);
    }

    [Fact]
    public void A2_NoLineWithoutAnAgent()
    {
        var m = new OpenAirAvoidMeter();
        for (int i = 0; i < 60; i++) Assert.Null(m.Add(1.0, 0, 0.1));
        Assert.Null(m.Add(1.0, 4, 0.04));
        for (int i = 0; i < 58; i++) Assert.Null(m.Add(1.0, 0, 0));
        Assert.Equal("[native] open_avoid agents_max=4 ms=0.0", m.Add(1.0, 0, 0));
    }

    [Fact]
    public void A3_ClockCarriesOverAndInvariantFormat()
    {
        var prev = System.Globalization.CultureInfo.CurrentCulture;
        System.Globalization.CultureInfo.CurrentCulture = new System.Globalization.CultureInfo("de-DE");
        try
        {
            var m = new OpenAirAvoidMeter();
            Assert.Null(m.Add(35, 2, 1.0));
            Assert.Equal("[native] open_avoid agents_max=2 ms=2.0", m.Add(35, 2, 1.0));
            Assert.Equal("[native] open_avoid agents_max=1 ms=1.3", m.Add(50, 1, 1.26));
        }
        finally
        {
            System.Globalization.CultureInfo.CurrentCulture = prev;
        }
    }
}
