using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text.Json;

namespace AnimaNative.Figures;

/// <summary>An RGBA colour of the section view, channels 0..1 (parsed from <c>#rrggbb</c> or <c>#rrggbbaa</c>).</summary>
public readonly record struct SectionColor(double R, double G, double B, double A = 1.0)
{
    public static readonly SectionColor White = new(1, 1, 1);

    /// <summary>A <c>#rrggbb</c> / <c>#rrggbbaa</c> string, or null for anything else.</summary>
    public static SectionColor? Parse(string? text)
    {
        if (text is null || text.Length is not (7 or 9) || text[0] != '#') return null;
        static int Hex(string s, int at) => int.Parse(s.AsSpan(at, 2), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
        for (int i = 1; i < text.Length; i++)
            if (!Uri.IsHexDigit(text[i])) return null;
        double a = text.Length == 9 ? Hex(text, 7) / 255.0 : 1.0;
        return new SectionColor(Hex(text, 1) / 255.0, Hex(text, 3) / 255.0, Hex(text, 5) / 255.0, a);
    }

    /// <summary>Linear blend: t = 0 gives <paramref name="a"/>, t = 1 gives <paramref name="b"/> (t clamped).</summary>
    public static SectionColor Lerp(SectionColor a, SectionColor b, double t)
    {
        t = double.IsFinite(t) ? Math.Clamp(t, 0.0, 1.0) : 0.0;
        return new SectionColor(a.R + (b.R - a.R) * t, a.G + (b.G - a.G) * t, a.B + (b.B - a.B) * t, a.A + (b.A - a.A) * t);
    }
}

/// <summary>How a layer point's first coordinate x is measured along the axis (see <see cref="SectionArt"/>).</summary>
public enum SectionAlong
{
    /// <summary>A share of the length: 0 = start (channel: the opening; part: the root), 1 = end (channel: the bottom; part: the tip).</summary>
    Fraction,
    /// <summary>Channel only: rest radii from the opening (negative = outside, in front of it).</summary>
    Open,
    /// <summary>Channel only: rest radii back from the bottom (negative = beyond it).</summary>
    End,
    /// <summary>Part only: tip radii back from the tip (negative = beyond it).</summary>
    Tip,
    /// <summary>Part only: root radii from the root.</summary>
    Root,
}

/// <summary>One point of a layer: x along the axis in its <see cref="Along"/> unit, v across it (radius multiples).</summary>
public readonly record struct SectionArtPoint(double X, double V, SectionAlong Along);

/// <summary>A colour ramp over one coordinate of the layer's points (x in the point's own along unit, or |v| / signed v).</summary>
public sealed record SectionGradient(bool AlongX, IReadOnlyList<(double At, SectionColor Color)> Stops, bool Signed = false)
{
    public SectionColor At(double value)
    {
        if (Stops.Count == 0) return SectionColor.White;
        if (value <= Stops[0].At) return Stops[0].Color;
        for (int i = 1; i < Stops.Count; i++)
            if (value <= Stops[i].At)
            {
                double span = Stops[i].At - Stops[i - 1].At;
                return SectionColor.Lerp(Stops[i - 1].Color, Stops[i].Color, span > 0 ? (value - Stops[i - 1].At) / span : 1.0);
            }
        return Stops[^1].Color;
    }
}

public enum SectionShapeKind { Polygon, Polyline, Ellipse }

/// <summary>When a layer is drawn.</summary>
public enum SectionWhen { Always, Engaged, Apart }

/// <summary>
/// One drawn element of a section art entry. Polygon and polyline carry <see cref="Points"/>; an ellipse a centre and
/// two radii (x in the along unit, v in radius multiples). <see cref="Mirror"/> adds the copy with v → −v;
/// <see cref="RepeatCount"/> copies shifted by <see cref="RepeatStep"/> along x. <see cref="Over"/> (channels only) draws
/// the layer above the part instead of below it. Outlines are drawn as smooth curves through their points unless
/// <see cref="Sharp"/>; <see cref="Flatten"/> (channels only) smooths the layer's distance from the lumen out with the stretch.
/// </summary>
public sealed record SectionArtLayer(
    SectionShapeKind Shape,
    IReadOnlyList<SectionArtPoint> Points,
    SectionArtPoint Center,
    double RadiusX,
    double RadiusV,
    bool Mirror,
    bool Over,
    SectionColor? Fill,
    SectionColor? Stroke,
    double Width,
    SectionColor? StretchFill,
    SectionColor? StretchStroke,
    SectionGradient? Gradient,
    int RepeatCount,
    double RepeatStep,
    SectionWhen When,
    bool Sharp = false,
    bool Flatten = false);

/// <summary>
/// The drawing of one channel kind or one part kind. Channel entries name channel ids (<see cref="Keys"/>), part entries
/// the op of the chain (<see cref="Keys"/> too). <see cref="Up"/> names the body direction the +v side faces
/// (<c>body_up</c>, <c>body_front</c>, <c>head_up</c>); <see cref="RestLumen"/> the drawn rest half-width as a share of the
/// declared channel radius; <see cref="StretchFull"/> the stretch (opened half-width / rest half-width) at which a
/// layer's stretch colour is reached; <see cref="AxisCurve"/> the channel's own centreline at rest (v per x).
/// A part's <see cref="Profile"/> is its outline (v per x, radius multiples) — drawn as the body with
/// <see cref="BodyFill"/>/<see cref="BodyStroke"/>/<see cref="BodyGradient"/>, and what the channel opens to.
/// A channel's <see cref="Backdrop"/> names what is drawn behind all its layers: <c>"receiver"</c> = a still side-on picture
/// of the receiving figure in the section plane (<see cref="SectionBackdrop"/>), null = nothing. A part's
/// <see cref="Capture"/> asks for the part's outline measured from a still picture of the owner's own mesh
/// (<see cref="SectionBackdrop.PlanPart"/>, <see cref="SectionInput.PartOutline"/>); its layers are drawn onto that outline.
/// Without a picture the rig radius stays.
/// </summary>
public sealed record SectionArtEntry(
    IReadOnlyList<string> Keys,
    string Up,
    double RestLumen,
    double StretchFull,
    IReadOnlyList<SectionArtPoint> AxisCurve,
    IReadOnlyList<SectionArtPoint> Profile,
    SectionColor? BodyFill,
    SectionColor? BodyStroke,
    double BodyWidth,
    SectionGradient? BodyGradient,
    IReadOnlyList<SectionArtLayer> Layers,
    string? Backdrop = null,
    bool Capture = false);

/// <summary>
/// The section view's art (docs/schnittstellen-3d.md § A1.10, <c>GET /play/section-art</c>): drawings a package ships as
/// data, matched by channel id and by the part chain's op. Everything is in normalised coordinates the client stretches
/// onto the real measures of the running scene: x along the axis (<see cref="SectionAlong"/>), v across it in radius
/// multiples. <see cref="Fallback"/> is the neutral drawing (a plain tube and a capsule) used when no entry matches.
/// Parsing is lenient: an entry or a layer that breaks the schema is dropped, never the whole set.
/// </summary>
public sealed class SectionArt
{
    public const int MaxLayers = 64;
    public const int MaxPoints = 512;
    public const double DefaultStretchFull = 2.0;
    /// <summary>The backdrop word of a channel entry: a still picture of the receiving figure behind the drawing.</summary>
    public const string ReceiverBackdrop = "receiver";

    public IReadOnlyList<SectionArtEntry> Channels { get; }
    public IReadOnlyList<SectionArtEntry> Parts { get; }

    public SectionArt(IReadOnlyList<SectionArtEntry> channels, IReadOnlyList<SectionArtEntry> parts)
    {
        Channels = channels;
        Parts = parts;
    }

    public static readonly SectionArt Empty = new(Array.Empty<SectionArtEntry>(), Array.Empty<SectionArtEntry>());

    /// <summary>The first channel entry naming <paramref name="id"/>, else the neutral tube.</summary>
    public SectionArtEntry ChannelFor(string id) => Find(Channels, id) ?? FallbackChannel;

    /// <summary>The first part entry naming <paramref name="op"/>, else the neutral capsule.</summary>
    public SectionArtEntry PartFor(string op) => Find(Parts, op) ?? FallbackPart;

    /// <summary>Whether a package entry (not the fallback) draws channel <paramref name="id"/>.</summary>
    public bool HasChannel(string id) => Find(Channels, id) is not null;

    /// <summary>Whether a package entry (not the fallback) draws parts of op <paramref name="op"/>.</summary>
    public bool HasPart(string op) => Find(Parts, op) is not null;

    private static SectionArtEntry? Find(IReadOnlyList<SectionArtEntry> list, string key)
    {
        foreach (var e in list)
            foreach (var k in e.Keys)
                if (k == key) return e;
        return null;
    }

    // ---- the neutral fallback (the approved sketch: a tube with a wall, a capsule) ----

    private static readonly SectionColor WallColor = new(0xb8 / 255.0, 0x70 / 255.0, 0x6a / 255.0);
    private static readonly SectionColor LumenColor = new(0x3b / 255.0, 0x1f / 255.0, 0x26 / 255.0);
    private static readonly SectionColor EdgeColor = new(0xe7 / 255.0, 0xa6 / 255.0, 0x9c / 255.0);
    private static readonly SectionColor PartColor = new(0xf1 / 255.0, 0xdc / 255.0, 0xc0 / 255.0);
    private static readonly SectionColor PartEdge = new(0xff / 255.0, 0xf4 / 255.0, 0xe2 / 255.0);
    private static readonly SectionColor StretchColor = new(0xe0 / 255.0, 0x8a / 255.0, 0x7a / 255.0);

    private static SectionArtPoint F(double x, double v) => new(x, v, SectionAlong.Fraction);

    private static SectionArtLayer Layer(SectionShapeKind shape, SectionArtPoint[] points, SectionColor? fill, SectionColor? stroke,
        double width = 1.5, bool mirror = false, SectionColor? stretchFill = null)
        => new(shape, points, default, 0, 0, mirror, false, fill, stroke, width, stretchFill, null, null, 1, 0, SectionWhen.Always, Sharp: true);

    /// <summary>The neutral channel: a lumen of the rest radius inside a wall of 1.6 rest radii, closed at the bottom.</summary>
    public static readonly SectionArtEntry FallbackChannel = new(
        Array.Empty<string>(), "body_front", 1.0, DefaultStretchFull, Array.Empty<SectionArtPoint>(), Array.Empty<SectionArtPoint>(),
        null, null, 0, null,
        new[]
        {
            // the wall (upper half, mirrored) up to one rest radius beyond the bottom, its colour turning with the stretch
            Layer(SectionShapeKind.Polygon, new[] { F(0, 1), new(-1.0, 1.0, SectionAlong.End), new(-1.0, 2.6, SectionAlong.End), F(0, 2.6) },
                WallColor, null, mirror: true, stretchFill: StretchColor),
            // the bottom
            Layer(SectionShapeKind.Polygon, new[] { F(1, 1), new(-1.0, 1.0, SectionAlong.End), new(-1.0, -1.0, SectionAlong.End), F(1, -1) },
                WallColor, null, stretchFill: StretchColor),
            // the lumen
            Layer(SectionShapeKind.Polygon, new[] { F(0, 1), F(1, 1), F(1, -1), F(0, -1) }, LumenColor, null),
            // the inner surface
            Layer(SectionShapeKind.Polyline, new[] { F(0, 1), F(1, 1), F(1, -1), F(0, -1) }, null, EdgeColor, 2.0),
        });

    /// <summary>The neutral part: a capsule of the measured length and radii.</summary>
    public static readonly SectionArtEntry FallbackPart = new(
        Array.Empty<string>(), "", 1.0, DefaultStretchFull, Array.Empty<SectionArtPoint>(), CapsuleProfile(),
        PartColor, PartEdge, 1.5, null, Array.Empty<SectionArtLayer>());

    /// <summary>The upper outline of a capsule: straight to one tip radius before the tip, then a quarter circle.</summary>
    private static SectionArtPoint[] CapsuleProfile()
    {
        var pts = new List<SectionArtPoint> { F(0, 1) };
        for (int i = 0; i <= 8; i++)
        {
            double phi = i * Math.PI / 16.0;
            pts.Add(new SectionArtPoint(1.0 - Math.Sin(phi), Math.Cos(phi), SectionAlong.Tip));
        }
        return pts.ToArray();
    }

    // ---- parsing ----

    /// <summary>Parse a <c>GET /play/section-art</c> body; anything that is not an object gives <see cref="Empty"/>.</summary>
    public static SectionArt Parse(JsonElement root)
    {
        if (root.ValueKind != JsonValueKind.Object) return Empty;
        return new SectionArt(Entries(root, "channels", "ids", channel: true), Entries(root, "parts", "ops", channel: false));
    }

    private static List<SectionArtEntry> Entries(JsonElement root, string field, string keysField, bool channel)
    {
        var list = new List<SectionArtEntry>();
        if (!root.TryGetProperty(field, out var arr) || arr.ValueKind != JsonValueKind.Array) return list;
        foreach (var e in arr.EnumerateArray())
            if (Entry(e, keysField, channel) is { } entry) list.Add(entry);
        return list;
    }

    private static SectionArtEntry? Entry(JsonElement e, string keysField, bool channel)
    {
        if (e.ValueKind != JsonValueKind.Object || !e.TryGetProperty(keysField, out var keysEl) || keysEl.ValueKind != JsonValueKind.Array)
            return null;
        var keys = new List<string>();
        foreach (var k in keysEl.EnumerateArray())
            if (k.ValueKind == JsonValueKind.String && k.GetString() is { Length: > 0 } s) keys.Add(s);
        if (keys.Count == 0) return null;
        var along = AlongOf(Str(e, "along"), channel) ?? SectionAlong.Fraction;
        var layers = new List<SectionArtLayer>();
        if (e.TryGetProperty("layers", out var ls) && ls.ValueKind == JsonValueKind.Array)
            foreach (var l in ls.EnumerateArray())
            {
                if (layers.Count >= MaxLayers) break;
                if (LayerOf(l, along, channel) is { } layer) layers.Add(layer);
            }
        var profile = channel ? Array.Empty<SectionArtPoint>() : (IReadOnlyList<SectionArtPoint>?)PointsOf(e, "profile", along, channel) ?? Array.Empty<SectionArtPoint>();
        if (!channel && profile.Count < 2) profile = FallbackPart.Profile;
        double rest = Num(e, "rest_lumen") is { } rl && rl > 0 && rl <= 10 ? rl : 1.0;
        double full = Num(e, "stretch_full") is { } sf && sf > 1.0 && sf <= 20 ? sf : DefaultStretchFull;
        return new SectionArtEntry(keys, Str(e, "up") ?? (channel ? "body_front" : ""), rest, full,
            channel ? (IReadOnlyList<SectionArtPoint>?)PointsOf(e, "axis_curve", along, channel) ?? Array.Empty<SectionArtPoint>() : Array.Empty<SectionArtPoint>(),
            profile,
            channel ? null : SectionColor.Parse(Str(e, "fill")) ?? (layers.Count == 0 ? FallbackPart.BodyFill : null),
            channel ? null : SectionColor.Parse(Str(e, "stroke")),
            Num(e, "width") is { } w && w > 0 && w <= 12 ? w : 1.5,
            channel ? null : GradientOf(e),
            layers,
            channel && Str(e, "backdrop") == ReceiverBackdrop ? ReceiverBackdrop : null,
            !channel && e.TryGetProperty("capture", out var cap) && cap.ValueKind == JsonValueKind.True);
    }

    private static SectionArtLayer? LayerOf(JsonElement l, SectionAlong entryAlong, bool channel)
    {
        if (l.ValueKind != JsonValueKind.Object) return null;
        var along = AlongOf(Str(l, "along"), channel) ?? entryAlong;
        SectionShapeKind shape;
        switch (Str(l, "shape"))
        {
            case "polygon": shape = SectionShapeKind.Polygon; break;
            case "polyline": shape = SectionShapeKind.Polyline; break;
            case "ellipse": shape = SectionShapeKind.Ellipse; break;
            default: return null;
        }
        IReadOnlyList<SectionArtPoint> points = Array.Empty<SectionArtPoint>();
        SectionArtPoint center = default;
        double rx = 0, rv = 0;
        if (shape == SectionShapeKind.Ellipse)
        {
            if (Pair(l, "center") is not { } c || Pair(l, "radii") is not { } r || !(r.A > 0) || !(r.B > 0)) return null;
            center = new SectionArtPoint(c.A, c.B, along);
            rx = r.A;
            rv = r.B;
        }
        else
        {
            var pts = PointsOf(l, "points", along, channel);
            if (pts is null || pts.Count < (shape == SectionShapeKind.Polygon ? 3 : 2)) return null;
            points = pts;
        }
        var fill = SectionColor.Parse(Str(l, "fill"));
        var stroke = SectionColor.Parse(Str(l, "stroke"));
        var gradient = GradientOf(l);
        if (shape == SectionShapeKind.Polyline ? stroke is null : fill is null && stroke is null && gradient is null) return null;
        int count = 1;
        double step = 0;
        if (l.TryGetProperty("repeat", out var rep) && rep.ValueKind == JsonValueKind.Object)
        {
            count = Num(rep, "count") is { } n ? (int)Math.Clamp(Math.Round(n), 1, 64) : 1;
            step = Num(rep, "step") ?? 0;
        }
        var when = Str(l, "when") switch { "engaged" => SectionWhen.Engaged, "apart" => SectionWhen.Apart, _ => SectionWhen.Always };
        return new SectionArtLayer(shape, points, center, rx, rv, l.TryGetProperty("mirror", out var m) && m.ValueKind == JsonValueKind.True,
            channel && Str(l, "z") == "over", fill, stroke, Num(l, "width") is { } w && w > 0 && w <= 12 ? w : 1.5,
            SectionColor.Parse(Str(l, "stretch_fill")), SectionColor.Parse(Str(l, "stretch_stroke")), gradient, count, step, when,
            l.TryGetProperty("sharp", out var sh) && sh.ValueKind == JsonValueKind.True,
            channel && l.TryGetProperty("flatten", out var fl) && fl.ValueKind == JsonValueKind.True);
    }

    private static SectionGradient? GradientOf(JsonElement l)
    {
        if (!l.TryGetProperty("gradient", out var g) || g.ValueKind != JsonValueKind.Object) return null;
        if (!g.TryGetProperty("stops", out var stops) || stops.ValueKind != JsonValueKind.Array) return null;
        var list = new List<(double, SectionColor)>();
        foreach (var s in stops.EnumerateArray())
        {
            if (s.ValueKind != JsonValueKind.Array || s.GetArrayLength() != 2) continue;
            var a = s[0];
            if (a.ValueKind != JsonValueKind.Number || SectionColor.Parse(s[1].ValueKind == JsonValueKind.String ? s[1].GetString() : null) is not { } c) continue;
            list.Add((a.GetDouble(), c));
        }
        if (list.Count == 0) return null;
        list.Sort((p, q) => p.Item1.CompareTo(q.Item1));
        bool alongX = Str(g, "axis") == "x";
        bool signed = !alongX && g.TryGetProperty("signed", out var sg) && sg.ValueKind == JsonValueKind.True;
        return new SectionGradient(alongX, list, signed);
    }

    private static List<SectionArtPoint>? PointsOf(JsonElement e, string field, SectionAlong along, bool channel)
    {
        if (!e.TryGetProperty(field, out var arr) || arr.ValueKind != JsonValueKind.Array) return null;
        var list = new List<SectionArtPoint>();
        foreach (var p in arr.EnumerateArray())
        {
            if (list.Count >= MaxPoints) break;
            if (p.ValueKind != JsonValueKind.Array || p.GetArrayLength() is < 2 or > 3) return null;
            if (p[0].ValueKind != JsonValueKind.Number || p[1].ValueKind != JsonValueKind.Number) return null;
            double x = p[0].GetDouble(), v = p[1].GetDouble();
            if (!double.IsFinite(x) || !double.IsFinite(v) || Math.Abs(x) > 100 || Math.Abs(v) > 100) return null;
            var a = along;
            if (p.GetArrayLength() == 3)
            {
                if (AlongOf(p[2].ValueKind == JsonValueKind.String ? p[2].GetString() : null, channel) is not { } own) return null;
                a = own;
            }
            list.Add(new SectionArtPoint(x, v, a));
        }
        return list;
    }

    private static SectionAlong? AlongOf(string? s, bool channel) => s switch
    {
        "fraction" => SectionAlong.Fraction,
        "open" when channel => SectionAlong.Open,
        "end" when channel => SectionAlong.End,
        "tip" when !channel => SectionAlong.Tip,
        "root" when !channel => SectionAlong.Root,
        _ => null,
    };

    private static string? Str(JsonElement e, string name)
        => e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;

    private static double? Num(JsonElement e, string name)
        => e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number && double.IsFinite(v.GetDouble()) ? v.GetDouble() : null;

    private static (double A, double B)? Pair(JsonElement e, string name)
    {
        if (!e.TryGetProperty(name, out var v) || v.ValueKind != JsonValueKind.Array || v.GetArrayLength() != 2) return null;
        if (v[0].ValueKind != JsonValueKind.Number || v[1].ValueKind != JsonValueKind.Number) return null;
        return (v[0].GetDouble(), v[1].GetDouble());
    }
}
