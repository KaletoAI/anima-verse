using System;
using System.Text.Json;
using AnimaNative.Scatter;
using AnimaNative.Scene;

namespace AnimaNative.World;

/// <summary>Task 40 (E4-T5), worldProps.ts: the landmark bands, standing bottom and § B2 scene spec.
/// Kept Godot-free so all world_props.json cases exercise the production placement inputs.</summary>
public static class WorldPropMath
{
    public const double LodScale = 3;
    public static ScatterLodCfg LodCfg(ScatterLodCfg c) => new(c.NearM * LodScale, c.FarM * LodScale, c.CullM * LodScale);
    /// <summary>Paket 5: a backdrop building shows its full model up to 60 m, its low tier up to 150 m and beyond that its
    /// far picture (tier <see cref="FarTier"/>) — it never hides, a skyline has no edge. Every line moves with the
    /// player's detail distance, half to twice; a tier is left only 10 % beyond its line.</summary>
    public const double BuildingFullM = 60, BuildingLowM = 150;
    public const byte FarTier = 3;
    public static byte BuildingTier(double distM, byte prev, ScatterLodCfg lod)
    {
        double k = Math.Clamp(lod.NearM / (ScatterLod.Defaults.NearM * LodScale), 0.5, 2);
        double full = BuildingFullM * k * (prev == 0 ? 1.1 : 1), low = BuildingLowM * k * (prev is 0 or 1 ? 1.1 : 1);
        return distM < full ? (byte)0 : distM < low ? (byte)1 : FarTier;
    }
    public static double Bottom(JsonElement wp, double groundY)
        => groundY + FiniteOffset(wp, "offset_y") + FiniteOffset(wp, "ground_offset_m");
    /// <summary>Paket 5: where the ground under a placement is read — its own point, or `base` for a sign on a
    /// facade: it stands on the ground of its building.</summary>
    public static (double X, double Z) GroundPoint(JsonElement wp)
        => wp.TryGetProperty("base", out var b) && b.ValueKind == JsonValueKind.Array && b.GetArrayLength() == 2
            ? (b[0].GetDouble(), b[1].GetDouble()) : (Json.Num(wp, "x"), Json.Num(wp, "z"));
    private static double FiniteOffset(JsonElement wp, string key)
    {
        double n = wp.TryGetProperty(key, out var v) ? Scene.Js.Number(v) : 0;
        return double.IsFinite(n) ? n : 0;
    }
    public static SceneModelSpec SceneSpec(JsonElement wp, double bottom)
        => ScenePayload.ParseModel(wp) with
        {
            Role = "prop", Id = Json.Str(wp, "prop_id"), Level = 0, Measure = "xyz",
            MaxM = Scene.Js.Or(Json.Num(wp, "max_m"), 1), AnchorX = Json.Num(wp, "x"), AnchorZ = Json.Num(wp, "z"),
            BottomY = bottom, SizeM = null,
        };
}
