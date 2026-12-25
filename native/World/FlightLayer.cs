using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// Paket 6 stage 5: the drones, flying cars and blimps of the worldmap (<c>flights</c>). Where one is follows from the motion second
/// alone (<see cref="MotionMath.Flight"/>). A searchlight is one spot of the light pool and a beam; the position lights only glow. With
/// moving scenery off nobody flies.
/// </summary>
public sealed partial class FlightLayer : Node3D
{
    private sealed class Craft
    {
        public required Node3D Node;
        public required MeshInstance3D Body;
        public required MeshInstance3D Glow;
        public MeshInstance3D? Beam;
        public string? Light;
        public readonly List<MotionProps> Screens = new();
        public readonly List<Node3D> Boards = new();
    }

    private sealed class Built
    {
        public required FlightSpec Spec;
        public required Node3D Node;
        public required Craft[] Crafts;
        public required ShaderMaterial Body, Glow;
        public ShaderMaterial? Beam;
        public TrainSound? Sound;
    }

    private readonly WorldHeight _height;
    private readonly PropLightPool? _lights;
    private readonly ModelCache? _models;
    private readonly Dictionary<string, Built> _built = new();
    private readonly HashSet<Task> _pending = new();
    private string _raw = "";
    private double _lastMotion = double.NaN, _stood;

    public Func<bool> SoundAllowed { get; set; } = () => true;
    public bool Indoor { get; set; }
    /// <summary>The bench: what a world without a flight path shows instead (a worldmap with <c>flights</c>).</summary>
    public JsonElement? Stand { get; set; }

    public IReadOnlyCollection<string> Ids => _built.Keys;
    /// <summary>Every vehicle there is now: its flight path, its node and its searchlight's handle.</summary>
    public IEnumerable<(string Id, int Index, Node3D Node, string? Light)> Crafts
        => _built.Values.SelectMany(b => b.Crafts.Select((c, i) => (b.Spec.Id, i, c.Node, c.Light))).Where(c => c.Node.Visible);
    public TrainSound? SoundOf(string id) => _built.GetValueOrDefault(id)?.Sound;
    public IEnumerable<Shader> Shaders => _built.Values.SelectMany(b => new[] { b.Body.Shader, b.Glow.Shader, b.Beam?.Shader }).OfType<Shader>().Distinct();
    public int ScreensOf(string id) => _built.GetValueOrDefault(id)?.Crafts.Sum(c => c.Screens.Count) ?? 0;
    public Task WhenIdleAsync() => Task.WhenAll(_pending.ToArray());

    public FlightLayer(WorldHeight height, PropLightPool? lights, ModelCache? models)
    {
        (_height, _lights, _models) = (height, lights, models);
        Name = "Flights";
    }

    public void SyncWorldMap(JsonElement map)
    {
        bool has = map.ValueKind == JsonValueKind.Object && map.TryGetProperty("flights", out _);
        if (!has && Stand is { } stand) (map, has) = (stand, true);
        string raw = has && map.TryGetProperty("flights", out var rows) ? rows.GetRawText() : "";
        if (raw == _raw) return;
        _raw = raw;
        var specs = has ? FlightSpec.Of(map).ToDictionary(s => s.Id) : new Dictionary<string, FlightSpec>();
        foreach (var id in _built.Keys.Where(id => !specs.TryGetValue(id, out var s) || s.Raw != _built[id].Spec.Raw).ToList()) Drop(id);
        foreach (var spec in specs.Values)
            if (!_built.ContainsKey(spec.Id)) _built[spec.Id] = Build(spec);
    }

    private void Drop(string id)
    {
        if (!_built.Remove(id, out var b)) return;
        foreach (var c in b.Crafts) Unlight(c);
        RemoveChild(b.Node);
        b.Node.QueueFree();
    }

    private void Unlight(Craft c)
    {
        if (c.Light is { } light) _lights?.Remove(light);
        c.Light = null;
    }

