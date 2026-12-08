using System;
using System.Collections.Generic;

namespace AnimaNative.Figures;

/// <summary>channelReadout.ts <c>ChannelReadoutValues</c>.</summary>
public readonly record struct ChannelReadoutValues(double DepthM, double RestRadiusM, double InsertionM, double InsertionOfDepth,
    double InsertionOfLength, double CompressK, double StretchM, double StretchDiameterM, double StretchRatio, double StretchAtM,
    double StretchOpeningM, double PartRadiusM);

/// <summary>channelReadout.ts <c>ChannelReadout</c>: one readout with its owners.</summary>
public readonly record struct ChannelReadoutRow(string Receiver, string Channel, string Entering, double W, ChannelReadoutValues Values);

/// <summary>
/// THE CHANNEL READOUT — packages/scene-render/src/channelReadout.ts <c>channelReadout</c>: how far an entering part
/// goes into a channel and how much it stretches the channel's width, raw per frame. Godot-free. Vectors:
/// shared/test-vectors/channel_rules.json.
/// </summary>
public static class ChannelReadout
{
    /// <summary>The readout of one entering chain (segments with the radius the opening widens to); null without segments.</summary>
    public static ChannelReadoutValues? Of(V3 o, V3 u, double depth, double restR, IReadOnlyList<OpeningSegment> segments, double k = 1)
    {
        if (segments.Count == 0) return null;
        double S(V3 p) => (p.X - o.X) * u.X + (p.Y - o.Y) * u.Y + (p.Z - o.Z) * u.Z;
        double front = 0, total = 0, inside = 0, stretch = 0, stretchAt = 0, opening = 0, partR = 0;
        for (int i = 0; i < segments.Count; i++)
        {
            var seg = segments[i];
            double sa = S(seg.A), sb = S(seg.B);
            double lo = Math.Min(sa, sb), hi = Math.Max(sa, sb);
            double r = Math.Max(0, seg.R);
            front = Math.Max(front, hi + r);
            double dx = seg.B.X - seg.A.X, dy = seg.B.Y - seg.A.Y, dz = seg.B.Z - seg.A.Z;
            double length = Math.Sqrt(dx * dx + dy * dy + dz * dz);
            total += length;
            if (hi >= 0)
            {
                inside += lo >= 0 ? length : hi - lo > 1e-12 ? length * hi / (hi - lo) : length;
                partR = Math.Max(partR, r);
                double excess = Math.Max(0, r - restR);
                if (excess > stretch) { stretch = excess; stretchAt = Math.Max(0, lo); }
                if (lo <= 0) opening = Math.Max(opening, excess);
            }
        }
        double insertion = Math.Max(0, front);
        return new ChannelReadoutValues(depth, restR, insertion, depth > 0 ? insertion / depth : 0, total > 0 ? inside / total : 0, k,
            stretch, 2 * stretch, restR > 0 ? stretch / restR : 0, stretchAt, opening, partR);
    }
}

/// <summary>One row of a report (the body of <c>POST /play/scene/readouts</c>).</summary>
public readonly record struct ReadoutReportRow(string Receiver, string Channel, string Entering, double InsertionOfDepth, double PartRadiusM,
    double RestRadiusM, double DepthM, int Reaches);

/// <summary>The body of <c>POST /play/scene/readouts</c> (readoutReports.ts <c>ReadoutReport</c>).</summary>
public static class PairReadouts
{
    public static string Body(string sceneId, IReadOnlyList<ReadoutReportRow> rows)
    {
        var list = new System.Text.Json.Nodes.JsonArray();
        foreach (var r in rows)
            list.Add(new System.Text.Json.Nodes.JsonObject
            {
                ["receiver"] = r.Receiver, ["channel"] = r.Channel, ["entering"] = r.Entering, ["insertion_of_depth"] = r.InsertionOfDepth,
                ["part_radius_m"] = r.PartRadiusM, ["rest_radius_m"] = r.RestRadiusM, ["depth_m"] = r.DepthM, ["reaches"] = r.Reaches,
            });
        return new System.Text.Json.Nodes.JsonObject { ["scene_id"] = sceneId, ["readouts"] = list }.ToJsonString();
    }
}

