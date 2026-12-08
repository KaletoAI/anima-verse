using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using AnimaNative.Api;

namespace AnimaNative.Check;

public sealed partial class FixtureSource
{
    private JsonElement _positionSteps;
    private int _positionStep;
    public List<PositionReport> PositionRequests { get; } = new();

    /// <summary>Task 50 / E7-T5: choose the Task 46 table explicitly; exhausted/unknown/mismatched writes fail.</summary>
    public void SelectPositionScenario(string name)
    {
        using var doc = JsonDocument.Parse(File.ReadAllBytes(PathOf("pos_answers.json")));
        _positionSteps = doc.RootElement.GetProperty("scenarios").GetProperty(name).Clone();
        _positionStep = 0; PositionRequests.Clear();
    }

    public Task<PositionAnswer> ReportPositionAsync(PositionReport report, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        if (_positionSteps.ValueKind != JsonValueKind.Array || _positionStep >= _positionSteps.GetArrayLength())
            throw new InvalidOperationException("Position fixture scenario absent or exhausted");
        // Plan E4: every report names why it goes; a missing or unknown reason fails every check that writes.
        if (report.reason is not ("stop" or "room" or "action" or "tick" or "location"))
            throw new InvalidOperationException($"Position report without a known reason: '{report.reason}'");
        var step = _positionSteps[_positionStep];
        // The Task 46 table fixes points/stamps; facing depends on the rendered fixture frame.
        // Task 90's resume checks assert exact facing separately, including the real HTTP serializer. The walking
        // direction (`dir`, omitted while unknown) depends on the rendered motion the same way.
        var pointRequest = JsonSerializer.SerializeToNode(report)!.AsObject();
        pointRequest.Remove("yaw"); pointRequest.Remove("dir");
        if (step.GetProperty("method").GetString() != "POST" || step.GetProperty("path").GetString() != "/play/pos"
            || (report.yaw is { } yaw && (!double.IsFinite(yaw) || Math.Abs(yaw) > Math.PI))
            || (report.dir is { } dir && (!double.IsFinite(dir) || Math.Abs(dir) > Math.PI))
            || !JsonNode.DeepEquals(pointRequest, JsonNode.Parse(step.GetProperty("request").GetRawText())))
            throw new InvalidOperationException("Position fixture request does not match step " + _positionStep);
        _positionStep++; PositionRequests.Add(report);
        return Task.FromResult(new PositionAnswer(step.GetProperty("status").GetInt32(), step.GetProperty("body").Clone()));
    }
}
