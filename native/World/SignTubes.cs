using System;
using System.Collections.Generic;
using AnimaNative.Scene;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// Paket 5 D5: the tubes of one placed neon sign (app/core/sign_mesh.py). The GLB names its materials: <c>neon_&lt;n&gt;</c>
/// and <c>neon_panel</c> follow the prop's own light (flicker × night gain, <see cref="PropLightPool.FactorOf"/>; steady
/// without a light), <c>neon_flicker_&lt;n&gt;</c> — a broken letter — stutters with <c>buzz</c> on its own clock and phase;
/// every other surface (<c>neon_off</c>, back, frame, ink) is left alone.
///
/// The template's materials are shared by every placement, so a surface gets its own copy — but only when its brightness
/// first leaves 1: a steady sign costs no material. A cut copy (<see cref="CutMaterials"/>, already the placement's own)
/// is driven through its uniform.
/// </summary>
public sealed class SignTubes
{
    private sealed class Tube
    {
        public required MeshInstance3D Mesh;
        public required int Surface;
        public required bool Broken;
        public required float Energy;
        public float Factor = 1f;
        public StandardMaterial3D? Own;
    }

    private static readonly List<WeakReference<SignTubes>> Live = new();
    private static readonly Random Rng = new();
    private static bool _off;

    private readonly List<Tube> _tubes = new();
    private readonly List<(MeshInstance3D Mesh, bool Shown)> _meshes = new();
    private readonly double _phase;
    private double _time;

    private SignTubes(double phase) { _phase = phase; }

    /// <summary>Paket 6 (<c>--shot-time</c>): every stutter stands at this second, in one phase; null = they run.</summary>
    public static double? PinnedTime { get; set; }

    /// <summary>How many surfaces are tubes, and how many of them belong to a broken letter.</summary>
    public (int Lit, int Broken) Count
    {
        get
        {
            int broken = 0;
            foreach (var t in _tubes) if (t.Broken) broken++;
            return (_tubes.Count - broken, broken);
        }
    }

    /// <summary>How many surfaces needed a material of their own so far.</summary>
    public int Copies
    {
        get
        {
            int n = 0;
            foreach (var t in _tubes) if (t.Own is not null) n++;
            return n;
        }
    }

    /// <summary>Binds a freshly placed model, before any cut copy is made. Null when it has no tube material (= is no sign).</summary>
    public static SignTubes? Apply(Node3D root, double? phase = null)
    {
        SignTubes? sign = null;
        void Visit(Node node)
        {
            if (node is MeshInstance3D { Mesh: { } mesh } mi)
            {
                bool any = false;
                for (int i = 0; i < mesh.GetSurfaceCount(); i++)
                {
                    if (mi.GetActiveMaterial(i) is not StandardMaterial3D std || !(std.ResourceName ?? "").StartsWith("neon_", StringComparison.Ordinal)) continue;
                    any = true;
                    sign ??= new SignTubes(phase ?? Rng.NextDouble() * Math.PI * 2);
                    if (IsTube(std.ResourceName!, out bool broken))
                        sign._tubes.Add(new Tube { Mesh = mi, Surface = i, Broken = broken, Energy = std.EmissionEnergyMultiplier });
                }
                if (any) sign!._meshes.Add((mi, mi.Visible));
            }
            foreach (var child in node.GetChildren()) Visit(child);
        }
        Visit(root);
        if (sign is null) return null;
        if (_off) sign.Show(false);
        lock (Live) Live.Add(new WeakReference<SignTubes>(sign));
        return sign;
    }

    /// <summary>Whether a material of the sign builder glows: <c>neon_&lt;n&gt;</c>, <c>neon_panel</c>, <c>neon_flicker_&lt;n&gt;</c>.</summary>
    public static bool IsTube(string name, out bool broken)
    {
        broken = name.StartsWith("neon_flicker_", StringComparison.Ordinal);
        return broken || name.StartsWith("neon_panel", StringComparison.Ordinal)
               || (name.Length > 5 && name.StartsWith("neon_", StringComparison.Ordinal) && char.IsAsciiDigit(name[5]));
    }

    /// <summary>
    /// One frame: the lit tubes take the brightness of the prop's light, the broken ones their stutter. With the lamps
    /// switched off as a whole (graphics option "Lamp lights") the light's clock stands still — the tubes then burn steadily.
    /// </summary>
    public void Tick(double dt, PropLightPool? pool, string? light)
    {
        _time += dt;
        if (light is not null) pool?.Mute(light, _off);
        if (_off) return;
        float lit = pool is { Visible: true } && light is not null ? (float)(pool.FactorOf(light) ?? 1) : 1f;
        float broken = float.NaN;
        foreach (var t in _tubes)
        {
            if (t.Broken && float.IsNaN(broken)) broken = (float)PropLights.FlickerFactor("buzz", PinnedTime ?? _time, PinnedTime is null ? _phase : 0);
            Drive(t, t.Broken ? broken : lit);
        }
    }

    private static void Drive(Tube t, float factor)
    {
        if (Math.Abs(factor - t.Factor) < 1e-3f || !GodotObject.IsInstanceValid(t.Mesh)) return;
        switch (t.Mesh.GetActiveMaterial(t.Surface))
        {
            case ShaderMaterial cut:
                cut.SetShaderParameter("emission_energy", t.Energy * factor);
                break;
            case StandardMaterial3D std:
                if (!ReferenceEquals(std, t.Own))
                {
                    t.Own = (StandardMaterial3D)std.Duplicate();
                    t.Mesh.SetSurfaceOverrideMaterial(t.Surface, t.Own);
                }
                t.Own!.EmissionEnergyMultiplier = t.Energy * factor;
                break;
        }
        t.Factor = factor;
    }

    private void Show(bool on)
    {
        foreach (var (mesh, shown) in _meshes)
            if (GodotObject.IsInstanceValid(mesh)) mesh.Visible = on && shown;
    }

    /// <summary>The signs standing now (dead ones are dropped on the way).</summary>
    public static List<SignTubes> Standing()
    {
        var all = new List<SignTubes>();
        lock (Live)
            Live.RemoveAll(w =>
            {
                if (!w.TryGetTarget(out var s) || s._meshes.TrueForAll(m => !GodotObject.IsInstanceValid(m.Mesh))) return true;
                all.Add(s);
                return false;
            });
        return all;
    }

    /// <summary>The switch <c>no-signs</c>: every sign hidden and its light muted (from its next tick); a sign mounted meanwhile too.</summary>
    public static bool Off
    {
        get => _off;
        set
        {
            if (_off == value) return;
            _off = value;
            foreach (var s in Standing()) s.Show(!value);
        }
    }
}