    private Built Build(FlightSpec spec)
    {
        var node = new Node3D { Name = "Flight" + spec.Id };
        AddChild(node);
        var body = new ShaderMaterial { Shader = _bodyShader ??= new Shader { Code = BodyCode } };
        body.SetShaderParameter("fl_color", new Color(spec.Color));
        body.SetShaderParameter("fl_lit", spec.Lights ? 1f : 0f);
        body.SetShaderParameter("fl_police", spec.Kind == "police_drone");
        var glow = new ShaderMaterial { Shader = _glowShader ??= new Shader { Code = GlowCode } };
        glow.SetShaderParameter("fl_police", spec.Kind == "police_drone");
        ShaderMaterial? beam = null;
        if (spec.Search is { } search)
        {
            beam = new ShaderMaterial { Shader = _beamShader ??= new Shader { Code = BeamCode } };
            beam.SetShaderParameter("fl_color", new Color(search.Color));
        }
        var meshes = FlightMeshes.Of(spec.Kind);
        MeshInstance3D Part(string name, Mesh mesh, Material material, float seen) => new()
        {
            Name = name, Mesh = mesh, MaterialOverride = material, VisibilityRangeEnd = seen, VisibilityRangeEndMargin = seen * .05f,
            CastShadow = GeometryInstance3D.ShadowCastingSetting.Off, GIMode = GeometryInstance3D.GIModeEnum.Disabled,
        };
        var crafts = new Craft[spec.Motion.Count];
        for (int i = 0; i < crafts.Length; i++)
        {
            var craft = new Craft
            {
                Node = new Node3D { Name = $"Craft{i}", Visible = false },
                Body = Part("Body", meshes.Body, body, spec.Hovers ? 260 : spec.Kind == "blimp" ? 3000 : 900),
                Glow = Part("Glow", meshes.Glow, glow, spec.Hovers ? 700 : 3000),
            };
            // The quads are blown up in the shader: their points alone are no size to cull by.
            craft.Glow.ExtraCullMargin = 6;
            craft.Glow.Visible = spec.Lights;
            craft.Glow.SetInstanceShaderParameter("fl_shift", (float)(i * .37 % 1));
            craft.Body.SetInstanceShaderParameter("fl_shift", (float)(i * .37 % 1));
            craft.Node.AddChild(craft.Body);
            craft.Node.AddChild(craft.Glow);
            node.AddChild(craft.Node);
            if (beam is not null)
            {
                craft.Beam = Part("Beam", BeamMesh(), beam, 500);
                craft.Beam.Visible = false;
                node.AddChild(craft.Beam);
            }
            crafts[i] = craft;
        }
        var built = new Built { Spec = spec, Node = node, Crafts = crafts, Body = body, Glow = glow, Beam = beam };
        if (spec.Screen is { } screen && _models is not null)
        {
            var task = HangScreens(built, screen);
            _pending.Add(task);
            _ = Forget(task);
        }
        return built;
    }

    private async Task Forget(Task task) { try { await task; } finally { _pending.Remove(task); } }

