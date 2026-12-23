using AnimaNative.Scene;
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


    /// <summary>The uniform names of <see cref="AtmosphereCode"/> beyond the four of <see cref="Code"/>.</summary>
    public const string ZenithDay = "sky_zenith_day", ZenithNight = "sky_zenith_night", ZenithDayOn = "sky_zenith_day_on",
                        ZenithNightOn = "sky_zenith_night_on", StarsOn = "sky_stars", MoonOn = "sky_moon",
                        GlowColor = "sky_glow_color", GlowStrength = "sky_glow_strength",
                        SkylineOn = "sl_on", SkylineCenter = "sl_center", SkylineSeed = "sl_seed", SkylineMin = "sl_hmin",
                        SkylineMax = "sl_hmax", SkylineDensity = "sl_density", SkylineArcCount = "sl_arc_count", SkylineArcs = "sl_arcs",
                        SkylinePalette = "sl_palette", SkylinePaletteCount = "sl_palette_count",
                        TrafficLanes = "sl_air_lanes", TrafficDensity = "sl_air_density", TrafficShift = "sl_air_shift", TrafficHeight = "sl_air_height",
                        SkylineTop = "sl_top", TrafficOn = "sl_air_on", TrafficBand = "sl_air_band";

    /// <summary>
    /// The sky under a world atmosphere or with a skyline (§ A17b rule 4, § A17c) — <see cref="Code"/> plus the world's
    /// zenith, stars/moon switches, the horizon glow and the skyline. Only such a world compiles it; every other world keeps
    /// <see cref="Code"/> byte for byte. The horizon stays the clock's sky exactly; the glow rises from 0 at the horizon.
    ///
    /// <b>Skyline.</b> Two cylinders (<see cref="Skyline.FrontRadiusM"/>, <see cref="Skyline.BackRadiusM"/>) around the camera
    /// target (<c>sl_center</c>); the view ray from the camera (<c>POSITION</c>) meets the cylinder from inside; the hit's
    /// compass angle (0 = south, +z) picks a cell along the ring, a hash of (cell, ring, seed) decides whether a tower stands
    /// (share <c>sl_density</c>), how high (<c>sl_hmin</c>…<c>sl_hmax</c>, tapered at arc ends like the mountains) and how
    /// wide. Windows (3 × 3.5 m) light up at night, some towers carry a sign panel from the palette with emission above 1
    /// (bloom makes it shine). The towers take their own haze towards the horizon; the fog pass never reaches the background.
    /// Not drawn in the cubemap pass.
    /// </summary>
    public static string AtmosphereCode { get; } = Compose(false);

    /// <summary>
    /// <see cref="AtmosphereCode"/> for two or more skylines (§ A17 <c>backdrops</c>); only a world that sends them compiles it.
    /// The same text, but every value of a skyline is an array over the sections, and <c>sl_find</c> picks the section first:
    /// one pass over the arcs of all sections (<see cref="Skyline.SectionAt"/>, at most <see cref="Skyline.MaxArcs"/>), then
    /// the ring is drawn once with that section's values. Rays above the tallest tower, and those that miss every traffic
    /// lane, stop before it.
    /// </summary>
    public static string SectionsCode { get; } = Compose(true);

    /// <summary>The variant sky's text for one skyline or for several; the one for one skyline is pinned by <c>--check backdrop</c>.</summary>
    private static string Compose(bool several)
    {
        // How the drawing code reads a value of its skyline: the uniform itself, or the entry of the section s.
        string Of(string name) => several ? name + "[s]" : name;
        string sections = $"[{Skyline.MaxSections}]";
        string seed = Of(SkylineSeed), count = Of(SkylinePaletteCount);
        string palette = several ? $"{SkylinePalette}[s * {Skyline.MaxPalette} + " : $"{SkylinePalette}[";
        string height = several ? $"{TrafficHeight}[s * {AirTraffic.MaxLanes} + k]" : $"{TrafficHeight}[k]";
        string uniforms = several ? $@"uniform float {SkylineSeed}{sections};
uniform float {SkylineMin}{sections};
uniform float {SkylineMax}{sections};
uniform float {SkylineDensity}{sections};
// The tallest tower of all sections.
uniform float {SkylineTop} = 0.0;
uniform int {SkylineArcCount} = 0;
// Start, end, section.
uniform vec3 {SkylineArcs}[{Skyline.MaxArcs}];
// Linear colours (not source_color): the palette is handed over already linear.
uniform vec3 {SkylinePalette}[{Skyline.MaxSections * Skyline.MaxPalette}];
uniform int {SkylinePaletteCount}{sections};
// Paket 6: the far air traffic (Core/Sky/AirTraffic.cs); 0 lanes = none in that section.
uniform bool {TrafficOn} = false;
// The lowest and the highest any lane of any section reaches.
uniform vec2 {TrafficBand} = vec2(0.0);
uniform int {TrafficLanes}{sections};
uniform float {TrafficDensity}{sections};
uniform float {TrafficShift}[{AirTraffic.MaxLanes}];
uniform float {TrafficHeight}[{Skyline.MaxSections * AirTraffic.MaxLanes}];" : $@"uniform float {SkylineSeed} = 1.0;
uniform float {SkylineMin} = 30.0;
uniform float {SkylineMax} = 120.0;
uniform float {SkylineDensity} = 0.6;
uniform int {SkylineArcCount} = 1;
uniform vec2 {SkylineArcs}[{Skyline.MaxArcs}];
// Linear colours (not source_color): the palette is handed over already linear.
uniform vec3 {SkylinePalette}[{Skyline.MaxPalette}];
uniform int {SkylinePaletteCount} = 0;
// Paket 6: the far air traffic (Core/Sky/AirTraffic.cs); 0 lanes = none.
uniform int {TrafficLanes} = 0;
uniform float {TrafficDensity} = 0.4;
uniform float {TrafficShift}[{AirTraffic.MaxLanes}];
uniform float {TrafficHeight}[{AirTraffic.MaxLanes}];";
        string arcs = several ? $@"// Skyline.SectionAt: the section with the larger arc factor at mid, and its factor at a; -1 = none.
int sl_find(float mid, float a, out float factor) {{
	int section = -1;
	float best = 0.0;
	factor = 0.0;
	for (int i = 0; i < {Skyline.MaxArcs}; i++) {{
		if (i >= {SkylineArcCount}) break;
		vec3 arc = {SkylineArcs}[i];
		float m = 1.0;
		float f = 1.0;
		if (arc.y - arc.x < 359.999) {{
			float y = arc.x + mod(mid - arc.x, 360.0);
			float x = arc.x + mod(a - arc.x, 360.0);
			m = clamp(min(y - arc.x, arc.y - y) / {CutShader.Number(Skyline.TaperDeg)}, 0.0, 1.0);
			f = clamp(min(x - arc.x, arc.y - x) / {CutShader.Number(Skyline.TaperDeg)}, 0.0, 1.0);
		}}
		float score = m + 0.001 * f;
		if (score > best) {{
			best = score;
			section = int(arc.z + 0.5);
			factor = f;
		}}
	}}
	return section;
}}" : $@"// Skyline.ArcFactor: 1 inside an arc, linear to 0 over {CutShader.Number(Skyline.TaperDeg)} degrees at each end.
float sl_arc(float a) {{
	float best = 0.0;
	for (int i = 0; i < {Skyline.MaxArcs}; i++) {{
		if (i >= {SkylineArcCount}) break;
		vec2 arc = {SkylineArcs}[i];
		if (arc.y - arc.x >= 359.999) return 1.0;
		float x = arc.x + mod(a - arc.x, 360.0);
		if (x <= arc.y) best = max(best, clamp(min(x - arc.x, arc.y - x) / {CutShader.Number(Skyline.TaperDeg)}, 0.0, 1.0));
	}}
	return best;
}}";
        string belowTop = several ? $" || p.y > {SkylineTop}" : "";
        string ringArc = several ? @"	float along = radians(ang) * radius;
	float cell = floor(along / cell_m);
	float arc;
	// The section by the middle of the cell: no tower is cut in two where the winner changes.
	int s = sl_find(degrees((cell + 0.5) * cell_m / radius), ang, arc);
	if (s < 0 || arc <= 0.0) return vec4(0.0);" : @"	float arc = sl_arc(ang);
	if (arc <= 0.0) return vec4(0.0);
	float along = radians(ang) * radius;
	float cell = floor(along / cell_m);";
        string airBand = several ? $@"	if (p.y < {TrafficBand}.x || p.y > {TrafficBand}.y) return vec3(0.0);
" : "";
        string airArc = several ? @"	float arc;
	int s = sl_find(ang, ang, arc);
	if (s < 0 || arc <= 0.0) return vec3(0.0);" : @"	float arc = sl_arc(ang);
	if (arc <= 0.0) return vec3(0.0);";
        string traffic = several ? TrafficOn : $"{TrafficLanes} > 0";
        return $@"shader_type sky;
// Anima native: the procedural sky under a world atmosphere / with a skyline (World/StageSky.cs AtmosphereCode).
uniform vec3 {Horizon} : source_color = vec3(0.623529, 0.780392, 0.909804);
uniform vec3 {SunColor} : source_color = vec3(1.0, 0.94902, 0.847059);
uniform vec3 {SunDir} = vec3(0.0, 0.8, 0.6);
uniform float {Night} = 0.0;
uniform bool {ZenithDayOn} = false;
uniform bool {ZenithNightOn} = false;
uniform vec3 {ZenithDay} : source_color = vec3(0.3, 0.5, 0.9);
uniform vec3 {ZenithNight} : source_color = vec3(0.05, 0.06, 0.12);
uniform float {StarsOn} = 1.0;
uniform float {MoonOn} = 1.0;
uniform vec3 {GlowColor} : source_color = vec3(0.0);
uniform float {GlowStrength} = 0.0;
uniform bool {SkylineOn} = false;
uniform vec2 {SkylineCenter} = vec2(0.0);
{uniforms}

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
float sl_hash(vec3 p) {{
	p = fract(p * vec3(0.1031, 0.1030, 0.0973));
	p += dot(p, p.yzx + 33.33);
	return fract((p.x + p.y) * p.z);
}}
{arcs}
// One ring: rgb and coverage (a = 1 where a tower is hit).
vec4 sl_ring(vec3 o, vec3 d, float radius, float cell_m, float ring, float haze, vec3 horizon, float night) {{
	vec2 oc = o.xz - {SkylineCenter};
	vec2 dd = d.xz;
	float a2 = dot(dd, dd);
	if (a2 < 1e-8) return vec4(0.0);
	float b = dot(oc, dd);
	float c = dot(oc, oc) - radius * radius;
	float disc = b * b - a2 * c;
	if (disc < 0.0) return vec4(0.0);
	float t = (-b + sqrt(disc)) / a2;
	if (t <= 0.0) return vec4(0.0);
	vec3 p = o + d * t;
	if (p.y < 0.0{belowTop}) return vec4(0.0);
	vec2 rel = p.xz - {SkylineCenter};
	float ang = mod(degrees(atan(rel.x, rel.y)) + 360.0, 360.0);
{ringArc}
	float u = fract(along / cell_m);
	if (sl_hash(vec3(cell, ring, {seed})) > {Of(SkylineDensity)}) return vec4(0.0);
	float h2 = sl_hash(vec3(cell + 17.0, ring, {seed}));
	float h3 = sl_hash(vec3(cell, ring + 5.0, {seed} + 3.0));
	float width = mix(0.55, 0.95, h3);
	float lo = (1.0 - width) * 0.5;
	if (u < lo || u > 1.0 - lo) return vec4(0.0);
	float height = mix({Of(SkylineMin)}, {Of(SkylineMax)}, h2 * h2) * arc;
	if (p.y > height) return vec4(0.0);
	vec3 col = mix(vec3(0.03, 0.03, 0.045), horizon, haze);
	// Windows: a 3 x 3.5 m grid on the face, a pane in each cell, lit by chance (more at night).
	float wx = (u - lo) * cell_m;
	vec2 wcell = floor(vec2(wx / 3.0, p.y / 3.5));
	vec2 wf = fract(vec2(wx / 3.0, p.y / 3.5));
	float pane = step(0.3, wf.x) * step(wf.x, 0.75) * step(0.3, wf.y) * step(wf.y, 0.8) * step(2.0, p.y) * step(p.y, height - 2.0);
	float lit = step(sl_hash(vec3(wcell.x + cell * 31.0, wcell.y + ring * 7.0, {seed} + 11.0)), 0.08 + 0.32 * night);
	vec3 warm = mix(vec3(1.0, 0.78, 0.45), vec3(0.75, 0.9, 1.0), step(0.7, sl_hash(vec3(wcell, cell + ring))));
	col += warm * 1.6 * pane * lit * night * (1.0 - 0.6 * haze);
	// A sign panel on some towers: a band of the tower in a palette colour, glowing (emission above 1) at night.
	if ({count} > 0 && sl_hash(vec3(cell, ring + 9.0, {seed} + 7.0)) < 0.35) {{
		float s0 = height * mix(0.45, 0.8, h3);
		float s1 = min(s0 + mix(6.0, 14.0, h2), height - 2.0);
		float side = 0.1 * width;
		if (p.y > s0 && p.y < s1 && u > lo + side && u < 1.0 - lo - side) {{
			int idx = clamp(int(floor(sl_hash(vec3(cell, ring, {seed} + 23.0)) * float({count}))), 0, {Skyline.MaxPalette - 1});
			col = {palette}idx] * mix(0.5, 2.4, night) * (1.0 - 0.5 * haze);
		}}
	}}
	return vec4(col, 1.0);
}}

