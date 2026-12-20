using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using AnimaNative.Embody;
using AnimaNative.World;

namespace AnimaNative.Scatter;

/// <summary>One authored row of <c>terrain_areas.meta.scatter[]</c>, as the server enriches it (§ A9).</summary>
public sealed record ScatterEntry(
    double DensityPer100m2, string? Model, double? MinSpacingM, string? YawMode, double? YawDeg, string? Place,
    double? Variant, double? ReshuffleMin, double? PropHeightM, double? SwayFactor, double? GroundOffsetM,
    Dictionary<string, string> Variants, List<Dictionary<string, string>>? ModelVariants)
{
    /// <summary>Task 39 (E4-T4): rim selection/jitter and the along-row recipe, passed verbatim to the samplers.</summary>
    public double? OffsetM { get; init; }
    public double? SpacingJitterM { get; init; }
    public string? Sides { get; init; }
    public double? SpacingM { get; init; }
    public double? StartM { get; init; }
    public string? Side { get; init; }
    public bool Blocks { get; init; }
}

/// <summary>A type of the catalog; <c>Surface</c> = <c>surfaceOfType</c> (the library id it wears, trimmed + lower-cased, '' = none).</summary>
public sealed record TerrainTypeInfo(string Kind, string Color, double Undergrowth, double SwayM, string Surface = "")
{
    /// <summary><c>swayFor</c>'s clamp of a type's <c>sway_m</c> (the browser 3D scene's ground.ts <c>SWAY_MIN_M</c>/<c>SWAY_MAX_M</c>); the scatter shaders read the same bounds.</summary>
    public const double SwayMinM = 0.01, SwayMaxM = 0.5;

    /// <summary>
    /// The walking half of ground.ts <c>typeAt</c> for this kind (§ A9): <c>speed_factor</c> (junk = 1),
    /// <c>movementOf(meta.movement, 'wilderness')</c>, the two sinks (<c>meta.move_sink_m</c>/<c>idle_sink_m</c> read with
    /// <c>Number()</c>, only for a <c>swim</c> ground, ≤ 0 / junk = 0) and <c>swimFrom(meta.swim_from_m)</c>.
    /// </summary>
    /// <summary>Task 49: only an explicit catalog false blocks wilderness walking.</summary>
    public bool Passable { get; init; } = true;
    /// <summary>Terrain look stage 4a: <c>meta.undergrowth_style</c> as the client reads it
    /// (<see cref="UndergrowthStyles.StyleOf"/> — one of the six styles, anything else = <c>grass</c>).</summary>
    public string UndergrowthStyle { get; init; } = UndergrowthStyles.DefaultStyle;
    public double SpeedFactor { get; init; } = 1;
    public string Movement { get; init; } = Figures.FigureClips.WalkRun;
    public double MoveSinkM { get; init; }
    public double IdleSinkM { get; init; }
    public double SwimFromM { get; init; } = Water.WaterGates.SwimFromDefaultM;
    public bool Overlay { get; init; }
    /// <summary>Paket 4 (§ A9 <c>meta.puddles</c>): the share of the kind's ground that holds puddles when wet, 0…1 (junk = 0).</summary>
    public double Puddles { get; init; }
}

/// <summary>
/// ground.ts <c>TerrainPoint</c> as the walking figure reads it: the movement word, the raw speed factor, the sinks,
/// the swim threshold and the mirror over the point (null = not water).
/// </summary>
public readonly record struct TerrainPoint(string Kind, double SpeedFactor, string Movement, double MoveSinkM,
                                           double IdleSinkM, double SwimFromM, double? WaterLevel);

/// <summary>A painted area: id, kind, the RAW polygon (junk corners as NaN — <c>cleanRing</c> drops them),
/// its scatter rows and the retained legacy row count (Task 39 ports all row kinds).</summary>
public sealed record TerrainAreaInfo(string Id, string Kind, List<P2> Polygon, List<ScatterEntry> Scatter, int OtherRows)
{
    /// <summary>Task 39: meta.stroke and its own along list; polygons have no stroke axis.</summary>
    public StrokeMath.Recipe? Stroke { get; init; }
    public IReadOnlyList<ScatterEntry> Along { get; init; } = Array.Empty<ScatterEntry>();
    public double StrokeWidthM { get; init; }
    public IReadOnlyList<P2>? CentreLine => Stroke is not null && StrokeWidthM > 0 && Stroke.Points.Count >= 2
        ? StrokeMath.CentreLine(Stroke) : null;
    /// <summary><c>meta.water_profile</c> is there — the bake carved a bed (<c>waterProfileOf</c>, W1).</summary>
    public bool WaterProfile { get; init; }
    /// <summary><c>meta.water_depth_effective</c> (null = the bake default).</summary>
    public double? WaterDepthEffective { get; init; }
    /// <summary><c>waterProfileOf(meta)</c>: the exact profile the gameplay reads (null = no carved bed).</summary>
    public Water.WaterProfile? Profile { get; init; }
    /// <summary><c>waterfallsFrom(profile, strokeWidthM(meta))</c> (W5): the falls of the area's own flow axis — empty for
    /// a polygon water (no stroke width) and for a dry area.</summary>
    public IReadOnlyList<Water.Waterfall> Falls { get; init; } = Array.Empty<Water.Waterfall>();
    public bool Overlay { get; init; }
}

