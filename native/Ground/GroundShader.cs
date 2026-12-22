using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using AnimaNative.Scatter;
using AnimaNative.Sky;
using AnimaNative.Terrain;
using AnimaNative.Water;
using Godot;

namespace AnimaNative.Ground;

/// <summary>
/// The ground material of the browser's open world as ONE Godot spatial shader — the chain
/// <c>scene/ground.ts</c> <c>rebuildBase</c> builds on the CDLOD terrain, minus what the spike does not draw:
///
///   1. <c>lcCompose</c> (<c>packages/scene-render/src/layerCut.ts</c> <c>terrainLayerGlsl</c>) — the layer cut:
///      the pair from the id mask (near window, else the coarse overview, else bare ground), the distance
///      rebuilt from the four sd texels of the own id texel (<c>lcSdAt</c>), the edge-noise push, the cut
///      (<c>lcWeight</c>: smoothstep of layer A's width, or the pixel-wide step at width 0), two
///      <c>textureGrad</c> samples per layer out of ONE texture array (the narrow one and the broad anti-tile
///      one), mixed by noise; albedo = that × the material colour (white).
///   2. <c>applyNaturalGround</c> (<c>scene/naturalGround.ts</c>) stages (2) colour patches and (3) height AO
///      on the composited albedo, then the clamp. Stage (1) is <c>USE_MAP</c>-guarded and the terrain has no map.
///   0. the CDLOD vertex stage of <c>patchTerrainLod</c> (<see cref="TerrainLodGlsl"/>: one instanced 33 × 33 patch per
///      piece, <c>INSTANCE_CUSTOM</c> = (x, z, size, level), heights out of the R32F pyramids, the block-descent morph;
///      the water variant lifts each tap onto the mirror and hands its depth to the fragment as <c>v_wet</c>).
///   3. the shading normal of <c>patchTerrainLod</c> (<c>tlodNormalAt</c>, see <see cref="TerrainNormal"/>).
///   4. three's <c>MeshStandardMaterial</c> lighting with <c>surfaceMaterial</c>'s matte defaults:
///      roughness 0.85, metalness 0.02, Lambert diffuse + GGX specular (Godot <c>diffuse_lambert</c>).
///
/// 5. the basement hole (<c>patchHole</c>, Task 16): while <c>hole_on</c>, a fragment whose world xz lies strictly
///    inside <c>hole_rect</c> (minX, minZ, maxX, maxZ) is discarded — the open view looks down into a cellar.
///
/// 6. the exploration veil (<c>applyFogVeil</c>, <c>scene/fogVeil.ts</c>, Task 26) on every variant, plain included: the
///    explored-cells textures A/B (one R8 texel per 64 m cell, linear filter = the 32 m soft edge, clamp to the zero
///    ring), crossfaded by <c>fv_mix</c>; the haze takes <c>fv_alpha · (1 − explored)</c> of the FINISHED colour
///    (<c>mix(outgoingLight, uFogColor, a)</c> at three's <c>opaque_fragment</c>). Godot has no hook after the lighting,
///    so the mix goes in as <c>ALBEDO · (1 − a)</c> plus <c>EMISSION = colour · a</c> — exact for the diffuse and
///    ambient share, the matte specular is not scaled (the water variant's trade, see there). On the wet pieces the
///    browser's veil runs BEFORE the water's sky/foam mixes (its body is inserted first), so the haze sits under them.
///    <c>fv_alpha</c> = 0 reads no texture (the uniform branch of the browser).
///
/// Differences that are cost-neutral: the id masks are RG8 UNORM textures read with <c>texelFetch</c> and
/// decoded <c>round(v·255)</c> (Godot's <see cref="Image"/> has no RG8UI format; the browser reads RG8UI
/// through a <c>usampler2D</c> — one fetch either way, exact bytes either way).
/// The literals come out of <see cref="NaturalGround"/> / <see cref="LayerCut"/>, like the browser prints
/// its shader out of the TS constants.
/// </summary>
public static class GroundShader
{
    private static Shader? _shader, _waterShader, _plainShader, _detailShader, _detailWaterShader;

    /// <summary>
    /// The dry ground, or (<paramref name="water"/>) the water variant every wet piece wears (Task S3c / 23); with
    /// <paramref name="detail"/> the terrain look stage 3 program (slope rock, relief normals, macro variation — the
    /// Graphics tab's "Ground detail"). Without it the program is the one before that stage, byte for byte.
    /// </summary>
    public static Shader Get(bool water = false, bool detail = false) => detail
        ? water ? _detailWaterShader ??= new Shader { Code = Code(true, true) } : _detailShader ??= new Shader { Code = Code(false, true) }
        : water ? _waterShader ??= new Shader { Code = Code(true) } : _shader ??= new Shader { Code = Code() };

    /// <summary>The plain terrain (<c>--plain-ground</c>, or the ground surfaces failed): the CDLOD stage under one matte colour.</summary>
    public static Shader Plain() => _plainShader ??= new Shader { Code = PlainCode() };

    /// <summary>The plain terrain's colour (sRGB, the S1a tile colour) and roughness.</summary>
    public static readonly Color PlainColor = new(0.50f, 0.58f, 0.40f);
    public const double PlainRoughness = 0.95;

    /// <summary>
    /// The plain terrain: the same vertex stage (dry, no lift) and the same shading normal, one matte colour, Lambert —
    /// what the S1a vertex-colour material was on the fixed meshes, and the veil. 22 uniforms: the 14 of the stage + the
    /// colour + the veil's 7.
    /// </summary>
    public static string PlainCode() => $@"shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;

uniform vec3 plain_albedo : source_color = vec3({PlainColor.R.ToString("0.00", CultureInfo.InvariantCulture)}, {PlainColor.G.ToString("0.00", CultureInfo.InvariantCulture)}, {PlainColor.B.ToString("0.00", CultureInfo.InvariantCulture)});
{VeilUniformBlock}{HemiUniformBlock}{TerrainLodGlsl.Chunk(false)}
varying vec2 v_world;
{VeilFunctions()}
void vertex() {{
{TerrainLodGlsl.VertexBody}
	v_world = tl_world.xz;
}}

void fragment() {{
	float fv_a = fv_amount(v_world);
	vec3 av_alb = plain_albedo * (1.0 - fv_a);
	vec3 av_n = tl_normal_at(v_world);
	ALBEDO = av_alb;
	EMISSION = fv_color * fv_a{HemiTerm("av_alb", "0.0", "av_n")};
	ROUGHNESS = {L(PlainRoughness)};
	METALLIC = 0.0;
	NORMAL = normalize((VIEW_MATRIX * vec4(av_n, 0.0)).xyz);
}}
";

    /// <summary>A GLSL literal with two decimals — and, like the browser's <c>ngLit</c>, refused when the number does
    /// not survive them (the shader would spend a different number than the maths).</summary>
    public static string L(double v)
    {
        var s = v.ToString("0.00", CultureInfo.InvariantCulture);
        if (double.Parse(s, CultureInfo.InvariantCulture) != v)
            throw new System.InvalidOperationException($"ground shader: {v} does not survive two decimals as \"{s}\"");
        return s;
    }

