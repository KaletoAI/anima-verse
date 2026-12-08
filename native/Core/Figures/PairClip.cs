using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using AnimaNative.Orders;

namespace AnimaNative.Figures;

/// <summary>One horizontal track of a raw pair clip half (three's <c>KeyframeTrack</c>: name, times, flat values).</summary>
public sealed record PairTrack(string Name, float[] Times, float[] Values);

/// <summary>
/// PAIR CLIPS (§ A8a) — the root path of a half (figures.ts <c>extractRootPath</c>, <c>isPairClipName</c>; the interpolation is
/// <see cref="BridgeTravel.RootPathAt"/>), the anchor transform and the height rule of npcs.ts <c>tickInteraction</c>.
/// The clip timing is the order's (<see cref="SceneClock"/>, vectors pair_clip_phase.json, hand derivations
/// native/tests/Derivations/pair_realtime.md). Vectors pair_clip_geometry.json (smoke_clip_pair.mjs) and pair_height.json (smoke_pair_storey.mjs).
/// </summary>
public static class PairClip
{
    /// <summary>figures.ts <c>PAIR_RESYNC_S</c>: the figure re-seeks its action only when its own time drifted more than this.</summary>
    public const double ResyncS = 0.2;
    /// <summary>The browser's clip files are Mixamo centimetres (three's FBXLoader keeps the file unit): /100 = metres.</summary>
    public const double BrowserUnitsPerMetre = 100;

    /// <summary><c>clipTempo</c>: a finite tempo clamped to [0.2, 1]; 1 for anything else (a row without one).</summary>
    public static double ClipTempo(double? tempo)
        => tempo is { } t && double.IsFinite(t) ? Math.Min(1, Math.Max(0.2, t)) : 1;

    /// <summary><c>isPairClipName</c>: a <c>&lt;kind&gt;__a</c> … <c>__e</c> role half (pair or group).</summary>
    public static bool IsPairClipName(string name) => ClipLibraryRules.IsPairName(name);