public sealed record PropBox(double X, double Z, double YawDeg, double HalfW, double HalfD);

/// <summary><c>GET /play/terrain</c> (the browser 3D scene <c>TerrainPayload</c>): types, areas bottom to top, prop boxes.</summary>
public sealed class TerrainPayload
{
    public string DefaultKind { get; private set; } = "";
    public Dictionary<string, TerrainTypeInfo> Types { get; } = new();
    public List<TerrainAreaInfo> Areas { get; } = new();
    public List<PropBox> PropBoxes { get; } = new();
    public WalkBlockers Blockers { get; private set; } = WalkBlockers.Empty;
    public string Sig { get; private set; } = "";

    /// <summary>The server's grey for a kind without a colour (<c>TERRAIN_FALLBACK_COLOR</c>).</summary>
    public const string FallbackColor = "#888888";

    public static double? NumOrNull(JsonElement e, string name)
        => e.ValueKind == JsonValueKind.Object && e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number
            ? v.GetDouble() : null;

    private static string? StrOrNull(JsonElement e, string name)
        => e.ValueKind == JsonValueKind.Object && e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String
            ? v.GetString() : null;

    private static Dictionary<string, string> Map(JsonElement e)
    {
        var d = new Dictionary<string, string>();
        if (e.ValueKind != JsonValueKind.Object) return d;
        foreach (var p in e.EnumerateObject())
            if (p.Value.ValueKind == JsonValueKind.String) d[p.Name] = p.Value.GetString() ?? "";
        return d;
    }

    public static List<P2> Points(JsonElement poly)
    {
        var list = new List<P2>();
        if (poly.ValueKind != JsonValueKind.Array) return list;
        foreach (var p in poly.EnumerateArray())
        {
            if (p.ValueKind != JsonValueKind.Array || p.GetArrayLength() < 2) continue;
            double x = p[0].ValueKind == JsonValueKind.Number ? p[0].GetDouble() : double.NaN;
            double z = p[1].ValueKind == JsonValueKind.Number ? p[1].GetDouble() : double.NaN;
            list.Add(new P2(x, z));
        }
        return list;
    }

    public static ScatterEntry ParseEntry(JsonElement e, bool along)
    {
        List<Dictionary<string, string>>? mv = null;
        if (e.TryGetProperty("model_variants", out var mvs) && mvs.ValueKind == JsonValueKind.Array)
        {
            mv = mvs.EnumerateArray().Where(m => m.ValueKind == JsonValueKind.Object).Select(Map).ToList();
            if (mv.Count == 0) mv = null;
        }
        return new ScatterEntry(
            NumOrNull(e, "density_per_100m2") ?? 0, StrOrNull(e, "model"), NumOrNull(e, "min_spacing_m"),
            StrOrNull(e, "yaw_mode"), NumOrNull(e, "yaw_deg"), StrOrNull(e, "place"), NumOrNull(e, "variant"),
            NumOrNull(e, "reshuffle_min"), NumOrNull(e, "prop_height_m"), NumOrNull(e, "sway_factor"),
            NumOrNull(e, "ground_offset_m"),
            e.TryGetProperty("variants", out var v) ? Map(v) : new Dictionary<string, string>(), mv)
        {
            OffsetM = NumOrNull(e, "offset_m"), SpacingJitterM = NumOrNull(e, "spacing_jitter_m"), Sides = StrOrNull(e, "sides"),
            SpacingM = NumOrNull(e, "spacing_m"), StartM = NumOrNull(e, "start_m"), Side = StrOrNull(e, "side"),
            Blocks = along && Json.Bool(e, "blocks"),
        };
    }

    /// <summary>typeAt's <c>depth(raw)</c>: <c>Number(raw)</c>, finite and &gt; 0, else 0 (junk is no depth, never NaN).</summary>
    private static double Depth(JsonElement meta, string name)
    {
        if (meta.ValueKind != JsonValueKind.Object || !meta.TryGetProperty(name, out var v)) return 0;
        double d = Scene.Js.Number(v);
        return double.IsFinite(d) && d > 0 ? d : 0;
    }

