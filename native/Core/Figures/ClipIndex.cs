using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using Json = AnimaNative.World.Json;

namespace AnimaNative.Figures;

/// <summary>
/// One listing entry as the browser's figure library sees it (<c>ClipSource</c> of the browser scene's clipCommit.ts):
/// the kind (a pair half as <c>&lt;kind&gt;__&lt;role&gt;</c>), its set (<c>""</c> = neutral), the opaque URL, the
/// loop flag (null = not given = loop) and whether it carries root motion (<c>root_motion.mode</c> other than
/// <c>strip</c>).
/// </summary>
public sealed record ClipSourceEntry(string Kind, string Set, string Url, bool? Loop = null, bool RootMotion = false)
{
    /// <summary>Per-surface reference-height corrections of THIS file, never baked into its tracks.</summary>
    public ClipHeightOffsets HeightOffsets { get; init; }
    /// <summary>Keep clips retain their authored hips turn in the access frame.</summary>
    public bool KeepFacing { get; init; }
    /// <summary>A pair/group half's contact pivot (<c>pair_pivot_cm</c>, <see cref="PairScale.PivotOf"/>); the origin when absent.</summary>
    public PairXZ PairPivot { get; init; }
    /// <summary>
    /// The renderer-only turn of THIS file's own role (<c>orientation.role_turn_deg[role]</c>, <see cref="RoleTurnDeg.Parse"/>):
    /// a file is one role, so only that role's entry of the clip-wide map is kept. Zero for a solo clip, an absent role or a
    /// malformed map.
    /// </summary>
    public RoleTurnDeg RoleTurn { get; init; }
    /// <summary>A pair/group half's contact data (<see cref="ClipContact"/>); null for a solo clip.</summary>
    public ClipContact? Contact { get; init; }
    /// <summary><c>clipLoops</c>: a missing flag loops (§ A8).</summary>
    public bool Loops => Loop ?? true;
}

/// <summary>One contact relation of a pair/group clip (contactTarget.ts <c>ContactRelation</c>, Ruling A139): the
/// attached part of the figure on place <paramref name="Part"/> meets <paramref name="Target"/> (one of
/// <see cref="ContactTarget.Targets"/>) of the figure on place <paramref name="At"/>.</summary>
public readonly record struct ContactRelation(string Part, string At, string Target);

/// <summary>
/// What a pair/group half's listing row says about its contact — the server has already resolved the clip's own
/// value over the package default over the shipped default (animation_clips.py <c>clip_contact_target</c> /
/// <c>clip_bend_limits</c> / <c>clip_root_angle</c>): the contact relations (<c>contact_target.relations</c>; none =
/// the auto-detection of pairFit.ts <c>findContact</c>), the bend limits per state (<c>bend_limits.limits</c>,
/// <see cref="ChainBend.LimitsOf"/>) and the root angle (<c>root_angle</c>, <see cref="ChainBend.RootAngleOf"/>).
/// </summary>
public sealed record ClipContact(IReadOnlyList<ContactRelation> Relations, BendLimits Limits, RootAngle Root)
{
    /// <summary>The contact data of one listing row; a missing or malformed block reads as its default (no relations,
    /// <see cref="ChainBend.DefaultLimits"/>, 0/0). A relation with an unknown target or without both places is dropped.</summary>
    public static ClipContact Parse(JsonElement row)
    {
        var relations = new List<ContactRelation>();
        if (row.ValueKind == JsonValueKind.Object && row.TryGetProperty("contact_target", out var ct) && ct.ValueKind == JsonValueKind.Object
            && ct.TryGetProperty("relations", out var rels) && rels.ValueKind == JsonValueKind.Array)
            foreach (var r in rels.EnumerateArray())
            {
                if (r.ValueKind != JsonValueKind.Object) continue;
                string part = Json.Str(r, "part"), at = Json.Str(r, "at"), target = Json.Str(r, "target");
                if (part.Length > 0 && at.Length > 0 && ContactTarget.IsContactTarget(target)) relations.Add(new ContactRelation(part, at, target));
            }
        JsonElement Block(string key, string? inner = null)
            => row.ValueKind == JsonValueKind.Object && row.TryGetProperty(key, out var b) && b.ValueKind == JsonValueKind.Object
                ? inner is null ? b : b.TryGetProperty(inner, out var i) ? i : default
                : default;
        return new ClipContact(relations, ChainBend.LimitsOf(Block("bend_limits", "limits")), ChainBend.RootAngleOf(Block("root_angle")));
    }

