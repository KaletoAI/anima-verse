using AnimaNative.Embody;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Plan E4 decision 5b: a row point the server set (no origin) is adopted once — a hard snap when it differs from the last
/// adopted server point by more than 0.01 m and from the shown figure by more than 0.05 m, never while held; the row's
/// point always becomes the last adopted one (also while held). A row with this session's origin is the server's echo of
/// a report and changes nothing; an origin of another session counts as a server point.
///
/// Hand derivation (Adopt(origin, session, row, last, shown, hold) → (Snap, LastAdopted)):
/// - S1: origin null, row (5,5), last none, shown (5,5.02): last none → new; |row − shown| = 0.02 ≤ 0.05 → (false, (5,5)).
/// - S2: the figure walked to (8,5), row still (5,5), last (5,5): |row − last| = 0 ≤ 0.01 → (false, (5,5)) — no pull back.
/// - S3: row (20,5), last (5,5), shown (8,5): |row − last| = 15 &gt; 0.01, |row − shown| = 12 &gt; 0.05 → (true, (20,5)).
/// - S4: origin (session, 7), row (8,5), last (20,5), shown (10,5): an echo → (false, (20,5)), last unchanged.
/// - S5: after S3 the figure walked to (22,5), row (20,5), last (20,5): |row − last| = 0 → (false, (20,5)).
/// - S6: hold, origin null, row (9,5), last (5,5), shown (10,5): held → no snap, carried → (false, (9,5)).
/// - S7: after S6 without hold, row (9,5), last (9,5), shown (10,5): |row − last| = 0 ≤ 0.01 → (false, (9,5)).
/// - S8: an old poll as hold, row (14,5), last (9,5), shown (10,5) → (false, (14,5)); the same row without hold, last
///   (14,5): |row − last| = 0 → (false, (14,5)), no late snap.
/// - S9 (closing review E4, Important 2): origin ("other-session", 3) — a report of ANOTHER session of the same user
///   (it took the avatar over, this client's reports are stale now): row (20,5), last (5,5), shown (8,5) → treated like a
///   server point: |row − last| = 15 &gt; 0.01, |row − shown| = 12 &gt; 0.05 → (true, (20,5)). The same foreign row again,
///   last (20,5): |row − last| = 0 → (false, (20,5)) — adopted once.
/// - Thresholds: last (0,0), row (0.02,0): |row − last| = 0.02 &gt; 0.01; shown (0.1,0): |row − shown| = 0.08 &gt; 0.05 → snap;
///   shown (0.06,0): 0.04 ≤ 0.05 → no snap. Last (0,0), row (0.005,0), shown (1,0): 0.005 ≤ 0.01 → no snap.
/// </summary>
public class ServerPointTests
{
    private const string Session = "session";
    private static readonly PositionOrigin Own = new(Session, 7);
    private static readonly PositionOrigin Foreign = new("other-session", 3);

    [Fact]
    public void S1FirstRowNearTheFigureIsOnlyRemembered()
        => Assert.Equal((false, (P2?)new P2(5, 5)), ServerPoint.Adopt(null, Session, new(5, 5), null, new(5, 5.02), false));

    [Fact]
    public void S2TheSameServerPointDoesNotPullTheWalkerBack()
        => Assert.Equal((false, (P2?)new P2(5, 5)), ServerPoint.Adopt(null, Session, new(5, 5), new P2(5, 5), new(8, 5), false));

    [Fact]
    public void S3ANewServerPointSnapsOnce()
        => Assert.Equal((true, (P2?)new P2(20, 5)), ServerPoint.Adopt(null, Session, new(20, 5), new P2(5, 5), new(8, 5), false));

    [Fact]
    public void S4AnEchoChangesNothing()
        => Assert.Equal((false, (P2?)new P2(20, 5)), ServerPoint.Adopt(Own, Session, new(8, 5), new P2(20, 5), new(10, 5), false));

    [Fact]
    public void S5AfterTheSnapTheFigureWalksOn()
    {
        var (snap, last) = ServerPoint.Adopt(null, Session, new(20, 5), new P2(5, 5), new(8, 5), false);
        Assert.True(snap);
        Assert.Equal((false, (P2?)new P2(20, 5)), ServerPoint.Adopt(null, Session, new(20, 5), last, new(22, 5), false));
    }

    [Fact]
    public void S6AndS7AHeldRowIsCarriedNotSnapped()
    {
        var held = ServerPoint.Adopt(null, Session, new(9, 5), new P2(5, 5), new(10, 5), true);
        Assert.Equal((false, (P2?)new P2(9, 5)), held);
        Assert.Equal((false, (P2?)new P2(9, 5)), ServerPoint.Adopt(null, Session, new(9, 5), held.LastAdopted, new(10, 5), false));
    }

    [Fact]
    public void S8AnOldPollIsCarriedAndNeverSnappedLater()
    {
        var old = ServerPoint.Adopt(null, Session, new(14, 5), new P2(9, 5), new(10, 5), true);
        Assert.Equal((false, (P2?)new P2(14, 5)), old);
        Assert.Equal((false, (P2?)new P2(14, 5)), ServerPoint.Adopt(null, Session, new(14, 5), old.LastAdopted, new(10, 5), false));
    }

    [Fact]
    public void S9AForeignSessionsPointIsAdoptedOnce()
    {
        var first = ServerPoint.Adopt(Foreign, Session, new(20, 5), new P2(5, 5), new(8, 5), false);
        Assert.Equal((true, (P2?)new P2(20, 5)), first);
        Assert.Equal((false, (P2?)new P2(20, 5)), ServerPoint.Adopt(Foreign, Session, new(20, 5), first.LastAdopted, new(8, 5), false));
        Assert.True(ServerPoint.IsOwn(Own, Session));
        Assert.False(ServerPoint.IsOwn(Foreign, Session));
        Assert.False(ServerPoint.IsOwn(null, Session));
    }

    [Fact]
    public void Thresholds()
    {
        Assert.True(ServerPoint.Adopt(null, Session, new(.02, 0), new P2(0, 0), new(.1, 0), false).Snap);
        Assert.False(ServerPoint.Adopt(null, Session, new(.02, 0), new P2(0, 0), new(.06, 0), false).Snap);
        Assert.False(ServerPoint.Adopt(null, Session, new(.005, 0), new P2(0, 0), new(1, 0), false).Snap);
    }
}
