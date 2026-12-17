using System;
using System.Collections.Generic;
using Godot;

namespace AnimaNative.Scatter;

/// <summary>
/// The Graphics tab's "Vegetation shadows" (terrain look stage 1): the authored scatter (trees, bushes, rocks — the
/// tuft cone, the <c>low</c> and the <c>full</c> tier) CASTS the sun's shadow, and scatter plus undergrowth RECEIVE it.
///
/// <b>Casting without touching the hemisphere arrangement.</b> A scatter node sits on <see cref="World.HemiUniforms.Layer"/>
/// alone: its shader carries the hemisphere pair as an emission term and the two pair lights skip that layer. The
/// shadow caster gate (<see cref="World.ShadowCasterGate"/>) never gives that layer the caster layer, because the pair
/// would then light those nodes twice. So the visible node keeps <c>cast_shadow = off</c> and gets one CHILD here — a
/// shadows-only <see cref="MultiMeshInstance3D"/> on the SAME <see cref="MultiMesh"/> (the instance buffer, the visible
/// count and the mesh are shared, so it casts exactly what is drawn), with the same material override (so the alpha cut
/// and the wind's vertex shader are the very same program: TIME, <c>MODEL_MATRIX</c> and the instance transform are
/// identical in the shadow pass, the shadow sways with the tree). It starts on NO render layer: the gate gives it
/// <see cref="World.ShadowCasterGate.Layer"/> while it meets the shadow box and takes it away outside, like every other
/// caster; a shadows-only instance draws nothing in the colour pass, so no light — pair or not — ever reaches it. As a
/// child it is hidden with its node (LOD, the cull distance, no-scatter).
///
/// Impostors (the far billboards) and the undergrowth cast nothing: the billboards stand beyond the cull distance, out
/// of the shadow box (and a camera-facing card would cast a wrong shape), and blades of grass cost a full extra
/// geometry pass for a shadow nobody can see under the trees' own.
///
/// <b>Off</b> = nothing extra runs: every proxy hidden with <c>cast_shadow</c> off (the gate skips it, the shadow pass
/// never sees it) and every scatter/undergrowth program back on its <c>shadows_disabled</c> variant
/// (<see cref="ScatterShaders.SetReceiveShadows"/>). Main switches it off together with the sun's shadow as well.
/// </summary>
public static class VegetationShadows
{
    /// <summary>The proxy child's node name.</summary>
    public const string ProxyName = "ShadowProxy";

    private static readonly List<WeakReference<MultiMeshInstance3D>> Proxies = new();
    private static bool _on = true;
    private static int _pruneAt = 64;

    /// <summary>The switch (default on). Setting it updates every live proxy and every tracked program at once.</summary>
    public static bool On
    {
        get => _on;
        set
        {
            if (_on == value) return;
            _on = value;
            foreach (var p in Live()) Apply(p);
            ScatterShaders.SetReceiveShadows(value);
            // A proxy switched back on must get the caster layer in the very next frame, wherever the box is.
            World.ShadowCasterGate.MarkDirty();
        }
    }

    /// <summary>
    /// The shadow twin of a scatter node: a shadows-only child on the same multimesh and material, on no render layer
    /// until the caster gate takes it in.
    /// </summary>
    public static MultiMeshInstance3D Attach(MultiMeshInstance3D visible)
    {
        var proxy = new MultiMeshInstance3D
        {
            Name = ProxyName,
            Multimesh = visible.Multimesh,
            MaterialOverride = visible.MaterialOverride,
            Layers = 0,
            GIMode = GeometryInstance3D.GIModeEnum.Disabled,
        };
        Apply(proxy);
        visible.AddChild(proxy);
        lock (Proxies)
        {
            // Drop the freed ones now and then (scatter props come and go with the window), amortised by doubling.
            if (Proxies.Count >= _pruneAt)
            {
                Proxies.RemoveAll(w => !w.TryGetTarget(out var p) || !GodotObject.IsInstanceValid(p));
                _pruneAt = Math.Max(64, Proxies.Count * 2);
            }
            Proxies.Add(new WeakReference<MultiMeshInstance3D>(proxy));
        }
        return proxy;
    }

    /// <summary>The node's material changed (a tier's mesh landed): its proxy wears the same one.</summary>
    public static void Sync(MultiMeshInstance3D visible)
    {
        if (ProxyOf(visible) is { } p) p.MaterialOverride = visible.MaterialOverride;
    }

    /// <summary>The proxy under a scatter node (null = none).</summary>
    public static MultiMeshInstance3D? ProxyOf(MultiMeshInstance3D visible)
        => visible.GetNodeOrNull<MultiMeshInstance3D>(ProxyName);

    /// <summary>The live proxies (dead ones are dropped on the way), for the switch, the bench and the checks.</summary>
    public static List<MultiMeshInstance3D> Live()
    {
        var live = new List<MultiMeshInstance3D>();
        lock (Proxies)
        {
            Proxies.RemoveAll(w => !w.TryGetTarget(out var p) || !GodotObject.IsInstanceValid(p));
            foreach (var w in Proxies)
                if (w.TryGetTarget(out var p)) live.Add(p);
        }
        return live;
    }

    /// <summary>A new world: nothing registered and the switch back at its default (Main applies the prefs again).</summary>
    public static void Reset()
    {
        lock (Proxies) Proxies.Clear();
        _on = true;
        ScatterShaders.SetReceiveShadows(true);
    }

    private static void Apply(MultiMeshInstance3D proxy)
    {
        proxy.CastShadow = _on ? GeometryInstance3D.ShadowCastingSetting.ShadowsOnly : GeometryInstance3D.ShadowCastingSetting.Off;
        proxy.Visible = _on;
    }
}