    /// <summary>The falls of one area's meta (ground.ts <c>rebuildAreas</c>): only an area with a profile has any.</summary>
    private static IReadOnlyList<Water.Waterfall> FallsOf(JsonElement? meta)
    {
        if (meta is not { } m || Water.WaterProfile.Of(m) is null) return Array.Empty<Water.Waterfall>();
        JsonElement? profile = m.TryGetProperty("water_profile", out var wp) ? wp.Clone() : null;
        JsonElement? width = Water.Waterfalls.StrokeWidthM(m) is { } w ? JsonSerializer.SerializeToElement(w) : null;
        return Water.Waterfalls.From(profile, width);
    }

    /// <summary>
    /// The water part of <c>typeAt(x, z)</c> (ground.ts): the LAST (topmost) non-overlay painted area containing the point
    /// decides, and its mirror is the profile's LOCAL level there (<c>waterLevelAt</c>); a topmost non-overlay area without
    /// a profile — a sandbank over a lake — takes the water away, whereas an overlay leaves the mirror underneath untouched.
    /// Null = no mirror over the point.
    /// </summary>
    public double? WaterLevelAt(double x, double z)
    {
        double? level = null;
        foreach (var a in Areas)
        {
            if (a.Overlay || !ScatterMath.PointInRing(x, z, a.Polygon)) continue;
            level = a.Profile?.LevelAt(x, z);
        }
        return level;
    }

    /// <summary>
    /// ground.ts <c>typeAt(x, z)</c>: the LAST (topmost) non-overlay painted area containing the point decides the ground
    /// kind, movement, sinks, swim threshold and mirror (<see cref="WaterLevelAt"/>); no ground area = the world's default
    /// kind; a kind without a catalog entry walks plainly (speed 1, <c>walk_run</c>, no sinks, the default swim threshold).
    /// Outside places (<paramref name="inPlace"/> false) <c>SpeedFactor</c> comes from the topmost known overlay area over
    /// the point when one covers it, otherwise from the ground; inside a place footprint (<paramref name="inPlace"/> true)
    /// overlays leave the underlying ground kind's speed untouched.
    /// </summary>
    public TerrainPoint TypeAt(double x, double z, bool inPlace = false)
    {
        string hit = "";
        double? level = null;
        double? overlaySpeed = null;
        foreach (var a in Areas)
        {
            if (a.Overlay && inPlace) continue;
            if (!ScatterMath.PointInRing(x, z, a.Polygon)) continue;
            if (a.Overlay)
            {
                if (TypeOf(a.Kind ?? "") is { } ot) overlaySpeed = ot.SpeedFactor;
                continue;
            }
            hit = a.Kind ?? "";
            level = a.Profile?.LevelAt(x, z);
        }
        var kind = hit.Length > 0 ? hit : DefaultKind;
        if (TypeOf(kind) is not { } t)
            return new TerrainPoint(kind, overlaySpeed ?? 1, Figures.FigureClips.WalkRun, 0, 0, Water.WaterGates.SwimFromDefaultM, level);
        return new TerrainPoint(kind, overlaySpeed ?? t.SpeedFactor, t.Movement, t.MoveSinkM, t.IdleSinkM, t.SwimFromM, level);
    }

    /// <summary>Task 49 / ground.ts: painted topmost kind, default kind, unknown kind stays passable.</summary>
    public bool PassableAt(double x, double z) => TypeOf(TypeAt(x,z).Kind)?.Passable ?? true;

