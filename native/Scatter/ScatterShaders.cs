using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Godot;
using AnimaNative.Scene;

namespace AnimaNative.Scatter;

/// <summary>
/// The scatter and undergrowth materials, with the browser's wind (<c>applySway</c> in
/// the browser scene's <c>ground.ts</c>) as a Godot spatial vertex shader:
///
///   swayDir   = normalize(instanceMatrixᵀ · (0.8, 0, 0.6)) / |instanceMatrix col 0|   (world-fixed, metres)
///   swayPhase = fract(sin(dot(instance translation xz, (12.9898, 78.233))) · 43758.5453) · 2π
///   swayUp    = (max(y, 0) / uSwayRef)²
///   xz       += amp · swayUp · sin(t · 1.7 + swayPhase) · swayDir.xz
///
/// The amplitude is a LITERAL like in the browser (one program per amplitude, two decimals), so an
/// amplitude below 0.01 compiles no wind at all (the browser does not patch it). In Godot the multimesh
/// instance transform is already folded into <c>MODEL_MATRIX</c> inside <c>vertex()</c>, and the scatter
/// node sits at the origin, so <c>MODEL_MATRIX</c> is three's <c>instanceMatrix</c>.
///
/// Fragment side, kept to what three's MeshStandardMaterial does with these inputs: albedo map × colour
/// (× instance colour for the undergrowth), roughness/metallic, alpha cut, Lambert diffuse + GGX. Received sun shadows
/// follow the Graphics tab's "Vegetation shadows" (<see cref="VegetationShadows"/>): on, the program reads the sun's
/// shadow like any lit material; off, it is compiled with <c>shadows_disabled</c> (the browser's
/// <c>receiveShadow = false</c>). The switch swaps the shader of every tracked material (<see cref="SetReceiveShadows"/>),
/// both variants come from the same cache.
/// Task 53 / E7-T8 chains the shared per-fragment corridor after wind, including instanced undergrowth.
/// The undergrowth has its own program family since terrain look stage 4a (<see cref="UndergrowthCode"/>).
/// The ground hole patch remains separate.
///
/// The hemisphere pair as a shader term (Task 26c, like the terrain's in Task 26b — <see cref="World.HemiUniforms"/>): the
/// scatter and undergrowth nodes sit on <see cref="World.HemiUniforms.Layer"/>, which the two pair lights skip, and the
/// fragment adds <c>EMISSION = albedo · (1 − metallic) · av_hemi · n.y</c> instead — the exact sum Godot forms for the
/// pair on a Lambert surface (<c>colour·E·π · max(N·L, 0)/π</c> each, the lower one negative, then × albedo × ao ×
/// (1 − metallic); ao is 1, n is the shading normal after Godot's back-face flip, which is what the lights read).
/// </summary>
public static class ScatterShaders
{
    public const double SwaySpeed = 1.7;
    public const double SwayMinM = TerrainTypeInfo.SwayMinM, SwayMaxM = TerrainTypeInfo.SwayMaxM;
    private static readonly Dictionary<string, Shader> Cache = new();

    /// <summary>Whether new and tracked scatter/undergrowth programs read the sun's shadow (the vegetation-shadow switch).</summary>
    public static bool ReceiveShadows { get; private set; } = true;

    /// <summary>One live scatter/undergrowth material and the program flags it was made with (its variant is swapped).</summary>
    private sealed record Tracked(WeakReference<ShaderMaterial> Material, double Amp, bool Textured, bool InstanceColor, bool AlphaCut,
                                  bool CullDisabled)
    {
        /// <summary>A program of its own family (the styled undergrowth): asked again for the current receive variant.</summary>
        public Func<Shader>? Variant { get; init; }
    }
    private static readonly List<Tracked> Live = new();
    private static int _pruneAt = 64;

    /// <summary>The live tracked materials (dead ones are dropped on the way), for the switch and the checks.</summary>
    public static List<ShaderMaterial> Materials()
    {
        var live = new List<ShaderMaterial>();
        lock (Live)
        {
            Live.RemoveAll(t => !t.Material.TryGetTarget(out var m) || !GodotObject.IsInstanceValid(m));
            foreach (var t in Live)
                if (t.Material.TryGetTarget(out var m)) live.Add(m);
        }
        return live;
    }

