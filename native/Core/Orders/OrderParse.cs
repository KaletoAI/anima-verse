using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using AnimaNative.Figures;
using AnimaNative.Scatter;

namespace AnimaNative.Orders;

/// <summary>
/// Reads the wire form of an order (plan E3 decision 2, <c>motion_orders.new_order</c>). A missing or empty
/// <c>order_id</c>, an unknown <c>kind</c>, a non-finite number or a field of the wrong type yields <c>null</c>; the
/// caller drops such an order instead of playing half of it. <c>flip_motion_s</c> may be missing or null (an order
/// that awaits a reaction or a grant has none).
/// </summary>
public static class OrderParse
{
    /// <summary>
    /// The kinds the server sends (<c>motion_orders.KINDS</c>). A <c>pair</c> order needs both its <c>pair</c> and its
    /// <c>scene</c> block (plan E5 decision 2), a <c>travel</c> order its <c>travel</c> block with the route or the window
    /// (plan E6 decisions 3 and 4), else it is null.
    /// </summary>
    public static readonly IReadOnlyList<string> Kinds = new[] { "prop_action", "walk", "pair", "cancel", "travel" };

    private sealed class BadOrder : Exception
    {
    }

    public static Order? From(JsonElement e)
    {
        if (e.ValueKind != JsonValueKind.Object)
            return null;
        try
        {
            string id = Str(e, "order_id");
            if (id.Length == 0)
                return null;
            string kind = Str(e, "kind");
            if (!Kinds.Contains(kind))
                return null;
            var actors = new List<OrderActor>();
            if (e.TryGetProperty("actors", out var list) && list.ValueKind != JsonValueKind.Null)
            {
                if (list.ValueKind != JsonValueKind.Array)
                    throw new BadOrder();
                foreach (var a in list.EnumerateArray())
                    actors.Add(Actor(a));
            }
            string location = "", room = "", execution = "";
            int level = 0;
            OrderPoint? goal = null;
            if (e.TryGetProperty("target", out var target) && target.ValueKind == JsonValueKind.Object)
            {
                location = Str(target, "location_id");
                room = Str(target, "room_id");
                execution = Str(target, "execution_id");
                level = (int)(OptNum(target, "level") ?? 0);
                if (OptNum(target, "x") is { } gx && OptNum(target, "z") is { } gz)
                    goal = new OrderPoint(gx, OptNum(target, "y") ?? 0, gz, OptNum(target, "yaw") ?? 0);
            }
            var scene = OptObject(e, "scene") is { } sc ? Scene(sc) : null;
            var pair = OptObject(e, "pair") is { } pr ? Pair(pr) : null;
            if (kind == "pair" && (scene is null || pair is null))
                return null;
            // Only a travel order carries a travel block, and it needs one.
            var travel = kind == "travel" && OptObject(e, "travel") is { } tr ? Travel(tr) : null;
            if (kind == "travel" && travel is null)
                return null;
            double speed = Num(e, "speed_m_s");
            // As motion_orders.new_order: a moving order needs a positive speed, a cancel may carry 0, never below.
            if (speed < 0 || (kind != "cancel" && speed == 0))
                return null;
            return new Order(
                id, (int)Num(e, "revision"), (long)(OptNum(e, "seq") ?? 0), kind,
                Num(e, "issued_motion_s"), Num(e, "eta_motion_s"), OptNum(e, "flip_motion_s"), Num(e, "deadline_motion_s"),
                Str(e, "status"), Str(e, "awaits"), Str(e, "gait"), speed,
                actors, location, room, level, goal, Route(e), Bool(e, "snap"))
            {
                ExecutionId = execution, Scene = scene, Pair = pair, Travel = travel,
            };
        }
        catch (BadOrder)
        {
            return null;
        }
    }

