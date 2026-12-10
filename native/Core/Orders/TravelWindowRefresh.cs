using System.Collections.Generic;

namespace AnimaNative.Orders;

/// <summary>
/// Plan E7 decision 4: a foreign journey is drawn from route windows (§ A11b "Travel order"), each reaching
/// <see cref="WindowAheadS"/> past its read. The worldmap poll renews them; when it pauses, the client asks
/// <c>GET /play/orders?since=&lt;seq&gt;&amp;windows=1</c> once a drawn window order's known stretch is down to
/// <see cref="LeadS"/>, at most every <see cref="SpacingS"/> — instead of the server widening every window. With the poll
/// running (6 s while the push stream is connected) the lowest coverage before the next poll is 30 − 6 = 24 s &gt; 10 s, so
/// no request is made. In a frozen world nothing can change: never due. A window cut at the route end
/// (<see cref="ReachesRouteEnd"/>) never counts, or the last 30 s of every foreign journey would ask every 5 s.
/// </summary>
public sealed class TravelWindowRefresh
{
    /// <summary>Ask once a drawn window covers no more than this many seconds ahead of the motion clock.</summary>
    public const double LeadS = 10;

    /// <summary>At most one request per this many client seconds.</summary>
    public const double SpacingS = 5;

    /// <summary>How far a window reaches past its read, seconds (= the server's <c>motion_orders.WINDOW_AHEAD_S</c>).</summary>
    public const double WindowAheadS = 30;

    private double _lastRequested = double.NegativeInfinity;

    /// <summary>
    /// A request is due: the world is not frozen, the last one lies <see cref="SpacingS"/> or more back, and some counted
    /// window covers <see cref="LeadS"/> or less ahead of <paramref name="motionNow"/> (an exhausted one included).
    /// </summary>
    public bool Due(double motionNow, double clientNow, IEnumerable<double> windowCoveredUntil, bool frozen)
    {
        if (frozen || clientNow - _lastRequested < SpacingS - 1e-9) return false;
        foreach (double covered in windowCoveredUntil)
            if (covered - motionNow <= LeadS + 1e-9)
                return true;
        return false;
    }

    /// <summary>A request went out at <paramref name="clientNow"/>: the next one waits <see cref="SpacingS"/>.</summary>
    public void Requested(double clientNow) => _lastRequested = clientNow;

    /// <summary>
    /// A window order read at <paramref name="motionNow"/> (the <c>motion_now</c> of the answer that brought it) is cut at
    /// the route end: its <c>eta_motion_s</c> (the window's end) lies less than <see cref="WindowAheadS"/> − 1 s = 29 s
    /// ahead — an uncut window has exactly 30 s.
    /// </summary>
    public static bool ReachesRouteEnd(double etaMotionS, double motionNow) => etaMotionS - motionNow < WindowAheadS - 1;

    /// <summary>The coverage of every window order not marked as reaching the route end — what <see cref="Due"/> reads.</summary>
    public static IEnumerable<double> Counted(IEnumerable<(double CoveredUntilS, bool ReachesRouteEnd)> windows)
    {
        foreach (var (covered, atEnd) in windows)
            if (!atEnd) yield return covered;
    }
}