// The lights of the flying cars on a view ray: a white lamp ahead, a red one behind, now and then one in a sign colour.
vec3 sl_air(vec3 o, vec3 d) {{
	vec2 oc = o.xz - {SkylineCenter};
	float a2 = dot(d.xz, d.xz);
	if (a2 < 1e-8) return vec3(0.0);
	float b = dot(oc, d.xz);
	float disc = b * b - a2 * (dot(oc, oc) - {CutShader.Number(AirTraffic.RadiusM * AirTraffic.RadiusM)});
	if (disc < 0.0) return vec3(0.0);
	vec3 p = o + d * ((-b + sqrt(disc)) / a2);
{airBand}	vec2 rel = p.xz - {SkylineCenter};
	float ang = mod(degrees(atan(rel.x, rel.y)) + 360.0, 360.0);
{airArc}
	vec3 sum = vec3(0.0);
	for (int k = 0; k < {AirTraffic.MaxLanes}; k++) {{
		if (k >= {Of(TrafficLanes)}) break;
		float dy = p.y - {height};
		if (abs(dy) > 5.0) continue;
		float at = mod(ang / 360.0 * {AirTraffic.Cells}.0 - {TrafficShift}[k] + {AirTraffic.Cells}.0, {AirTraffic.Cells}.0);
		float cell = floor(at);
		vec3 key = vec3(cell, float(k) + 41.0, {seed});
		if (sl_hash(key) > {Of(TrafficDensity)}) continue;
		float jit = sl_hash(key + vec3(3.0, 0.0, 5.0));
		vec2 q = vec2((at - cell - 0.35 - 0.3 * jit) * {CutShader.Number(AirTraffic.CellM)}, dy - 3.0 * (jit - 0.5));
		float way = k % 2 == 0 ? 1.0 : -1.0;
		float head = exp(-dot(q - vec2(1.4 * way, 0.0), q - vec2(1.4 * way, 0.0)) / 0.5);
		float tail = exp(-dot(q + vec2(1.4 * way, 0.0), q + vec2(1.4 * way, 0.0)) / 0.35);
		vec3 lamp = vec3(1.0, 0.9, 0.72);
		if ({count} > 0 && jit < 0.2) lamp = {palette}clamp(int(jit * 5.0 * float({count})), 0, {Skyline.MaxPalette - 1})];
		sum += lamp * 2.6 * head + vec3(1.0, 0.06, 0.04) * 1.6 * tail;
	}}
	return sum * arc;
}}