    /// <summary>The blimp's screen on both flanks: the library model, a board behind it.</summary>
    private async Task HangScreens(Built b, JsonElement row)
    {
        var spec = WorldPropMath.SceneSpec(row, 0);
        string url = ModelVariants.PickModelVariant(spec, "full");
        double Distance() => b.Crafts.Min(c => SceneModels.ToCamera(c.Node));
        if (url.Length == 0 || await _models!.GetAsync(url, distance: Distance) is not { } template) return;
        await _models.Mounts.Turn(Distance);
        if (!IsInstanceValid(this) || _built.GetValueOrDefault(b.Spec.Id) != b) return;
        float scale = (float)Json.Num(row, "scale", 1), high = (float)Json.Num(row, "height_m", 1) * scale, wide = (float)Json.Num(row, "width_m", 1) * scale;
        var dark = new StandardMaterial3D { AlbedoColor = new Color(.05f, .05f, .06f), Roughness = .6f };
        foreach (var craft in b.Crafts)
            foreach (int side in new[] { -1, 1 })
            {
                var placed = ModelPlacement.Place(ModelCache.Instance(template), spec);
                SceneModels.CastNone(placed);
                // The model's front (+z) looks out of the flank.
                var hook = new Node3D { Name = side < 0 ? "ScreenLeft" : "ScreenRight", Position = new Vector3(5.6f * side, -high / 2, 0),
                                        Basis = new Basis(Vector3.Up, MathF.PI / 2 * side) * Basis.FromScale(Vector3.One * scale) };
                hook.AddChild(placed);
                craft.Node.AddChild(hook);
                var board = new MeshInstance3D { Name = "Board", Mesh = new BoxMesh { Size = new Vector3(1.4f, high + .6f, wide + .6f) }, MaterialOverride = dark,
                                                 Position = new Vector3(4.85f * side, 0, 0), CastShadow = GeometryInstance3D.ShadowCastingSetting.Off };
                craft.Node.AddChild(board);
                craft.Boards.Add(hook);
                craft.Boards.Add(board);
                if (MotionProps.Apply(placed, spec.Motion) is { } motion) craft.Screens.Add(motion);
            }
    }

    // ---- the frame ----

    public void Tick(double dt, double motion, double night, Vector3 camera)
    {
        if (_built.Count == 0) return;
        _stood = motion == _lastMotion ? _stood + dt : 0;
        _lastMotion = motion;
        bool audible = _stood < 0.3 && !MotionProps.Still && SoundAllowed();
        foreach (var b in _built.Values)
        {
            foreach (var m in new[] { b.Body, b.Glow })
            {
                m.SetShaderParameter("fl_time", (float)(motion % 64));
                m.SetShaderParameter("fl_night", (float)night);
            }
            b.Beam?.SetShaderParameter("fl_night", (float)night);
            (double D, Vector3 At, Vector3 Going)? heard = null;
            for (int i = 0; i < b.Crafts.Length; i++)
            {
                var c = b.Crafts[i];
                if (MotionProps.Still)
                {
                    c.Node.Visible = false;
                    if (c.Beam is not null) c.Beam.Visible = false;
                    Unlight(c);
                    continue;
                }
                var (at, going, keep) = Fly(b.Spec, c, motion, i);
                double d = at.DistanceTo(camera);
                // One right before the eye gives way.
                float near = (float)Math.Clamp((d - b.Spec.BodyM * .7) / Math.Max(.3, b.Spec.BodyM * .6), 0, 1);
                float shown = (float)keep * near;
                c.Node.Visible = shown > 0;
                c.Body.SetInstanceShaderParameter("fl_keep", shown);
                c.Glow.SetInstanceShaderParameter("fl_keep", shown);
                foreach (var board in c.Boards) board.Visible = shown > .5f;
                foreach (var screen in c.Screens) screen.Tick(motion, null, null);
                if (heard is null || d < heard.Value.D) heard = (d, at, going);
                if (b.Spec.Search is { } search) Search(b, c, search, at, motion, night, keep, i);
            }
            if (!b.Spec.Sound) continue;
            if (b.Sound is null) b.Node.AddChild(b.Sound = new TrainSound(() => _hum ??= Hum()) { Name = "Sound" });
            double away = heard is { D: > .5 } h ? h.Going.Dot((h.At - camera) / (float)h.D) : 0;
            b.Sound.Set(audible && heard is { } n ? FlightSoundMath.Volume(b.Spec.Kind, n.D) * (Indoor ? TrainSoundMath.Muffled : 1) : 0,
                        FlightSoundMath.Of(b.Spec.Kind).Pitch * TrainSoundMath.Pitch(away), heard?.At ?? camera, dt);
        }
    }