    private static OrderActor Actor(JsonElement a)
    {
        if (a.ValueKind != JsonValueKind.Object)
            throw new BadOrder();
        if (!a.TryGetProperty("start", out var start) || start.ValueKind != JsonValueKind.Object)
            throw new BadOrder();
        var steps = new List<OrderStep>();
        if (a.TryGetProperty("sequence", out var seq) && seq.ValueKind != JsonValueKind.Null)
        {
            if (seq.ValueKind != JsonValueKind.Array)
                throw new BadOrder();
            foreach (var s in seq.EnumerateArray())
            {
                if (s.ValueKind != JsonValueKind.Object)
                    throw new BadOrder();
                steps.Add(new OrderStep(Str(s, "step"), Str(s, "pose_kind"), Str(s, "pose_key"), OptNum(s, "nominal_s") ?? 0));
            }
        }
        var anchor = OptPoint(a, "anchor");
        double rootOffset = a.TryGetProperty("anchor", out var an) && an.ValueKind == JsonValueKind.Object
            ? OptNum(an, "root_offset") ?? 0
            : 0;
        return new OrderActor(
            Str(a, "name"), Str(a, "role"), Str(a, "clip_role"), OptNum(a, "height_cm"), Point(start),
            Str(start, "room_id"), (int)(OptNum(start, "level") ?? 0), OptPoint(a, "access"), anchor, rootOffset,
            Str(a, "entry_mode"), steps, Bool(a, "reports_arrival"), OptPoint(a, "stand"))
        {
            Held = Bool(a, "held"), Alt = Str(a, "alt"),
        };
    }

    /// <summary>A block that is an object, null when missing or null; any other type makes the order unreadable.</summary>
    private static JsonElement? OptObject(JsonElement e, string name)
    {
        if (!e.TryGetProperty(name, out var v) || v.ValueKind == JsonValueKind.Null)
            return null;
        if (v.ValueKind != JsonValueKind.Object)
            throw new BadOrder();
        return v;
    }

    /// <summary><c>scene</c>: {scene_id, clip_key, tempo, clip_s, clip_at_motion_s, finales {name: entry}}.</summary>
    private static OrderScene Scene(JsonElement s)
    {
        var finales = new List<OrderFinale>();
        if (OptObject(s, "finales") is { } map)
        {
            foreach (var f in map.EnumerateObject())
            {
                if (f.Value.ValueKind != JsonValueKind.Object)
                    throw new BadOrder();
                var v = f.Value;
                string role = Str(v, "role");
                double durationS = OptNum(v, "duration_s") ?? 0;
                finales.Add(new OrderFinale(f.Name, Str(v, "id"), Str(v, "kind"), role.Length > 0 ? role : null, Str(v, "alt"),
                                            Tempo(OptNum(v, "tempo") ?? 1), durationS,
                                            (int)(OptNum(v, "loop_count") ?? 0), OptNum(v, "started_motion_s") ?? 0)
                {
                    Effects = Effects(v, durationS),
                });
            }
        }
        string sceneId = Str(s, "scene_id");
        if (sceneId.Length == 0)
            throw new BadOrder();
        return new OrderScene(sceneId, Str(s, "clip_key"), Tempo(Num(s, "tempo")), Num(s, "clip_s"), Num(s, "clip_at_motion_s"),
                              finales);
    }

    /// <summary>A tempo must run the clock forward (the server clamps to [0.2; 1]); zero or less drops the order.</summary>
    private static double Tempo(double tempo) => tempo > 0 ? tempo : throw new BadOrder();

    /// <summary>
    /// Optional <c>effects</c> list on a finale entry (§ A8c): each invalid effect object is skipped without failing
    /// the enclosing order; absent, null or empty yields <see cref="Array.Empty{T}"/>.
    /// </summary>
    private static IReadOnlyList<FinaleEffect> Effects(JsonElement finale, double durationS)
    {
        if (!finale.TryGetProperty("effects", out var list) || list.ValueKind != JsonValueKind.Array)
            return Array.Empty<FinaleEffect>();
        List<FinaleEffect>? parsed = null;
        foreach (var item in list.EnumerateArray())
        {
            if (TryEffect(item, durationS) is { } fx)
            {
                parsed ??= new List<FinaleEffect>();
                parsed.Add(fx);
            }
        }
        return parsed is { Count: > 0 } ? parsed : Array.Empty<FinaleEffect>();
    }

