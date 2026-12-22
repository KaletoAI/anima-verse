using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;
using AnimaNative.Scene;
using AnimaNative.Sky;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// Paket 6 stage 3: the small motion of one placed prop — a fan spins, a lamp sways, a warning light blinks, a stall steams
/// (<see cref="MotionMath"/> at the motion clock). Spin and sway turn a node between the placement's Yaw and Fit, so the
/// axes are the prop's own in metres and no material changes; with <c>parts</c> only the surfaces of those materials move,
/// split off into meshes of their own (shared by every placement of the model). Blink drives the emission of its surfaces
/// and the prop's light. Steam is one mesh of camera-facing puffs.
/// </summary>
public sealed class SmallMotion
{
    private sealed class Lamp
    {
        public required MeshInstance3D Mesh;
        public required int Surface;
        public required string Name;
        public required float Energy;
        public required Color Colour;
        public float Factor = 1f;
        public StandardMaterial3D? Own;
    }

    /// <summary>The air outdoors: where the wind blows to (horizontal, unit length), its strength and the rain, 0…1 each.</summary>
    public static (Vector3 To, double Wind, double Rain) Air { get; set; } = (Vector3.Forward, CalmWind, 0);

    /// <summary>The wind of a world without weather.</summary>
    public const double CalmWind = 0.2;

    private static readonly ConditionalWeakTable<Mesh, Dictionary<string, ArrayMesh>> Splits = new();
    private static Shader? _steamShader;

    private readonly PropMotion _motion;
    private readonly bool _indoor;
    private readonly List<Lamp> _lamps = new();
    private Node3D? _pivot;
    private Vector3 _centre;
    private Node3D? _yaw;
    private Vector3 _vent;
    private MeshInstance3D? _steam;
    private ShaderMaterial? _steamMaterial;

    private SmallMotion(PropMotion motion, bool indoor) { _motion = motion; _indoor = indoor; }

    /// <summary>The node that turns (spin, sway), the angle it has, and the plume (null before the first tick).</summary>
    public Node3D? Pivot => _pivot;
    public double Angle { get; private set; }
    public MeshInstance3D? Plume => _steam;

    /// <summary>How many surfaces blink.</summary>
    public int Lamps => _lamps.Count;

    /// <summary>What a lamp's surface burns with now, by the name of its material (NaN = no such lamp).</summary>
    public float FactorOf(string material) => _lamps.FirstOrDefault(l => l.Name == material)?.Factor ?? float.NaN;

    /// <summary>Still in the tree's hands (its model was not swapped or dropped)?</summary>
    public bool Alive => GodotObject.IsInstanceValid(_pivot ?? _yaw) || _lamps.Exists(l => GodotObject.IsInstanceValid(l.Mesh));

    /// <summary>Binds a freshly placed model (<see cref="ModelPlacement.Place"/>), before anything remembers its surfaces: the
    /// split makes new ones. Null when there is nothing to move.</summary>
    public static SmallMotion? Apply(Node3D root, PropMotion motion, bool indoor)
    {
        var small = new SmallMotion(motion, indoor);
        if (motion.Blink is { } blink)
        {
            small.FindLamps(root, blink.Parts);
            return small._lamps.Count > 0 || blink.Pattern != "sequence" ? small : null;
        }
        if (root.GetNodeOrNull<Node3D>("Yaw") is not { } yaw || yaw.GetNodeOrNull<Node3D>("Fit") is not { } fit) return null;
        var box = ModelPlacement.Measure(fit, Transform3D.Identity);
        if (motion.Steam is { } steam)
        {
            float scale = Math.Max(root.Transform.Basis.Scale.X, 1e-6f);
            small._yaw = yaw;
            small._vent = new Vector3(box.GetCenter().X, box.Position.Y, box.GetCenter().Z)
                          + new Vector3((float)steam.X, (float)steam.Y, (float)steam.Z) / scale;
            // The model of a steam effect only carries its size (app/core/effect_mesh.py).
            foreach (var mi in Meshes(root))
                if (mi.Mesh.GetSurfaceCount() == 1 && NameOf(mi, 0) == "effect_none") mi.Visible = false;
            return small;
        }
        var parts = motion.Spin?.Parts ?? motion.Sway?.Parts ?? Array.Empty<string>();
        var pivot = new Node3D { Name = "Motion" };
        if (parts.Length == 0)
        {
            yaw.RemoveChild(fit);
            pivot.AddChild(fit);
        }
        else if (SplitOff(fit, parts, pivot) is { } moved) box = moved;
        else
        {
            pivot.Free();
            return null;
        }
        yaw.AddChild(pivot);
        small._pivot = pivot;
        small._centre = box.GetCenter();
        if (motion.Sway is { } sway) small._centre.Y = sway.PivotTop ? box.End.Y : box.Position.Y;
        return small;
    }