    public static string Code(bool water = false, bool detail = false)
    {
        var taps = NaturalGround.AoTaps();
        var tapReads = string.Join("\n\t\t\t+ ", System.Array.ConvertAll(taps,
            t => $"ng_height_at(p + vec2({L(t.Dx)}, {L(t.Dz)}))"));
        return $@"shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_lambert, specular_schlick_ggx;

// ---- layer cut (layerCut.ts terrainLayerGlsl) ----
uniform sampler2DArray lc_surf : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D lc_near_id : filter_nearest, repeat_disable;
uniform sampler2D lc_near_sd : filter_nearest, repeat_disable;
uniform sampler2D lc_far_id : filter_nearest, repeat_disable;
uniform vec4 lc_near = vec4(0.0, 0.0, 1.0, 0.0);          // originX, originZ, idStep, idSize (0 = no window)
uniform vec4 lc_near_sd_geom = vec4(0.0, 0.0, 1.0, 1.0);  // originX, originZ, sdStep, sdSize
uniform vec4 lc_far = vec4(0.0, 0.0, 1.0, 0.0);           // originX, originZ, step, 0
uniform vec2 lc_far_size = vec2(0.0);                     // cols, rows
uniform vec2 lc_sd_code = vec2(128.0, 1.0);               // zero, codes per metre
uniform float lc_band_m = 8.0;
uniform vec4 lc_layer[{LayerCut.MaxLayers}];              // edge_blend_m, metres per texture tile, 0, 0

// ---- natural ground (naturalGround.ts) ----
uniform sampler2D ng_height : filter_linear, repeat_disable;
uniform vec4 ng_field = vec4(0.0, 0.0, 1.0, 0.0);
uniform vec2 ng_field_size = vec2(1.0);
uniform float ng_strength = 0.0;

uniform float ground_roughness = 0.85;
uniform float ground_metallic = 0.02;

// ---- basement hole (ground.ts patchHole) ----
uniform vec4 hole_rect = vec4(0.0);   // minX, minZ, maxX, maxZ (world)
uniform float hole_on = 0.0;
{WeatherUniformBlock}{(detail ? DetailUniformBlock : "")}{VeilUniformBlock}{HemiUniformBlock}{(water ? WaterUniforms : "")}{TerrainLodGlsl.Chunk(water)}
varying vec2 v_world;{(detail ? "\nvarying float v_world_y;" : "")}
{VeilFunctions()}
void vertex() {{
{TerrainLodGlsl.VertexBody}
	v_world = tl_world.xz;{(detail ? "\n\tv_world_y = tl_world.y;" : "")}{(water ? "\n\tv_wet = tl_wet;" : "")}
}}

float lc_hash(vec2 p) {{
	return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453);
}}
float lc_noise(vec2 p) {{
	vec2 i = floor(p);
	vec2 f = fract(p);
	vec2 w = f * f * (3.0 - 2.0 * f);
	return mix(mix(lc_hash(i), lc_hash(i + vec2(1.0, 0.0)), w.x),
	           mix(lc_hash(i + vec2(0.0, 1.0)), lc_hash(i + vec2(1.0, 1.0)), w.x), w.y);
}}

float lc_sd_texel(ivec2 t) {{
	int last = int(lc_near_sd_geom.w) - 1;
	return (texelFetch(lc_near_sd, clamp(t, ivec2(0), ivec2(last)), 0).r * 255.0 - lc_sd_code.x) / lc_sd_code.y;
}}

float lc_sd_at(vec2 p, vec2 id_idx) {{
	float ratio = max(floor(lc_near.z / lc_near_sd_geom.z + 0.5), 1.0);
	vec2 t0 = id_idx * ratio;
	vec2 t1 = t0 + (ratio - 1.0);
	vec2 c0 = lc_near_sd_geom.xy + (t0 + 0.5) * lc_near_sd_geom.z;
	float span_m = (ratio - 1.0) * lc_near_sd_geom.z;
	vec2 f = span_m > 0.0 ? (p - c0) / span_m : vec2(0.0);
	float s00 = lc_sd_texel(ivec2(t0));
	float s10 = lc_sd_texel(ivec2(int(t1.x), int(t0.y)));
	float s01 = lc_sd_texel(ivec2(int(t0.x), int(t1.y)));
	float s11 = lc_sd_texel(ivec2(t1));
	return mix(mix(s00, s10, f.x), mix(s01, s11, f.x), f.y);
}}

float lc_weight(float sd, float blend_m, float pixel_m) {{
	float b = max(blend_m, 1e-4);
	float soft = smoothstep(-0.5 * b, 0.5 * b, sd);
	float hard = clamp(sd / max(pixel_m, 1e-6) + 0.5, 0.0, 1.0);
	return blend_m > 0.0 ? soft : hard;
}}

vec3 lc_surface(int layer, vec2 p, vec2 dpdx, vec2 dpdy, float wide) {{
	float size_m = max(lc_layer[layer].y, 0.01);
	vec2 gx = dpdx / size_m;
	vec2 gy = dpdy / size_m;
	vec3 narrow = textureGrad(lc_surf, vec3(p / size_m, float(layer)), gx, gy).rgb;
	vec3 broad = textureGrad(lc_surf,
		vec3(p / size_m * {L(NaturalGround.DetailScale)} + {L(NaturalGround.DetailOffset)}, float(layer)),
		gx * {L(NaturalGround.DetailScale)}, gy * {L(NaturalGround.DetailScale)}).rgb;
	return mix(narrow, broad, wide);
}}

vec3 lc_compose(vec2 p, vec2 dpdx, vec2 dpdy) {{
	ivec2 pair;
	float sd = lc_band_m;
	float near_n = lc_near.w;
	vec2 near_idx = (p - lc_near.xy) / lc_near.z;
	if (near_n > 0.5 && near_idx.x >= 0.0 && near_idx.y >= 0.0 && near_idx.x < near_n && near_idx.y < near_n) {{
		vec2 id_idx = floor(near_idx);
		pair = ivec2(round(texelFetch(lc_near_id, ivec2(id_idx), 0).rg * 255.0));
		sd = lc_sd_at(p, id_idx);
	}} else if (lc_far_size.x > 1.5) {{
		vec2 far_idx = floor((p - lc_far.xy) / lc_far.z);
		far_idx = clamp(far_idx, vec2(0.0), lc_far_size - 1.0);
		pair = ivec2(round(texelFetch(lc_far_id, ivec2(far_idx), 0).rg * 255.0));
	}} else {{
		pair = ivec2(0);
	}}
	int a = pair.x;
	int b = pair.y;
	float blend_m = lc_layer[a].x;
	float cap = min({L(LayerCut.EdgeNoiseM)}, 0.5 * max(blend_m, 0.0));
	float sd_n = sd + (lc_noise(p / {L(LayerCut.EdgeWaveM)} + vec2(5.0, 23.0)) * 2.0 - 1.0) * cap;
	float pixel_m = max(length(dpdx), length(dpdy));
	float w = lc_weight(sd_n, blend_m, pixel_m);
	float wide = lc_noise(p / {L(NaturalGround.MixM)}) * {L(NaturalGround.MixMax)};
	return a == b
		? lc_surface(a, p, dpdx, dpdy, wide)
		: mix(lc_surface(b, p, dpdx, dpdy, wide), lc_surface(a, p, dpdx, dpdy, wide), w);
}}

{(detail ? DetailFunctions() + FarFunctions() : "")}vec2 ng_field_uv_of(vec2 p) {{
	return ((p - ng_field.xy) / ng_field.z + 0.5) / ng_field_size;
}}
float ng_height_at(vec2 p) {{
	return texture(ng_height, ng_field_uv_of(p)).r;
}}

{WeatherFunctions()}{(water ? WaterFunctions() : "")}
void fragment() {{
	vec2 p = v_world;
	// The two derivatives, ONCE and at uniform control flow (layerCut.ts lcCompose).
	vec2 dpdx = dFdx(p);
	vec2 dpdy = dFdy(p);{(detail ? "\n\tfloat gd_hx = dFdx(v_world_y);\n\tfloat gd_hy = dFdy(v_world_y);" : "")}
	// patchHole: the strict test of the browser, after the derivatives so they stay in uniform control flow.
	if (hole_on > 0.5 && p.x > hole_rect.x && p.x < hole_rect.z && p.y > hole_rect.y && p.y < hole_rect.w) discard;
{(detail ? "\tvec4 gd_rel;\n\tvec3 gd_ug_pair;\n\tvec3 alb = gd_compose(p, dpdx, dpdy, gd_rel, gd_ug_pair) * vec3(1.0);" : "\tvec3 alb = lc_compose(p, dpdx, dpdy) * vec3(1.0);")}
	// (2) colour patches — brightness, then saturation through the own luminance; hue untouched.
	float ng_tint = lc_noise(p / {L(NaturalGround.TintM)}) * 2.0 - 1.0;
	float ng_sat = lc_noise(p / {L(NaturalGround.TintM)} + vec2(37.0, 11.0)) * 2.0 - 1.0;
	alb *= 1.0 + {L(NaturalGround.TintAmp)} * ng_tint;
	float ng_lum = dot(alb, vec3(0.2126, 0.7152, 0.0722));
	alb = mix(vec3(ng_lum), alb, 1.0 + {L(NaturalGround.TintAmp)} * ng_sat);
{(detail ? DetailFragment(water) : "")}	// (3) height AO — the ring of four taps against the own height of the overview field.
	if (ng_strength > 0.0) {{
		float ng_own = ng_height_at(p);
		float ng_around = (1.0 / {taps.Length}.0) * (
			{tapReads});
		float ng_t = clamp((ng_around - ng_own) / {L(NaturalGround.AoSpanM)}, -1.0, 1.0);
		float ng_shade = ng_t > 0.0 ? -{L(NaturalGround.AoDown)} * ng_t : -{L(NaturalGround.AoUp)} * ng_t;
		vec2 ng_uv = ng_field_uv_of(p);
		float ng_in = step(0.0, ng_uv.x) * step(ng_uv.x, 1.0) * step(0.0, ng_uv.y) * step(ng_uv.y, 1.0);
		alb *= 1.0 + ng_shade * ng_strength * ng_in;
	}}
	alb = clamp(alb, 0.0, 1.0);
{WetStage(detail)}{(water ? WaterFragment(detail) : detail ? DetailDryFragment : DryFragment)}{WetPost(water, detail)}
}}
";
    }


    // ── Paket 4: the wet look (Core/Sky/Weather.cs WeatherMath, World/WeatherLayer.cs) ──────────────────────────────────
    // Seven global uniforms (project.godot [shader_globals]): wx_wet / wx_rain / wx_splash = 0 without a map run none of it (a
    // uniform branch: a dry world draws exactly what it drew before), the map of the atmosphere zones' weather and the dry
    // mask of hulls and shelters, each with its geometry.

    /// <summary>The weather at a place, for every shader that gets wet: the zones' map (WetMap.cs: R wetness, G rain) where it
    /// reaches, else the world's two values — without a map no texture is read.</summary>
    public const string WeatherHere = @"global uniform float wx_wet;
