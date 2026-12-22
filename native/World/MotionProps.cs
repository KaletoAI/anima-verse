using System;
using System.Collections.Generic;
using AnimaNative.Scene;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// Paket 6: one placed prop that moves — a <see cref="SmallMotion"/>, or a screen or hologram (app/core/motion_mesh.py). The GLB names its materials: <c>screen_panel</c> (the
/// pictures in one column), <c>screen_ticker</c> (the endless strip) and <c>holo</c>. Each gets a shader of its own whose
/// uniforms come from <see cref="MotionMath"/> at the motion clock, so every client shows the same picture; the prop's light
/// takes the colour and brightness of the picture. With <see cref="Still"/> (graphics option "Moving scenery" off, switch
/// <c>no-motion</c>) the first picture stands, the hologram stands and every small motion rests.
///
/// Bound BEFORE any cut copy is made: <see cref="CutMaterials"/> carries the shader and its uniforms over, and every tick
/// writes to the material the surface wears now.
/// </summary>
public sealed class MotionProps
{
    private sealed class Part
    {
        public required MeshInstance3D Mesh;
        public required int Surface;
        public required string Name;
        public ulong Written;
    }

    private static readonly List<WeakReference<MotionProps>> Live = new();
    private static Shader? _screenShader, _holoShader;

    /// <summary>All moving scenery stands still (from each prop's next tick).</summary>
    public static bool Still { get; set; }

    private readonly List<Part> _parts = new();
    private readonly PropMotion _motion;
    private readonly SmallMotion? _small;
    private (ScreenState Screen, HologramState Holo, double Lines)? _last;
    private bool _driven;

    private MotionProps(PropMotion motion, SmallMotion? small = null) { _motion = motion; _small = small; }

    /// <summary>The fan, the lamp, the plume … — null for a screen or hologram.</summary>
    public SmallMotion? Small => _small;

    /// <summary>How many surfaces are driven.</summary>
    public int Parts => _parts.Count;

    /// <summary>The state shown last (null before the first tick; the other kind's half is default).</summary>
    public (ScreenState Screen, HologramState Holo)? Shown => _last is { } l ? (l.Screen, l.Holo) : null;

    /// <summary>Binds a freshly placed model, before its slots, signs and cuts (parts that move become meshes of their own). Null
    /// without a motion block or without one of its materials. <paramref name="indoor"/>: no wind and no rain reach it.</summary>
    public static MotionProps? Apply(Node3D root, PropMotion? motion, bool indoor = false)
    {
        if (motion is null) return null;
        if (motion.Screen is null && motion.Hologram is null)
        {
            if (SmallMotion.Apply(root, motion, indoor) is not { } small) return null;
            var mover = new MotionProps(motion, small);
            lock (Live) Live.Add(new WeakReference<MotionProps>(mover));
            return mover;
        }
        var prop = new MotionProps(motion);
        void Visit(Node node)
        {
            if (node is MeshInstance3D { Mesh: { } mesh } mi)
                for (int i = 0; i < mesh.GetSurfaceCount(); i++)
                {
                    if (mi.GetActiveMaterial(i) is not StandardMaterial3D std) continue;
                    string name = std.ResourceName ?? "";
                    ShaderMaterial? own = name switch
                    {
                        "screen_panel" when motion.Screen is { } s => ScreenMaterial(std, s.Frames),
                        "screen_ticker" when motion.Screen is not null => ScreenMaterial(std, 1),
                        "holo" when motion.Hologram is { } h => HoloMaterial(std, mi, h, motion.Scanlines),
                        _ => null,
                    };
                    if (own is null) continue;
                    own.ResourceName = name;
                    mi.SetSurfaceOverrideMaterial(i, own);
                    prop._parts.Add(new Part { Mesh = mi, Surface = i, Name = name });
                }
            foreach (var child in node.GetChildren()) Visit(child);
        }
        Visit(root);
        if (prop._parts.Count == 0) return null;
        lock (Live) Live.Add(new WeakReference<MotionProps>(prop));
        return prop;
    }

    internal static ShaderMaterial ScreenMaterial(StandardMaterial3D std, int frames)
    {
        var m = new ShaderMaterial { Shader = _screenShader ??= new Shader { Code = ScreenCode } };
        m.SetShaderParameter("mp_frames", std.EmissionTexture);
        m.SetShaderParameter("mp_count", (float)frames);
        m.SetShaderParameter("mp_energy", std.EmissionEnergyMultiplier);
        return m;
    }