    /// <summary>Puts a vehicle where it is now; answers its place, its velocity and how much of it is there.</summary>
    private static (Vector3 At, Vector3 Going, double Keep) Fly(FlightSpec spec, Craft c, double motion, int i)
    {
        var s = MotionMath.Flight(spec.Motion, spec.LengthM, motion, i);
        var p = spec.At(s.S);
        var (dx, dy, dz, bend) = spec.Heading(s.S);
        var at = new Vector3((float)p.X, (float)p.Y, (float)p.Z);
        double yaw = Math.Atan2(dx, dz) + s.TurnDeg * Math.PI / 180;
        Basis stance;
        if (spec.Hovers)
        {
            at.Y += (float)(.1 * Math.Sin(2 * Math.PI * (motion / 3.1 + i * .37)));
            // Leaning into its way, level while it turns round.
            stance = new Basis(Vector3.Up, (float)yaw) * new Basis(Vector3.Right, (float)(.14 * Math.Abs(Math.Cos(s.TurnDeg * Math.PI / 180))));
        }
        else
        {
            double roll = spec.Kind == "blimp" ? 0 : Math.Clamp(bend * 1.2, -28, 28) * Math.PI / 180;
            stance = new Basis(Vector3.Up, (float)yaw) * new Basis(Vector3.Right, (float)-Math.Asin(Math.Clamp(dy, -1, 1))) * new Basis(Vector3.Back, (float)roll);
        }
        c.Node.Transform = new Transform3D(stance, at);
        float way = (float)(spec.Motion.SpeedMps * Math.Cos(s.TurnDeg * Math.PI / 180));
        return (at, new Vector3((float)dx, (float)dy, (float)dz) * way, s.Keep);
    }

    private void Search(Built b, Craft c, SearchLightSpec search, Vector3 at, double motion, double night, double keep, int i)
    {
        var (ax, az) = MotionMath.SearchAim(b.Spec.Motion, motion, i);
        double x = at.X + ax, z = at.Z + az;
        var lamp = at - new Vector3(0, .15f * (float)b.Spec.BodyM, 0);
        var ground = new Vector3((float)x, (float)_height.GroundAt(x, z), (float)z);
        var dir = ground - lamp;
        double far = Math.Max(.5, dir.Length());
        dir = dir.Normalized();
        if (_lights is not null)
        {
            c.Light ??= _lights.Register(new ScenePropLight(search.Color, search.Intensity, search.RangeM, "none", "night", .22, new P2(0, 0), Math.Max(1, lamp.Y - ground.Y))
                                         { Kind = "spot", ConeDeg = search.ConeDeg }, lamp, "");
            _lights.Move(c.Light, lamp);
            _lights.Aim(c.Light, dir, Math.Max(1, lamp.Y - ground.Y));
            _lights.Drive(c.Light, null, keep);
        }
        if (c.Beam is null) return;
        c.Beam.Visible = night > .05 && keep > 0;
        // The cone opens along +z: 1 m long and 1 m in radius, stretched to the ground.
        float wide = (float)(far * Math.Tan(search.ConeDeg * Math.PI / 360));
        var up = Math.Abs(dir.Y) > .99f ? Vector3.Forward : Vector3.Up;
        c.Beam.Transform = new Transform3D(Basis.LookingAt(-dir, up) * Basis.FromScale(new Vector3(wide, wide, (float)far)), lamp);
        c.Beam.SetInstanceShaderParameter("fl_keep", (float)keep);
    }

    private static ArrayMesh? _beam;
    private static ArrayMesh BeamMesh()
    {
        if (_beam is not null && IsInstanceValid(_beam)) return _beam;
        var st = new SurfaceTool();
        st.Begin(Mesh.PrimitiveType.Triangles);
        const int around = 28;
        void Put(int i, float v)
        {
            float a = MathF.Tau * i / around, r = Mathf.Lerp(.02f, 1, v);
            st.SetNormal(new Vector3(MathF.Cos(a), MathF.Sin(a), 0));
            st.SetUV(new Vector2((float)i / around, v));
            st.AddVertex(new Vector3(MathF.Cos(a) * r, MathF.Sin(a) * r, v));
        }
        for (int i = 0; i < around; i++)
            foreach (var (k, v) in new[] { (i, 0f), (i + 1, 0f), (i + 1, 1f), (i, 0f), (i + 1, 1f), (i, 1f) }) Put(k, v);
        return _beam = st.Commit();
    }