    public static TerrainPayload Parse(JsonElement root)
    {
        var t = new TerrainPayload { DefaultKind = Json.Str(root, "default_kind"), Sig = Json.Str(root, "sig") };
        foreach (var ty in Json.Arr(root, "types"))
        {
            var kind = Json.Str(ty, "kind");
            if (kind.Length == 0) continue;
            ty.TryGetProperty("meta", out var meta);
            double ug = NumOrNull(meta, "undergrowth") ?? double.NaN;
            double sway = NumOrNull(meta, "sway_m") ?? double.NaN;
            t.Types[kind.ToLowerInvariant()] = new TerrainTypeInfo(kind, Json.Str(ty, "color"),
                !double.IsFinite(ug) || ug <= 0 ? 0 : Math.Min(ug, 1),                                  // undergrowthFor
                !double.IsFinite(sway) || sway <= 0 ? 0 : Math.Min(Math.Max(sway, TerrainTypeInfo.SwayMinM), TerrainTypeInfo.SwayMaxM), // swayFor
                (ty.TryGetProperty("surface", out var sf) && sf.ValueKind == JsonValueKind.String ? sf.GetString() ?? "" : "")
                    .Trim().ToLowerInvariant())                                                          // surfaceOfType
            {
                Passable = !ty.TryGetProperty("passable", out var passable) || passable.ValueKind != JsonValueKind.False,
                SpeedFactor = NumOrNull(ty, "speed_factor") is { } spd && double.IsFinite(spd) ? spd : 1,
                Movement = Figures.FigureClips.MovementOf(StrOrNull(meta, "movement"), Water.GroundScope.Wilderness),
                MoveSinkM = StrOrNull(meta, "movement") == Figures.FigureClips.Swim ? Depth(meta, "move_sink_m") : 0,
                IdleSinkM = StrOrNull(meta, "movement") == Figures.FigureClips.Swim ? Depth(meta, "idle_sink_m") : 0,
                SwimFromM = Water.WaterGates.SwimFrom(NumOrNull(meta, "swim_from_m")),
                UndergrowthStyle = UndergrowthStyles.StyleOf(StrOrNull(meta, "undergrowth_style")),
                Overlay = Json.Bool(meta, "overlay"),
                Puddles = NumOrNull(meta, "puddles") is { } pd && double.IsFinite(pd) && pd > 0 ? Math.Min(pd, 1) : 0,
            };
        }
        foreach (var a in Json.Arr(root, "areas"))
        {
            if (a.ValueKind != JsonValueKind.Object) continue;
            var rows = new List<ScatterEntry>();
            var along = new List<ScatterEntry>();
            StrokeMath.Recipe? stroke = null;
            double width = 0;
            if (a.TryGetProperty("meta", out var meta) && meta.ValueKind == JsonValueKind.Object)
            {
                if (meta.TryGetProperty("scatter", out var sc) && sc.ValueKind == JsonValueKind.Array)
                    foreach (var e in sc.EnumerateArray())
                        if (e.ValueKind == JsonValueKind.Object) rows.Add(ParseEntry(e, along: false));
                if (meta.TryGetProperty("stroke", out var st) && st.ValueKind == JsonValueKind.Object)
                {
                    if (st.TryGetProperty("points", out var pts) && pts.ValueKind == JsonValueKind.Array)
                        stroke = new(Points(pts), StrOrNull(st, "style"), NumOrNull(st, "spacing_m"), NumOrNull(st, "amplitude_m"));
                    width = st.TryGetProperty("width_m", out var w) ? Scene.Js.Number(w) : 0;
                    if (st.TryGetProperty("along", out var al) && al.ValueKind == JsonValueKind.Array)
                        along.AddRange(al.EnumerateArray().Where(e => e.ValueKind == JsonValueKind.Object).Select(e => ParseEntry(e, along: true)));
                }
            }
            bool hasMeta = a.TryGetProperty("meta", out var am) && am.ValueKind == JsonValueKind.Object;
            var areaKind = Json.Str(a, "kind");
            t.Areas.Add(new TerrainAreaInfo(Json.Str(a, "id"), areaKind,
                a.TryGetProperty("polygon", out var poly) ? Points(poly) : new List<P2>(), rows, 0)
            {
                Stroke = stroke, StrokeWidthM = width, Along = along,
                Overlay = t.TypeOf(areaKind)?.Overlay == true,
                WaterProfile = hasMeta && am.TryGetProperty("water_profile", out var wp) && wp.ValueKind == JsonValueKind.Object,
                // The browser hands the raw value to waterOpaqueDepthM, which reads it with Number(): a numeric
                // string is a depth, junk is NaN (→ the default); absent stays null (undefined).
                WaterDepthEffective = hasMeta && am.TryGetProperty("water_depth_effective", out var wd)
                    ? Scene.Js.Number(wd) : null,
                Profile = hasMeta ? Water.WaterProfile.Of(am) : null,
                Falls = FallsOf(hasMeta ? am : null),
            });
        }
        foreach (var b in Json.Arr(root, "prop_boxes"))
            t.PropBoxes.Add(new PropBox(NumOrNull(b, "x") ?? double.NaN, NumOrNull(b, "z") ?? double.NaN,
                                        NumOrNull(b, "yaw_deg") ?? double.NaN, NumOrNull(b, "half_w") ?? double.NaN,
                                        NumOrNull(b, "half_d") ?? double.NaN));
        t.Blockers = WalkBlockers.Parse(root);
        return t;
    }