    private static ShaderMaterial HoloMaterial(StandardMaterial3D std, MeshInstance3D mi, HologramMotion h, bool scanlines)
    {
        var box = mi.Mesh.GetAabb();
        var centre = box.GetCenter();
        // The shader turns and lifts the figure out of the box the engine culls by.
        mi.ExtraCullMargin = Math.Max(mi.ExtraCullMargin, box.Size.Length() / 2 + (float)h.AmplitudeM);
        mi.CastShadow = GeometryInstance3D.ShadowCastingSetting.Off;
        var m = new ShaderMaterial { Shader = _holoShader ??= new Shader { Code = HoloCode } };
        m.SetShaderParameter("mp_color", std.Emission);
        m.SetShaderParameter("mp_energy", std.EmissionEnergyMultiplier);
        m.SetShaderParameter("mp_alpha", std.AlbedoColor.A);
        m.SetShaderParameter("mp_pivot", new Vector2(centre.X, centre.Z));
        m.SetShaderParameter("mp_scanlines", scanlines ? 1f : 0f);
        return m;
    }

    /// <summary>One frame at motion second <paramref name="t"/>; an unchanged state touches nothing.</summary>
    public void Tick(double t, PropLightPool? pool, string? light)
    {
        if (_small is not null)
        {
            _small.Tick(t, Still, pool, light);
            return;
        }
        ScreenState screen = default;
        HologramState holo = default;
        double lines = 0;
        if (_motion.Screen is { } s)
        {
            screen = MotionMath.Screen(s, Still ? 0 : t);
            // Still = the first picture at full brightness, whatever second 0 holds (a pulse, a glitch).
            if (Still) screen = screen with { Frame = 0, Next = 0, Mix = 0, Offset = 0, Gain = 1, Glitch = 0 };
            Light(pool, light, s, screen);
        }
        else if (_motion.Hologram is { } h)
        {
            holo = Still ? new HologramState(0, 0, 1) : MotionMath.Hologram(h, t);
            // The lines climb one spacing in four seconds.
            lines = Still || !_motion.Scanlines ? 0 : t / 4 - Math.Floor(t / 4);
            if (light is not null) pool?.Drive(light, null, holo.Gain);
        }
        bool changed = _last != (screen, holo, lines);
        _last = (screen, holo, lines);
        foreach (var p in _parts)
        {
            if (!GodotObject.IsInstanceValid(p.Mesh) || p.Mesh.GetActiveMaterial(p.Surface) is not ShaderMaterial m) continue;
            ulong id = m.GetInstanceId();
            if (!changed && id == p.Written) continue;
            p.Written = id;
            if (p.Name == "holo")
            {
                m.SetShaderParameter("mp_yaw", (float)(holo.YawDeg * Math.PI / 180));
                m.SetShaderParameter("mp_lift", (float)holo.LiftM);
                m.SetShaderParameter("mp_gain", (float)holo.Gain);
                m.SetShaderParameter("mp_lines", (float)lines);
                continue;
            }
            bool ticker = p.Name == "screen_ticker";
            bool runs = ticker || _motion.Screen!.Mode == "scroll";
            m.SetShaderParameter("mp_pick", ticker ? Vector3.Zero : new Vector3(screen.Frame, screen.Next, (float)screen.Mix));
            m.SetShaderParameter("mp_shift", runs ? Shift(_motion.Dir, screen.Offset) : Vector2.Zero);
            m.SetShaderParameter("mp_gain", (float)screen.Gain);
            m.SetShaderParameter("mp_glitch", (float)screen.Glitch);
        }
    }

    /// <summary>What the picture's run adds to the texture coordinate: a picture running LEFT reads further to the right.</summary>
    public static Vector2 Shift(string dir, double offset) => dir switch
    {
        "right" => new Vector2(-(float)offset, 0),
        "up" => new Vector2(0, (float)offset),
        "down" => new Vector2(0, -(float)offset),
        _ => new Vector2((float)offset, 0),
    };

    /// <summary>The light follows the picture; a light somebody coloured by hand keeps its colour and takes the brightness.</summary>
    private void Light(PropLightPool? pool, string? light, ScreenMotion s, ScreenState now)
    {
        if (light is null || pool is null) return;
        if (Still)
        {
            if (_driven) pool.Drive(light, null, 1);
            _driven = false;
            return;
        }
        bool own = string.Equals(pool.ColourOf(light), s.Colors[0], StringComparison.OrdinalIgnoreCase);
        pool.Drive(light, own ? new Color((float)now.R, (float)now.G, (float)now.B).LinearToSrgb() : null, now.Gain);
        _driven = true;
    }

    /// <summary>The moving props standing now (dead ones are dropped on the way).</summary>
    public static List<MotionProps> Standing()
    {
        var all = new List<MotionProps>();
        lock (Live)
            Live.RemoveAll(w =>
            {
                if (!w.TryGetTarget(out var p) || !(p._small?.Alive ?? false) && p._parts.TrueForAll(x => !GodotObject.IsInstanceValid(x.Mesh))) return true;
                all.Add(p);
                return false;
            });
        return all;
    }

