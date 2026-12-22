using System;
using System.Collections.Generic;
using AnimaNative.Scene;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// Paket 3 D8: the lit windows of one placed hull. The hull's window glass (materials <c>glass</c> and <c>blind</c>)
/// carries its window cell in UV2; this binder gives every such surface its own copy of the material with the
/// location's 256×1 emission map read on UV2, and turns the emission energy with the night
/// (<c>strength · night</c>; 0 by day, so a day hull looks exactly as before). A cut or occlusion copy made later from
/// that material (<see cref="CutMaterials.Convert"/> carries emission and emission-on-UV2) is found again on every
/// <see cref="SetNight"/> through the surface's active material.
/// </summary>
public sealed class WindowGlowBinder
{
    /// <summary>The hull materials that are window glass (app/core/hull_model.py <c>GLOW_MATERIALS</c>).</summary>
    public static readonly string[] GlowMaterials = { "glass", "blind" };

    private readonly List<(MeshInstance3D Mesh, int Surface)> _surfaces = new();
    private readonly WindowGlowSpec _spec;
    private float _energy = -1f;

    /// <summary>How many glass surfaces carry the glow.</summary>
    public int Surfaces => _surfaces.Count;

    /// <summary>The emission energy set last.</summary>
    public float Energy => Math.Max(0f, _energy);

    private WindowGlowBinder(WindowGlowSpec spec) { _spec = spec; }

    /// <summary>
    /// Binds the glow onto a freshly placed hull, BEFORE any occlusion or cut copy is made. Null when the spec is absent,
    /// the hull has no window cells (an older model without UV2 — every window would read cell 0) or no glass surface.
    /// </summary>
    /// <param name="shared">Paket 5: the glowing materials of the backdrop buildings, one per glass and pattern — equal
    /// buildings keep ONE material and the renderer batches them. Null = every hull gets its own.</param>
    public static WindowGlowBinder? Apply(Node3D root, WindowGlowSpec? spec, Dictionary<string, StandardMaterial3D>? shared = null)
    {
        if (spec is not { Cells: true }) return null;
        var binder = new WindowGlowBinder(spec);
        ImageTexture? texture = null;
        string pattern = shared is null ? "" : $"|{spec.Seed}|{spec.Fraction}|{spec.Strength}|{string.Join(",", spec.Colors)}";
        var copies = new Dictionary<Material, StandardMaterial3D>();
        void Visit(Node node)
        {
            if (node is MeshInstance3D mi && mi.Mesh is { } mesh)
                for (int i = 0; i < mesh.GetSurfaceCount(); i++)
                {
                    var src = mi.GetActiveMaterial(i);
                    if (src is not StandardMaterial3D std || !IsGlass(std)) continue;
                    StandardMaterial3D? copy = null;
                    if (!copies.TryGetValue(src, out copy) && shared?.TryGetValue(src.GetInstanceId() + pattern, out copy) != true)
                    {
                        texture ??= Texture(spec);
                        copy = (StandardMaterial3D)std.Duplicate();
                        copy.EmissionEnabled = true;
                        copy.Emission = Colors.White;
                        copy.EmissionTexture = texture;
                        copy.EmissionOnUV2 = true;
                        // MULTIPLY: emission = white × the cell's texel, so a dark cell emits nothing. Add would be
                        // white + texel — every window white (acceptance finding B2, 2026-12-19).
                        copy.EmissionOperator = BaseMaterial3D.EmissionOperatorEnum.Multiply;
                        copy.EmissionEnergyMultiplier = 0f;
                        copies[src] = copy;
                        if (shared is not null)
                        {
                            shared[src.GetInstanceId() + pattern] = copy;
                            copy.SetMeta(WetMeshes.SharedMeta, true);
                        }
                    }
                    mi.SetSurfaceOverrideMaterial(i, copy);
                    binder._surfaces.Add((mi, i));
                }
            foreach (var child in node.GetChildren()) Visit(child);
        }
        Visit(root);
        if (binder._surfaces.Count == 0) return null;
        binder.SetNight(0);
        return binder;
    }

    /// <summary>A material is window glass when its name (the glTF material name) is one of <see cref="GlowMaterials"/>.</summary>
    public static bool IsGlass(Material m)
    {
        var name = m.ResourceName ?? "";
        foreach (var g in GlowMaterials)
            if (name == g || name.StartsWith(g + ".", StringComparison.Ordinal) || name.StartsWith(g + "_", StringComparison.Ordinal))
                return true;
        return false;
    }

    /// <summary>The 256×1 emission map: a lit cell in its palette colour, a dark cell black (nearest filtering, no mipmaps).</summary>
    public static ImageTexture Texture(WindowGlowSpec spec)
    {
        var img = Image.CreateEmpty(WindowGlowMath.Cells, 1, false, Image.Format.Rgb8);
        var texels = WindowGlowMath.Texels(spec);
        for (int i = 0; i < texels.Length; i++)
            img.SetPixel(i, 0, texels[i].Length > 0 ? Color.FromHtml(texels[i]) : Colors.Black);
        return ImageTexture.CreateFromImage(img);
    }

    /// <summary>The night (0 day … 1 night) turns the energy: <c>strength · night</c>; an unchanged value touches nothing.</summary>
    public void SetNight(double night)
    {
        float energy = (float)(_spec.Strength * Math.Clamp(night, 0, 1));
        if (Math.Abs(energy - _energy) < 1e-3f) return;
        _energy = energy;
        foreach (var (mi, i) in _surfaces)
        {
            if (!GodotObject.IsInstanceValid(mi)) continue;
            switch (mi.GetActiveMaterial(i))
            {
                case StandardMaterial3D std: std.EmissionEnergyMultiplier = energy; break;
                case ShaderMaterial sm: sm.SetShaderParameter("emission_energy", energy); break;
            }
        }
    }
}