    /// <summary>Value equality over the relations (a listing row parsed twice is the same entry).</summary>
    public bool Equals(ClipContact? other)
        => other is not null && Limits == other.Limits && Root == other.Root && Relations.SequenceEqual(other.Relations);

    public override int GetHashCode()
    {
        var h = new HashCode();
        h.Add(Limits); h.Add(Root);
        foreach (var r in Relations) h.Add(r);
        return h.ToHashCode();
    }

    /// <summary>PlacePreview.tsx (Ruling A158): the root angle turns the attached part on every part place — a place
    /// some relation with a target names as <c>part</c>; without such a relation on every place.</summary>
    public RootAngle? RootFor(string role)
    {
        bool any = false;
        foreach (var r in Relations)
        {
            if (r.Target == "none") continue;
            any = true;
            if (r.Part == role) return Root;
        }
        return any ? null : Root;
    }
}

/// <summary>Absolute per-surface centimetre corrections for a 1.70 m figure; absent fields mean zero.</summary>
public readonly record struct ClipHeightOffsets(double Ground = 0, double Seat = 0, double Lie = 0)
{
    /// <summary>Independent horizontal calibration carried by the existing per-source resolver.</summary>
    public ClipShift Shift { get; init; }
    public static string Surface(string? group) => group is "seat" or "lie" ? group : "ground";

    public double Metres(string? group, double figureHeight)
        => (Surface(group) switch { "seat" => Seat, "lie" => Lie, _ => Ground }) / 100 * figureHeight / 1.7;

    public static ClipHeightOffsets Parse(JsonElement value)
    {
        if (value.ValueKind != JsonValueKind.Object) return default;
        double Cm(string key) => value.TryGetProperty(key, out var n) && n.ValueKind == JsonValueKind.Number
                                 && n.TryGetDouble(out var v) && double.IsFinite(v) ? v : 0;
        return new(Cm("ground"), Cm("seat"), Cm("lie"));
    }
}

/// <summary>
/// The committed library: kind → (set → clip) in listing order of the kinds, plus the pair-half roots keyed EXACTLY like
/// it — kind, then set (the browser 3D scene's clipCommit.ts <c>pairRootsOf</c>): the root always belongs to the very file a figure
/// plays for its set.
/// </summary>
public sealed class ClipIndex<C>
{
    /// <summary>Kinds in the order their first clip was committed (the JS Map's insertion order).</summary>
    public List<string> Kinds { get; } = new();
    public Dictionary<string, Dictionary<string, C>> BySet { get; } = new(StringComparer.Ordinal);
    public Dictionary<string, Dictionary<string, object?>> PairRoots { get; } = new(StringComparer.Ordinal);
    public bool HasKind(string kind) => BySet.ContainsKey(kind);

    /// <summary>
    /// <c>pairRootFor(roots, kind, chain)</c>: the root of half <paramref name="kind"/> along the set chain
    /// <c>[...sets, '']</c> (the order <see cref="ClipLibraryRules.ClipsFor"/> picks the file by); null when no set of the
    /// chain has that half.
    /// </summary>
    public object? PairRootFor(string kind, IReadOnlyList<string>? sets)
    {
        if (!PairRoots.TryGetValue(kind, out var bySet)) return null;
        foreach (var set in (sets ?? Array.Empty<string>()).Append(""))
            if (bySet.TryGetValue(set, out var r)) return r;
        return null;
    }
}

/// <summary>The per-clip operations of <c>commitInListOrder</c> (<c>CommitOps</c>).</summary>
public interface IClipCommitOps<C>
{
    void SetFlags(C clip, ClipSourceEntry source);
    bool IsPair(string kind);
    object? PairRoot(C clip);
    C Rename(C clip, string kind);
}

/// <summary>
/// The library bookkeeping of the browser 3D scene's figure library as pure functions: <c>commitInListOrder</c>
/// (the browser scene's clipCommit.ts; vectors shared/test-vectors/clip_commit.json, derivations
/// native/tests/Derivations/clip_order.md), the per-character set chain (<c>clipsFor</c>, figures.ts) and
/// the pair-half name test (<c>isPairClipName</c>).
/// </summary>
public static class ClipLibraryRules
{
    private static readonly Regex PairName = new("__[a-e](~[a-z0-9][a-z0-9-]*)?$", RegexOptions.CultureInvariant);

    /// <summary><c>isPairClipName</c>: a role half <c>&lt;kind&gt;__a</c> … <c>__e</c> (pair or group clip), optionally an alt half <c>~&lt;alt&gt;</c> (G6).</summary>
    public static bool IsPairName(string kind) => PairName.IsMatch(kind);