global uniform float wx_rain;
global uniform sampler2D wx_zone : filter_linear, repeat_disable;
global uniform vec4 wx_zone_geom;                     // originX, originZ, width and depth in metres (width 0 = no map)
// The wetness and the rain at a world point.
vec2 wx_here(vec2 p) {
	if (wx_zone_geom.z <= 0.0) return vec2(wx_wet, wx_rain);
	vec2 uv = (p - wx_zone_geom.xy) / wx_zone_geom.zw;
	if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) return vec2(wx_wet, wx_rain);
	return textureLod(wx_zone, uv, 0.0).rg;
}
";

    public const string WeatherUniformBlock = @"
// ---- Paket 4 weather (WeatherLayer.cs) ----
" + WeatherHere + @"global uniform float wx_splash;
global uniform sampler2D wx_dry;
global uniform vec4 wx_dry_geom;                      // originX, originZ, metres per texel, texels (0 = no mask)
";

    /// <summary>The dry share at a world point (1 = under a hull or a shelter), the puddle share of the layer pair, the puddle
    /// field and the rain rings (CPU twin of the field: <see cref="WeatherMath.Puddle"/>).</summary>
    public static string WeatherFunctions() => $@"float wx_dry_at(vec2 p) {{
	if (wx_dry_geom.w < 0.5) return 0.0;
	vec2 uv = (p - wx_dry_geom.xy) / (wx_dry_geom.z * wx_dry_geom.w);
	if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) return 0.0;
	return texture(wx_dry, uv).r;
}}
float wx_layer_puddles(vec2 p) {{
	ivec2 pair = ivec2(0);
	float sd = lc_band_m;
	vec2 near_idx = (p - lc_near.xy) / lc_near.z;
	if (lc_near.w > 0.5 && near_idx.x >= 0.0 && near_idx.y >= 0.0 && near_idx.x < lc_near.w && near_idx.y < lc_near.w) {{
		vec2 id_idx = floor(near_idx);
		pair = ivec2(round(texelFetch(lc_near_id, ivec2(id_idx), 0).rg * 255.0));
		sd = lc_sd_at(p, id_idx);
	}} else if (lc_far_size.x > 1.5) {{
		vec2 far_idx = clamp(floor((p - lc_far.xy) / lc_far.z), vec2(0.0), lc_far_size - 1.0);
		pair = ivec2(round(texelFetch(lc_far_id, ivec2(far_idx), 0).rg * 255.0));
	}}
	return mix(lc_layer[pair.y].z, lc_layer[pair.x].z, smoothstep(-1.0, 1.0, sd));
}}
float wx_puddle(vec2 p, float share, float wet) {{
	if (share <= 0.0) return 0.0;
	float field = 0.65 * lc_noise(p / {L(WeatherMath.PuddleScaleM)}) + 0.35 * lc_noise(p * 3.0 / {L(WeatherMath.PuddleScaleM)} + vec2(17.0, 5.0));
	float t = 0.75 - 0.4 * share;
	return smoothstep(t, t + {L(WeatherMath.PuddleEdge)}, field) * smoothstep(0.3, 0.7, wet);
}}
vec2 wx_ring(vec2 p, float t) {{
	vec2 q = p * 1.6;
	vec2 cell = floor(q);
	vec2 c = (vec2(lc_hash(cell + 3.1), lc_hash(cell + 7.7)) - 0.5) * 0.4;
	vec2 d = fract(q) - 0.5 - c;
	float r = length(d);
	float ph = fract(t * 0.9 + lc_hash(cell));
	float ring = r - ph * 0.45;
	float a = (1.0 - ph) * exp(-ring * ring * 900.0) * step(r, 0.49);
	return d / max(r, 1e-3) * a * cos(ring * 60.0);
}}
float wx_splash_at(vec2 p, float t) {{
	vec2 q = p * 4.0;
	vec2 cell = floor(q);
	vec2 c = (vec2(lc_hash(cell + 1.3), lc_hash(cell + 9.1)) - 0.5) * 0.6;
	float ph = fract(t * 2.3 + lc_hash(cell + 4.2));
	float r = length(fract(q) - 0.5 - c);
	return pow(1.0 - ph, 4.0) * (1.0 - smoothstep(0.03, 0.06 + 0.05 * ph, r));
}}
";

    /// <summary>The wet stage on the composed albedo (before the variant's output): darker, splashes, the puddles' rings.</summary>
    public static string WetStage(bool detail) => $@"	// Paket 4: the wet look — skipped as a whole where it is dry.
	float wx_m = 0.0;
	float wx_pud = 0.0;
	float wx_rough = 0.0;
	vec3 wx_pn = vec3(0.0, 1.0, 0.0);
	vec2 wx_h = wx_here(p);
	if (wx_h.x > 0.0) {{
		vec3 wx_n0 = {(detail ? "gd_n" : "tl_normal_at(p)")};
		wx_m = wx_h.x * (1.0 - wx_dry_at(p)) * smoothstep({L(WeatherMath.SteepNy)}, {L(WeatherMath.FlatNy)}, wx_n0.y);
		if (wx_m > 0.0) {{
			wx_pud = wx_puddle(p, wx_layer_puddles(p), wx_h.x) * step({L(WeatherMath.PuddleNy)}, wx_n0.y) * wx_m / max(wx_h.x, 1e-4);
			alb *= 1.0 - {L(1 - WeatherMath.GroundDarken)} * wx_m;
			alb *= 1.0 - {L(1 - WeatherMath.PuddleDarken)} * wx_pud;
			wx_rough = mix({L(WeatherMath.GroundWetRoughMin)}, {L(WeatherMath.GroundWetRoughMax)}, lc_noise(p / 1.7 + vec2(3.0, 9.0)));
			float wx_t = mod(TIME, 3600.0);
			if (wx_h.y > 0.0 && wx_pud > 0.0) {{
				vec2 g = wx_ring(p, wx_t) + wx_ring(p * 1.37 + vec2(0.5, 0.2), wx_t + 0.37);
				wx_pn = normalize(vec3(-g.x * 0.6 * wx_h.y, 1.0, -g.y * 0.6 * wx_h.y));
			}}
			if (wx_splash > 0.0 && wx_h.y > 0.0) {{
				float wx_d = length(p - CAMERA_POSITION_WORLD.xz);
				if (wx_d < 14.0) alb = mix(alb, vec3(0.75), wx_splash_at(p, wx_t) * wx_splash * wx_h.y * wx_m * (1.0 - wx_d / 14.0));
			}}
		}}
	}}