    private static IEnumerable<MeshInstance3D> Meshes(Node node)
    {
        if (node is MeshInstance3D { Mesh: not null } mi) yield return mi;
        foreach (var child in node.GetChildren())
            foreach (var found in Meshes(child)) yield return found;
    }

    private static string NameOf(MeshInstance3D mi, int surface) => mi.GetActiveMaterial(surface)?.ResourceName ?? "";

    private void FindLamps(Node3D root, string[] parts)
    {
        foreach (var mi in Meshes(root))
            for (int i = 0; i < mi.Mesh.GetSurfaceCount(); i++)
                if (mi.GetActiveMaterial(i) is StandardMaterial3D { EmissionEnabled: true } std
                    && (parts.Length == 0 || Array.IndexOf(parts, std.ResourceName ?? "") >= 0))
                    _lamps.Add(new Lamp { Mesh = mi, Surface = i, Name = std.ResourceName ?? "", Energy = std.EmissionEnergyMultiplier, Colour = std.Emission });
    }

    /// <summary>The surfaces of <paramref name="parts"/> as meshes under <paramref name="pivot"/> (whose frame is that of
    /// <paramref name="fit"/>'s parent); their box there, null when the model has none of them.</summary>
    private static Aabb? SplitOff(Node3D fit, string[] parts, Node3D pivot)
    {
        Aabb? box = null;
        foreach (var mi in Meshes(fit).ToList())
        {
            var moving = Enumerable.Range(0, mi.Mesh.GetSurfaceCount()).Where(i => Array.IndexOf(parts, NameOf(mi, i)) >= 0).ToList();
            if (moving.Count == 0) continue;
            var resting = Enumerable.Range(0, mi.Mesh.GetSurfaceCount()).Except(moving).ToList();
            var xf = mi.Transform;
            for (Node? n = mi.GetParent(); n is Node3D up; n = n.GetParent())
            {
                xf = up.Transform * xf;
                if (up == fit) break;
            }
            var part = new MeshInstance3D { Name = $"Moving_{mi.Name}", Transform = xf, CastShadow = mi.CastShadow, Layers = mi.Layers, GIMode = mi.GIMode };
            Wear(part, mi, moving);
            pivot.AddChild(part);
            var own = xf * part.Mesh.GetAabb();
            box = box is { } b ? b.Merge(own) : own;
            Wear(mi, mi, resting);
        }
        return box;
    }

    /// <summary>Lets <paramref name="target"/> show those surfaces of <paramref name="source"/>, with the materials they wear.</summary>
    private static void Wear(MeshInstance3D target, MeshInstance3D source, List<int> surfaces)
    {
        var mesh = source.Mesh;
        var worn = surfaces.Select(source.GetSurfaceOverrideMaterial).ToList();
        if (surfaces.Count == 0) { target.Mesh = null; return; }
        if (surfaces.Count < mesh.GetSurfaceCount())
        {
            var made = Splits.GetOrCreateValue(mesh);
            string key = string.Join(',', surfaces);
            if (!made.TryGetValue(key, out var split))
            {
                split = new ArrayMesh();
                foreach (int i in surfaces)
                {
                    split.AddSurfaceFromArrays(Mesh.PrimitiveType.Triangles, mesh.SurfaceGetArrays(i));
                    split.SurfaceSetMaterial(split.GetSurfaceCount() - 1, mesh.SurfaceGetMaterial(i));
                }
                made[key] = split;
            }
            mesh = split;
        }
        target.Mesh = mesh;
        for (int i = 0; i < worn.Count; i++) target.SetSurfaceOverrideMaterial(i, worn[i]);
    }

    /// <summary>One frame at motion second <paramref name="t"/>; <paramref name="still"/> = at rest, lamps on, no steam.</summary>
    public void Tick(double t, bool still, PropLightPool? pool, string? light)
    {
        if (_motion.Blink is { } blink) TickBlink(blink, t, still, pool, light);
        else if (_motion.Steam is { } steam) TickSteam(steam, t, still);
        else if (GodotObject.IsInstanceValid(_pivot) && _pivot!.IsInsideTree())
        {
            if (!still && !_pivot.IsVisibleInTree()) return;
            char axis = _motion.Spin?.Axis ?? _motion.Sway!.Axis;
            Angle = still ? 0 : _motion.Spin is { } spin ? MotionMath.SpinDeg(spin, t) : Swing(_motion.Sway!, t);
            var turn = new Basis(axis switch { 'x' => Vector3.Right, 'z' => Vector3.Back, _ => Vector3.Up }, (float)(Angle * Math.PI / 180));
            _pivot.Transform = new Transform3D(turn, _centre - turn * _centre);
        }
    }