/// <summary>
/// THE CHANNEL READOUT REPORTS to the server — hud/src/game/readoutReports.ts <c>createReadoutReporter</c>: fed with
/// every frame's raw readouts it keeps one window per (scene, receiver, channel, entering) and sends, at most once per
/// <see cref="IntervalMs"/> per key, the MEANS of insertionOfDepth and partRadiusM over the window, the LAST
/// restRadiusM and depthM, and how often insertionOfDepth ≥ 1 STARTED in it (the edge state outlives the window and
/// resets when the key misses a frame). One send per scene and frame. Readouts whose receiver plays in no scene are
/// never reported. Pure: the send and the clock are the caller's.
/// </summary>
public sealed class ReadoutReporter
{
    /// <summary><c>REPORT_INTERVAL_MS</c>.</summary>
    public const double IntervalMs = 1000;

    private sealed class Window
    {
        public string SceneId = "", Receiver = "", Channel = "", Entering = "";
        public double Start, SumDepthShare, SumPartR, RestR, Depth;
        public int N, Reaches;
    }

    private readonly Action<string, List<ReadoutReportRow>> _send;
    private readonly Func<string, string> _sceneOf;
    private readonly double _interval;
    // Insertion order is the Map's of the TypeScript: the rows of a report come in the order their windows opened.
    private readonly List<(string Key, Window W)> _windows = new();
    private HashSet<string> _reached = new(StringComparer.Ordinal), _nowReached = new(StringComparer.Ordinal);

    public ReadoutReporter(Action<string, List<ReadoutReportRow>> send, Func<string, string> sceneOf, double intervalMs = IntervalMs)
    {
        _send = send; _sceneOf = sceneOf; _interval = intervalMs;
    }

    public void Feed(IReadOnlyList<ChannelReadoutRow> readouts, double nowMs)
    {
        if (readouts.Count == 0 && _windows.Count == 0 && _reached.Count == 0) return;
        _nowReached.Clear();
        for (int i = 0; i < readouts.Count; i++)
        {
            var r = readouts[i];
            string sceneId = _sceneOf(r.Receiver);
            if (sceneId.Length == 0) continue;
            string key = sceneId + "|" + r.Receiver + "|" + r.Channel + "|" + r.Entering;
            Window? w = null;
            foreach (var e in _windows) if (e.Key == key) { w = e.W; break; }
            if (w is null)
            {
                w = new Window { SceneId = sceneId, Receiver = r.Receiver, Channel = r.Channel, Entering = r.Entering, Start = nowMs };
                _windows.Add((key, w));
            }
            w.N++;
            w.SumDepthShare += r.Values.InsertionOfDepth;
            w.SumPartR += r.Values.PartRadiusM;
            w.RestR = r.Values.RestRadiusM;
            w.Depth = r.Values.DepthM;
            if (r.Values.InsertionOfDepth >= 1)
            {
                if (!_reached.Contains(key)) w.Reaches++;
                _nowReached.Add(key);
            }
        }
        (_reached, _nowReached) = (_nowReached, _reached);
        List<(string Scene, List<ReadoutReportRow> Rows)>? due = null;
        for (int i = 0; i < _windows.Count; i++)
        {
            var w = _windows[i].W;
            if (nowMs - w.Start < _interval) continue;
            _windows.RemoveAt(i--);
            due ??= new();
            List<ReadoutReportRow>? rows = null;
            foreach (var d in due) if (d.Scene == w.SceneId) { rows = d.Rows; break; }
            if (rows is null) due.Add((w.SceneId, rows = new()));
            rows.Add(new ReadoutReportRow(w.Receiver, w.Channel, w.Entering, w.SumDepthShare / w.N, w.SumPartR / w.N, w.RestR, w.Depth, w.Reaches));
        }
        if (due is not null) foreach (var (scene, rows) in due) _send(scene, rows);
    }
}