    /// <summary>
    /// The vegetation-shadow switch's receive half: every tracked material gets the variant with (on) or without (off)
    /// <c>shadows_disabled</c>; materials made afterwards are made with it. Same uniform names in both variants, so every
    /// parameter stays.
    /// </summary>
    public static void SetReceiveShadows(bool on)
    {
        if (ReceiveShadows == on) return;
        ReceiveShadows = on;
        List<Tracked> all;
        lock (Live) all = Live.ToList();
        foreach (var t in all)
            if (t.Material.TryGetTarget(out var m) && GodotObject.IsInstanceValid(m))
                m.Shader = t.Variant?.Invoke() ?? Get(t.Amp, t.Textured, t.InstanceColor, t.AlphaCut, t.CullDisabled);
    }

    private static ShaderMaterial Track(ShaderMaterial m, double amp, bool textured, bool instanceColor, bool alphaCut, bool cullDisabled,
                                        Func<Shader>? variant = null)
    {
        lock (Live)
        {
            // Drop the dead entries now and then (scatter cells come and go all session), amortised by doubling.
            if (Live.Count >= _pruneAt)
            {
                Live.RemoveAll(t => !t.Material.TryGetTarget(out var old) || !GodotObject.IsInstanceValid(old));
                _pruneAt = Math.Max(64, Live.Count * 2);
            }
            Live.Add(new Tracked(new WeakReference<ShaderMaterial>(m), amp, textured, instanceColor, alphaCut, cullDisabled) { Variant = variant });
        }
        return m;
    }

    /// <summary>The literal the browser compiles (<c>applySway</c>): clamped to 0.5, two decimals; 0 = none.</summary>
    public static double Amp(double swayM)
    {
        double amp = Js.Round(Math.Min(Math.Max(swayM, 0), SwayMaxM) * 100) / 100;
        return amp >= SwayMinM ? amp : 0;
    }

    /// <summary>The program for these flags in the current receive variant (<see cref="ReceiveShadows"/>).</summary>
    public static Shader Get(double amp, bool textured, bool instanceColor, bool alphaCut, bool cullDisabled)
    {
        bool receive = ReceiveShadows;
        string key = $"{amp:0.00}|{textured}|{instanceColor}|{alphaCut}|{cullDisabled}|{receive}";
        if (Cache.TryGetValue(key, out var s)) return s;
        s = new Shader { Code = OcclusionShader.Inject(Code(amp, textured, instanceColor, alphaCut, cullDisabled, receive)) };
        // Shader safety (Task S3c): a sway shader that does not compile falls back to the same material without
        // the wind (same uniform names, so every SetShaderParameter still lands) instead of the error colour.
        if (!World.ShaderSafety.Ok(s, $"scatter[sway={amp:0.00}{(textured ? ",tex" : "")}{(instanceColor ? ",inst" : "")}{(alphaCut ? ",cut" : "")}{(cullDisabled ? ",both" : "")}]"))
            s = new Shader { Code = OcclusionShader.Inject(Code(0, textured, instanceColor, alphaCut, cullDisabled, receive)) };
        Cache[key] = s;
        return s;
    }

    /// <param name="receiveShadows">false = <c>shadows_disabled</c> (no sun shadow read on this program).</param>
    public static string Code(double amp, bool textured, bool instanceColor, bool alphaCut, bool cullDisabled, bool receiveShadows)
    {
        var inv = CultureInfo.InvariantCulture;
        string bend = amp > 0
            ? $@"
	vec3 sway_dir = normalize(transpose(mat3(MODEL_MATRIX)) * vec3(0.8, 0.0, 0.6)) / max(length(MODEL_MATRIX[0].xyz), 1e-6);
	float sway_phase = fract(sin(dot(MODEL_MATRIX[3].xz, vec2(12.9898, 78.233))) * 43758.5453) * 6.2831853;
	float sway_up = pow(max(VERTEX.y, 0.0) / sway_ref, 2.0);
	VERTEX.xz += {amp.ToString("0.00", inv)} * sway_up * sin(TIME * {SwaySpeed.ToString("0.00", inv)} + sway_phase) * sway_dir.xz;"
            : "";
        string albedo = textured ? "texture(albedo_tex, UV) * albedo_color" : "albedo_color";
        if (instanceColor) albedo = $"({albedo}) * COLOR";
        return $@"shader_type spatial;
render_mode {(cullDisabled ? "cull_disabled" : "cull_back")}, depth_draw_opaque, diffuse_lambert, specular_schlick_ggx{(receiveShadows ? "" : ", shadows_disabled")};
uniform vec4 albedo_color : source_color = vec4(1.0);
{(textured ? "uniform sampler2D albedo_tex : source_color, filter_linear_mipmap, repeat_enable;" : "")}
uniform float roughness_v = 0.95;
uniform float metallic_v = 0.0;
uniform float sway_ref = 1.0;
uniform vec3 av_hemi = vec3(0.0);
{(alphaCut ? "uniform float alpha_cut = 0.5;" : "")}
void vertex() {{{bend}
}}
void fragment() {{
	vec4 c = {albedo};
	ALBEDO = c.rgb;
	ROUGHNESS = roughness_v;
	METALLIC = metallic_v;
	EMISSION = c.rgb * (1.0 - metallic_v) * av_hemi * normalize((INV_VIEW_MATRIX * vec4(NORMAL, 0.0)).xyz).y;
{(alphaCut ? "	ALPHA = c.a;\n	ALPHA_SCISSOR_THRESHOLD = alpha_cut;" : "")}
}}
";
    }

