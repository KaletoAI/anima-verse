using System.Linq;
using System.Text.Json;
using AnimaNative.Figures;
using AnimaNative.Overview;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Task 42 / plan E6 Task 4: the row's travel block is display state (decision 12) — the ETA strings, the target, the
/// journey id and the name tag's <c>starts_in_s</c>, nulls retained — and the perf readout carries the sync counters.
/// </summary>
public class TravelPayloadTests
{
    /// <summary>
    /// Plan E6 Task 5 [P3]: a follower's row carries <c>follow = {leader, slot}</c>; null (the leader's row is not in the
    /// payload), an absent field, an empty leader, a negative or missing slot are no follow.
    /// </summary>
    [Fact]
    public void TheFollowFieldIsParsed()
    {
        using var doc = JsonDocument.Parse("""
        {"characters":[
          {"name":"A","follow":{"leader":"L","slot":1}},
          {"name":"B","follow":null},
          {"name":"C"},
          {"name":"D","follow":{"leader":"","slot":0}},
          {"name":"E","follow":{"leader":"L","slot":-1}},
          {"name":"F","follow":{"leader":"L"}}]}
        """);
        var rows = CharacterRow.ParseList(doc.RootElement);
        Assert.Equal(new FollowRef("L", 1), rows[0].Follow);
        Assert.All(rows.Skip(1), r => Assert.Null(r.Follow));
        // Review fix round 1 (M4): the key itself marks a follower — null included (the leader's row is not in the
        // payload); only a row without the key is none.
        Assert.Equal(new[] { true, true, false, true, true, true }, rows.Select(r => r.IsFollower).ToArray());
    }

    [Fact]
    public void TheTravelDisplayFieldsAreParsed()
    {
        using var doc = JsonDocument.Parse("""
        {"characters":[{"name":"T","travel":{
        "waypoints":[[0,0],[30,0]],"progress_m":2,"journey_id":"J","starts_in_s":2,"target_id":"L",
        "target_name":"Home","eta_game":"Y0002-D109T14:00:00","eta_hhmm":"14:00","eta_label":"Summer"}}]}
        """);
        var t = CharacterRow.ParseList(doc.RootElement)[0].Travel!;
        Assert.Equal("J", t.JourneyId); Assert.Equal(2d, t.StartsInS); Assert.Equal(2d, t.ProgressM);
        Assert.Equal("L", t.TargetId); Assert.Equal("Home", t.TargetName); Assert.Equal("14:00", t.EtaHhmm);
        Assert.Equal("Summer", t.EtaLabel); Assert.Equal("Y0002-D109T14:00:00", t.EtaGame);
    }

    [Fact]
    public void ReceiptSurvivesTheBootstrapAndPollRootClones()
    {
        using var raw = JsonDocument.Parse("{\"sync\":{\"clock_age_ms\":300,\"build_ms\":200}}");
        var stamp = new MapReceipt(0, 500, 540);
        using var stamped = stamp.Attach(raw.RootElement);
        var clone = stamped.RootElement.Clone();
        Assert.Equal(stamp, MapReceipt.FromMap(clone));
        Assert.Null(MapReceipt.FromMap(raw.RootElement));
    }

    [Fact]
    public void SyncCountersReachPerfReadout()
    {
        var j = PerfReadout.ToJson(new PerfSample(60, 0, 0, 0, 0, 0, 0, 0, 0, 0, Sync: new TravelCounters(6, 7)));
        Assert.Equal(6, j["sync"]!["arrive"]!.GetValue<int>());
        Assert.Equal(7, j["sync"]!["place"]!.GetValue<int>());
        Assert.Null(j["sync"]!["travBack"]);
    }
}
