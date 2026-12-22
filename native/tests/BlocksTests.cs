using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using AnimaNative.Bench;
using AnimaNative.Gltf;
using AnimaNative.Scatter;
using AnimaNative.World;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>Paket 5 stage 4: the tiers of a backdrop building, the bench quarter and the sharing of materials by content.</summary>
public class BlocksTests
{
    private static readonly ScatterLodCfg Default = WorldPropMath.LodCfg(ScatterLod.Defaults);

    /// <summary>Full below 60, low below 150, far beyond; a shown tier is kept 10 % longer (66, 165); nothing hides.</summary>
    [Theory]
    [InlineData(59, 1, 0)] [InlineData(61, 1, 1)] [InlineData(65, 0, 0)] [InlineData(67, 0, 1)]
    [InlineData(149, 3, 1)] [InlineData(151, 3, 3)] [InlineData(164, 1, 1)] [InlineData(166, 1, 3)] [InlineData(9000, 3, 3)]
    public void BuildingTiers(double dist, byte prev, byte tier) => Assert.Equal(tier, WorldPropMath.BuildingTier(dist, prev, Default));

    /// <summary>The detail distance moves the lines, clamped to half and twice: a tenth of it still shows full at 29 m, ten
    /// times it shows the far picture from 300 m.</summary>
    [Fact]
    public void DetailDistanceMovesTheLines()
    {
        var tiny = new ScatterLodCfg(Default.NearM / 10, Default.FarM / 10, Default.CullM / 10);
        var huge = new ScatterLodCfg(Default.NearM * 10, Default.FarM * 10, Default.CullM * 10);
        Assert.Equal(0, WorldPropMath.BuildingTier(29, 1, tiny));
        Assert.Equal(1, WorldPropMath.BuildingTier(31, 1, tiny));
        Assert.Equal(1, WorldPropMath.BuildingTier(299, 3, huge));
        Assert.Equal(3, WorldPropMath.BuildingTier(301, 3, huge));
    }

    /// <summary>9 × 6 plots less the four in the middle are 50; the nearest stands (0 | 48, 26) … away from the drive's start:
    /// columns 4 and 5 (x 0 and 48) are free in the two middle rows (z ±26).</summary>
    [Fact]
    public void Quarter()
    {
        var plots = BenchBlocks.Plots(100, 200);
        Assert.Equal(BenchBlocks.Count, plots.Count);
        Assert.Equal((100 - 192.0, 200 - 130.0), plots[0]);
        Assert.Equal((100 + 192.0, 200 + 130.0), plots[^1]);
        Assert.DoesNotContain(plots, p => Math.Abs(p.Z - 200) < 30 && p.X >= 100 && p.X <= 148);
        using var none = JsonDocument.Parse("""{"world_props":[{"id":"p","x":0,"z":0}]}""");
        Assert.Empty(BenchBlocks.Copies(none.RootElement, 0, 0));
    }

    private static byte[] Glb(string materials, params string[] images)
    {
        var bin = new List<byte>();
        var views = new JsonArray();
        var list = new JsonArray();
        var textures = new JsonArray();
        foreach (var image in images)
        {
            var raw = Encoding.ASCII.GetBytes(image);
            views.Add(new JsonObject { ["buffer"] = 0, ["byteOffset"] = bin.Count, ["byteLength"] = raw.Length });
            list.Add(new JsonObject { ["bufferView"] = views.Count - 1, ["mimeType"] = "image/png" });
            textures.Add(new JsonObject { ["source"] = list.Count - 1 });
            bin.AddRange(raw);
            while (bin.Count % 4 != 0) bin.Add(0);
        }
        var root = new JsonObject { ["materials"] = JsonNode.Parse(materials), ["bufferViews"] = views, ["images"] = list, ["textures"] = textures };
        var json = Encoding.UTF8.GetBytes(root.ToJsonString());
        int padded = (json.Length + 3) & ~3;
        return BitConverter.GetBytes(0x46546C67u).Concat(BitConverter.GetBytes(2u)).Concat(BitConverter.GetBytes(28 + padded + bin.Count))
            .Concat(BitConverter.GetBytes(padded)).Concat(BitConverter.GetBytes(0x4E4F534Au)).Concat(json)
            .Concat(Enumerable.Repeat((byte)' ', padded - json.Length)).Concat(BitConverter.GetBytes(bin.Count))
            .Concat(BitConverter.GetBytes(0x004E4942u)).Concat(bin).ToArray();
    }

    private static JsonNode Json(byte[] glb) => JsonNode.Parse(Encoding.UTF8.GetString(glb, 20, BitConverter.ToInt32(glb, 12)))!;

    private const string Wall = """{"name":"wall","pbrMetallicRoughness":{"baseColorTexture":{"index":IDX}}}""";
    private const string Roof = """{"name":"roof","normalTexture":{"index":IDX}}""";

    /// <summary>The same wall stands in two files at different texture indices: one key. A different image: another key.</summary>
    [Fact]
    public void KeysFollowTheContent()
    {
        var (_, one) = GlbShare.Strip(Glb($"[{Wall.Replace("IDX", "0")}]", "bricks"), _ => false);
        var (_, two) = GlbShare.Strip(Glb($"[{Wall.Replace("IDX", "1")}]", "tiles", "bricks"), _ => false);
        var (_, other) = GlbShare.Strip(Glb($"[{Wall.Replace("IDX", "0")}]", "tiles"), _ => false);
        Assert.Equal(one[0], two[0]);
        Assert.NotEqual(one[0], other[0]);
    }

    /// <summary>A known wall loses its texture and the file its image; the roof's image moves from index 1 to 0. Nothing
    /// known = the same bytes.</summary>
    [Fact]
    public void KnownMaterialsLoseTheirImages()
    {
        var glb = Glb($"[{Wall.Replace("IDX", "0")},{Roof.Replace("IDX", "1")}]", "bricks", "waves");
        var (same, keys) = GlbShare.Strip(glb, _ => false);
        Assert.Same(glb, same);
        var root = Json(GlbShare.Strip(glb, k => k == keys[0]).Glb);
        Assert.Null(root["materials"]![0]!["pbrMetallicRoughness"]!["baseColorTexture"]);
        Assert.Equal(0, (int)root["materials"]![1]!["normalTexture"]!["index"]!);
        Assert.Equal(1, (int)Assert.Single(root["images"]!.AsArray())!["bufferView"]!);
        var bare = Json(GlbShare.Strip(glb, _ => true).Glb);
        Assert.Null(bare["images"]);
        Assert.Null(bare["textures"]);
    }
}
