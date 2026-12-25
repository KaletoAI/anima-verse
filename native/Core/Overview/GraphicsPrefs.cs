using System;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace AnimaNative.Overview;

/// <summary>
/// What <see cref="GraphicsPrefs.Check"/> answers: either the finished prefs, or WHICH field was refused —
/// <c>"antiAliasing"</c> (checked first) or <c>"shadows"</c>. The TS <c>GraphicsPrefsCheck</c> union.
/// </summary>
public readonly record struct GraphicsPrefsCheck(GraphicsPrefs? Prefs, string? Error)
{
    public bool Ok => Prefs is not null;
}

/// <summary>
/// Port of the graphics prefs of hud/src/game/prefs.ts (Task 26d, the menu's Graphics tab): the anti-aliasing
/// level (<c>"off"</c> / <c>"2x"</c> / <c>"4x"</c>), sun shadows and render resolution, and the feature switches (water
/// mirrors, lamp lights, fog &amp; horizon — which also carries the procedural sky —, cloth physics, vegetation shadows and
/// ambient shading = SSAO, ground detail = slope rock, relief normals and macro variation; moving scenery = Paket 6's screens and holograms), and the size of the disk cache. Stored under <see cref="Key"/>
/// (the HUD's localStorage, mirrored to <c>user://hud_storage.json</c>); the scene reads it at start with
/// <see cref="Load"/> and takes every change from the HUD's <c>applyGraphicsPrefs</c> through <see cref="Check"/>,
/// so a malformed message leaves the picture alone. Vectors: shared/test-vectors/graphics_prefs.json.
/// </summary>
public readonly record struct GraphicsPrefs(string AntiAliasing, bool Shadows, double? RenderScale = null,
    bool WaterMirrors = true, bool LampLights = true, bool FogHorizon = true, bool ClothPhysics = false,
    bool VegetationShadows = true, bool AmbientShading = true, bool GroundDetail = true, string LightLevel = "high",
    string RainLevel = "full", bool MovingScenery = true, int CacheGb = 8)
{
    /// <summary>The size of the disk cache in GiB, in menu order (<c>CACHE_SIZES_GB</c>).</summary>
    public static readonly int[] CacheSizesGb = { 4, 8, 12, 20 };

    /// <summary><c>cacheGbOf</c>: an offered size as a JSON number, else 8.</summary>
    private static int CacheGbOf(JsonNode? node)
        => node is JsonValue v && v.GetValueKind() == JsonValueKind.Number && v.TryGetValue<double>(out var gb)
            && Array.FindIndex(CacheSizesGb, s => s == gb) is >= 0 and var i ? CacheSizesGb[i] : 8;

    /// <summary><see cref="CacheGb"/> in bytes.</summary>
    public long CacheBytes => (long)CacheGb << 30;

    /// <summary>Paket 4: the "Rain" option, in menu order (<c>RAIN_LEVELS</c>; what each draws: <see cref="Sky.RainLevel.Of"/>).</summary>
    public static readonly string[] RainLevels = { "off", "simple", "full" };

    /// <summary><c>rainLevelOf</c>: an exact level string, else null.</summary>
    private static string? RainLevelOf(JsonNode? node)
        => node is JsonValue v && v.GetValueKind() == JsonValueKind.String && Array.IndexOf(RainLevels, v.GetValue<string>()) >= 0
            ? v.GetValue<string>() : null;

    /// <summary>Paket 3: the "Lights" option, in menu order (<c>LIGHT_LEVELS</c>).</summary>
    public static readonly string[] LightLevels = { "low", "medium", "high" };

    /// <summary><c>lightLevelOf</c>: an exact level string, else null.</summary>
    private static string? LightLevelOf(JsonNode? node)
        => node is JsonValue v && v.GetValueKind() == JsonValueKind.String && Array.IndexOf(LightLevels, v.GetValue<string>()) >= 0
            ? v.GetValue<string>() : null;

    /// <summary><c>lightBudgetCapOf</c>: the cap a level puts on the world's <c>light_budget</c> — low 6, medium 16, high 32.</summary>
    public static int LightBudgetCapOf(string level) => level switch { "low" => 6, "medium" => 16, _ => 32 };

    /// <summary><c>GRAPHICS_PREFS_KEY</c>.</summary>
    public const string Key = "av3d.view.graphics.v1";

    /// <summary><c>ANTI_ALIASING_LEVELS</c>, in menu order.</summary>
    public static readonly string[] Levels = { "off", "2x", "4x" };

    /// <summary><c>DEFAULT_GRAPHICS_PREFS</c>: 2× (4× costs ~6 ms/frame on the iGPU it was measured on), shadows on.</summary>
    public static readonly GraphicsPrefs Defaults = new("2x", true);

    /// <summary><c>antiAliasingOf</c>: a JSON string that is exactly one of the levels (case-sensitive), else null.</summary>
    private static string? LevelOf(JsonNode? node)
        => node is JsonValue v && v.GetValueKind() == JsonValueKind.String && Array.IndexOf(Levels, v.GetValue<string>()) >= 0
            ? v.GetValue<string>() : null;

    /// <summary><c>flag</c>: a real JSON boolean, else null (the string "false" and 0 are not one).</summary>
    private static bool? FlagOf(JsonNode? node)
        => node is JsonValue v && v.GetValueKind() is JsonValueKind.True or JsonValueKind.False ? v.GetValue<bool>() : null;

    /// <summary>
    /// <c>checkGraphicsPrefs(antiAliasing, shadows)</c>: values from outside (a bridge message) → the prefs, or the
    /// refused field. The level is checked first; missing or invalid renderScale defaults to auto.
    /// </summary>
    public static GraphicsPrefsCheck Check(JsonNode? antiAliasing, JsonNode? shadows, JsonNode? renderScale = null,
        JsonNode? waterMirrors = null, JsonNode? lampLights = null, JsonNode? fogHorizon = null, JsonNode? clothPhysics = null,
        JsonNode? vegetationShadows = null, JsonNode? ambientShading = null, JsonNode? groundDetail = null, JsonNode? lightLevel = null,
        JsonNode? rainLevel = null, JsonNode? movingScenery = null, JsonNode? cacheGb = null)
    {
        if (LevelOf(antiAliasing) is not { } aa) return new GraphicsPrefsCheck(null, "antiAliasing");
        if (FlagOf(shadows) is not { } on) return new GraphicsPrefsCheck(null, "shadows");
        return new GraphicsPrefsCheck(new GraphicsPrefs(aa, on, RenderScaleOf(renderScale),
            FlagOf(waterMirrors) ?? true, FlagOf(lampLights) ?? true, FlagOf(fogHorizon) ?? true,
            FlagOf(clothPhysics) ?? false, FlagOf(vegetationShadows) ?? true, FlagOf(ambientShading) ?? true,
            FlagOf(groundDetail) ?? true, LightLevelOf(lightLevel) ?? "high", RainLevelOf(rainLevel) ?? "full",
            FlagOf(movingScenery) ?? true, CacheGbOf(cacheGb)), null);
    }

    /// <summary>
    /// <c>loadGraphicsPrefs(raw)</c>: the stored string → complete prefs; never throws. Field by field — a bad level
    /// does not switch the shadows back on. Not JSON, not an object, an array, null: the defaults.
    /// </summary>
    public static GraphicsPrefs Load(string? raw)
    {
        if (string.IsNullOrEmpty(raw)) return Defaults;
        JsonNode? parsed;
        try
        {
            parsed = JsonNode.Parse(raw);
        }
        catch (JsonException)
        {
            return Defaults;
        }
        if (parsed is not JsonObject p) return Defaults;
        return new GraphicsPrefs(LevelOf(p["antiAliasing"]) ?? Defaults.AntiAliasing, FlagOf(p["shadows"]) ?? Defaults.Shadows, RenderScaleOf(p["renderScale"]),
            FlagOf(p["waterMirrors"]) ?? true, FlagOf(p["lampLights"]) ?? true, FlagOf(p["fogHorizon"]) ?? true,
            FlagOf(p["clothPhysics"]) ?? false, FlagOf(p["vegetationShadows"]) ?? true, FlagOf(p["ambientShading"]) ?? true,
            FlagOf(p["groundDetail"]) ?? true, LightLevelOf(p["lightLevel"]) ?? "high", RainLevelOf(p["rainLevel"]) ?? "full",
            FlagOf(p["movingScenery"]) ?? true, CacheGbOf(p["cacheGb"]));
    }

    /// <summary><c>saveGraphicsPrefs</c>: fixed key order, no spaces — the same bytes the HUD writes.</summary>
    public static string Save(GraphicsPrefs p)
        => new JsonObject { ["antiAliasing"] = p.AntiAliasing, ["shadows"] = p.Shadows, ["renderScale"] = RenderScaleJson(p.RenderScale),
            ["waterMirrors"] = p.WaterMirrors, ["lampLights"] = p.LampLights, ["fogHorizon"] = p.FogHorizon,
            ["clothPhysics"] = p.ClothPhysics, ["vegetationShadows"] = p.VegetationShadows,
            ["ambientShading"] = p.AmbientShading, ["groundDetail"] = p.GroundDetail,
            ["lightLevel"] = Array.IndexOf(LightLevels, p.LightLevel) >= 0 ? p.LightLevel : "high",
            ["rainLevel"] = Array.IndexOf(RainLevels, p.RainLevel) >= 0 ? p.RainLevel : "full",
            ["movingScenery"] = p.MovingScenery, ["cacheGb"] = p.CacheGb }.ToJsonString();

    public const int RenderPixelBudget = 1920 * 1080;
    // Null represents "auto"; fixed values stay JSON numbers on the shared wire.
    public static readonly double?[] RenderScales = { null, 1, 0.85, 0.75, 0.66, 0.5 };
    public static double? RenderScaleOf(JsonNode? node)
        => node is JsonValue v && v.GetValueKind() == JsonValueKind.Number
            && v.TryGetValue<double>(out var scale) && Array.IndexOf(RenderScales, (double?)scale) >= 0 ? scale : null;

    public static JsonNode RenderScaleJson(double? scale)
        => scale is { } s ? JsonValue.Create(s)! : JsonValue.Create("auto")!;

    public static double AutoRenderScale(double widthPx, double heightPx)
    {
        double pixels = widthPx * heightPx;
        if (pixels <= RenderPixelBudget) return 1;
        return Math.Clamp(Math.Floor(Math.Sqrt(RenderPixelBudget / pixels) * 20) / 20, 0.5, 1);
    }

    public static double EffectiveRenderScale(double? pref, double widthPx, double heightPx)
        => pref ?? AutoRenderScale(widthPx, heightPx);

    /// <summary><c>msaaSamplesOf</c>: the MSAA sample count a level asks for (0 = disabled).</summary>
    public static int MsaaSamplesOf(string antiAliasing) => antiAliasing switch
    {
        "4x" => 4,
        "2x" => 2,
        _ => 0,
    };

    /// <summary><c>browserAntialias</c> (the browser's one bit; ported for the vector file, unused natively).</summary>
    public static bool BrowserAntialias(GraphicsPrefs p) => p.AntiAliasing != "off";

    /// <summary><c>pickBrowserAntiAliasing</c> (the browser menu's Off / On; ported for the vector file, unused natively).</summary>
    public static string PickBrowserAntiAliasing(bool on, string current)
        => !on ? "off" : current == "off" ? Defaults.AntiAliasing : current;
}
