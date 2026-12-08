using System;
using AnimaNative.Scatter;

namespace AnimaNative.Embody;

/// <summary>
/// Plan E4 decision 5b: the embodied avatar adopts a point the SERVER set — a world-map row whose <c>pos_origin</c> is null
/// (every server writer clears the origin: admin moves, spawn, arrival rooms, follower setters) — once, as a hard snap.
/// A row with an origin of THIS session is the server's copy of one of the client's own reports and changes nothing; an
/// origin of another session (the same user took the avatar over in a second client, closing review E4, Important 2) is
/// adopted like a server point, so the retired client shows where the avatar really is. While
/// <c>hold</c> (the avatar holds a furniture order, the grace after its end, or a poll older than the last accepted own
/// report) the row's point is only carried as the last adopted one, never snapped, so the same point cannot snap later.
/// </summary>
public static class ServerPoint
{
    /// <summary>Within this distance a row point is the server point adopted last (no new point).</summary>
    public const double SameM = .01;
    /// <summary>Within this distance of the shown figure a new server point needs no snap.</summary>
    public const double ShownM = .05;

    /// <summary>True when <paramref name="rowPos"/> is a server point other than <paramref name="lastAdopted"/>.</summary>
    public static bool IsNew(P2 rowPos, P2? lastAdopted)
        => lastAdopted is not { } last || Math.Sqrt((rowPos.X-last.X)*(rowPos.X-last.X)+(rowPos.Z-last.Z)*(rowPos.Z-last.Z)) > SameM;

    /// <summary>True when <paramref name="origin"/> is one of this session's own reports.</summary>
    public static bool IsOwn(PositionOrigin? origin, string session) => origin is not null && origin.Session == session;

    /// <summary>
    /// <paramref name="origin"/> of this <paramref name="session"/> → (false, <paramref name="lastAdopted"/>); otherwise the row's point becomes the last
    /// adopted one and Snap = !hold ∧ new (&gt; <see cref="SameM"/> from the last adopted, or none) ∧ more than
    /// <see cref="ShownM"/> from <paramref name="shown"/>.
    /// </summary>
    public static (bool Snap, P2? LastAdopted) Adopt(PositionOrigin? origin, string session, P2 rowPos, P2? lastAdopted, P2 shown, bool hold)
    {
        if (IsOwn(origin, session)) return (false, lastAdopted);
        bool far = Math.Sqrt((rowPos.X-shown.X)*(rowPos.X-shown.X)+(rowPos.Z-shown.Z)*(rowPos.Z-shown.Z)) > ShownM;
        return (!hold && IsNew(rowPos, lastAdopted) && far, rowPos);
    }
}