";

    /// <summary>The wet output after the variant's: the roughness and, in a puddle, the flat rippled normal.</summary>
    public static string WetPost(bool water, bool detail)
    {
        string baseR = water ? "rough" : detail ? "gd_rough" : "ground_roughness", baseN = water ? "nw" : "av_n";
        string k = water ? " * (1.0 - tw_s)" : "";
        return $@"
	if (wx_m > 0.0) {{
		float wx_k = wx_m{k};
		float wx_p = wx_pud{k};
		ROUGHNESS = mix(mix({baseR}, wx_rough, wx_k), {L(WeatherMath.PuddleRough)}, wx_p);
		SPECULAR = mix(0.5, {L(WeatherMath.WetSpecular)}, max(wx_k, wx_p));
		if (wx_p > 0.0) NORMAL = normalize((VIEW_MATRIX * vec4(normalize(mix({baseN}, wx_pn, wx_p)), 0.0)).xyz);
	}}";
    }

    private static readonly string DryFragment = $@"	float fv_a = fv_amount(p);
	vec3 av_alb = alb * (1.0 - fv_a);
	vec3 av_n = tl_normal_at(p);
	ALBEDO = av_alb;
	EMISSION = fv_color * fv_a{HemiTerm("av_alb", "ground_metallic", "av_n")};
	ROUGHNESS = ground_roughness;
	METALLIC = ground_metallic;
	NORMAL = normalize((VIEW_MATRIX * vec4(av_n, 0.0)).xyz);";


    // ── Ground detail (terrain look stage 3, GroundDetailMath.cs) ──────────────────────────────────────────────────────
    // Six uniforms: the relief array (one baked slice per surface slice, GroundSurfaces), the rock's albedo and its packed
    // normal + roughness (GroundDetail, shipped with the client), and the three part switches of the bench matrix
    // (no-slope-rock, no-ground-normals, no-ground-macro). All three off is the program before this stage, not this one.

    private static string D(double v) => TerrainLodGlsl.Lit(v);

    public static readonly string DetailUniformBlock = $@"
// ---- ground detail (terrain look stage 3, GroundDetailMath.cs) ----
uniform sampler2DArray gd_relief : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D gd_rock_albedo : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D gd_rock_nr : filter_linear_mipmap_anisotropic, repeat_enable;
uniform float gd_rock_on = 1.0;                       // bench no-slope-rock: 0
uniform float gd_relief_on = 1.0;                     // bench no-ground-normals: 0
uniform float gd_macro_on = 1.0;                      // bench no-ground-macro: 0
uniform vec4 gd_ug[{LayerCut.MaxLayers}];                             // far undergrowth per layer: strength, style row (FarUndergrowth.LayerParams)
uniform float gd_far_ug_on = 1.0;                     // bench no-far-undergrowth: 0
";

    /// <summary>The detail program's own functions: the composite with its relief, the far blend, the rock.</summary>
    public static string DetailFunctions() => $@"// ---- ground detail ----
// The far blend: the broad sample's share rises to {D(GroundDetailMath.FarMax)} while one pixel grows from {D(GroundDetailMath.FarStart)} to {D(GroundDetailMath.FarEnd)} texture tiles.
float gd_wide(int layer, float wide, float pixel_m) {{
	if (gd_macro_on < 0.5) return wide;
	return max(wide, {D(GroundDetailMath.FarMax)} * smoothstep({D(GroundDetailMath.FarStart)}, {D(GroundDetailMath.FarEnd)}, pixel_m / max(lc_layer[layer].y, 0.01)));
}}
// The baked relief of a layer at the very coordinates lc_surface reads (narrow, broad, the same mix).
vec4 gd_relief_tap(int layer, vec2 p, vec2 dpdx, vec2 dpdy, float wide) {{
	float size_m = max(lc_layer[layer].y, 0.01);
	vec2 gx = dpdx / size_m;
	vec2 gy = dpdy / size_m;
	vec4 narrow = textureGrad(gd_relief, vec3(p / size_m, float(layer)), gx, gy);
	vec4 broad = textureGrad(gd_relief,
		vec3(p / size_m * {L(NaturalGround.DetailScale)} + {L(NaturalGround.DetailOffset)}, float(layer)),
		gx * {L(NaturalGround.DetailScale)}, gy * {L(NaturalGround.DetailScale)});
	return mix(narrow, broad, wide);
}}
// lc_compose with the far blend and the relief of the same pair, cut and mix.
vec3 gd_compose(vec2 p, vec2 dpdx, vec2 dpdy, out vec4 rel, out vec3 ug) {{
	ivec2 pair;
	float sd = lc_band_m;
	float near_n = lc_near.w;
	vec2 near_idx = (p - lc_near.xy) / lc_near.z;
	if (near_n > 0.5 && near_idx.x >= 0.0 && near_idx.y >= 0.0 && near_idx.x < near_n && near_idx.y < near_n) {{
		vec2 id_idx = floor(near_idx);
		pair = ivec2(round(texelFetch(lc_near_id, ivec2(id_idx), 0).rg * 255.0));
		sd = lc_sd_at(p, id_idx);
	}} else if (lc_far_size.x > 1.5) {{
		vec2 far_idx = floor((p - lc_far.xy) / lc_far.z);
		far_idx = clamp(far_idx, vec2(0.0), lc_far_size - 1.0);
		pair = ivec2(round(texelFetch(lc_far_id, ivec2(far_idx), 0).rg * 255.0));
	}} else {{
		pair = ivec2(0);
	}}
	int a = pair.x;
	int b = pair.y;
	float blend_m = lc_layer[a].x;
	float cap = min({L(LayerCut.EdgeNoiseM)}, 0.5 * max(blend_m, 0.0));
	float sd_n = sd + (lc_noise(p / {L(LayerCut.EdgeWaveM)} + vec2(5.0, 23.0)) * 2.0 - 1.0) * cap;
	float pixel_m = max(length(dpdx), length(dpdy));
	float w = lc_weight(sd_n, blend_m, pixel_m);
	float wide = lc_noise(p / {L(NaturalGround.MixM)}) * {L(NaturalGround.MixMax)};
	float wa = gd_wide(a, wide, pixel_m);
	vec4 flat_rel = vec4({D(GroundDetailMath.ByteZero)} / 255.0);
	vec4 rel_a = gd_relief_on > 0.5 ? gd_relief_tap(a, p, dpdx, dpdy, wa) : flat_rel;
	if (a == b) {{
		rel = rel_a;
		ug = vec3(float(a), float(a), 1.0);
		return lc_surface(a, p, dpdx, dpdy, wa);
	}}
	float wb = gd_wide(b, wide, pixel_m);
	vec4 rel_b = gd_relief_on > 0.5 ? gd_relief_tap(b, p, dpdx, dpdy, wb) : flat_rel;
	rel = mix(rel_b, rel_a, w);
	ug = vec3(float(a), float(b), w);
	return mix(lc_surface(b, p, dpdx, dpdy, wb), lc_surface(a, p, dpdx, dpdy, wa), w);
}}
// GroundDetailMath.RockJitter / RockWeight.
float gd_rock_jitter(vec2 p) {{
	return (lc_noise(p / {D(GroundDetailMath.RockJitterFineM)} + vec2(71.0, 3.0)) * {D(GroundDetailMath.RockJitterFineW)}
		+ lc_noise(p / {D(GroundDetailMath.RockJitterBroadM)} + vec2(13.0, 57.0)) * {D(GroundDetailMath.RockJitterBroadW)}) * 2.0 - 1.0;
}}
float gd_rock_weight(float ny, vec2 p) {{
	float slope = degrees(acos(clamp(ny, 0.0, 1.0)));
	float lo = {D(GroundDetailMath.RockStartDeg)} + gd_rock_jitter(p) * {D(GroundDetailMath.RockJitterDeg)};
	return smoothstep(lo, lo + {D(GroundDetailMath.RockFullDeg - GroundDetailMath.RockStartDeg)}, slope);
}}
// One projection plane of the rock: the near tile and, far away, the broad one (explicit gradients, so the branches are safe).
void gd_rock_plane(vec2 uv, vec2 gx, vec2 gy, float far, out vec3 alb, out vec3 nr) {{
	vec2 u0 = uv / {D(GroundDetailMath.RockTileM)};
	vec2 g0x = gx / {D(GroundDetailMath.RockTileM)};
	vec2 g0y = gy / {D(GroundDetailMath.RockTileM)};
	alb = vec3(0.0);
	nr = vec3(0.0);
	if (far < 0.999) {{
		alb += textureGrad(gd_rock_albedo, u0, g0x, g0y).rgb * (1.0 - far);
		nr += textureGrad(gd_rock_nr, u0, g0x, g0y).rgb * (1.0 - far);
	}}
	if (far > 0.001) {{
		vec2 u1 = u0 * {D(GroundDetailMath.RockBroadScale)} + vec2(0.37, 0.61);
		vec2 g1x = g0x * {D(GroundDetailMath.RockBroadScale)};
		vec2 g1y = g0y * {D(GroundDetailMath.RockBroadScale)};
		alb += textureGrad(gd_rock_albedo, u1, g1x, g1y).rgb * far;
		nr += textureGrad(gd_rock_nr, u1, g1x, g1y).rgb * far;
	}}
}}
// The triplanar rock (whiteout-free UDN blend): each plane's tangent normal is added to the terrain normal along the
// plane's two world axes; u is mirrored on the back faces so the tangent x always points along increasing u.
void gd_rock(vec3 pw, vec3 dpx, vec3 dpy, vec3 n, float far, out vec3 alb, out vec3 nw, out float rough) {{
	vec3 bw = pow(abs(n), vec3({D(GroundDetailMath.RockBlendPower)}));
	bw /= max(bw.x + bw.y + bw.z, 1e-5);
	vec3 sg = vec3(n.x < 0.0 ? -1.0 : 1.0, n.y < 0.0 ? -1.0 : 1.0, n.z < 0.0 ? -1.0 : 1.0);
	alb = vec3(0.0);
	vec3 sum = n;
	rough = 0.0;
	float wsum = 0.0;
	vec3 a;
	vec3 t;
	if (bw.x > 0.01) {{
		gd_rock_plane(vec2(pw.z * sg.x, -pw.y), vec2(dpx.z * sg.x, -dpx.y), vec2(dpy.z * sg.x, -dpy.y), far, a, t);
		vec2 tn = t.xy * 2.0 - 1.0;
		sum += vec3(0.0, tn.y, tn.x * sg.x) * bw.x;
		alb += a * bw.x;
		rough += t.z * bw.x;
		wsum += bw.x;
	}}
	if (bw.y > 0.01) {{
		gd_rock_plane(vec2(pw.x * sg.y, -pw.z), vec2(dpx.x * sg.y, -dpx.z), vec2(dpy.x * sg.y, -dpy.z), far, a, t);
		vec2 tn = t.xy * 2.0 - 1.0;
		sum += vec3(tn.x * sg.y, 0.0, tn.y) * bw.y;
		alb += a * bw.y;
		rough += t.z * bw.y;
		wsum += bw.y;
	}}
	if (bw.z > 0.01) {{
		gd_rock_plane(vec2(-pw.x * sg.z, -pw.y), vec2(-dpx.x * sg.z, -dpx.y), vec2(-dpy.x * sg.z, -dpy.y), far, a, t);
		vec2 tn = t.xy * 2.0 - 1.0;
		sum += vec3(-tn.x * sg.z, tn.y, 0.0) * bw.z;
		alb += a * bw.z;
		rough += t.z * bw.z;
		wsum += bw.z;
	}}
	alb /= max(wsum, 1e-5);
	rough /= max(wsum, 1e-5);
	nw = normalize(sum);
}}