void sky() {{
	vec3 d = normalize(EYEDIR);
	float up = max(d.y, 0.0);
	vec3 zd = {ZenithDayOn} ? {ZenithDay} : {Horizon} * vec3(0.42, 0.60, 0.95);
	vec3 zn = {ZenithNightOn} ? {ZenithNight} : {Horizon} * vec3(0.40, 0.45, 0.62);
	vec3 zenith = mix(zd, zn, {Night});
	vec3 col = mix({Horizon}, zenith, smoothstep(0.0, 0.55, up));
	if (!AT_CUBEMAP_PASS) {{
		float above = smoothstep(0.0, 0.08, up);
		// The light dome of a city: rises from 0 at the horizon, so the horizon stays the fog colour.
		col += {GlowColor} * {GlowStrength} * smoothstep(0.0, 0.03, up) * exp(-8.0 * up);
		vec2 uv = d.xz / (up + 0.12) * 0.9 + TIME * vec2(0.0045, 0.0018);
		float n = av_fbm(uv * 1.6);
		float cover = 0.46;
		float cloud = smoothstep(cover, cover + 0.25, n) * smoothstep(0.01, 0.16, up);
		float body = smoothstep(cover, cover + 0.45, n);
		vec3 day_cloud = mix(vec3(0.80, 0.83, 0.88), vec3(1.0), body) * mix(vec3(1.0), {SunColor}, 0.25);
		vec3 night_cloud = {Horizon} * mix(1.2, 2.0, body);
		col = mix(col, mix(day_cloud, night_cloud, {Night}), cloud * 0.85);
		float mu = max(dot(d, normalize({SunDir})), 0.0);
		float disc = smoothstep(0.99955, 0.99975, mu) * (1.0 - cloud);
		float glow = pow(mu, 180.0) * 0.45 + pow(mu, 10.0) * 0.10;
		float strength = mix(1.0, 0.35, {Night});
		float moon = mix(1.0, {MoonOn}, {Night});
		col += {SunColor} * (disc * mix(1.6, 0.9, {Night}) + glow * strength * (1.0 - 0.6 * cloud)) * above * moon;
		vec2 cell = floor(d.xz / (up + 0.25) * 140.0);
		float star = step(0.9975, av_hash(cell)) * {Night} * smoothstep(0.08, 0.4, up) * (1.0 - cloud) * {StarsOn};
		col += vec3(0.75, 0.8, 0.9) * star;
		if ({SkylineOn}) {{
			vec4 s = sl_ring(POSITION, d, {CutShader.Number(Skyline.FrontRadiusM)}, {CutShader.Number(Skyline.FrontCellM)}, 0.0, {CutShader.Number(Skyline.FrontHaze)}, {Horizon}, {Night});
			if (s.a <= 0.0) s = sl_ring(POSITION, d, {CutShader.Number(Skyline.BackRadiusM)}, {CutShader.Number(Skyline.BackCellM)}, 1.0, {CutShader.Number(Skyline.BackHaze)}, {Horizon}, {Night});
			if (s.a > 0.0) col = s.rgb;
			if ({traffic}) col += sl_air(POSITION, d) * {Night};
		}}
	}}
	COLOR = col;
}}
";
    }

    /// <summary>The direction TOWARDS the sun for the stage's sun angle (the light shines from its offset to the target).</summary>
    public static Vector3 SunDirection(double sunAngle)
    {
        var o = StageLight.SunOffset(sunAngle);
        return new Vector3((float)o.X, (float)o.Y, (float)o.Z).Normalized();
    }
}