    /// <summary>The listing and playback name of a solo, role half or alternative role half (G6).</summary>
    public static string IndexName(string kind, string? role = null, string? alt = null)
        => string.IsNullOrEmpty(role) ? kind : $"{kind}__{role}" + (string.IsNullOrEmpty(alt) ? "" : $"~{alt}");

    /// <summary>Prefer the requested half; a missing alt uses its own role's base, never another role.</summary>
    public static string? SelectClip(string clip, string baseClip, Func<string, bool> usable)
        => usable(clip) ? clip : clip != baseClip && usable(baseClip) ? baseClip : null;

    /// <summary>Append alt_clips after clips, retaining source flags and the listing's set precedence.</summary>
    public static List<ClipSourceEntry> ParseEntries(JsonElement root)
    {
        var entries = new List<ClipSourceEntry>();
        foreach (var c in Json.Arr(root, "clips").Concat(Json.Arr(root, "alt_clips")))
        {
            if (c.ValueKind != JsonValueKind.Object) continue;
            var url = Json.Str(c, "url");
            if (url.Length == 0) continue;
            var kind = Json.Str(c, "kind");
            var role = Json.Str(c, "role");
            bool? loop = c.TryGetProperty("loop", out var l) && l.ValueKind is JsonValueKind.True or JsonValueKind.False
                ? l.ValueKind == JsonValueKind.True : null;
            // `!!c.root_motion && c.root_motion.mode !== 'strip'`
            bool rootMotion = c.TryGetProperty("root_motion", out var rm) && rm.ValueKind == JsonValueKind.Object
                              && !(rm.TryGetProperty("mode", out var mode) && mode.ValueKind == JsonValueKind.String && mode.GetString() == "strip");
            entries.Add(new ClipSourceEntry(IndexName(kind, role, Json.Str(c, "alt")), Json.Str(c, "set"), url, loop, rootMotion)
            {
                PairPivot = c.TryGetProperty("pair_pivot_cm", out var pivot) ? PairScale.PivotOf(pivot) : PairScale.Origin,
                KeepFacing = rootMotion && rm.TryGetProperty("mode", out var facingMode) && facingMode.ValueKind == JsonValueKind.String && facingMode.GetString() == "keep",
                Contact = role.Length > 0 ? ClipContact.Parse(c) : null,
                RoleTurn = c.TryGetProperty("orientation", out var turnBook) && turnBook.ValueKind == JsonValueKind.Object
                           && turnBook.TryGetProperty("role_turn_deg", out var turns) ? RoleTurnDeg.Parse(turns, role) : RoleTurnDeg.None,
                HeightOffsets = (c.TryGetProperty("height_offsets_cm", out var offsets) ? ClipHeightOffsets.Parse(offsets) : default) with
                {
                    Shift = c.TryGetProperty("orientation", out var orientation) && orientation.ValueKind == JsonValueKind.Object
                        && orientation.TryGetProperty("shift_cm", out var horizontal) ? ClipShift.Parse(horizontal) : default,
                },
            });
        }
        return entries;
    }

    /// <summary>
    /// <c>commitInListOrder(sources, results, ops)</c>: downloads may finish in any order, the LISTING owns
    /// precedence — the first clip per (kind, set) wins; a missing result (null or past the end) leaves a gap.
    /// The pair-half roots are then taken from the committed index (<c>pairRootsOf</c>): per pair kind and set, the root
    /// of the clip that won that slot.
    /// </summary>
    public static ClipIndex<C> CommitInListOrder<C>(IReadOnlyList<ClipSourceEntry> sources, IReadOnlyList<C?> results,
                                                    IClipCommitOps<C> ops) where C : class
    {
        var index = new ClipIndex<C>();
        for (int i = 0; i < sources.Count; i++)
        {
            var s = sources[i];
            if (i >= results.Count || results[i] is not { } r) continue;
            var clip = ops.Rename(r, s.Kind);
            ops.SetFlags(clip, s);
            if (!index.BySet.TryGetValue(s.Kind, out var bySet))
            {
                index.BySet[s.Kind] = bySet = new Dictionary<string, C>(StringComparer.Ordinal);
                index.Kinds.Add(s.Kind);
            }
            bySet.TryAdd(s.Set, clip);
        }
        foreach (var kind in index.Kinds)
        {
            if (!ops.IsPair(kind)) continue;
            var roots = new Dictionary<string, object?>(StringComparer.Ordinal);
            foreach (var (set, clip) in index.BySet[kind]) roots[set] = ops.PairRoot(clip);
            index.PairRoots[kind] = roots;
        }
        return index;
    }