";


    // ── Far undergrowth (terrain look stage 5, FarUndergrowth.cs) ─────────────────────────────────────────────────────
    // Two uniforms (gd_ug per layer, the bench switch gd_far_ug_on) and constant tables printed from FarUndergrowth: the
    // fade per style row (read from the undergrowth's own element table), the looks, the blossom colours.

    private static string Floats(IEnumerable<double> v) => string.Join(", ", v.Select(D));
    private static string V3(UgRgb c) => $"vec3({D(c.R)}, {D(c.G)}, {D(c.B)})";
    private static string V4(UgRgb c, double w) => $"vec4({D(c.R)}, {D(c.G)}, {D(c.B)}, {D(w)})";

    /// <summary>The far undergrowth's constants and functions (the detail program only).</summary>
    public static string FarFunctions()
    {
        int n = FarUndergrowth.FadeSamples, rows = FarUndergrowth.StyleOrder.Count;
        var fade = FarUndergrowth.StyleOrder.SelectMany(FarUndergrowth.FadeTable);
        var looks = FarUndergrowth.StyleOrder.SelectMany(s =>
        {
            var l = FarUndergrowth.Looks[s];
            return new[]
            {
                $"vec4(0.0, 0.0, {D(l.Mottle)}, {D(l.Streak)})", V4(l.PatchUp, l.PatchUpAmount), V4(l.PatchDown, l.PatchDownAmount),
                V4(l.Blotch, l.BlotchCover), $"vec4({D((int)l.Speck)}, {D(l.SpeckCover)}, {D(l.SpeckAmount)}, {D(l.BlotchShade)})",
            };
        });
        var flowers = UndergrowthStyles.FlowerPalette;
        return $@"// ---- far undergrowth (terrain look stage 5) ----
// Per style row ({string.Join(", ", FarUndergrowth.StyleOrder)}): the pattern's opacity at 0, {D(FarUndergrowth.FadeStepM)}, … m of camera
// distance — one minus the share of ground the style's undergrowth instances still cover there, from their own element table.
const int GD_UG_FADE_N = {n};
const float GD_UG_FADE[{n * rows}] = float[{n * rows}]({Floats(fade)});
// Per style row five vec4: (0, 0, mottle, streak), (patch-up multiplier, amount), (patch-down multiplier, amount),
// (clump multiplier, cover), (speck kind 0/1 flowers/2 stones, speck cover, speck amount, clump contact shade).
const vec4 GD_UG_LOOK[{5 * rows}] = vec4[{5 * rows}]({string.Join(", ", looks)});
const vec3 GD_UG_FLOWER[{flowers.Count}] = vec3[{flowers.Count}]({string.Join(", ", flowers.Select(V3))});
const vec3 GD_UG_FLOWER_MEAN = {V3(FarUndergrowth.FlowerMean())};

float gd_ug_hash(vec2 p) {{
	vec3 p3 = fract(vec3(p.xyx) * 0.1031);
	p3 += dot(p3, p3.yzx + 33.33);
	return fract((p3.x + p3.y) * p3.z);
}}
float gd_ug_noise(vec2 p) {{
	vec2 i = floor(p);
	vec2 f = fract(p);
	vec2 w = f * f * (3.0 - 2.0 * f);
	return mix(mix(gd_ug_hash(i), gd_ug_hash(i + vec2(1.0, 0.0)), w.x),
	           mix(gd_ug_hash(i + vec2(0.0, 1.0)), gd_ug_hash(i + vec2(1.0, 1.0)), w.x), w.y);
}}
// A field that never shrinks under {D(FarUndergrowth.FeaturePx)} pixels: q in feature units, px = one pixel in feature units. Past that the
// next octave (twice the size) blends in; the offset follows the level, so a level change is seamless.
float gd_ug_oct(vec2 q, float px, float off) {{
	float lod = max(log2(max(px, 1e-6) * {D(FarUndergrowth.FeaturePx)}), 0.0);
	float k = floor(lod);
	float t = lod - k;
	float s = exp2(-k);
	float n0 = gd_ug_noise(q * s + vec2(off + k * 17.0, off * 0.5 + k * 31.0));
	float n1 = gd_ug_noise(q * (s * 0.5) + vec2(off + (k + 1.0) * 17.0, off * 0.5 + (k + 1.0) * 31.0));
	return clamp(0.5 + (mix(n0, n1, t) - 0.5) * inversesqrt(t * t + (1.0 - t) * (1.0 - t)), 0.0, 1.0);
}}
float gd_ug_fade(int row, float d) {{
	float x = max(d, 0.0) / {D(FarUndergrowth.FadeStepM)};
	if (x >= float(GD_UG_FADE_N - 1)) return 1.0;
	int i = int(x);
	int o = row * GD_UG_FADE_N + i;
	return mix(GD_UG_FADE[o], GD_UG_FADE[o + 1], x - float(i));
}}
// One speck lattice level: the dot share at p (anti-aliased over the pixel) and the cell's dice.
vec2 gd_ug_speck(vec2 p, float level, float pixel_m) {{
	float c = {D(FarUndergrowth.SpeckCellM)} * exp2(level);
	vec2 base = floor(p / c);
	vec2 cell = base + vec2(level * 41.0, level * 23.0);
	vec2 j = vec2(gd_ug_hash(cell + vec2(7.1, 0.3)), gd_ug_hash(cell + vec2(0.7, 3.7)));
	vec2 centre = (base + {D(FarUndergrowth.SpeckRadius)} + {D(1 - 2 * FarUndergrowth.SpeckRadius)} * j) * c;
	float r = {D(FarUndergrowth.SpeckRadius)} * c;
	float m = 1.0 - smoothstep(r - 0.5 * pixel_m, r + 0.5 * pixel_m, distance(p, centre));
	return vec2(m, gd_ug_hash(cell));
}}
// One style's colour on the ground albedo: f = (mottle, patch, clump, streak) fields, sp = the two speck levels (share,
// dice), spk = (level blend, dissolved into the mean).
vec3 gd_ug_style(int row, vec3 alb, vec4 f, vec4 sp, vec2 spk) {{
	vec4 r0 = GD_UG_LOOK[row * 5];
	vec4 r1 = GD_UG_LOOK[row * 5 + 1];
	vec4 r2 = GD_UG_LOOK[row * 5 + 2];
	vec4 r3 = GD_UG_LOOK[row * 5 + 3];
	vec4 r4 = GD_UG_LOOK[row * 5 + 4];
	vec3 c = alb * ((1.0 + r0.z * (f.x * 2.0 - 1.0)) * (1.0 + r0.w * (f.w * 2.0 - 1.0)));
	float s = f.y * 2.0 - 1.0;
	c *= mix(vec3(1.0), r1.rgb, r1.a * smoothstep(0.0, 0.7, s));
	c *= mix(vec3(1.0), r2.rgb, r2.a * smoothstep(0.0, 0.7, -s));
	if (r3.a > 0.0) {{
		float edge = 1.0 - r3.a;
		float bz = f.z + {D(FarUndergrowth.BlotchRough)} * (f.x - 0.5);
		float bm = smoothstep(edge - {D(FarUndergrowth.BlotchSoft)}, edge + {D(FarUndergrowth.BlotchSoft)}, bz);
		float ring = smoothstep(edge - {D(FarUndergrowth.BlotchRing)}, edge, bz) * (1.0 - bm);
		c = mix(c * (1.0 - r4.w * ring), c * r3.rgb, bm);
	}}
	if (r4.x > 0.5) {{
		float cover = r4.y * ({D(FarUndergrowth.SpeckClusterA)} + {D(FarUndergrowth.SpeckClusterB)} * f.y);
		float m0 = sp.y < cover ? sp.x : 0.0;
		float m1 = sp.w < cover ? sp.z : 0.0;
		vec3 k0;
		vec3 k1;
		vec3 kf;
		if (r4.x < 1.5) {{
			k0 = GD_UG_FLOWER[min(int(fract(sp.y * 13.7) * {flowers.Count}.0), {flowers.Count - 1})];
			k1 = GD_UG_FLOWER[min(int(fract(sp.w * 13.7) * {flowers.Count}.0), {flowers.Count - 1})];
			kf = GD_UG_FLOWER_MEAN;
		}} else {{
			kf = vec3(dot(alb, vec3(0.2126, 0.7152, 0.0722)) * {D(FarUndergrowth.StoneLift)});
			k0 = kf * (1.0 + {D(FarUndergrowth.StoneJitter)} * (fract(sp.y * 13.7) * 2.0 - 1.0));
			k1 = kf * (1.0 + {D(FarUndergrowth.StoneJitter)} * (fract(sp.w * 13.7) * 2.0 - 1.0));
		}}
		float mean = cover * {D(System.Math.PI * FarUndergrowth.SpeckRadius * FarUndergrowth.SpeckRadius * FarUndergrowth.SpeckFarKeep)};
		vec3 acc = mix(mix(k0 * m0, k1 * m1, spk.x), kf * mean, spk.y);
		float m = mix(mix(m0, m1, spk.x), mean, spk.y);
		c = c * (1.0 - r4.z * m) + r4.z * acc;
	}}
	return c;
}}
// The far undergrowth on the composited albedo: each layer of the pair moved toward its style's colour by its strength ×
// the fade at camera distance d, mixed with the cut weight the albedo used; keep = 1, or the water's fade.
vec3 gd_far_ug(vec3 alb, vec2 p, float pixel_m, float d, vec3 pair, float keep) {{
	int a = int(pair.x + 0.5);
	int b = int(pair.y + 0.5);
	vec4 ua = gd_ug[a];
	vec4 ub = gd_ug[b];
	int ra = int(ua.y + 0.5);
	int rb = int(ub.y + 0.5);
	float sa = ua.x > 0.0 ? ua.x * keep * gd_ug_fade(ra, d) : 0.0;
	float sb = a != b && ub.x > 0.0 ? ub.x * keep * gd_ug_fade(rb, d) : 0.0;
	if (sa + sb <= 0.001) return alb;
	float px = max(pixel_m, 1e-4);
	bool on_a = sa > 0.0;
	bool on_b = sb > 0.0;
	vec4 f = vec4(0.5);
	f.x = gd_ug_oct(p / {D(FarUndergrowth.MottleM)}, px / {D(FarUndergrowth.MottleM)}, 3.0);
	f.y = gd_ug_oct(p / {D(FarUndergrowth.PatchM)}, px / {D(FarUndergrowth.PatchM)}, 11.0);
	if ((on_a && GD_UG_LOOK[ra * 5 + 3].a > 0.0) || (on_b && GD_UG_LOOK[rb * 5 + 3].a > 0.0))
		f.z = gd_ug_oct(p / {D(FarUndergrowth.BlotchM)}, px / {D(FarUndergrowth.BlotchM)}, 23.0);
	if ((on_a && GD_UG_LOOK[ra * 5].w > 0.0) || (on_b && GD_UG_LOOK[rb * 5].w > 0.0)) {{
		vec2 sd = vec2({D(FarUndergrowth.StreakDirX)}, {D(FarUndergrowth.StreakDirZ)});
		vec2 q = vec2(dot(p, sd) / {D(FarUndergrowth.StreakWidthM)}, dot(p, vec2(-sd.y, sd.x)) / {D(FarUndergrowth.StreakLengthM)});
		f.w = gd_ug_oct(q, px / {D(FarUndergrowth.StreakWidthM)}, 37.0);
	}}
	vec4 sp = vec4(0.0, 1.0, 0.0, 1.0);
	vec2 spk = vec2(0.0);
	if ((on_a && GD_UG_LOOK[ra * 5 + 4].x > 0.5) || (on_b && GD_UG_LOOK[rb * 5 + 4].x > 0.5)) {{
		float lod = max(log2(px * {D(FarUndergrowth.SpeckPx / FarUndergrowth.SpeckCellM)}), 0.0);
		float lc = min(lod, {D(FarUndergrowth.SpeckMaxOctave)});
		float k = min(floor(lc), {D(FarUndergrowth.SpeckMaxOctave - 1)});
		spk = vec2(lc - k, smoothstep({D(FarUndergrowth.SpeckMaxOctave)}, {D(FarUndergrowth.SpeckMaxOctave + 1)}, lod));
		if (spk.y < 0.999) {{
			sp.xy = gd_ug_speck(p, k, px);
			sp.zw = gd_ug_speck(p, k + 1.0, px);
		}}
	}}
	vec3 ca = on_a ? mix(alb, gd_ug_style(ra, alb, f, sp, spk), sa) : alb;
	vec3 cb = on_b ? mix(alb, gd_ug_style(rb, alb, f, sp, spk), sb) : alb;
	return a == b ? ca : mix(cb, ca, pair.z);
}}

";
    }

    /// <summary>
    /// The detail terms between the colour patches and the height AO: the relief normal and roughness, the slope rock
    /// (not under the water mirror) and the macro variation. Leaves <c>gd_n</c> (world shading normal) and <c>gd_rough</c>.
    /// </summary>
    public static string DetailFragment(bool water)
    {
        string wetFade = water ? "\n\tgd_rock_w *= 1.0 - clamp(v_wet / " + D(GroundDetailMath.RockWetFadeM) + ", 0.0, 1.0);" : "";
        string ugKeep = water ? "1.0 - clamp(v_wet / " + D(FarUndergrowth.WetFadeM) + ", 0.0, 1.0)" : "1.0";
        return $@"	// ---- far undergrowth (terrain look stage 5): before the slope rock, which replaces it ----
	if (gd_far_ug_on > 0.5) {{
		float gd_ug_d = distance(CAMERA_POSITION_WORLD, vec3(p.x, v_world_y, p.y));
		alb = gd_far_ug(alb, p, max(length(dpdx), length(dpdy)), gd_ug_d, gd_ug_pair, {ugKeep});
	}}
	// ---- ground detail (terrain look stage 3) ----
	vec3 gd_geo = tl_normal_at(p);
	vec3 gd_n = gd_geo;
	float gd_rough = ground_roughness;
	if (gd_relief_on > 0.5) {{
		vec2 gd_t = (gd_rel.rg * 255.0 - {D(GroundDetailMath.ByteZero)}) / {D(GroundDetailMath.ByteSpan)};
		float gd_relief_k = 1.0 - {D(1 - GroundDetailMath.ReliefFarKeep)}
			* smoothstep({D(GroundDetailMath.ReliefFadeStartM)}, {D(GroundDetailMath.ReliefFadeEndM)}, max(length(dpdx), length(dpdy)));
		gd_n = normalize(gd_geo + vec3(gd_t.x, 0.0, gd_t.y) * ({D(GroundDetailMath.ReliefStrength)} * gd_relief_k));
		gd_rough = ground_roughness + (gd_rel.b * 255.0 - {D(GroundDetailMath.ByteZero)}) / {D(GroundDetailMath.ByteSpan)} * {D(GroundDetailMath.RoughRange)};
	}}
	float gd_rock_w = gd_rock_on > 0.5 ? gd_rock_weight(gd_geo.y, p) : 0.0;{wetFade}
	if (gd_rock_w > 0.001) {{
		vec3 gd_dpx = vec3(dpdx.x, gd_hx, dpdx.y);
		vec3 gd_dpy = vec3(dpdy.x, gd_hy, dpdy.y);
		float gd_far = gd_macro_on > 0.5
			? {D(GroundDetailMath.FarMax)} * smoothstep({D(GroundDetailMath.FarStart)}, {D(GroundDetailMath.FarEnd)}, max(length(gd_dpx), length(gd_dpy)) / {D(GroundDetailMath.RockTileM)})
			: 0.0;
		vec3 gd_ra;
		vec3 gd_rn;
		float gd_rr;
		gd_rock(vec3(p.x, v_world_y, p.y), gd_dpx, gd_dpy, gd_geo, gd_far, gd_ra, gd_rn, gd_rr);
		alb = mix(alb, gd_ra, gd_rock_w);
		gd_n = normalize(mix(gd_n, gd_rn, gd_rock_w));
		gd_rough = mix(gd_rough, gd_rr, gd_rock_w);
	}}
	if (gd_macro_on > 0.5) {{
		float gd_b = lc_noise(p / {D(GroundDetailMath.MacroBroadM)} + vec2(3.0, 17.0)) * {D(GroundDetailMath.MacroBroadW)}
			+ lc_noise(p / {D(GroundDetailMath.MacroFineM)} + vec2(41.0, 29.0)) * {D(GroundDetailMath.MacroFineW)};
		float gd_s = lc_noise(p / {D(GroundDetailMath.MacroSatM)} + vec2(61.0, 7.0));
		alb *= 1.0 + {D(GroundDetailMath.MacroBrightAmp)} * (gd_b * 2.0 - 1.0);
		float gd_l = dot(alb, vec3(0.2126, 0.7152, 0.0722));
		alb = mix(vec3(gd_l), alb, 1.0 + {D(GroundDetailMath.MacroSatAmp)} * (gd_s * 2.0 - 1.0));
	}}
";
    }

    /// <summary>The dry output of the detail program: the detail normal into both the sun (NORMAL) and the hemisphere term.</summary>
    private static readonly string DetailDryFragment = $@"	float fv_a = fv_amount(p);
	vec3 av_alb = alb * (1.0 - fv_a);
	vec3 av_n = gd_n;
	ALBEDO = av_alb;
	EMISSION = fv_color * fv_a{HemiTerm("av_alb", "ground_metallic", "av_n")};
	ROUGHNESS = gd_rough;
	METALLIC = ground_metallic;
	NORMAL = normalize((VIEW_MATRIX * vec4(av_n, 0.0)).xyz);";

    // ── The hemisphere term (Task 26b, World/HemiUniforms.cs) ──────────────────────────────────────────────────────────
    // The pair of shadowless directional lights that emulates three's HemisphereLight adds pair·n.y to a Lambert surface;
    // the terrain instances sit on a render layer those two lights skip, and the term is added here instead — the exact
    // sum Godot forms for them: colour·energy·max(N·L, 0) per light, × albedo × (1 − metallic) (ao is 1).

    public const string HemiUniformBlock = @"
