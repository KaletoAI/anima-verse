using System.Collections.Generic;
using System.Linq;
using AnimaNative.Orders;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Plan E7 Task 5 (decision 4): a client asks <c>/play/orders?windows=1</c> once a drawn foreign journey's known stretch
/// is down to <see cref="TravelWindowRefresh.LeadS"/> = 10 s, at most every <see cref="TravelWindowRefresh.SpacingS"/> = 5 s,
/// never in a frozen world and never for a window cut at the route end. Expected values by hand from the decision.
/// </summary>
public class TravelWindowRefreshTests
{
    [Fact]
    public void ThePollAloneKeepsTheCoverageAboveTheLead()
    {
        // (a) A window reaches WINDOW_AHEAD_S = 30 s past its read; the worldmap poll comes every 6 s while the push stream
        // is connected, so the lowest coverage before the next poll is 30 − 6 = 24 s > 10 s: no request.
        var r = new TravelWindowRefresh();
        Assert.False(r.Due(motionNow: 100, clientNow: 0, new[] { 124.0 }, frozen: false));
    }

    [Fact]
    public void TenSecondsLeftAsksThenWaitsFiveSeconds()
    {
        // (b) Coverage 110 − 100 = 10 s ≤ LeadS: due. After Requested(50) the next one waits SpacingS = 5 s: at 54.9 not
        // yet, at 55.0 again (the coverage is still 10 s — the answer did not come).
        var r = new TravelWindowRefresh();
        Assert.True(r.Due(100, 50, new[] { 110.0 }, false));
        r.Requested(50);
        Assert.False(r.Due(104.9, 54.9, new[] { 114.9 }, false));
        Assert.True(r.Due(105, 55, new[] { 115.0 }, false));
    }

    [Fact]
    public void NoWindowOrderNoRequest()
    {
        // (c) Nothing drawn under a window: nothing to refresh.
        Assert.False(new TravelWindowRefresh().Due(100, 0, new double[0], false));
    }

    [Fact]
    public void AFrozenWorldNeverAsks()
    {
        // (d) Coverage 109 − 100 = 9 s would be due, but in a frozen world nothing can change (review I3).
        Assert.False(new TravelWindowRefresh().Due(100, 0, new[] { 109.0 }, frozen: true));
    }

    [Fact]
    public void AWindowCutAtTheRouteEndDoesNotCount()
    {
        // (e) Marked when eta − motion_now < WINDOW_AHEAD_S − 1 = 29 s: the server's window at 1297 on a 300 s route from
        // 1000 ends at 1000 + min(297 + 30, 300) = 1300 (3 s < 29: cut); at 1100 it ends at 1130 (30 s, uncut); a read
        // 1.5 s short of the full 30 (28.5 s) is cut as well.
        Assert.True(TravelWindowRefresh.ReachesRouteEnd(1300, 1297));
        Assert.False(TravelWindowRefresh.ReachesRouteEnd(1130, 1100));
        Assert.True(TravelWindowRefresh.ReachesRouteEnd(1128.5, 1100));
        Assert.Equal(30, TravelWindowRefresh.WindowAheadS);
        // A window order with coverage 1300 − 1297 = 3 s marked as reaching the route end is left out of the coverage, so
        // nothing is due; the same window unmarked would be.
        var marked = TravelWindowRefresh.Counted(new[] { (CoveredUntilS: 1300.0, ReachesRouteEnd: true) }).ToList();
        Assert.Empty(marked);
        Assert.False(new TravelWindowRefresh().Due(1297, 0, marked, false));
        var unmarked = TravelWindowRefresh.Counted(new[] { (CoveredUntilS: 1300.0, ReachesRouteEnd: false) }).ToList();
        Assert.Equal(new[] { 1300.0 }, unmarked);
        Assert.True(new TravelWindowRefresh().Due(1297, 0, unmarked, false));
    }
}