    private static FinaleEffect? TryEffect(JsonElement e, double durationS)
    {
        if (e.ValueKind != JsonValueKind.Object)
            return null;
        if (!TryStr(e, "type", out string type) || type != "droplets")
            return null;
        if (!TryStr(e, "bone", out string bone) || bone.Length is < 1 or > 80)
            return null;
        if (!e.TryGetProperty("axis", out var ax) || ax.ValueKind != JsonValueKind.Array || ax.GetArrayLength() != 3)
            return null;
        if (!TryFinite(ax[0], out double axX) || !TryFinite(ax[1], out double axY) || !TryFinite(ax[2], out double axZ))
            return null;
        double axisLen = Math.Sqrt(axX * axX + axY * axY + axZ * axZ);
        if (!(axisLen > 1e-9) || !double.IsFinite(axisLen))
            return null;
        if (!e.TryGetProperty("pulses_s", out var ps) || ps.ValueKind != JsonValueKind.Array)
            return null;
        int pulseLen = ps.GetArrayLength();
        if (pulseLen is < 1 or > 12 || !double.IsFinite(durationS) || durationS < 0)
            return null;
        var pulses = new double[pulseLen];
        for (int i = 0; i < pulseLen; i++)
        {
            if (!TryFinite(ps[i], out double p) || p < 0 || p > durationS)
                return null;
            if (i > 0 && p < pulses[i - 1])
                return null;
            pulses[i] = p;
        }
        if (!e.TryGetProperty("count", out var cntEl) || cntEl.ValueKind != JsonValueKind.Number
            || !cntEl.TryGetInt32(out int count) || count is < 1 or > 120)
            return null;
        if (!TryFieldNum(e, "speed_m_s", out double speed) || speed < 0.1 || speed > 8.0)
            return null;
        if (!TryFieldNum(e, "decay", out double decay) || decay < 0.3 || decay > 1.0)
            return null;
        if (!TryFieldNum(e, "spread_deg", out double spread) || spread < 0.0 || spread > 60.0)
            return null;
        if (!TryFieldNum(e, "size_m", out double size) || size < 0.001 || size > 0.03)
            return null;
        if (!TryStr(e, "color", out string color) || !IsHexColor6(color))
            return null;
        if (!TryFieldNum(e, "gloss", out double gloss) || gloss < 0.0 || gloss > 1.0)
            return null;
        if (!TryFieldNum(e, "stick_s", out double stick) || stick < 1.0 || stick > 300.0)
            return null;
        if (!TryFieldNum(e, "run_m", out double run) || run < 0.0 || run > 0.2)
            return null;
        return new FinaleEffect(type, bone, new V3(axX, axY, axZ), pulses, count, speed, decay, spread, size, color,
                                gloss, stick, run);
    }

    private static bool TryStr(JsonElement e, string name, out string value)
    {
        if (e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String && v.GetString() is { } s)
        {
            value = s;
            return true;
        }
        value = "";
        return false;
    }

    private static bool TryFinite(JsonElement v, out double d)
    {
        if (v.ValueKind == JsonValueKind.Number && v.TryGetDouble(out d) && double.IsFinite(d))
            return true;
        d = 0;
        return false;
    }

    private static bool TryFieldNum(JsonElement e, string name, out double d)
    {
        if (e.TryGetProperty(name, out var v))
            return TryFinite(v, out d);
        d = 0;
        return false;
    }

    private static bool IsHexColor6(string s)
    {
        if (s.Length != 7 || s[0] != '#')
            return false;
        for (int i = 1; i < 7; i++)
        {
            char c = s[i];
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')))
                return false;
        }
        return true;
    }

    /// <summary><c>pair</c>: {id, kind, anchor {x, z, yaw, place_id}, loop, clip_duration_s, loop_count}.</summary>
    private static OrderPair Pair(JsonElement p)
    {
        string id = Str(p, "id");
        var anchor = OptObject(p, "anchor") ?? throw new BadOrder();
        if (id.Length == 0)
            throw new BadOrder();
        string place = Str(anchor, "place_id");
        double? loopCount = OptNum(p, "loop_count");
        return new OrderPair(id, Str(p, "kind"), Num(anchor, "x"), Num(anchor, "z"), OptNum(anchor, "yaw") ?? 0,
                             place.Length > 0 ? place : null, Bool(p, "loop"), OptNum(p, "clip_duration_s") ?? 0,
                             loopCount is { } lc ? (int)lc : null);
    }