// ---- hemisphere pair as a shader term (HemiUniforms.cs) ----
uniform vec3 av_hemi = vec3(0.0);                     // the pair's linear colour × energy, 0 = off
";

    /// <summary>The term added to EMISSION: <c>albedo · (1 − metallic) · av_hemi · n.y</c> of the world shading normal.</summary>
    public static string HemiTerm(string albedo, string metallic, string worldNormal)
        => $" + {albedo} * (1.0 - {metallic}) * av_hemi * normalize({worldNormal}).y";

    // ── The exploration veil (fogVeil.ts, Task 26) ─────────────────────────────────────────────────────────────────────
    // Seven uniforms, bound and pushed by VeilUniforms (World/VeilUniforms.cs) — the browser's shared uniform objects.

    /// <summary>The veil's uniform names, in declaration order (the binding and the check use this list).</summary>
    public static readonly string[] VeilUniformNames =
        { "fv_cells_a", "fv_cells_b", "fv_geom_a", "fv_geom_b", "fv_mix", "fv_alpha", "fv_color" };

    public const string VeilUniformBlock = @"
// ---- exploration veil (fogVeil.ts) ----
uniform sampler2D fv_cells_a : hint_default_black, filter_linear, repeat_disable;
uniform sampler2D fv_cells_b : hint_default_black, filter_linear, repeat_disable;
uniform vec4 fv_geom_a = vec4(0.0, 0.0, 1.0, 1.0);   // cx0, cz0, cols, rows (cells)
uniform vec4 fv_geom_b = vec4(0.0, 0.0, 1.0, 1.0);
uniform float fv_mix = 1.0;                           // 0 = A, 1 = B
uniform float fv_alpha = 0.0;                         // 0.72 · height ramp, 0 = off
uniform vec3 fv_color = vec3(0.0);                    // the sky, linear
";

    /// <summary>
    /// <c>fogExploredAt</c> (texel centres on cell centres, so the linear filter ramps over the 64 m between two and
    /// crosses 0.5 on the shared boundary) and the amount of haze at a plan point.
    /// </summary>
    public static string VeilFunctions() => $@"
