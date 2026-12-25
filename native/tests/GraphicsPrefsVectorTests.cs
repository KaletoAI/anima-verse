using System;
using System.Collections.Generic;
using System.Text.Json.Nodes;
using AnimaNative.Overview;
using AnimaNative.Tests.Vectors;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// shared/test-vectors/graphics_prefs.json against the C# port <see cref="GraphicsPrefs"/> (hand derivations:
/// scripts/smoke_graphics_prefs.mjs; TS source: hud/src/game/prefs.ts).
///
/// <code>
///   TS fn                     C#                                     shape translation
///   loadGraphicsPrefs         GraphicsPrefs.Load                     string | null; → {antiAliasing, shadows}
///   checkGraphicsPrefs        GraphicsPrefs.Check                    two raw JSON values; → {ok, prefs} | {ok, error}
///   saveGraphicsPrefs         GraphicsPrefs.Save                     {antiAliasing, shadows} → GraphicsPrefs
///   msaaSamplesOf             GraphicsPrefs.MsaaSamplesOf
///   browserAntialias          GraphicsPrefs.BrowserAntialias         {antiAliasing, shadows} → GraphicsPrefs
///   pickBrowserAntiAliasing   GraphicsPrefs.PickBrowserAntiAliasing
///   graphicsPrefsConstants    Key / Levels / Defaults                the smoke adapter's {key, levels, defaults}
/// </code>
/// </summary>
public class GraphicsPrefsVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("graphics_prefs"));

    private static readonly Dictionary<string, Func<JsonArray, JsonNode?>> Dispatch = new()
    {
        ["autoRenderScale"] = a => JsonValue.Create(GraphicsPrefs.AutoRenderScale(a[0]!.GetValue<double>(), a[1]!.GetValue<double>())),
        ["effectiveRenderScale"] = a => JsonValue.Create(GraphicsPrefs.EffectiveRenderScale(GraphicsPrefs.RenderScaleOf(a[0]), a[1]!.GetValue<double>(), a[2]!.GetValue<double>())),
        ["loadGraphicsPrefs"] = a => PrefsJson(GraphicsPrefs.Load(a[0]?.GetValue<string>())),
        ["checkGraphicsPrefs"] = a => CheckJson(GraphicsPrefs.Check(a[0], a[1], a.Count > 2 ? a[2] : null,
            a.Count > 3 ? a[3] : null, a.Count > 4 ? a[4] : null, a.Count > 5 ? a[5] : null, a.Count > 6 ? a[6] : null,
            a.Count > 7 ? a[7] : null, a.Count > 8 ? a[8] : null, a.Count > 9 ? a[9] : null, a.Count > 10 ? a[10] : null, a.Count > 11 ? a[11] : null,
            a.Count > 12 ? a[12] : null, a.Count > 13 ? a[13] : null)),
        ["lightBudgetCapOf"] = a => JsonValue.Create(GraphicsPrefs.LightBudgetCapOf(a[0]!.GetValue<string>())),
        ["saveGraphicsPrefs"] = a => JsonValue.Create(GraphicsPrefs.Save(Prefs(a[0]))),
        ["msaaSamplesOf"] = a => JsonValue.Create(GraphicsPrefs.MsaaSamplesOf(a[0]!.GetValue<string>())),
        ["browserAntialias"] = a => JsonValue.Create(GraphicsPrefs.BrowserAntialias(Prefs(a[0]))),
        ["pickBrowserAntiAliasing"] = a => JsonValue.Create(GraphicsPrefs.PickBrowserAntiAliasing(
            a[0]!.GetValue<bool>(), a[1]!.GetValue<string>())),
        ["graphicsPrefsConstants"] = _ =>
        {
            var levels = new JsonArray();
            foreach (var l in GraphicsPrefs.Levels) levels.Add(l);
            return new JsonObject { ["key"] = GraphicsPrefs.Key, ["levels"] = levels, ["defaults"] = PrefsJson(GraphicsPrefs.Defaults) };
        },
    };

    /// <summary>A vector's TS <c>GraphicsPrefs</c> object (always well-formed in the file).</summary>
    private static GraphicsPrefs Prefs(JsonNode? node)
    {
        return GraphicsPrefs.Load(node!.ToJsonString());
    }

    private static JsonObject PrefsJson(GraphicsPrefs p) => JsonNode.Parse(GraphicsPrefs.Save(p))!.AsObject();

    private static JsonObject CheckJson(GraphicsPrefsCheck c) => c.Prefs is { } p
        ? new JsonObject { ["ok"] = true, ["prefs"] = PrefsJson(p) }
        : new JsonObject { ["ok"] = false, ["error"] = c.Error };

    public static TheoryData<string> Cases => VectorFile.Labels("graphics_prefs");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(Dispatch));

    /// <summary>What the scene stores reads back as the same prefs (save ∘ load is the identity on every pair).</summary>
    [Fact]
    public void SaveLoadRoundTrip()
    {
        foreach (var aa in GraphicsPrefs.Levels)
            foreach (var on in new[] { true, false })
            foreach (var scale in GraphicsPrefs.RenderScales)
            foreach (var water in new[] { true, false })
            foreach (var lamps in new[] { true, false })
            foreach (var fog in new[] { true, false })
            foreach (var cloth in new[] { true, false })
            foreach (var vegetation in new[] { true, false })
            foreach (var ambient in new[] { true, false })
            foreach (var ground in new[] { true, false })
            foreach (var light in GraphicsPrefs.LightLevels)
            foreach (var rain in GraphicsPrefs.RainLevels)
            foreach (var moving in new[] { true, false })
            {
                var p = new GraphicsPrefs(aa, on, scale, water, lamps, fog, cloth, vegetation, ambient, ground, light, rain, moving);
                Assert.Equal(p, GraphicsPrefs.Load(GraphicsPrefs.Save(p)));
            }
        foreach (var gb in GraphicsPrefs.CacheSizesGb)
            Assert.Equal(gb * 1073741824L, GraphicsPrefs.Load(GraphicsPrefs.Save(GraphicsPrefs.Defaults with { CacheGb = gb })).CacheBytes);
        Assert.Equal(AnimaNative.Cache.DiskCache.DefaultLimitBytes, GraphicsPrefs.Defaults.CacheBytes);
    }
}