    /// <summary>three's <c>new Color(hex).multiplyScalar(k)</c> (linear working space) as the sRGB colour a
    /// <c>source_color</c> uniform expects.</summary>
    public static Color ScaledColor(string hex, double k)
    {
        Color c;
        try { c = Color.FromHtml(hex); } catch (Exception) { c = new Color(0.533f, 0.533f, 0.533f); }
        var lin = c.SrgbToLinear();
        var scaled = new Color((float)(lin.R * k), (float)(lin.G * k), (float)(lin.B * k), 1f);
        return scaled.LinearToSrgb();
    }

    /// <summary>The tuft stand-in of a scatter entry (<c>buildScatter</c>): kind colour × 0.75, roughness 0.95.</summary>
    public static ShaderMaterial Tuft(string kindColor, double sway, double refH)
    {
        double amp = Amp(sway);
        var m = Track(new ShaderMaterial { Shader = Get(amp, false, false, false, false) }, amp, false, false, false, false);
        World.HemiUniforms.Bind(m);
        m.SetShaderParameter("albedo_color", ScaledColor(kindColor, 0.75));
        m.SetShaderParameter("roughness_v", 0.95f);
        m.SetShaderParameter("sway_ref", (float)(refH > 0 ? refH : 1));
        return m;
    }

    /// <summary>A loaded prop's own material (a CLONE in the browser) with the wind on top.</summary>
    public static ShaderMaterial FromGltf(Material? src, double sway, double refH)
        => GltfMaterial(src, sway, refH, null);

    private static readonly Dictionary<string, Shader> BakeCache = new();

    /// <summary>The bake variant of the scatter shader (clip-space X/Y compensation for the frame's aspect), cached per
    /// aspect and flags so a bake does not compile one shader per surface.</summary>
    private static Shader BakeShader(double aspect, bool textured, bool alphaCut, bool cullOff)
    {
        string a = (Math.Max(1, aspect) / aspect).ToString("R", CultureInfo.InvariantCulture);
        string b = Math.Max(1, aspect).ToString("R", CultureInfo.InvariantCulture);
        string key = $"{a}|{b}|{textured}|{alphaCut}|{cullOff}";
        if (BakeCache.TryGetValue(key, out var s)) return s;
        s = new Shader { Code = Code(0, textured, false, alphaCut, cullOff, false)
            .Replace("void vertex() {", "void vertex() {\n\tPOSITION = PROJECTION_MATRIX * MODELVIEW_MATRIX * vec4(VERTEX, 1.0);\n\tPOSITION.xy *= vec2("
                + a + ", " + b + ");") };
        BakeCache[key] = s;
        return s;
    }

    private static ShaderMaterial GltfMaterial(Material? src, double sway, double refH, double? bakeAspect)
    {
        using var std = src is BaseMaterial3D b ? Neutralize(b) : null;
        bool alphaCut = std is { Transparency: BaseMaterial3D.TransparencyEnum.AlphaScissor };
        bool cullOff = std is { CullMode: BaseMaterial3D.CullModeEnum.Disabled };
        var tex = std?.AlbedoTexture;
        double amp = Amp(sway);
        var shader = bakeAspect is double aspect
            ? BakeShader(aspect, tex is not null, alphaCut, cullOff)
            : Get(amp, tex is not null, false, alphaCut, cullOff);
        var m = new ShaderMaterial { Shader = shader };
        if (bakeAspect is null)
        {
            Track(m, amp, tex is not null, false, alphaCut, cullOff);
            World.HemiUniforms.Bind(m);
        }
        m.SetShaderParameter("albedo_color", std?.AlbedoColor ?? Colors.White);
        if (tex is not null) m.SetShaderParameter("albedo_tex", tex);
        m.SetShaderParameter("roughness_v", std?.Roughness ?? 1f);
        m.SetShaderParameter("metallic_v", std?.Metallic ?? 0f);
        m.SetShaderParameter("sway_ref", (float)(refH > 0 ? refH : 1));
        if (alphaCut) m.SetShaderParameter("alpha_cut", std!.AlphaScissorThreshold);
        return m;
    }