    private double Swing(SwayMotion m, double t)
    {
        if (_indoor) return MotionMath.SwayDeg(m, t, 0, 0);
        // Where the free end goes at a positive angle: hanging, about x to -z and about z to +x; standing, the other way.
        var side = (m.Axis == 'x' ? Vector3.Forward : Vector3.Right) * (m.PivotTop ? 1 : -1);
        var world = (_pivot!.GetParent<Node3D>().GlobalTransform.Basis * side).Normalized();
        return MotionMath.SwayDeg(m, t, Air.Wind, world.Dot(Air.To));
    }

    private void TickBlink(BlinkMotion m, double t, bool still, PropLightPool? pool, string? light)
    {
        var (on, part) = still ? (true, m.Pattern == "sequence" ? 0 : -1) : MotionMath.Blink(m, t);
        Color? colour = null;
        foreach (var lamp in _lamps)
        {
            bool lit = part < 0 ? on : lamp.Name == m.Parts[part];
            if (part >= 0 && lit) colour = lamp.Colour;
            Burn(lamp, lit ? 1f : 0f);
        }
        if (light is not null) pool?.Drive(light, colour, on ? 1 : 0);
    }

    private static void Burn(Lamp lamp, float factor)
    {
        if (!GodotObject.IsInstanceValid(lamp.Mesh)) return;
        var worn = lamp.Mesh.GetActiveMaterial(lamp.Surface);
        // A cut copy made since is a new material that burns at full brightness: write it even when the factor stands.
        if (factor == lamp.Factor && (factor == 1f || worn is not ShaderMaterial && ReferenceEquals(worn, lamp.Own))) return;
        if (worn is ShaderMaterial cut) cut.SetShaderParameter("emission_energy", lamp.Energy * factor);
        else if (worn is StandardMaterial3D std)
        {
            if (!ReferenceEquals(std, lamp.Own))
            {
                lamp.Own = (StandardMaterial3D)std.Duplicate();
                lamp.Mesh.SetSurfaceOverrideMaterial(lamp.Surface, lamp.Own);
            }
            lamp.Own!.EmissionEnergyMultiplier = lamp.Energy * factor;
        }
        lamp.Factor = factor;
    }

    private void TickSteam(SteamMotion m, double t, bool still)
    {
        if (!GodotObject.IsInstanceValid(_yaw)) return;
        if (_steam is null)
        {
            if (still) return;
            // Made at the first tick, after the cuts: a plume is no surface of the model.
            _steam = BuildSteam(m);
            _yaw!.AddChild(_steam);
        }
        if (_steam.Visible == still) _steam.Visible = !still;
        if (still || !_steam.IsVisibleInTree()) return;
        var (_, age, alpha) = MotionMath.Steam(m, t, _indoor ? 0 : Air.Rain);
        _steamMaterial!.SetShaderParameter("st_age", (float)age);
        _steamMaterial.SetShaderParameter("st_alpha", (float)alpha);
        _steamMaterial.SetShaderParameter("st_drift", _indoor ? Vector3.Zero : Air.To * (float)(Air.Wind * m.HeightM));
    }

