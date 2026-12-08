using System;
using System.Collections.Generic;

namespace AnimaNative.Orders;

/// <summary>
/// The joint start of a pair order (plan E5 decision 4, spec 5i, heal rule 4): the shared clip starts when every
/// participant this client plays stands at its access, at the latest <see cref="GraceS"/> after the local eta. An order
/// with a held actor never asks (its start is the accept of the active revision).
/// </summary>
public static class PairStart
{
    /// <summary>The deadline after the local eta (= <see cref="OrderPlayer.HealGraceS"/>).</summary>
    public const double GraceS = 5.0;

    private const double Eps = 1e-9;

    /// <summary>
    /// The client time of the joint start, or null while it is still out: every arrival known ⇒ the latest of them (no
    /// participant ⇒ <paramref name="clientNow"/>); otherwise <c>etaLocal + GraceS</c> once that has come, else null.
    /// </summary>
    public static double? StartAt(IReadOnlyList<double?> arrivedLocal, double etaLocal, double clientNow)
    {
        double latest = double.NegativeInfinity;
        bool all = true;
        foreach (var a in arrivedLocal)
        {
            if (a is { } t)
                latest = Math.Max(latest, t);
            else
                all = false;
        }
        if (all)
            return arrivedLocal.Count == 0 ? clientNow : latest;
        double deadline = etaLocal + GraceS;
        return clientNow >= deadline - Eps ? deadline : null;
    }
}