    private static AudioStreamWav? _hum;

    /// <summary>2 s of 22.05 kHz mono: four rotors a little out of tune over the rush of air; the end is faded into the start. Fixed seed.</summary>
    public static AudioStreamWav Hum()
    {
        const int rate = 22050, fade = rate / 5, n = rate * 2 + fade;
        var rng = new Random(616);
        var s = new float[n];
        double air = 0;
        for (int i = 0; i < n; i++)
        {
            double t = (double)i / rate, v = 0;
            foreach (double f in new[] { 176.0, 181, 187.5, 192 })
                for (int k = 1; k <= 6; k++) v += Math.Sin(2 * Math.PI * f * k * t + k * f) / (k * (k == 1 ? 1.6 : 1));
            air += (rng.NextDouble() * 2 - 1 - air) * .25;
            s[i] = (float)(v * .09 + air * .28);
        }
        for (int i = 0; i < fade; i++) s[i] = s[i] * i / fade + s[n - fade + i] * (1 - (float)i / fade);
        var data = new byte[(n - fade) * 2];
        for (int i = 0; i < n - fade; i++)
        {
            short v = (short)Math.Clamp(s[i] * .7 * short.MaxValue, short.MinValue, short.MaxValue);
            (data[2 * i], data[2 * i + 1]) = ((byte)(v & 0xff), (byte)((v >> 8) & 0xff));
        }
        return new AudioStreamWav { Format = AudioStreamWav.FormatEnum.Format16Bits, MixRate = rate, Stereo = false, Data = data,
                                    LoopMode = AudioStreamWav.LoopModeEnum.Forward, LoopBegin = 0, LoopEnd = n - fade };
    }

    private static Shader? _bodyShader, _glowShader, _beamShader;

    /// <summary>The two flashing lamps (parts 5 and 6) at a second: a police drone's in turn, any other one's a short flash.</summary>
    private const string Flash = """
float fl_flash(int kind, float t, bool police) {
	float u = fract(t);
	if (!police) return step(u, 0.12);
	float half_turn = kind == 5 ? u * 2.0 : fract(u + 0.5) * 2.0;
	return half_turn < 1.0 ? step(fract(half_turn * 3.0), 0.55) : 0.0;
}
vec3 fl_lamp(int kind, bool police) {
	if (kind == 3) return vec3(1.0, 0.94, 0.82);
	if (kind == 4) return vec3(1.0, 0.05, 0.03);
	if (!police) return vec3(1.0, 0.12, 0.06);
	return kind == 5 ? vec3(1.0, 0.03, 0.05) : vec3(0.05, 0.2, 1.0);
}
""";