    /// <summary>Task 38 (E4-T3), D7: clone before neutralizing. Only an untextured metallic factor strictly above
    /// 0.5 is zeroed; source textures and factors on authored metal remain owned by the imported material.</summary>
    public static BaseMaterial3D Neutralize(BaseMaterial3D src)
    {
        var copy = (BaseMaterial3D)src.Duplicate();
        if (copy.MetallicTexture is null && copy.Metallic > 0.5f) copy.Metallic = 0;
        return copy;
    }

    /// <summary>Task 38 (E4-T3): the same material as the native scatter, with no wind or live hemisphere binding.
    /// A square Camera3D frustum conservatively encloses the frame; adjusting clip X/Y preserves the browser's rectangular
    /// orthographic frame exactly in a 128² texture, without stretching geometry, normals or light directions.</summary>
    public static ShaderMaterial ForImpostorBake(Material? src, double aspect, Vector3 hemi)
    {
        var m = GltfMaterial(src, 0, 1, aspect);
        m.SetShaderParameter("av_hemi", hemi);
        return m;
    }

    /// <summary>Task 38 (E4-T3): sRGB input, opaque alpha scissor, +Z front face. Orientation lives in the LOD
    /// instance matrices, never in a per-frame billboard shader. StageAmbience uses linear tonemapping/exposure 1.</summary>
    private static Shader? _impostorShader;
    private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<Texture2D, ShaderMaterial> ImpostorMaterials = new();

