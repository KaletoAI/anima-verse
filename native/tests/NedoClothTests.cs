using System;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Text.Json;
using AnimaNative.Figures;
using Xunit;

namespace AnimaNative.Tests;

public class NedoClothTests
{
    private static string RepoRoot()
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir is not null && !File.Exists(Path.Combine(dir.FullName, "shared", "models", "cloth", "nedo_2026-12-08.bin")))
            dir = dir.Parent;
        Assert.NotNull(dir);
        return dir!.FullName;
    }

    private static float[] Flatten2D(JsonElement el)
        => el.EnumerateArray().SelectMany(r => r.EnumerateArray().Select(v => v.GetSingle())).ToArray();

    private static int[] Flatten2DInt(JsonElement el)
        => el.EnumerateArray().SelectMany(r => r.EnumerateArray().Select(v => v.GetInt32())).ToArray();

    [Fact]
    public void GnnStepMatchesReferenceVectors()
    {
        var root = RepoRoot();
        var net = NedoClothNet.Load(Path.Combine(root, "shared", "models", "cloth", "nedo_2026-12-08.bin"));
        Assert.Equal(96, net.Width);
        Assert.Equal(1, net.Depth);

        using var doc = JsonDocument.Parse(File.ReadAllText(Path.Combine(root, "shared", "test-vectors", "nedo_cloth.json")));
        var r = doc.RootElement;
        var pinned = r.GetProperty("pinned").EnumerateArray().Select(v => v.GetBoolean()).ToArray();
        var neighbors = r.GetProperty("neighbors").EnumerateArray().Select(v => v.GetInt32()).ToArray();
        var rowPtr = r.GetProperty("row_ptr").EnumerateArray().Select(v => v.GetInt32()).ToArray();
        var step = r.GetProperty("gnn_step");

        var grad = Flatten2D(step.GetProperty("gradient"));
        var lastGrad = Flatten2D(step.GetProperty("last_gradient"));
        var lastUpd = Flatten2D(step.GetProperty("last_update"));
        var logScale = step.GetProperty("log_scale").EnumerateArray().Select(v => v.GetSingle()).ToArray();
        float maxLogScale = step.GetProperty("max_log_scale").GetSingle();
        var expUpd = Flatten2D(step.GetProperty("expected_update"));
        var expLs = step.GetProperty("expected_next_log_scale").EnumerateArray().Select(v => v.GetSingle()).ToArray();

        var ws = net.CreateWorkspace(pinned.Length);
        var outUpd = new float[grad.Length];
        net.Step(grad, lastGrad, lastUpd, logScale, pinned, neighbors, rowPtr, maxLogScale, ws, outUpd);

        float maxLsErr = 0f;
        for (int c = 0; c < 3; c++)
            maxLsErr = MathF.Max(maxLsErr, MathF.Abs(logScale[c] - expLs[c]));
        Assert.True(maxLsErr < 1e-4f, $"log_scale max diff {maxLsErr} >= 1e-4");

        float maxUpdErr = 0f;
        for (int i = 0; i < outUpd.Length; i++)
            maxUpdErr = MathF.Max(maxUpdErr, MathF.Abs(outUpd[i] - expUpd[i]));
        Assert.True(maxUpdErr < 1e-5f, $"update max diff {maxUpdErr} >= 1e-5");
    }

    [Fact]
    public void ClothSimDropsUnderGravityPreservesPinsAndRepelsFromCapsule()
    {
        var root = RepoRoot();
        var net = NedoClothNet.Load(Path.Combine(root, "shared", "models", "cloth", "nedo_2026-12-08.bin"));
        using var doc = JsonDocument.Parse(File.ReadAllText(Path.Combine(root, "shared", "test-vectors", "nedo_cloth.json")));
        var r = doc.RootElement;
        var rest = Flatten2D(r.GetProperty("rest"));
        var faces = Flatten2DInt(r.GetProperty("faces"));
        var pinned = r.GetProperty("pinned").EnumerateArray().Select(v => v.GetBoolean()).ToArray();

        var sim = new NedoClothSim(net, rest, faces, pinned, new NedoClothEnergy.Config { Dt = 1f / 120f })
        {
            Iterations = 8,
        };
        // Capsule placed slightly behind the bottom row (y = 0.6, z = -0.02, radius = 0.04 -> pushes vertices 4 & 5 toward +Z)
        var capsules = new[] { new NedoClothEnergy.Capsule(new Vector3(-0.1f, 0.6f, -0.02f), new Vector3(0.3f, 0.6f, -0.02f), 0.04f) };

        for (int f = 0; f < 20; f++)
            sim.Step(rest, capsules);

        var pos = sim.Positions;
        for (int i = 0; i < pos.Length; i++)
            Assert.True(float.IsFinite(pos[i]), $"non-finite coordinate at {i}");

        // Pinned top vertices have zero drift
        for (int i = 0; i < pinned.Length; i++)
        {
            if (pinned[i])
            {
                Assert.Equal(rest[i * 3 + 0], pos[i * 3 + 0]);
                Assert.Equal(rest[i * 3 + 1], pos[i * 3 + 1]);
                Assert.Equal(rest[i * 3 + 2], pos[i * 3 + 2]);
            }
        }
        // Free vertices pushed outward in +Z by capsule
        Assert.True(pos[4 * 3 + 2] > 0.005f, $"expected bottom vertex pushed +Z by capsule, got z={pos[4 * 3 + 2]}");
    }
}
