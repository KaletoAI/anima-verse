using AnimaNative.Sky;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// The procedural sky of terrain look stage 1 (<see cref="StageAmbience.SkyOn"/>): Godot's <c>BGMode.Sky</c> with one
/// cheap sky shader instead of the one-colour background — a deeper zenith, soft drifting clouds, a sun (moon at
/// night) disc and glow at the stage sun's direction, stars at night.
///
/// <b>The horizon is the clock's sky, exactly.</b> The distance fog (Sky/FogPost.cs and its compute twin) mixes every
/// pixel at 520 m and beyond fully into that colour and leaves the background alone; the exploration veil and the
/// mountain backdrop fade into it too. So at and below the horizon this shader returns <c>sky_horizon</c> unchanged —
/// the uniform is the SAME Godot colour the stage writes into <c>Environment.background_color</c> (both are decoded
/// with Godot's sRGB→linear, a <c>source_color</c> uniform as the background colour), and with the linear tone map the
/// two reach the screen as the same bytes. Everything else (the gradient, clouds, the sun's glow, stars) rises from
/// zero above the horizon, so there is no seam at the fog line.
///
/// <b>Cost.</b> Only pixels the scene leaves empty run the shader. Ambient light and reflections do not read the sky
/// (<c>AmbientSource.Color</c>, <c>ReflectionSource.Disabled</c>), but Godot still keeps the sky's radiance map: it is
/// held at 32 px, refreshed incrementally, and the cubemap pass draws the gradient only (no clouds, no noise).
/// </summary>
public static class StageSky
{
    /// <summary>The uniform names (the stage writes them on every clock/ambience change).</summary>
    public const string Horizon = "sky_horizon", SunDir = "sky_sun_dir", SunColor = "sky_sun_color", Night = "sky_night";

    public static string Code { get; } = $@"shader_type sky;
// Anima native: terrain look stage 1, the procedural sky (World/StageSky.cs). The horizon is the clock's sky exactly.
uniform vec3 {Horizon} : source_color = vec3(0.623529, 0.780392, 0.909804);
uniform vec3 {SunColor} : source_color = vec3(1.0, 0.94902, 0.847059);
uniform vec3 {SunDir} = vec3(0.0, 0.8, 0.6);
uniform float {Night} = 0.0;

float av_hash(vec2 p) {{
	p = fract(p * vec2(123.34, 456.21));
	p += dot(p, p + 45.32);
	return fract(p.x * p.y);
}}
float av_noise(vec2 p) {{
	vec2 i = floor(p);
	vec2 f = fract(p);
	f = f * f * (3.0 - 2.0 * f);
	return mix(mix(av_hash(i), av_hash(i + vec2(1.0, 0.0)), f.x),
	           mix(av_hash(i + vec2(0.0, 1.0)), av_hash(i + vec2(1.0, 1.0)), f.x), f.y);
}}
float av_fbm(vec2 p) {{
	float s = 0.0;
	float a = 0.5;
	for (int i = 0; i < 4; i++) {{
		s += a * av_noise(p);
		p = p * 2.03 + vec2(17.1, 9.2);
		a *= 0.5;
	}}
	return s;
}}

void sky() {{
	vec3 d = normalize(EYEDIR);
	float up = max(d.y, 0.0);
	vec3 zenith = {Horizon} * mix(vec3(0.42, 0.60, 0.95), vec3(0.40, 0.45, 0.62), {Night});
	// At and below the horizon: the clock's sky unchanged (t = 0 there, and every term below is scaled by 'above').
	vec3 col = mix({Horizon}, zenith, smoothstep(0.0, 0.55, up));
	if (!AT_CUBEMAP_PASS) {{
		float above = smoothstep(0.0, 0.08, up);
		// Clouds: one layer projected onto a plane, drifting slowly; thinner towards the horizon.
		vec2 uv = d.xz / (up + 0.12) * 0.9 + TIME * vec2(0.0045, 0.0018);
		float n = av_fbm(uv * 1.6);
		float cover = 0.46;
		float cloud = smoothstep(cover, cover + 0.25, n) * smoothstep(0.01, 0.16, up);
		float body = smoothstep(cover, cover + 0.45, n);
		vec3 day_cloud = mix(vec3(0.80, 0.83, 0.88), vec3(1.0), body) * mix(vec3(1.0), {SunColor}, 0.25);
		vec3 night_cloud = {Horizon} * mix(1.2, 2.0, body);
		col = mix(col, mix(day_cloud, night_cloud, {Night}), cloud * 0.85);
		// Sun (moon at night): disc and glow at the stage light's direction, behind the clouds.
		float mu = max(dot(d, normalize({SunDir})), 0.0);
		float disc = smoothstep(0.99955, 0.99975, mu) * (1.0 - cloud);
		float glow = pow(mu, 180.0) * 0.45 + pow(mu, 10.0) * 0.10;
		float strength = mix(1.0, 0.35, {Night});
		col += {SunColor} * (disc * mix(1.6, 0.9, {Night}) + glow * strength * (1.0 - 0.6 * cloud)) * above;
		// Stars at night.
		vec2 cell = floor(d.xz / (up + 0.25) * 140.0);
		float star = step(0.9975, av_hash(cell)) * {Night} * smoothstep(0.08, 0.4, up) * (1.0 - cloud);
		col += vec3(0.75, 0.8, 0.9) * star;
	}}
	COLOR = col;
}}
";

    /// <summary>The direction TOWARDS the sun for the stage's sun angle (the light shines from its offset to the target).</summary>
    public static Vector3 SunDirection(double sunAngle)
    {
        var o = StageLight.SunOffset(sunAngle);
        return new Vector3((float)o.X, (float)o.Y, (float)o.Z).Normalized();
    }
}