    /// <summary>
    /// <c>clipsFor(name)</c>: per kind of the index (its order), the first clip along the character's set chain
    /// <c>[...sets, '']</c>; kinds without one in the chain are skipped. Returns (kind, set, clip).
    /// </summary>
    public static List<(string Kind, string Set, C Clip)> ClipsFor<C>(ClipIndex<C> index, IReadOnlyList<string>? sets)
    {
        var chain = (sets ?? Array.Empty<string>()).Append("").ToList();
        var output = new List<(string, string, C)>();
        foreach (var kind in index.Kinds)
        {
            var bySet = index.BySet[kind];
            foreach (var set in chain)
                if (bySet.TryGetValue(set, out var clip)) { output.Add((kind, set, clip)); break; }
        }
        return output;
    }

    /// <summary><c>CLIP_SYNONYMS</c> (figures.ts): the alias layer a canonical kind no clip carries literally is bound through.</summary>
    public static readonly IReadOnlyList<(string Kind, string[] Needles)> ClipSynonyms = new[]
    {
        ("idle", new[] { "idle", "stand", "breath" }),
        ("walk", new[] { "walk" }),
        ("run", new[] { "run" }),
        ("sit", new[] { "sit" }),
        ("lie", new[] { "lie", "lay", "sleep" }),
        ("dance", new[] { "dance", "samba" }),
        ("wave", new[] { "wave", "greet" }),
    };

    /// <summary>
    /// The action table of a figure (<c>Figure</c> constructor): one action per clip name lower-cased (a later
    /// clip of the same lower-cased name replaces the earlier one's clip but keeps its position, like a JS Map
    /// <c>set</c>), then every <see cref="ClipSynonyms"/> kind not bound literally, through
    /// <see cref="FigureClips.ResolveClipName"/>. Returns (action kind, clip name it plays) in action order.
    /// </summary>
    public static List<(string Kind, string Clip)> BindActions(IReadOnlyList<string> clipNames)
    {
        var order = new List<string>();
        var byName = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var name in clipNames)
        {
            var key = name.ToLowerInvariant();
            if (key.Length == 0) continue;
            if (!byName.ContainsKey(key)) order.Add(key);
            byName[key] = name;
        }
        var actions = order.Select(k => (k, byName[k])).ToList();
        var have = new HashSet<string>(order, StringComparer.Ordinal);
        foreach (var (kind, needles) in ClipSynonyms)
        {
            if (have.Contains(kind)) continue;
            var hit = FigureClips.ResolveClipName(order, needles);
            if (hit.Length > 0 && byName.TryGetValue(hit, out var clip)) { actions.Add((kind, clip)); have.Add(kind); }
        }
        return actions;
    }

    /// <summary>
    /// The stand-in pace of <c>Figure.play</c>: no clip of the idle family for a wanted idle → 0.1 (reads as
    /// breathing); no clip of the run family for a wanted run → 1.5 (the walk take, sped up); else 1.
    /// Judged by family of the wanted kind and of the kind actually chosen (<c>""</c> = none).
    /// </summary>
    public static double StandInPace(string wantKind, string chosenKind)
    {
        bool gotFamily = chosenKind.Length > 0 && FigureClips.AnimFamily(chosenKind) == FigureClips.AnimFamily(wantKind);
        var family = FigureClips.AnimFamily(wantKind);
        return family == "idle" && !gotFamily ? 0.1 : family == "run" && !gotFamily ? 1.5 : 1;
    }

    /// <summary>Crossfade of a clip switch (<c>fadeIn(0.25)</c>/<c>fadeOut(0.25)</c> in <c>Figure.play</c>).</summary>
    public const double CrossfadeS = 0.25;
}

/// <summary>A figure's resolution tier: the full mesh or the distance edition (<c>low_url</c>).</summary>
public enum FigureTier { Full, Low }

/// <summary>
/// The distance tiers of figures (view state, the browser 3D scene's main.ts <c>FIGURE_TIER_NEAR/FAR</c> + npcs.ts
/// <c>tickFigureTiers</c>): evaluated every <see cref="TickS"/>; nearer than <see cref="NearM"/> → full, farther
/// than <see cref="FarM"/> → low, in between the last wish stays (hysteresis); the player-driven figure is
/// always full.
/// </summary>
public static class FigureTiers
{
    public const double NearM = 25, FarM = 35, TickS = 1.0;

    public static FigureTier Next(FigureTier current, double distanceM, bool playerDriven = false)
        => playerDriven ? FigureTier.Full
           : distanceM < NearM ? FigureTier.Full
           : distanceM > FarM ? FigureTier.Low : current;
}