    /// <summary>The surface colours and roughness are motion_mesh._emissive's; the light of the picture is emission.</summary>
    public const string ScreenCode = """
shader_type spatial;
// Unshaded: the picture shines by itself, and the screen's own light stands a few centimetres in front of it.
render_mode cull_back, unshaded;

uniform sampler2D mp_frames : source_color, filter_linear_mipmap, repeat_enable;
uniform float mp_count = 1.0;
uniform float mp_energy = 1.0;
uniform vec3 mp_pick = vec3(0.0);
uniform vec2 mp_shift = vec2(0.0);
uniform float mp_gain = 1.0;
uniform float mp_glitch = 0.0;

float mp_hash(vec2 p) {
	return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453);
}

// One picture of the column; half a texel (or half a pixel, when small) stays clear of its neighbours.
vec3 mp_at(float frame, vec2 uv, vec2 dx, vec2 dy) {
	float edge = min(0.5, max(0.5 * mp_count / float(textureSize(mp_frames, 0).y), 0.5 * (abs(dx.y) + abs(dy.y))));
	float v = (frame + clamp(fract(uv.y), edge, 1.0 - edge)) / mp_count;
	vec2 part = vec2(1.0, 1.0 / mp_count);
	return textureGrad(mp_frames, vec2(uv.x, v), dx * part, dy * part).rgb;
}

vec3 mp_picture(vec2 uv, vec2 dx, vec2 dy) {
	vec3 c = mp_at(mp_pick.x, uv, dx, dy);
	if (mp_pick.z > 0.0) c = mix(c, mp_at(mp_pick.y, uv, dx, dy), mp_pick.z);
	return c;
}

void vertex() {
}

void fragment() {
	vec2 uv = vec2(UV.x, UV.y * mp_count);
	vec2 dx = dFdx(uv);
	vec2 dy = dFdy(uv);
	float row = floor(uv.y * 24.0);
	uv += mp_shift;
	vec3 c;
	if (mp_glitch > 0.5) {
		if (mp_hash(vec2(row, mp_glitch)) < 0.35) uv.x += (mp_hash(vec2(row + 57.0, mp_glitch)) - 0.5) * 0.2;
		vec2 apart = vec2(0.012, 0.0);
		c = vec3(mp_picture(uv + apart, dx, dy).r, mp_picture(uv, dx, dy).g, mp_picture(uv - apart, dx, dy).b);
	} else {
		c = mp_picture(uv, dx, dy);
	}
	ALBEDO = c * mp_energy * mp_gain;
}
""";

    /// <summary>Additive and without depth: what stands behind shines through. The rim glows more than the middle.</summary>
    public const string HoloCode = """
shader_type spatial;
render_mode unshaded, blend_add, depth_draw_never, cull_disabled, shadows_disabled;

uniform vec4 mp_color : source_color = vec4(1.0);
uniform float mp_energy = 1.0;
uniform float mp_alpha = 0.35;
uniform vec2 mp_pivot = vec2(0.0);
uniform float mp_scanlines = 0.0;
uniform float mp_yaw = 0.0;
uniform float mp_lift = 0.0;
uniform float mp_gain = 1.0;
uniform float mp_lines = 0.0;

varying float mp_height;

void vertex() {
	float c = cos(mp_yaw);
	float s = sin(mp_yaw);
	vec2 at = VERTEX.xz - mp_pivot;
	VERTEX.xz = mp_pivot + vec2(c * at.x + s * at.y, c * at.y - s * at.x);
	NORMAL.xz = vec2(c * NORMAL.x + s * NORMAL.z, c * NORMAL.z - s * NORMAL.x);
	VERTEX.y += mp_lift / max(length(MODEL_MATRIX[1].xyz), 1e-6);
	mp_height = (MODEL_MATRIX * vec4(VERTEX, 1.0)).y;
}

void fragment() {
	float rim = 1.0 - clamp(abs(dot(normalize(NORMAL), normalize(VIEW))), 0.0, 1.0);
	float glow = mix(0.7, 1.6, rim * rim);
	if (mp_scanlines > 0.5) {
		// One line per 3 cm; from afar, where a line is smaller than a pixel, their mean.
		float line = mp_height / 0.03 - mp_lines;
		float seen = 1.0 - smoothstep(0.3, 0.8, fwidth(line));
		glow *= 0.7 + 0.3 * seen * sin(6.28318530718 * line);
	}
	ALBEDO = mp_color.rgb * mp_energy * glow;
	ALPHA = clamp(mp_alpha * mp_gain, 0.0, 1.0);
}
""";
}