float fv_explored_at(sampler2D cells, vec4 geom, vec2 p) {{
	vec2 uv = (p / {L(FogVeil.CellM)} - geom.xy) / geom.zw;
	return texture(cells, uv).r;
}}
float fv_amount(vec2 p) {{
	if (fv_alpha <= 0.0) return 0.0;
	float seen = mix(fv_explored_at(fv_cells_a, fv_geom_a, p), fv_explored_at(fv_cells_b, fv_geom_b, p), fv_mix);
	return fv_alpha * (1.0 - clamp(seen, 0.0, 1.0));
}}
";

    // ── The water variant (Wasser v2 K-A: the browser scene's waterShade.ts terrainWaterFragmentGlsl) ──────────
    // The wet pieces' vertices are LIFTED onto the mirror by the vertex stage (TerrainLodGlsl tl_lift, per tap of the
    // morph pair) and hand the depth over the drawn bed out as v_wet (vTlodWet). Every water field is sampled HERE at
    // the pixel's own xz, on the water pyramid's BASE lattice (tl_water_geom, the browser's uTlodWaterGeom): the signed
    // distance through the very function and texture the vertex stage gates its lift by (tl_sd_at + tl_inside — ONE
    // field, so the drawn surface and the drawn look ride the same shore ramp, finding G1), the kind row (look table)
    // and the flow (ripple drift).

    private const string WaterUniforms = @"
// ---- water variant (waterShade.ts) ----
uniform sampler2D tw_wave : filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D tw_kind : filter_nearest, repeat_disable;
uniform sampler2D tw_flow : filter_nearest, repeat_disable;
uniform sampler2D tw_look : filter_nearest, repeat_disable;
uniform vec3 tw_sky = vec3(0.62, 0.78, 0.91);
uniform float tw_ripple_on = 1.0;                     // the bench switch no-water-extras (Task 26b): 0 = flat water
varying float v_wet;
";

    private static string WaterFunctions() => $@"