    /// <summary>
    /// <c>travel</c>: {started_at_s, waypoints [[x, z, t], …] (at least two), cross_motion_s} for a participant, or
    /// {started_at_s, window [[x, z, t], …] (at least one)} for anybody else; <c>t</c> never falls.
    /// </summary>
    private static OrderTravel Travel(JsonElement t)
    {
        double started = Num(t, "started_at_s");
        bool window = !t.TryGetProperty("waypoints", out var list) || list.ValueKind == JsonValueKind.Null;
        if (window && (!t.TryGetProperty("window", out list) || list.ValueKind == JsonValueKind.Null))
            throw new BadOrder();
        if (list.ValueKind != JsonValueKind.Array)
            throw new BadOrder();
        var points = new List<(double X, double Z, double T)>();
        foreach (var p in list.EnumerateArray())
        {
            if (p.ValueKind != JsonValueKind.Array || p.GetArrayLength() != 3)
                throw new BadOrder();
            var point = (Finite(p[0]), Finite(p[1]), Finite(p[2]));
            if (points.Count > 0 && point.Item3 < points[^1].T)
                throw new BadOrder();
            points.Add(point);
        }
        if (points.Count < (window ? 1 : 2))
            throw new BadOrder();
        return new OrderTravel(started, points, window ? null : OptNum(t, "cross_motion_s"), window);
    }

    private static OrderPoint Point(JsonElement p)
    {
        if (p.ValueKind != JsonValueKind.Object)
            throw new BadOrder();
        return new OrderPoint(Num(p, "x"), Num(p, "y"), Num(p, "z"), OptNum(p, "yaw") ?? 0);
    }

    private static OrderPoint? OptPoint(JsonElement e, string name)
        => e.TryGetProperty(name, out var p) && p.ValueKind != JsonValueKind.Null ? Point(p) : null;

    /// <summary>Hint route points: <c>[x, z]</c>, <c>[x, y, z]</c> or <c>{x, z}</c>.</summary>
    private static IReadOnlyList<P2> Route(JsonElement e)
    {
        var route = new List<P2>();
        if (!e.TryGetProperty("hint_route", out var r) || r.ValueKind == JsonValueKind.Null)
            return route;
        if (r.ValueKind != JsonValueKind.Array)
            throw new BadOrder();
        foreach (var p in r.EnumerateArray())
        {
            if (p.ValueKind == JsonValueKind.Object)
            {
                route.Add(new P2(Num(p, "x"), Num(p, "z")));
                continue;
            }
            if (p.ValueKind != JsonValueKind.Array)
                throw new BadOrder();
            int n = p.GetArrayLength();
            if (n != 2 && n != 3)
                throw new BadOrder();
            route.Add(new P2(Finite(p[0]), Finite(p[n - 1])));
        }
        return route;
    }

    private static double Finite(JsonElement v)
    {
        if (v.ValueKind != JsonValueKind.Number || !v.TryGetDouble(out double d) || !double.IsFinite(d))
            throw new BadOrder();
        return d;
    }

    private static double Num(JsonElement e, string name)
        => OptNum(e, name) ?? throw new BadOrder();

    private static double? OptNum(JsonElement e, string name)
        => e.TryGetProperty(name, out var v) && v.ValueKind != JsonValueKind.Null ? Finite(v) : null;

    private static string Str(JsonElement e, string name)
    {
        if (!e.TryGetProperty(name, out var v) || v.ValueKind == JsonValueKind.Null)
            return "";
        if (v.ValueKind != JsonValueKind.String)
            throw new BadOrder();
        return v.GetString() ?? "";
    }

    private static bool Bool(JsonElement e, string name)
    {
        if (!e.TryGetProperty(name, out var v) || v.ValueKind == JsonValueKind.Null)
            return false;
        return v.ValueKind switch
        {
            JsonValueKind.True => true,
            JsonValueKind.False => false,
            _ => throw new BadOrder(),
        };
    }
}
