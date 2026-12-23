using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using System.Text.Json.Nodes;
using AnimaNative.Figures;
using AnimaNative.Tests.Vectors;
using Xunit;
using static AnimaNative.Tests.SceneVectorAdapters;
using static AnimaNative.Tests.ScatterVectorAdapters;

namespace AnimaNative.Tests;

/// <summary>
/// shared/test-vectors/cloth_motion.json against <see cref="ClothMotion"/> (hand derivations:
/// native/tests/Derivations/cloth_motion.md; the Game-Admin preview's port runs the same file).
///
/// <code>
///   vector fn   C#
///   partsOf     ClothParts.Of per name → the part's number
///   build       new ClothMotion(fabric, quad, faces, part, ClothBody.Build(plane, reach 0.12)) → counts
///   run         the same, then per frame body.Pose + Step(mats, shift, 0, 1/60) → OutPoint after the last frame
///   toBind      ClothMotion.Unskin(matrix, point, normal) → {pos, nrm}
/// </code>
/// </summary>
public class ClothMotionVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("cloth_motion"));

    private static Vector3 V(JsonNode? n) => new((float)Num(((JsonArray)n!)[0]), (float)Num(((JsonArray)n!)[1]), (float)Num(((JsonArray)n!)[2]));
    private static Vector3[] Vs(JsonNode? n) => ((JsonArray)n!).Select(V).ToArray();
    private static float[] Fs(JsonNode? n) => ((JsonArray)n!).Select(x => (float)Num(x)).ToArray();
    private static JsonArray J(Vector3 v) => new(v.X, v.Y, v.Z);

    private static (ClothMotion Cloth, ClothBody Body) Build(JsonArray a)
    {
        var quad = a[0];
        var plane = a[1];
        var fab = a[2];
        var rest = Vs(Key(quad, "rest"));
        var cloth = new ClothSkin(rest, Vs(Key(quad, "normals")), new int[rest.Length], Enumerable.Repeat(1f, rest.Length).ToArray(), true);
        var bodyRest = Vs(Key(plane, "rest"));
        var body = ClothBody.Build(bodyRest, Vs(Key(plane, "normals")), new int[bodyRest.Length],
                                   Enumerable.Repeat(1f, bodyRest.Length).ToArray(), rest, 0.12f)!;
        var fabric = ClothFabric.Of("silk", Num(Key(fab, "bend")), Num(Key(fab, "friction")), Num(Key(fab, "drag")), Num(Key(fab, "settle")), Num(Key(fab, "reach")),
            Num(Key(fab, "body_reach")), Num(Key(fab, "sleeve_reach")), Num(Key(fab, "opening_band")), Num(Key(fab, "seam")))!.Value;
        var part = Enum.Parse<ClothPart>(Str(a[3]));
        var faces = ((JsonArray)Key(quad, "faces")!).Select(x => (int)Num(x)).ToArray();
        return (new ClothMotion(fabric, cloth, faces, Enumerable.Repeat(part, rest.Length).ToArray(), body), body);
    }

    private static readonly Dictionary<string, Func<JsonArray, JsonNode?>> Dispatch = new()
    {
        ["partsOf"] = a => new JsonArray(((JsonArray)Arity(a, 1, 1)[0]!).Select(n => (JsonNode)(int)ClothParts.Of(Str(n))).ToArray()),
        ["build"] = a =>
        {
            var (c, _) = Build(Arity(a, 4, 4));
            return new JsonObject { ["particles"] = c.Particles, ["edges"] = c.Edges, ["bends"] = c.BendCount, ["held"] = c.HeldCount };
        },
        ["seamed"] = a =>
        {
            var (c, _) = Build(Arity(a, 4, 4));
            return new JsonArray(Enumerable.Range(0, c.Particles).Select(i => (JsonNode)c.SeamedAt(i)).ToArray());
        },
        ["rooms"] = a =>
        {
            var (c, _) = Build(Arity(a, 4, 4));
            return new JsonArray(Enumerable.Range(0, c.Particles).Select(i => (JsonNode)c.RoomOf(i)).ToArray());
        },
        ["run"] = a =>
        {
            var (c, body) = Build(Arity(a, 5, 5));
            bool first = true;
            foreach (var frame in (JsonArray)a[4]!)
            {
                var mats = Fs(Key(frame, "mats"));
                var shift = V(Key(frame, "shift"));
                body.Pose(mats, shift, first);
                c.Step(mats, shift, 0, 1f / 60);
                first = false;
            }
            return new JsonArray(c.OutPoint.Select(p => (JsonNode)J(p)).ToArray());
        },
        ["toBind"] = a =>
        {
            var (p, n) = ClothMotion.Unskin(Fs(Arity(a, 3, 3)[0]), V(a[1]), V(a[2]));
            return new JsonObject { ["pos"] = J(p), ["nrm"] = J(n) };
        },
    };

    public static TheoryData<string> Cases => VectorFile.Labels("cloth_motion");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(Dispatch));

    [Fact]
    public void FabricOutOfRangeIsRefused()
    {
        Assert.Null(ClothFabric.Of("x", 1.5, 0.2, 1, 25, 0.03, 0.01, 0.01, 0, 0));
        Assert.Null(ClothFabric.Of("x", 0.2, null, 1, 25, 0.03, 0.01, 0.01, 0, 0));
        Assert.Null(ClothFabric.Of("x", 0.2, 0.2, -1, 25, 0.03, 0.01, 0.01, 0, 0));
        Assert.Null(ClothFabric.Of("x", 0.2, 0.2, 1, 25, null, 0.01, 0.01, 0, 0));
        Assert.Null(ClothFabric.Of("x", 0.2, 0.2, 1, 25, 0, 0.01, 0.01, 0, 0));
        Assert.Null(ClothFabric.Of("x", 0.2, 0.2, 1, 25, 0.03, -0.01, 0.01, 0, 0));
        Assert.Null(ClothFabric.Of("x", 0.2, 0.2, 1, 25, 0.03, 0.01, 0.01, null, 0));
        Assert.Null(ClothFabric.Of("x", 0.2, 0.2, 1, 25, 0.03, 0.01, 0.01, 0, 1.5));
        Assert.Null(ClothFabric.Of("x", 0.2, 0.2, 1, 25, 0.03, 0.01, 0.01, 0, null));
        Assert.NotNull(ClothFabric.Of("silk", 0.15, 0.2, 1.2, 25, 0.03, 0, 0.01, 0.05, 0));
    }
}
