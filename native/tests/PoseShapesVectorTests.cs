using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using AnimaNative.Figures;
using AnimaNative.Overview;
using AnimaNative.Tests.Vectors;
using Xunit;
using static AnimaNative.Tests.SceneVectorAdapters;
using static AnimaNative.Tests.ScatterVectorAdapters;

namespace AnimaNative.Tests;

/// <summary>
/// shared/test-vectors/pose_shapes.json against <see cref="PoseShapes"/> (hand derivations: the docstring of
/// scripts/smoke_pose_shapes.mjs, which replays the same file through packages/scene-render/src/poseShapes.ts).
///
/// <code>
///   vector fn    C#
///   influences   PoseShapes.Influences(features, samples, sigma) → {target: weight}
///   valid        PoseShapesPayload.Parse(payload) is not null
///   pose         PoseShapeBlend.Bind on the rig {name, parent, at, turn} (world bind) and a mesh with these morph
///                targets, the joints turned about model axes, Update → {features, weights}; null = not bound
/// </code>
/// </summary>
public class PoseShapesVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("pose_shapes"));

    private static V3 V(JsonNode? n) => new(Num(((JsonArray)n!)[0]), Num(((JsonArray)n!)[1]), Num(((JsonArray)n!)[2]));
    private static Quat Turn(JsonNode? n) => n is JsonArray t ? Quat.FromAxisAngle(V(t[0]), Num(t[1]) * Math.PI / 180) : Quat.Identity;
    private static readonly V3 One = new(1, 1, 1);

    private sealed record Rig(string[] Names, int[] Parents, Affine[] Bind, Quat[] BindTurn);

    private static Rig RigOf(JsonNode? node)
    {
        var bones = ((JsonArray)node!).ToArray();
        var turns = bones.Select(b => Turn(Key(b, "turn"))).ToArray();
        return new Rig(bones.Select(b => Str(Key(b, "name"))).ToArray(), bones.Select(b => Key(b, "parent") is { } p ? (int)Num(p) : -1).ToArray(),
                       bones.Select((b, i) => RigMath.Compose(V(Key(b, "at")), turns[i], One)).ToArray(), turns);
    }

    private static PoseShapeBlend? BlendOf(Rig rig, JsonNode? payload, string[] morphs, PoseShapeJoints table)
        => PoseShapeBlend.Bind(PoseShapesPayload.Parse(payload)!, t => Array.IndexOf(morphs, t),
                               Enumerable.Range(0, rig.Names.Length).ToDictionary(i => BoneNames.Norm(rig.Names[i]), i => (i, RigMath.Inverse(rig.Bind[i]))), table);

    /// <summary>The world matrices of the rig with joints turned about MODEL axes (local' = local · B⁻¹ · Q · B) under a root.</summary>
    private static Affine[] Pose(Rig rig, JsonNode? pose)
    {
        var root = Key(pose, "root") is { } r ? RigMath.Compose(V(Key(r, "at")), Turn(Key(r, "turn")), One * Num(Key(r, "scale"))) : Affine.Identity;
        var world = new Affine[rig.Names.Length];
        for (int i = 0; i < world.Length; i++)
        {
            var local = rig.Parents[i] < 0 ? rig.Bind[i] : RigMath.Inverse(rig.Bind[rig.Parents[i]]).Times(rig.Bind[i]);
            foreach (var t in (JsonArray)Key(pose, "turns")!)
                if ("mixamorig:" + Str(((JsonArray)t!)[0]) == rig.Names[i])
                    local = local.Times(RigMath.Compose(default, rig.BindTurn[i].Inverse() * Quat.FromAxisAngle(V(((JsonArray)t)[1]), Num(((JsonArray)t)[2]) * Math.PI / 180) * rig.BindTurn[i], One));
            world[i] = (rig.Parents[i] < 0 ? root : world[rig.Parents[i]]).Times(local);
        }
        return world;
    }

    private static PoseShapeSample[] Samples(JsonNode? n) => ((JsonArray)n!).Select(s => new PoseShapeSample(
        Str(Key(s, "pose")), StrOrNull(Key(s, "target")), ((JsonArray)Key(s, "dirs")!).Select(V).ToArray())).ToArray();

    private static void Fill(PoseShapeJoints table, Affine[] world)
    {
        for (int i = 0; i < table.Bones.Count; i++) table.Pose[i] = world[table.Bones[i]];
    }

    private static readonly Dictionary<string, Func<JsonArray, JsonNode?>> Dispatch = new()
    {
        ["influences"] = a =>
        {
            var got = PoseShapes.Influences(((JsonArray)Arity(a, 3, 3)[0]!).Select(V).ToArray(), Samples(a[1]), Num(a[2]));
            return new JsonObject(got.Select(kv => KeyValuePair.Create(kv.Key, (JsonNode?)kv.Value)));
        },
        ["valid"] = a => PoseShapesPayload.Parse(Arity(a, 1, 1)[0]) is not null,
        ["pose"] = a =>
        {
            var rig = RigOf(Arity(a, 4, 4)[0]);
            var morphs = ((JsonArray)a[2]!).Select(Str).ToArray();
            var table = new PoseShapeJoints();
            if (BlendOf(rig, a[1], morphs, table) is not { } blend) return null;
            Fill(table, Pose(rig, a[3]));
            blend.Update(table.Pose);
            var weights = new JsonObject();
            for (int m = 0; m < morphs.Length; m++) weights[morphs[m]] = Array.IndexOf(blend.Morphs, m) is >= 0 and var k ? blend.Weights[k] : 0;
            var features = Enumerable.Range(0, blend.Groups).Select(g => (JsonNode)new JsonArray(blend.Features(g).Select(f => (JsonNode)new JsonArray(f.X, f.Y, f.Z)).ToArray()));
            return new JsonObject { ["features"] = new JsonArray(features.ToArray()), ["weights"] = weights };
        },
    };

    public static TheoryData<string> Cases => VectorFile.Labels("pose_shapes");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(Dispatch));

    /// <summary>1000 steps of 1e-5 (0.01 in all): written about every tenth step, never 1e-4 or more behind; 0 always lands.</summary>
    [Fact]
    public void ASlowChangeIsWrittenInStepsAndNeverDrifts()
    {
        float written = 0.5f;
        int writes = 0;
        for (int i = 1; i <= 1000; i++)
        {
            float now = 0.5f + i * 1e-5f;
            if (PoseShapes.Due(written, now)) { written = now; writes++; }
            Assert.True(Math.Abs(now - written) < PoseShapes.WriteStep);
        }
        Assert.InRange(writes, 85, 100);
        Assert.False(PoseShapes.Due(0.5f, 0.5f));
        Assert.False(PoseShapes.Due(0, 5e-5f));
        Assert.True(PoseShapes.Due(5e-5f, 0));
        Assert.False(PoseShapes.Due(0, 0));
    }

    [Fact]
    public void AMalformedDirectionIsRefused()
    {
        JsonNode Payload(string dirs) => JsonNode.Parse("{\"version\":2,\"targets\":[\"t\"],\"groups\":[{\"frame\":\"Hips\",\"sigma\":0.5,"
            + "\"segments\":[[\"A\",\"B\"]],\"samples\":[{\"pose\":\"p\",\"target\":\"t\",\"dirs\":" + dirs + "}]}]}")!;
        Assert.NotNull(PoseShapesPayload.Parse(Payload("[[0,1,0]]")));
        Assert.Null(PoseShapesPayload.Parse(Payload("[[0,1]]")));
        Assert.Null(PoseShapesPayload.Parse(Payload("[[0,\"1\",0]]")));
        Assert.Null(PoseShapesPayload.Parse(Payload("[null]")));
    }

    /// <summary>Two garments ask for the same joints: each is read once per figure and frame. An update allocates nothing.</summary>
    [Fact]
    public void JointsAreSharedAndAnUpdateAllocatesNothing()
    {
        var c = File.Value.Case("[7c] the spine leaned 30 degrees changes nothing");
        var args = File.Value.ResolveArgs(c);
        var rig = RigOf(args[0]);
        var table = new PoseShapeJoints();
        var a = BlendOf(rig, args[1], new[] { "sit", "arms_down_l" }, table)!;
        var b = BlendOf(rig, args[1], new[] { "sit" }, table)!;
        Assert.Equal(11, table.Bones.Count);   // the hips, 2 × 3 leg joints, the spine, 3 arm joints
        Fill(table, Pose(rig, args[3]));
        var pose = table.Pose;
        a.Update(pose);
        long before = GC.GetAllocatedBytesForCurrentThread();
        for (int i = 0; i < 100; i++) { a.Update(pose); b.Update(pose); }
        Assert.Equal(0, GC.GetAllocatedBytesForCurrentThread() - before);
        Assert.Equal(a.Weights[0], b.Weights[0]);
    }
}