    /// <summary>Task 39 D4: epoch signature includes list identity; a poll within the same epochs does no work.</summary>
    public string EpochSignature(double seconds)
    {
        var parts = new List<string>();
        foreach (var a in Areas)
        {
            void Rows(IEnumerable<ScatterEntry> rows, string list)
            {
                int i = 0;
                foreach (var e in rows)
                {
                    var epoch = ScatterMath.ReshuffleEpoch(seconds, e.ReshuffleMin);
                    if (epoch is double n) parts.Add($"{a.Id}/{list}{i}:{n.ToString(System.Globalization.CultureInfo.InvariantCulture)}");
                    i++;
                }
            }
            Rows(a.Along, "a"); Rows(a.Scatter, "s");
        }
        return string.Join("|", parts);
    }

    /// <summary>Task 39 D5: exact world-space footprint signature (position, yaw and boundary, including map3d fallback).
    /// Unrelated location fields cannot trigger sampling; deletion and new outlines do.</summary>
    public static string FootprintSignature(JsonElement worldmap)
        => System.Text.Json.JsonSerializer.Serialize(LocationFootprints(worldmap));

    public TerrainTypeInfo? TypeOf(string kind) => Types.TryGetValue((kind ?? "").ToLowerInvariant(), out var t) ? t : null;

    public string KindColor(string kind) => TypeOf(kind)?.Color is { Length: > 0 } c ? c : FallbackColor;

    /// <summary>Every usable prop box as a footprint (<c>propBoxFootprints</c>).</summary>
    public List<P2[]> PropFootprints()
    {
        var list = new List<P2[]>();
        foreach (var b in PropBoxes)
            if (ScatterMath.PropBoxFootprint(b.X, b.Z, b.YawDeg, b.HalfW, b.HalfD) is { } fp) list.Add(fp);
        return list;
    }

    /// <summary>
    /// The placed locations' drawn outlines in world metres (<c>worldFootprints</c> in ground.ts): the
    /// worldmap row's <c>boundary</c> (else <c>map3d.boundary</c>) through § A1.1; a row without a usable
    /// boundary or position is dropped.
    /// </summary>
    public static List<P2[]> LocationFootprints(JsonElement worldmap)
    {
        var list = new List<P2[]>();
        foreach (var loc in Json.Arr(worldmap, "locations"))
        {
            if (loc.ValueKind != JsonValueKind.Object) continue;
            JsonElement b = default;
            bool has = loc.TryGetProperty("boundary", out b) && b.ValueKind == JsonValueKind.Array;
            if (!has && loc.TryGetProperty("map3d", out var m3) && m3.ValueKind == JsonValueKind.Object)
                has = m3.TryGetProperty("boundary", out b) && b.ValueKind == JsonValueKind.Array;
            if (!has) continue;
            var local = Sanitize(b);
            if (local is null) continue;
            double? cx = NumOrNull(loc, "pos_x"), cz = NumOrNull(loc, "pos_z");
            if (cx is not double x0 || !double.IsFinite(x0) || cz is not double z0 || !double.IsFinite(z0)) continue;
            double yawDeg = NumOrNull(loc, "yaw_deg") is double y && double.IsFinite(y) ? y : 0;
            double yaw = yawDeg * Math.PI / 180;
            double c = Math.Cos(yaw), s = Math.Sin(yaw);
            list.Add(local.Select(p => new P2(x0 + p.X * c + p.Z * s, z0 - p.X * s + p.Z * c)).ToArray());
        }
        return list;
    }

    /// <summary><c>sanitizePolygon</c>: all-or-nothing finite pairs, closing duplicate dropped, ≥ 3.</summary>
    private static List<P2>? Sanitize(JsonElement b)
    {
        var pts = new List<P2>();
        foreach (var p in b.EnumerateArray())
        {
            if (p.ValueKind != JsonValueKind.Array || p.GetArrayLength() < 2) return null;
            if (p[0].ValueKind != JsonValueKind.Number || p[1].ValueKind != JsonValueKind.Number) return null;
            pts.Add(new P2(p[0].GetDouble(), p[1].GetDouble()));
        }
        if (pts.Count >= 2 && pts[0] == pts[^1]) pts.RemoveAt(pts.Count - 1);
        return pts.Count >= 3 ? pts : null;
    }

    /// <summary><c>pickVariant</c>: the wanted tier, else full/low, else any; '' = no mesh.</summary>
    public static string PickVariant(Dictionary<string, string>? variants, string tier)
    {
        if (variants is null) return "";
        foreach (var t in new[] { tier, "full", "low" }.Concat(variants.Keys))
            if (variants.TryGetValue(t, out var url) && !string.IsNullOrEmpty(url)) return url;
        return "";
    }
}