    public const string BodyCode = """
shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx, cull_disabled;

""" + Ground.GroundShader.WeatherHere + """
uniform vec4 fl_color : source_color = vec4(0.3, 0.3, 0.3, 1.0);
uniform float fl_lit = 1.0;
uniform float fl_night = 1.0;
uniform float fl_time = 0.0;
uniform bool fl_police = false;
instance uniform float fl_keep = 1.0;
instance uniform float fl_shift = 0.0;
varying vec2 fl_world;

""" + Flash + """
void vertex() {
	fl_world = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xz;
}

void fragment() {
	int kind = int(UV2.x + 0.5);
	vec3 tint = fl_color.rgb;
	float rough = 0.35;
	float metal = 0.4;
	vec3 shine = vec3(0.0);
	float grain = fract(52.9829189 * fract(dot(FRAGCOORD.xy, vec2(0.06711056, 0.00583715))));
	if (grain >= fl_keep) discard;
	if (kind == 1) {
		tint = vec3(0.035);
		rough = 0.6;
	} else if (kind == 2) {
		tint = vec3(0.015, 0.02, 0.03);
		rough = 0.06;
		metal = 0.0;
	} else if (kind >= 3 && kind <= 6) {
		tint = vec3(0.1);
		shine = fl_lamp(kind, fl_police) * 6.0 * fl_lit * (kind > 4 ? fl_flash(kind, fl_time + fl_shift, fl_police) : 1.0);
	} else if (kind == 7) {
		// A turning rotor: two blades and the ring of their tips (UV = the place on the disc, whole turns per second).
		float turn = fl_time * 6.2831853 * 7.0 + fl_shift * 40.0;
		vec2 blade = mat2(vec2(cos(turn), -sin(turn)), vec2(sin(turn), cos(turn))) * UV;
		float r = length(UV);
		if (abs(blade.y) > 0.10 && (r < 0.94 || r > 1.0)) discard;
		tint = vec3(0.25);
		metal = 0.0;
	} else if (kind == 8) {
		tint = vec3(0.02);
		shine = vec3(0.25, 0.75, 1.0) * 3.5 * fl_lit;
	} else if (kind == 9) {
		float pane = step(0.18, fract(UV.x / 0.9)) * step(-6.1, UV.y) * step(UV.y, -5.5);
		tint = mix(vec3(0.12), vec3(0.02), pane);
		shine = vec3(1.0, 0.72, 0.4) * pane * fl_lit * mix(0.3, 1.2, fl_night);
	}
	float wet = wx_here(fl_world).x * 0.7;
	if (!FRONT_FACING) NORMAL = -NORMAL;
	ALBEDO = tint * mix(1.0, 0.75, wet);
	ROUGHNESS = mix(rough, min(rough, 0.18), wet);
	METALLIC = metal;
	EMISSION = shine;
}
""";

    public const string GlowCode = """
shader_type spatial;
render_mode unshaded, blend_add, cull_disabled, depth_draw_never, shadows_disabled;

uniform float fl_night = 1.0;
uniform float fl_time = 0.0;
uniform bool fl_police = false;
instance uniform float fl_keep = 1.0;
instance uniform float fl_shift = 0.0;

""" + Flash + """
void vertex() {
	vec4 middle = MODELVIEW_MATRIX * vec4(VERTEX, 1.0);
	// Far away a lamp keeps a pixel or two.
	float size = max(UV2.y, -middle.z * 0.006);
	middle.xy += (UV - 0.5) * size;
	middle.z += 0.05;
	POSITION = PROJECTION_MATRIX * middle;
}

void fragment() {
	int kind = int(UV2.x + 0.5);
	float r = length(UV - 0.5) * 2.0;
	float soft = pow(max(0.0, 1.0 - r), 2.6);
	float on = kind > 4 ? fl_flash(kind, fl_time + fl_shift, fl_police) : 0.7;
	ALBEDO = fl_lamp(kind, fl_police) * soft * on * fl_keep * mix(0.2, 0.8, fl_night);
}
""";

    public const string BeamCode = """
shader_type spatial;
render_mode unshaded, blend_add, cull_disabled, depth_draw_never, shadows_disabled;

""" + Ground.GroundShader.WeatherHere + """
uniform vec4 fl_color : source_color = vec4(1.0);
uniform float fl_night = 1.0;
instance uniform float fl_keep = 1.0;
varying vec2 fl_world;

void vertex() {
	fl_world = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xz;
}

void fragment() {
	// Thick in the middle, gone at the rim; brightest at the lamp. Rain in the air shows it better.
	float facing = pow(abs(dot(normalize(NORMAL), normalize(VIEW))), 2.0);
	// UV.y passes 1 on the rim (MSAA shades a pixel's middle, outside the triangle); pow of a negative is NaN, a white ball under bloom.
	float along = pow(max(0.0, 1.0 - UV.y), 1.4) * smoothstep(0.0, 0.02, UV.y);
	ALBEDO = fl_color.rgb * facing * along * fl_night * fl_keep * (0.10 + 0.07 * wx_here(fl_world).x);
}
""";
}