    private static readonly Regex MixamoPrefix = new("^mixamorig:?", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    private static readonly Regex HipsDot = new("hips\\.", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>
    /// <c>extractRootPath(clip)</c>: the FIRST <c>.position</c> track whose name (a leading <c>mixamorig:</c> stripped)
    /// matches <c>/hips\./i</c>; per key its x and z divided by <paramref name="unitsPerMetre"/> (Float32, like the
    /// browser's arrays) — metres in the clip's own frame, Y ignored. No such track = the zero path at t 0.
    /// The browser divides by 100 (FBXLoader keeps Mixamo centimetres); Godot's FBX import already yields metres.
    /// </summary>
    public static RootPath ExtractRootPath(IEnumerable<PairTrack> tracks, double unitsPerMetre = BrowserUnitsPerMetre)
    {
        foreach (var t in tracks)
        {
            if (!t.Name.EndsWith(".position", StringComparison.Ordinal) || !HipsDot.IsMatch(MixamoPrefix.Replace(t.Name, ""))) continue;
            int n = t.Times.Length;
            var xz = new float[n * 2];
            for (int i = 0; i < n; i++)
            {
                xz[i * 2] = (float)(t.Values[i * 3] / unitsPerMetre);
                xz[i * 2 + 1] = (float)(t.Values[i * 3 + 2] / unitsPerMetre);
            }
            return new RootPath((float[])t.Times.Clone(), xz);
        }
        return new RootPath(new float[] { 0 }, new float[] { 0, 0 });
    }

    /// <summary>
    /// The anchor transform of § A8a (npcs.ts <c>tickInteraction</c> ↔ <c>interaction_engine._rotate</c>):
    /// <c>x = ax + rx·cos(yaw) + rz·sin(yaw)</c>, <c>z = az − rx·sin(yaw) + rz·cos(yaw)</c>.
    /// </summary>
    public static (double X, double Z) AnchorPoint(double ax, double az, double yaw, double rx, double rz)
    {
        double c = Math.Cos(yaw), s = Math.Sin(yaw);
        return (ax + rx * c + rz * s, az - rx * s + rz * c);
    }

    /// <summary>
    /// The height of a pair figure (npcs.ts <c>tickInteraction</c>): a pair seated on a PLACE stands at the place's first
    /// slot (<paramref name="seatY"/> non-null — even at 0); else the room's standing height
    /// (<paramref name="roomStand"/>, null = none); else the ground. The later rungs are asked only when needed.
    /// </summary>
    public static double StandY(double? seatY, Func<double?> roomStand, Func<double> ground)
        => seatY ?? roomStand() ?? ground();
}

/// <summary>
/// The interaction block of a worldmap row (§ A8a <c>MapInteraction</c>), as parsed (<see cref="CharacterRow"/>): the
/// play state only (plan E5 decision 12) — who plays which half where. Its clip clock is the order's
/// (<see cref="SceneClock"/>, <see cref="PairPlay.From"/>).
/// </summary>
/// <param name="ClipDurationS">the clip's own length (<c>clip_duration_s ?? 0</c>)</param>
/// <param name="Members">role ("a".."e", clip order) → name of every participant, this figure included (G2b)</param>
public sealed record PairInteraction(string Id, string Kind, string Role, IReadOnlyDictionary<string, string> Members, PairAnchor Anchor,
                                     double ClipDurationS, bool Loop)
{
    public string Alt { get; init; } = "";
    /// <summary><c>scene_id</c>: the scene this interaction plays in ("" = none of its own: a pair a furniture run owns).</summary>
    public string SceneId { get; init; } = "";
    /// <summary>The role's own half, used when this rig lacks the alternative.</summary>
    public string Base => ClipLibraryRules.IndexName(Kind, Role);
    /// <summary>The requested half, including the optional alternative suffix.</summary>
    public string Clip => ClipLibraryRules.IndexName(Kind, Role, Alt);
}

/// <summary>
/// The held clip's clock of a SOLO furniture scene (plan E5, a scene order without a pair block): a thin reader on the
/// order's one <see cref="SceneClock"/> — CLIP seconds since the clip began and the tempo; the figure wraps against the
/// clip it plays. The clock starts at the figure's local <c>loop_started</c> (or with the start value of an order
/// accepted active); nothing reconciles it with a poll.
/// </summary>
public sealed class HeldClock(SceneClock clock)
{
    public SceneClock Clock { get; } = clock;

    /// <summary>The clip seconds at client time <paramref name="clientNow"/>.</summary>
    public double ClipT(double clientNow) => Clock.ClipT(clientNow);

    /// <summary>Clip seconds per real second of the running section.</summary>
    public double Tempo => Clock.Tempo;
}

/// <summary>The pair's anchor: world x/z, the yaw of the clip frame (three's Y rotation) and the place it sits on (null = ground).</summary>
public readonly record struct PairAnchor(double X, double Z, double Yaw, string? PlaceId);

/// <summary>
/// A pair interaction as the renderer runs it (npcs.ts <c>PairPlay</c>): one figure's half of a pair ORDER (plan E5
/// decision 12, <see cref="From"/>) — the anchor, the half, and the order's one <see cref="SceneClock"/> shared by every
/// half of the order (lockstep). The phase is read from that clock (<see cref="Phase"/>); nothing advances it per frame
/// and no poll snaps it. A play without a clock (built by hand) stands at phase 0, unfrozen, at tempo 1.
/// </summary>
public sealed class PairPlay
{
    public (PairPose From, double At)? Blend { get; set; }
    public required string Id { get; init; }
    /// <summary><c>&lt;kind&gt;__&lt;role&gt;</c>, optionally followed by <c>~&lt;alt&gt;</c>.</summary>
    public required string Clip { get; init; }
    public string Base { get; init; } = "";
    /// <summary>The interaction's clip kind and this figure's place in it (the order's <c>pair.kind</c> / the actor's clip role).</summary>
    public string Kind { get; init; } = "";
    public string Role { get; init; } = "";
    /// <summary>role → member name (the order's actors, this figure included) — the pair height's cast.</summary>
    public IReadOnlyDictionary<string, string> Roles { get; set; } = new Dictionary<string, string>();
    /// <summary>The order's <c>scene.scene_id</c> ("" = none): what the channel readout reports are filed under.</summary>
    public string SceneId { get; set; } = "";

    public string? ResolveClip(Func<string, bool> usable)
        => ClipLibraryRules.SelectClip(Clip, Base.Length > 0 ? Base : Clip, usable);
    public PairAnchor Anchor { get; set; }
    public double ClipDuration { get; init; }
    public bool Loop { get; init; }

    /// <summary>The order's clip clock (shared by every half of the order); null = none (phase 0).</summary>
    public SceneClock? Clock { get; init; }

    /// <summary>The world is frozen (set by the coordinator from the world map's <c>game_rate</c>).</summary>
    public bool Frozen { get; set; }

    /// <summary>Clip seconds per real second, read from the clock (1 without one).</summary>
    public double Tempo => Clock?.Tempo ?? 1;

    /// <summary>
    /// The half <paramref name="a"/> plays of the pair order <paramref name="o"/> on <paramref name="clock"/>: id, kind,
    /// anchor, loop and length from <c>o.pair</c>, the clip role and alt half from the actor, the cast from every actor,
    /// the scene id from <c>o.scene</c>.
    /// </summary>
    public static PairPlay From(Order o, OrderActor a, SceneClock clock)
    {
        var pair = o.Pair ?? throw new ArgumentException($"order {o.Id} has no pair block");
        var roles = new Dictionary<string, string>();
        foreach (var actor in o.Actors)
            if (actor.ClipRole.Length > 0 && actor.Name.Length > 0)
                roles[actor.ClipRole] = actor.Name;
        return new PairPlay
        {
            Id = pair.Id, Kind = pair.Kind, Role = a.ClipRole,
            Clip = ClipLibraryRules.IndexName(pair.Kind, a.ClipRole, a.Alt), Base = ClipLibraryRules.IndexName(pair.Kind, a.ClipRole),
            Anchor = new PairAnchor(pair.AnchorX, pair.AnchorZ, pair.Yaw, pair.PlaceId),
            Loop = pair.Loop, ClipDuration = pair.ClipDurationS, Roles = roles, SceneId = o.Scene?.SceneId ?? "", Clock = clock,
        };
    }

    /// <summary>The phase the half is seeked to at client time <paramref name="clientNow"/> (<see cref="SceneClock.PhaseOf"/>).</summary>
    public double Phase(double clientNow)
        => Clock is null ? 0 : SceneClock.PhaseOf(Clock.ClipT(clientNow), Loop, ClipDuration);

    /// <summary>The clip seconds of the order's clock at <paramref name="clientNow"/> (0 without a clock).</summary>
    public double ClipTAt(double clientNow) => Clock?.ClipT(clientNow) ?? 0;

    /// <summary>
    /// The placement part of <c>tickInteraction</c>: the root at <c>anchor + R_y(yaw) · clipRoot</c>; the height of the
    /// place's first slot when the anchor names a place the lookup knows (<paramref name="seatY"/>: id, anchor x, z →
    /// slot 0's y or null), else the room's stand at the point, else the ground there.
    /// </summary>
    public V3 Place((double X, double Z) root, Func<string, double, double, double?> seatY,
                    Func<double, double, double?> roomStand, Func<double, double, double> ground)
    {
        var a = Anchor;
        var (x, z) = PairClip.AnchorPoint(a.X, a.Z, a.Yaw, root.X, root.Z);
        double? seat = !string.IsNullOrEmpty(a.PlaceId) ? seatY(a.PlaceId!, a.X, a.Z) : null;
        return new V3(x, PairClip.StandY(seat, () => roomStand(x, z), () => ground(x, z)), z);
    }
}

/// <summary>
/// The figure's BIND anchoring — packages/scene-render/src/figure.ts <c>anchorFigureBind</c> and the same centring in
/// the browser 3D scene's <c>Figure</c> constructor: the body measured in its bind pose, centred on its bounding box in XZ, its lowest
/// point on y = 0. Vectors shared/test-vectors/figure_normalisation.json (hand derivations:
/// native/tests/Derivations/figure_normalisation.md).
/// </summary>
public static class FigureBind
{
    /// <summary>The offset that centres a box (scaled by <paramref name="scale"/>) in XZ and puts its bottom on 0.</summary>
    public static V3 Offset(V3 min, V3 max, double scale)
    {
        double cx = (min.X + max.X) * 0.5, cz = (min.Z + max.Z) * 0.5;
        return new V3(-cx * scale, -min.Y * scale, -cz * scale);
    }

    /// <summary>
    /// <c>anchorFigureBind(THREE, pivot, figureHeight)</c>: the pivot's scale and position are reset (owned), the bind box
    /// measured, <c>k = height / (size.y || 1)</c>, position <see cref="Offset"/>(min, max, k). Returns k and the position.
    /// </summary>
    public static (double Scale, V3 Position) Anchor(V3 min, V3 max, double figureHeight)
    {
        double sy = max.Y - min.Y;
        double k = figureHeight / (sy == 0 || double.IsNaN(sy) ? 1 : sy);
        return (k, Offset(min, max, k));
    }
}