int tw_kind_row(vec2 p) {{
	if (tl_water_geom.w <= 0.0) return 0;
	ivec2 sz = textureSize(tw_kind, 0);
	float kcols = float(sz.x);
	float krows = float(sz.y);
	float stp = tl_water_geom.z;
	if (kcols < 1.0 || krows < 1.0 || stp <= 0.0) return 0;
	float fx = (p.x - tl_water_geom.x) / stp;
	float fz = (p.y - tl_water_geom.y) / stp;
	int i = int(clamp(floor(fx + 0.5), 0.0, kcols - 1.0));
	int j = int(clamp(floor(fz + 0.5), 0.0, krows - 1.0));
	return int(texelFetch(tw_kind, ivec2(i, j), 0).r + 0.5);
}}
vec2 tw_flow_at(vec2 p) {{
	if (tl_water_geom.w <= 0.0) return vec2(0.0);
	ivec2 sz = textureSize(tw_flow, 0);
	float cols = float(sz.x);
	float rows = float(sz.y);
	float stp = tl_water_geom.z;
	if (cols < 2.0 || rows < 2.0 || stp <= 0.0) return vec2(0.0);
	float fx = (p.x - tl_water_geom.x) / stp;
	float fz = (p.y - tl_water_geom.y) / stp;
	if (fx < 0.0 || fz < 0.0 || fx > cols - 1.0 || fz > rows - 1.0) return vec2(0.0);
	float fi = min(floor(fx), cols - 2.0);
	float fj = min(floor(fz), rows - 2.0);
	float tx = fx - fi;
	float tz = fz - fj;
	int i = int(fi);
	int j = int(fj);
	vec2 f00 = texelFetch(tw_flow, ivec2(i, j), 0).rg;
	vec2 f10 = texelFetch(tw_flow, ivec2(i + 1, j), 0).rg;
	vec2 f01 = texelFetch(tw_flow, ivec2(i, j + 1), 0).rg;
	vec2 f11 = texelFetch(tw_flow, ivec2(i + 1, j + 1), 0).rg;
	return mix(mix(f00, f10, tx), mix(f01, f11, tx), tz);
}}
float tw_smooth(float t) {{
	float c = clamp(t, 0.0, 1.0);
	return c * c * (3.0 - 2.0 * c);
}}
// THE map is three's CanvasTexture, uploaded with flipY: its sample coordinate (u, v) reads the canvas row (1 − v)·N, i.e.
// Godot's (u, −v) on the periodic map — and the y gradients flip with it.
vec3 tw_wave_at(vec2 uv, vec2 gx, vec2 gy) {{
	vec2 f = vec2(1.0, -1.0);
	return textureGrad(tw_wave, uv * f, gx * f, gy * f).xyz;
}}
vec2 tw_frame(vec2 v, vec2 ax, vec2 ay, float aniso) {{
	return ax * (dot(v, ax) / aniso) + ay * dot(v, ay);
}}
vec3 tw_ripple(vec2 p, vec2 gx, vec2 gy, float wave_m, float speed, float flow_speed, float t) {{
	float px = max(length(gx), length(gy));
	float detail = clamp(1.0 - px / wave_m, 0.0, 1.0);
	vec2 flow = tw_flow_at(p);
	float len = length(flow);
	bool still = len < 1e-4;
	vec2 ax = still ? vec2(1.0, 0.0) : flow / max(len, 1e-4);
	vec2 ay = vec2(-ax.y, ax.x);
	float sp = still ? speed : flow_speed * len;
	float sgn = still ? 1.0 : -1.0;
	float aniso = 1.0;
	float cross_a = still ? 0.6 : 0.15;
	float cross_b = still ? 1.3 : 0.3;
	vec2 dir_a = ax + ay * cross_a;
	vec2 dir_b = still ? -(ax * 0.8 + ay * cross_b) : ax * 0.8 - ay * cross_b;
	float lam_a = wave_m;
	float lam_b = wave_m * 0.63;
	float lam_c = wave_m * 2.0;
	vec2 uv_a = tw_frame(p / lam_a + dir_a * (t * sp * sgn / lam_a), ax, ay, aniso);
	vec2 uv_b = tw_frame(p / lam_b + dir_b * (t * sp * sgn / lam_b), ax, ay, aniso);
	vec2 uv_c = tw_frame((p + ax * (t * sp * sgn)) / lam_c, ax, ay, 8.0);
	vec3 n_a = tw_wave_at(uv_a, tw_frame(gx, ax, ay, aniso) / lam_a, tw_frame(gy, ax, ay, aniso) / lam_a) * 2.0 - 1.0;
	vec3 n_b = tw_wave_at(uv_b, tw_frame(gx, ax, ay, aniso) / lam_b, tw_frame(gy, ax, ay, aniso) / lam_b) * 2.0 - 1.0;
	vec3 n_c = tw_wave_at(uv_c, tw_frame(gx, ax, ay, 8.0) / lam_c, tw_frame(gy, ax, ay, 8.0) / lam_c) * 2.0 - 1.0;
	vec3 n = normalize(n_a + n_b + n_c * (still ? 0.0 : 0.35));
	n = mix(vec3(0.0, 0.0, 1.0), n, detail);
	return normalize(vec3(n.x, n.z, n.y));
}}
";

    /// <summary>
    /// <c>tlodWaterSurface</c> + <c>tlodWaterNormal</c> + <c>tlodWaterOut</c>. The last one writes on three's
    /// FINISHED light (<c>mix(light, sky, k)</c>, then <c>mix(…, white, foam)</c>); a Godot spatial shader has no
    /// post-light hook, so the same two mixes go in as <c>ALBEDO × (1 − k)(1 − f)</c> plus
    /// <c>EMISSION = sky·k·(1 − f) + f</c> — identical for the diffuse share, the specular share is not
    /// scaled down (cost-neutral; a hair brighter highlight on deep water).
    /// </summary>
    private static string WaterFragment(bool detail = false) => $@"	float rough = {(detail ? "gd_rough" : "ground_roughness")};
	float metal = ground_metallic;
	float tw_a = 0.0;
	float tw_s = 0.0;
	float tw_foam = 0.0;
	float tw_skymix = 0.0;
	vec3 tw_n = vec3(0.0, 1.0, 0.0);
	float d = v_wet;
	float edge = max(fwidth(d), {L(WaterShade.EdgeFadeM)});
	if (d > 0.0) {{
		int rows = textureSize(tw_look, 0).y;
		float inside = tl_inside(tl_sd_at(p));
		int layer = clamp(tw_kind_row(p), 0, rows - 1);
		float rim = clamp(d / edge, 0.0, 1.0) * inside;
		if (rim > 0.0) {{
			vec4 look0 = texelFetch(tw_look, ivec2(0, layer), 0);
			vec4 look1 = texelFetch(tw_look, ivec2(1, layer), 0);
			vec4 look2 = texelFetch(tw_look, ivec2(2, layer), 0);
			float shore = tw_smooth(d / max(look1.w, 1e-3));
			tw_s = rim * mix({L(WaterShade.ShallowSurfaceMin)}, 1.0, shore);
			tw_a = shore * rim;
			tw_skymix = look0.w;
			if (tw_ripple_on > 0.5) {{
				float raw_foam = 1.0 - tw_smooth(d / {L(WaterShade.FoamBandM)});
				tw_foam = raw_foam * min(shore + raw_foam * {L(WaterShade.FoamMinCover)}, 1.0) * rim;
				tw_n = tw_ripple(p, dpdx, dpdy, max(look1.x, 0.05), look1.y, look1.z, mod(TIME, 3600.0));
			}}
			alb = mix(alb, look0.rgb, tw_a);
			rough = mix(rough, look2.x, tw_s);
			metal = mix(metal, look2.y, tw_s);
		}}
	}}
	vec3 nw;
	if (tw_s <= 0.0) nw = {(detail ? "gd_n" : "tl_normal_at(p)")};
	else if (tw_a >= 1.0) nw = tw_n;
	else nw = normalize(mix({(detail ? "gd_n" : "tl_normal_at(p)")}, vec3(0.0, 1.0, 0.0), tw_a) + (tw_n - vec3(0.0, 1.0, 0.0)) * tw_s);
	NORMAL = normalize((VIEW_MATRIX * vec4(nw, 0.0)).xyz);
	float fres = pow(1.0 - clamp(dot(VIEW, NORMAL), 0.0, 1.0), 3.0);
	float k = clamp(fres * tw_skymix, 0.0, 1.0) * tw_s;
	float f = tw_foam * {L(WaterShade.FoamStrength)};
	// The veil first, then the sky and the foam (the browser's insertion order): ((L·(1 − a) + C·a)·(1 − k) + S·k)·(1 − f) + f.
	float fv_a = fv_amount(p);
	vec3 av_alb = alb * (1.0 - k) * (1.0 - f) * (1.0 - fv_a);
	ALBEDO = av_alb;
	EMISSION = (fv_color * fv_a * (1.0 - k) + tw_sky * k) * (1.0 - f) + vec3(f){HemiTerm("av_alb", "metal", "nw")};
	ROUGHNESS = rough;
	METALLIC = metal;";
}