    private MeshInstance3D BuildSteam(SteamMotion m)
    {
        int puffs = MotionMath.Steam(m, 0, 0).Puffs;
        var points = new Vector3[puffs * 4];
        var corners = new Vector2[puffs * 4];
        var which = new Vector2[puffs * 4];
        var index = new int[puffs * 6];
        for (int i = 0; i < puffs; i++)
        {
            for (int k = 0; k < 4; k++)
            {
                corners[4 * i + k] = new Vector2(k is 1 or 2 ? 1 : 0, k >= 2 ? 1 : 0);
                which[4 * i + k] = new Vector2((float)i / puffs, (float)WindowGlowMath.Hash01(m.Seed, i + 1));
            }
            int at = 4 * i;
            new[] { at, at + 2, at + 1, at, at + 3, at + 2 }.CopyTo(index, 6 * i);
        }
        var arrays = new Godot.Collections.Array();
        arrays.Resize((int)Mesh.ArrayType.Max);
        arrays[(int)Mesh.ArrayType.Vertex] = points;
        arrays[(int)Mesh.ArrayType.TexUV] = corners;
        arrays[(int)Mesh.ArrayType.TexUV2] = which;
        arrays[(int)Mesh.ArrayType.Index] = index;
        var mesh = new ArrayMesh();
        mesh.AddSurfaceFromArrays(Mesh.PrimitiveType.Triangles, arrays);
        _steamMaterial = new ShaderMaterial { Shader = _steamShader ??= new Shader { Code = SteamCode } };
        _steamMaterial.SetShaderParameter("st_color", new Color(m.Color));
        _steamMaterial.SetShaderParameter("st_size", (float)m.SizeM);
        _steamMaterial.SetShaderParameter("st_height", (float)m.HeightM);
        mesh.SurfaceSetMaterial(0, _steamMaterial);
        float scale = Math.Max(_yaw!.GetParent<Node3D>().Transform.Basis.Scale.X, 1e-6f), reach = (float)(2 * m.HeightM + 2 * m.SizeM) / scale;
        return new MeshInstance3D
        {
            Name = "Steam", Mesh = mesh, Position = _vent, CastShadow = GeometryInstance3D.ShadowCastingSetting.Off,
            GIMode = GeometryInstance3D.GIModeEnum.Disabled, CustomAabb = new Aabb(Vector3.One * -reach, Vector3.One * 2 * reach),
            VisibilityRangeEnd = (float)(60 + 15 * m.HeightM), VisibilityRangeEndMargin = 10,
            VisibilityRangeFadeMode = GeometryInstance3D.VisibilityRangeFadeModeEnum.Self,
        };
    }

    /// <summary>Puffs that face the camera, grow and thin out on their way up and lean with the wind. Lit like a cloud: by
    /// what falls on it from above, so a lamp colours it and the night darkens it.</summary>
    public const string SteamCode = """
shader_type spatial;
render_mode blend_mix, depth_draw_never, cull_disabled, shadows_disabled, specular_disabled, diffuse_lambert_wrap, skip_vertex_transform;

uniform vec4 st_color : source_color = vec4(1.0);
uniform float st_size = 0.5;
uniform float st_height = 2.0;
uniform float st_age = 0.0;
uniform float st_alpha = 0.16;
uniform vec3 st_drift = vec3(0.0);

varying float st_life;
varying float st_turn;

void vertex() {
	float age = fract(st_age + UV2.x);
	float own = UV2.y * 6.28318530718;
	// A puff starts within the vent and wanders a little on its own way.
	vec3 at = MODEL_MATRIX[3].xyz;
	at.y += st_height * age;
	at.xz += vec2(cos(own), sin(own)) * st_size * (0.2 + 0.35 * age);
	at.xz += vec2(sin(own * 3.0 + age * 5.0), cos(own * 2.0 + age * 4.0)) * st_size * 0.25 * age;
	at += st_drift * age * age;
	float wide = st_size * mix(0.45, 1.4, age);
	vec3 view = (VIEW_MATRIX * vec4(at, 1.0)).xyz;
	VERTEX = view + vec3((UV - 0.5) * wide * 2.0, 0.0);
	NORMAL = normalize((VIEW_MATRIX * vec4(0.0, 1.0, 0.0, 0.0)).xyz + vec3(0.0, 0.0, 0.6));
	st_life = age;
	st_turn = own + age * (UV2.y - 0.5) * 2.0;
}

float st_hash(vec2 p) {
	return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453);
}

float st_noise(vec2 p) {
	vec2 i = floor(p);
	vec2 f = fract(p);
	f = f * f * (3.0 - 2.0 * f);
	return mix(mix(st_hash(i), st_hash(i + vec2(1.0, 0.0)), f.x), mix(st_hash(i + vec2(0.0, 1.0)), st_hash(i + vec2(1.0, 1.0)), f.x), f.y);
}

void fragment() {
	vec2 p = UV - 0.5;
	float c = cos(st_turn);
	float s = sin(st_turn);
	vec2 q = vec2(c * p.x - s * p.y, s * p.x + c * p.y);
	float cloud = 0.65 * st_noise(q * 5.0 + st_turn * 7.0) + 0.35 * st_noise(q * 11.0 - st_turn * 5.0);
	float round_off = 1.0 - smoothstep(0.1, 0.5, length(p) + 0.18 * (cloud - 0.5));
	float fade = smoothstep(0.0, 0.12, st_life) * pow(max(0.0, 1.0 - st_life), 1.3);
	// Close to the eye it thins out instead of filling the picture.
	float near = smoothstep(0.3, 1.5, -VERTEX.z);
	ALBEDO = st_color.rgb;
	ROUGHNESS = 1.0;
	METALLIC = 0.0;
	ALPHA = clamp(st_alpha * 2.0 * round_off * (0.4 + 0.6 * cloud) * fade * near, 0.0, 1.0);
}
""";
}