    /// <summary>The billboard material of one bake: ONE shader for every billboard and one material per baked texture,
    /// shared by all entries leasing that URL. A shader per call compiled hundreds of shaders on every scatter rebuild
    /// (136–212 ms main-thread applies, multi-second first-use hitches on the 2026-10-28 bench).</summary>
    public static ShaderMaterial Impostor(Texture2D texture)
        => ImpostorMaterials.GetValue(texture, t =>
        {
            _impostorShader ??= new Shader { Code = OcclusionShader.Inject(@"shader_type spatial;
render_mode unshaded, cull_back, depth_draw_opaque, shadows_disabled;
uniform sampler2D albedo_tex : source_color, filter_linear_mipmap, repeat_disable;
void fragment() {
    vec4 c = texture(albedo_tex, UV);
    ALBEDO = c.rgb;
    ALPHA = c.a;
    ALPHA_SCISSOR_THRESHOLD = 0.5;
}") };
            var m = new ShaderMaterial { Shader = _impostorShader };
            m.SetShaderParameter("albedo_tex", t);
            return m;
        });

    // ── The styled undergrowth (terrain look stage 4a) ───────────────────────────────────────────────────────────────

    private static readonly Dictionary<string, Shader> UgCache = new();

    /// <summary>The undergrowth program of one draw family in the current receive variant (cached; the corridor patch on).</summary>
    public static Shader UndergrowthShader(UgDraw draw)
    {
        bool receive = ReceiveShadows;
        string key = $"{draw}|{receive}";
        if (UgCache.TryGetValue(key, out var s)) return s;
        s = new Shader { Code = OcclusionShader.Inject(UndergrowthCode(draw, receive)) };
        World.ShaderSafety.Ok(s, $"undergrowth[{draw}]");
        UgCache[key] = s;
        return s;
    }

    /// <summary>
    /// The undergrowth program (§ A9, terrain look stage 4a). Vertex: the browser's wind with the amplitude as a UNIFORM
    /// (<c>sway_amp</c> metres at the tip, quadratic in the height over <c>sway_ref</c>), then the smooth distance fade —
    /// the whole instance shrinks about its foot by <c>1 − smoothstep(start, fade_end, d)</c>, <c>start = fade_start +
    /// INSTANCE_CUSTOM.a · fade_jitter · (fade_end − fade_start)</c>, d = camera → instance origin (the CPU twin is
    /// <see cref="UndergrowthStyles.FadeScale"/>). Colours: <c>COLOR</c> = the body colour, <c>INSTANCE_CUSTOM.rgb</c> = the
    /// accent, both linear. Cards and the flat patch: the art texture's R × 2 is the painted shade (root dark → tip
    /// light), G mixes body → accent, A is cut at <c>alpha_cut</c>; both sides drawn and the normal written straight up, so
    /// a card is lit like the ground under it. Solids: their own normals, u = the accent share, v brightens toward the top.
    /// The hemisphere pair as the shader term (<see cref="World.HemiUniforms"/>), no shadow cast (the nodes say so).
    /// </summary>
    public static string UndergrowthCode(UgDraw draw, bool receiveShadows)
    {
        bool card = draw != UgDraw.Solid;
        string frag = card
            ? @"	vec4 t = texture(art_tex, UV);
	vec3 c = mix(COLOR.rgb, v_accent, t.g) * (t.r * 2.0);
	ALBEDO = c;
	ROUGHNESS = roughness_v;
	METALLIC = 0.0;
	NORMAL = normalize((VIEW_MATRIX * vec4(0.0, 1.0, 0.0, 0.0)).xyz);
	EMISSION = c * av_hemi;
	ALPHA = t.a;
	ALPHA_SCISSOR_THRESHOLD = alpha_cut;"
            : @"	vec3 c = mix(COLOR.rgb, v_accent, UV.x) * (0.78 + 0.32 * UV.y);
	ALBEDO = c;
	ROUGHNESS = roughness_v;
	METALLIC = 0.0;
	EMISSION = c * av_hemi * normalize((INV_VIEW_MATRIX * vec4(NORMAL, 0.0)).xyz).y;";
        return $@"shader_type spatial;
render_mode {(card ? "cull_disabled" : "cull_back")}, depth_draw_opaque, diffuse_lambert, specular_schlick_ggx{(receiveShadows ? "" : ", shadows_disabled")};
{(card ? "uniform sampler2D art_tex : filter_linear_mipmap, repeat_disable;\nuniform float alpha_cut = 0.4;" : "")}
uniform float roughness_v = 0.95;
uniform float sway_amp = 0.0;
uniform float sway_ref = 1.0;
uniform float fade_start = 30.0;
uniform float fade_end = 60.0;
uniform float fade_jitter = 0.5;
uniform vec3 av_hemi = vec3(0.0);
varying vec3 v_accent;
void vertex() {{
	float ug_d = distance(CAMERA_POSITION_WORLD, MODEL_MATRIX[3].xyz);
	float ug_start = fade_start + INSTANCE_CUSTOM.a * fade_jitter * (fade_end - fade_start);
	float ug_s = 1.0 - smoothstep(ug_start, fade_end, ug_d);
	if (sway_amp > 0.0) {{
		vec3 sway_dir = normalize(transpose(mat3(MODEL_MATRIX)) * vec3(0.8, 0.0, 0.6)) / max(length(MODEL_MATRIX[0].xyz), 1e-6);
		float sway_phase = fract(sin(dot(MODEL_MATRIX[3].xz, vec2(12.9898, 78.233))) * 43758.5453) * 6.2831853;
		float sway_up = pow(max(VERTEX.y, 0.0) / sway_ref, 2.0);
		VERTEX.xz += sway_amp * sway_up * sin(TIME * {SwaySpeed.ToString("0.00", CultureInfo.InvariantCulture)} + sway_phase) * sway_dir.xz;
	}}
	VERTEX *= ug_s;
	v_accent = INSTANCE_CUSTOM.rgb;
}}
void fragment() {{
{frag}
}}
";
    }

    /// <summary>One undergrowth material: an element's art, its share of the kind's wind, its fade band. Tracked for the
    /// vegetation-shadow switch, bound to the hemisphere term.</summary>
    public static ShaderMaterial Undergrowth(UgElementSpec e, Texture2D? tex, double kindSwayM, double fadeM, double cullM)
    {
        var m = Track(new ShaderMaterial { Shader = UndergrowthShader(e.Draw) }, 0, tex is not null, true, tex is not null,
                      e.Draw != UgDraw.Solid, () => UndergrowthShader(e.Draw));
        World.HemiUniforms.Bind(m);
        if (tex is not null)
        {
            m.SetShaderParameter("art_tex", tex);
            m.SetShaderParameter("alpha_cut", (float)UndergrowthArt.AlphaCut);
        }
        m.SetShaderParameter("roughness_v", e.Draw == UgDraw.Solid ? (e.Id == UgElement.Mushroom ? 0.7f : 0.9f) : 0.95f);
        m.SetShaderParameter("sway_amp", (float)(Amp(kindSwayM) * e.Sway));
        m.SetShaderParameter("sway_ref", (float)e.HRefM);
        m.SetShaderParameter("fade_start", (float)fadeM);
        m.SetShaderParameter("fade_end", (float)cullM);
        m.SetShaderParameter("fade_jitter", (float)UndergrowthStyles.FadeJitter);
        return m;
    }
}
