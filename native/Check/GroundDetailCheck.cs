using System;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using AnimaNative.Bench;
using AnimaNative.Ground;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check grounddetail</c> (part of every <c>--check</c>, terrain look stage 3): the ground detail — slope rock, relief
/// normals from the albedo's luminance, macro variation — against numbers derived by hand here:
///
///   D0 the programs: the detail-off program, without the Paket 4 wet stage, is the ground program of e4ff99e4b byte for byte (its SHA-256, printed by
///      that commit's <c>GroundShader.Code()</c> / <c>Code(true)</c>), the detail programs parse with 49 / 59 uniforms
///      (41 / 51 + the eight <c>gd_*</c>), and both feed the detail normal into the sun (NORMAL) and the hemisphere term;
///   D1 the slope-rock weight at given normals and jitters, and the jitter noise inside [−1, 1];
///   D2 the vegetation rule: the normal of a plane sampled like the shader's, the share kept at 30°, 38.5° and 45°;
///   D3 the relief bake on a known luminance gradient (x ramp and z ramp), a flat colour slice, the decoded shading
///      normal and roughness;
///   D4 the macro factors' bounds and smoothness, the distance blend's ends and middle;
///   D5 the switch on live materials: every part off = the program before this stage (and the uniform values survive
///      the swap), one part off = the detail program with that part's uniform 0, the bench switches and the Graphics
///      tab's action do exactly that; the shipped rock: decoded, 1024² with mipmaps, the packed texel = the files' texels;
///   D6 the far undergrowth (terrain look stage 5): the fade read from the undergrowth's element table (0 near, 1 past the
///      last cull, the forest's mushroom step), the strength, the octave rule, the speck mean, the neutral style colour,
///      the tables printed into the program and the pattern placed before the slope rock.
/// </summary>
public static class GroundDetailCheck
{
    // D0: SHA-256 of GroundShader.Code() and Code(true) as e4ff99e4b printed them (13220 / 21734 characters).
    private const string OldDryHash = "DFED5F673B4966837BF8402BAEF41E6D347F56BA377091236539E0390241625B";
    private const string OldWetHash = "43F1C4DE8C32DE342A5B3A05DBAE37DE787A29330FF9099DCFE9131C26161B69";

    /// <summary>A detail-off program with the Paket 4 pieces removed (uniforms, functions, wet stage, wet output).</summary>
    internal static string WithoutWeather(string code, bool water)
    {
        string[] pieces = { GroundShader.WeatherUniformBlock, GroundShader.WeatherFunctions(), GroundShader.WetStage(false), GroundShader.WetPost(water, false) };
        foreach (var p in pieces)
        {
            if (!code.Contains(p, StringComparison.Ordinal)) throw new InvalidOperationException("grounddetail D0: a Paket 4 piece is missing from the program");
            code = code.Replace(p, "", StringComparison.Ordinal);
        }
        return code;
    }

    public static string Run(Node3D host)
    {
        // ---- D0 programs ----
        // Paket 4 added the wet stage (its uniform branch draws nothing while the world is dry): with its four inserted
        // pieces taken out again, both programs are still e4ff99e4b's byte for byte.
        string dry = WithoutWeather(GroundShader.Code(), false), wet = WithoutWeather(GroundShader.Code(true), true);
        Expect("D0 detail-off dry program = e4ff99e4b's", Hash(dry) == OldDryHash && dry.Length == 13220, $"{Hash(dry)} {dry.Length}");
        Expect("D0 detail-off water program = e4ff99e4b's", Hash(wet) == OldWetHash && wet.Length == 21734, $"{Hash(wet)} {wet.Length}");
        int nDry = GroundShader.Get(false, true).GetShaderUniformList().Count, nWet = GroundShader.Get(true, true).GetShaderUniformList().Count;
        Expect("D0 detail programs parse with 49 / 59 uniforms (41 / 51 + gd_relief, gd_rock_albedo, gd_rock_nr, gd_ug, four switches)",
               nDry == 49 && nWet == 59, $"{nDry} / {nWet}");
        foreach (var (code, name) in new[] { (GroundShader.Code(false, true), "dry"), (GroundShader.Code(true, true), "wet") })
        {
            Expect($"D0 {name}: the detail normal feeds the hemisphere term",
                   code.Contains(GroundShader.HemiTerm("av_alb", "ground_metallic", "av_n")) || code.Contains(GroundShader.HemiTerm("av_alb", "metal", "nw")), "");
            Expect($"D0 {name}: the detail normal is the shading normal", name == "dry"
                   ? code.Contains("vec3 av_n = gd_n;") && code.Contains("NORMAL = normalize((VIEW_MATRIX * vec4(av_n, 0.0)).xyz);")
                   : code.Contains("if (tw_s <= 0.0) nw = gd_n;") && code.Contains("NORMAL = normalize((VIEW_MATRIX * vec4(nw, 0.0)).xyz);"), "");
            Expect($"D0 {name}: roughness from the detail", code.Contains(name == "dry" ? "ROUGHNESS = gd_rough;" : "float rough = gd_rough;"), "");
        }
        Expect("D0 the water bed keeps its look (rock fades over 0.5 m of water)",
               GroundShader.Code(true, true).Contains("gd_rock_w *= 1.0 - clamp(v_wet / 0.5, 0.0, 1.0);")
               && !GroundShader.Code(false, true).Contains("v_wet"), "");

        // ---- D1 slope rock (hand: smoothstep(32 + 4j, 45 + 4j, slope)) ----
        Near("D1 30° → 0", GroundDetailMath.RockWeight(Math.Cos(30 * Math.PI / 180), 0), 0);
        Near("D1 32° → 0 (the start)", GroundDetailMath.RockWeight(Math.Cos(32 * Math.PI / 180), 0), 0);
        Near("D1 38.5° → 0.5 (t = 6.5/13)", GroundDetailMath.RockWeight(Math.Cos(38.5 * Math.PI / 180), 0), 0.5);
        // t = 3.25/13 = 0.25 → 0.25²·(3 − 0.5) = 0.15625
        Near("D1 35.25° → 0.15625", GroundDetailMath.RockWeight(Math.Cos(35.25 * Math.PI / 180), 0), 0.15625);
        Near("D1 45° → 1", GroundDetailMath.RockWeight(Math.Cos(45 * Math.PI / 180), 0), 1);
        Near("D1 level ground → 0", GroundDetailMath.RockWeight(1, 1), 0);
        // jitter +1: lo = 36, t = 2.5/13 = 5/26 → (25/676)(68/26) = 1700/17576
        Near("D1 38.5° at jitter +1 → 1700/17576", GroundDetailMath.RockWeight(Math.Cos(38.5 * Math.PI / 180), 1), 1700.0 / 17576);
        // jitter −1: lo = 28, t = 2/13 → (4/169)(35/13) = 140/2197
        Near("D1 30° at jitter −1 → 140/2197", GroundDetailMath.RockWeight(Math.Cos(30 * Math.PI / 180), -1), 140.0 / 2197);
        double jMin = 9, jMax = -9;
        for (int i = 0; i < 200; i++)
        for (int k = 0; k < 200; k++)
        {
            double j = GroundDetailMath.RockJitter(i * 1.37 - 120, k * 1.91 - 200);
            jMin = Math.Min(jMin, j);
            jMax = Math.Max(jMax, j);
        }
        Expect("D1 the jitter stays in [−1, 1] and uses most of it", jMin >= -1 && jMax <= 1 && jMax - jMin > 1, $"{jMin:0.000}..{jMax:0.000}");

        // ---- D2 vegetation (a plane h = x·tan θ: the normal's y is cos θ exactly) ----
        foreach (var deg in new[] { 30.0, 38.5, 45.0, 60.0 })
        {
            double tan = Math.Tan(deg * Math.PI / 180);
            double ny = GroundDetailMath.NormalY(2 * tan, -2 * tan, 0, 0, 2);
            Near($"D2 normal y of a {deg}° plane = cos", ny, Math.Cos(deg * Math.PI / 180), 1e-12);
            int kept = 0;
            const int n = 4000;
            for (int i = 0; i < n; i++)
                if (GroundDetailMath.KeepsVegetation((x, z) => x * tan, 13.37 + i * 0.53, -7.1 + i * 0.29)) kept++;
            double share = kept / (double)n, want = deg <= 32 ? 1 : deg >= 45 ? 0 : 0.5;
            Expect($"D2 {deg}° keeps {want:0.0} of the vegetation", Math.Abs(share - want) <= (want is 0 or 1 ? 0 : 0.03), $"{share:0.000}");
        }

        // ---- D3 relief bake (16², grey ramp 100 + 4x along x; then along z) ----
        // Interior texel (5, 7): ∂L/∂x = Sobel (1 + 2 + 1)·(8/255) / 8 = 4/255; n = normalize(−6·4/255, 0, 1) → x = −0.0937035
        // → 128 + round(−11.9003) = 116; G 128. Roughness: L̄ = (100 + 4·7.5)/255 = 130/255, L = 120/255,
        // (L̄ − L)·4 = 40/255 = 0.156863 → 128 + round(19.92) = 148.
        var rampX = Ramp(16, alongX: true);
        var bx = GroundDetailMath.BakeRelief(rampX, 16);
        Texel("D3 x ramp (5, 7)", bx, 16, 5, 7, 116, 128, 148);
        var bz = GroundDetailMath.BakeRelief(Ramp(16, alongX: false), 16);
        Texel("D3 z ramp (7, 5): the tilt in G (rows = +z)", bz, 16, 7, 5, 128, 116, 148);
        // Flat N + (116, 128): decode −12/127 = −0.0944882 · 0.55 = −0.0519685 → normalize(−0.0519685, 1, 0) x = −0.0518985
        var rn = GroundDetailMath.ReliefNormal((0, 1, 0), 116, 128);
        Near("D3 shading normal x (bright side up: tilts to −x)", rn.X, -0.0519685 / Math.Sqrt(1 + 0.0519685 * 0.0519685), 1e-6);
        Near("D3 shading normal z", rn.Z, 0, 1e-12);
        // 148: +20/127 · 0.12 = +0.0188976 → 0.8688976
        Near("D3 roughness of 148 on 0.85", GroundDetailMath.ReliefRoughness(0.85, 148), 0.85 + 20.0 / 127 * 0.12, 1e-12);
        // Distance fade: 1 at ≤ 0.03 m per pixel, 0.35 from 0.2 m, the middle 0.115 m → 1 − 0.65·0.5 = 0.675.
        Near("D3 relief fade near", GroundDetailMath.ReliefFade(0.01), 1);
        Near("D3 relief fade middle", GroundDetailMath.ReliefFade(0.115), 0.675);
        Near("D3 relief fade far", GroundDetailMath.ReliefFade(0.5), 0.35);
        var flat = new byte[16 * 16 * 4];
        for (int i = 0; i < 16 * 16; i++) { flat[4 * i] = 50; flat[4 * i + 1] = 82; flat[4 * i + 2] = 20; flat[4 * i + 3] = 255; }
        var bf = GroundDetailMath.BakeRelief(flat, 16);
        Expect("D3 a colour slice bakes flat (128, 128, 128, 255) everywhere",
               Enumerable.Range(0, 256).All(i => bf[4 * i] == 128 && bf[4 * i + 1] == 128 && bf[4 * i + 2] == 128 && bf[4 * i + 3] == 255), "");
        var fn = GroundDetailMath.ReliefNormal((0, 1, 0), 128, 128);
        Expect("D3 flat bytes keep the normal and the roughness exactly", fn == (0, 1, 0) && GroundDetailMath.ReliefRoughness(0.85, 128) == 0.85, $"{fn}");

        // ---- D4 macro + distance blend ----
        double bMin = 9, bMax = 0, sMin = 9, sMax = 0, step = 0;
        for (int i = 0; i < 200; i++)
        for (int k = 0; k < 200; k++)
        {
            double x = i * 20.0 - 2000, z = k * 20.0 - 2000;
            var (b, s) = GroundDetailMath.Macro(x, z);
            bMin = Math.Min(bMin, b); bMax = Math.Max(bMax, b); sMin = Math.Min(sMin, s); sMax = Math.Max(sMax, s);
            var (b1, _) = GroundDetailMath.Macro(x + 1, z);
            step = Math.Max(step, Math.Abs(b1 - b));
        }
        Expect("D4 brightness in [0.9, 1.1], saturation in [0.86, 1.14]", bMin >= 0.9 && bMax <= 1.1 && sMin >= 0.86 && sMax <= 1.14,
               $"b {bMin:0.000}..{bMax:0.000} s {sMin:0.000}..{sMax:0.000}");
        Expect("D4 the variation is visible (brightness spread over 0.08)", bMax - bMin > 0.08, $"{bMax - bMin:0.000}");
        // Slope bound: smoothstep's 1.5 per cell, ×2 for the ±1 map, × 0.1: 0.4·1.5/70·0.2 + 0.6·1.5/230·0.2 = 0.0025
        Expect("D4 macro is smooth: under 0.0025 per metre (no popping, nothing per pixel)", step <= 0.0025, $"{step:0.00000}");
        Near("D4 far blend 0 below 0.004 tiles per pixel", GroundDetailMath.FarWeight(0.004 * 3, 3), 0);
        Near("D4 far blend 0.5 (half the broad sample) from 0.03 tiles per pixel", GroundDetailMath.FarWeight(0.03 * 3, 3), 0.5);
        Near("D4 far blend 0.25 in the middle (0.5 · smoothstep ½)", GroundDetailMath.FarWeight(0.017 * 3, 3), 0.25);

        // ---- D6 far undergrowth ----
        string far = FarUndergrowthPart();

        // ---- D5 live materials ----
        var detail = Materials(host);
        return $"grounddetail D0..D6 ok (old programs = e4ff99e4b, detail 49/59 uniforms; rock w(38.5°) 0.5; relief (5,7) → 116/128/148; "
               + $"macro b {bMin:0.000}..{bMax:0.000}; {far}; {detail})";
    }

    private static string Materials(Node3D host)
    {
        bool rock = GroundDetail.SlopeRock, relief = GroundDetail.Relief, macro = GroundDetail.Macro, farUg = GroundDetail.FarUndergrowthPattern;
        var mat = new ShaderMaterial { Shader = GroundShader.Get() };
        var wetMat = new ShaderMaterial { Shader = GroundShader.Get(true) };
        mat.SetShaderParameter("lc_band_m", 5f);
        mat.SetShaderParameter("hole_rect", new Vector4(1, 2, 3, 4));
        var tex = ImageTexture.CreateFromImage(Image.CreateEmpty(4, 4, false, Image.Format.Rgba8));
        mat.SetShaderParameter("ng_height", tex);
        try
        {
            GroundDetail.Register(mat, false);
            GroundDetail.Register(wetMat, true);
            Expect("D5 registered (dry + water)", GroundDetail.Materials().Count(m => m.Mat == mat || m.Mat == wetMat) == 2, "");
            Expect("D5 default: the detail programs", mat.Shader == GroundShader.Get(false, true) && wetMat.Shader == GroundShader.Get(true, true), "");
            var ctx = new BenchSwitchContext();
            var parts = new[] { "no-slope-rock", "no-ground-normals", "no-ground-macro", "no-far-undergrowth" };
            var uniforms = new[] { "gd_rock_on", "gd_relief_on", "gd_macro_on", "gd_far_ug_on" };
            for (int p = 0; p < parts.Length; p++)
            {
                var sw = BenchSwitches.Apply(parts[p], ctx);
                Expect($"D5 {parts[p]}: detail program kept, {uniforms[p]} = 0, the others 1", sw.Applied && mat.Shader == GroundShader.Get(false, true)
                       && Enumerable.Range(0, parts.Length).All(q => (float)mat.GetShaderParameter(uniforms[q]) == (q == p || (q == 0 && GroundDetail.RockError is not null) ? 0f : 1f)),
                       sw.Detail);
                sw.Restore();
            }
            var all = parts.Select(v => BenchSwitches.Apply(v, ctx)).ToList();
            Expect("D5 all four off = the program before stage 3 (dry and water, hash of D0)",
                   mat.Shader == GroundShader.Get() && wetMat.Shader == GroundShader.Get(true) && Hash(WithoutWeather(mat.Shader.Code, false)) == OldDryHash
                   && Hash(WithoutWeather(wetMat.Shader.Code, true)) == OldWetHash, all.Last().Detail);
            Expect("D5 the uniforms survive the swap", (float)mat.GetShaderParameter("lc_band_m") == 5f
                   && mat.GetShaderParameter("hole_rect").AsVector4() == new Vector4(1, 2, 3, 4)
                   && mat.GetShaderParameter("ng_height").As<Texture2D>() == tex
                   && mat.GetShaderParameter("gd_rock_albedo").As<Texture2D>() is not null == (GroundDetail.RockError is null), "");
            foreach (var sw in Enumerable.Reverse(all)) sw.Restore();
            Expect("D5 restored: the detail program again, the uniforms still there", mat.Shader == GroundShader.Get(false, true)
                   && (float)mat.GetShaderParameter("lc_band_m") == 5f && (float)mat.GetShaderParameter("gd_relief_on") == 1f, "");
            // The Graphics tab's action: ground detail off = the three switches.
            var graphics = new GraphicsFeatureSwitches();
            graphics.Apply(Overview.GraphicsPrefs.Defaults with { GroundDetail = false }, ctx);
            Expect("D5 Graphics \"Ground detail\" off = the old program", mat.Shader == GroundShader.Get() && !GroundDetail.On, "");
            graphics.Apply(Overview.GraphicsPrefs.Defaults, ctx);
            Expect("D5 Graphics \"Ground detail\" on = the detail program", mat.Shader == GroundShader.Get(false, true) && GroundDetail.On, "");

            // The shipped rock.
            Expect("D5 the rock material loads", GroundDetail.RockError is null, GroundDetail.RockError ?? "");
            var (albedo, nr) = GroundDetail.RockTextures();
            var ai = albedo!.GetImage();
            var ni = nr!.GetImage();
            Expect("D5 rock textures 1024² RGBA8 with mipmaps", ai.GetSize() == new Vector2I(1024, 1024) && ni.GetSize() == new Vector2I(1024, 1024)
                   && ai.HasMipmaps() && ni.HasMipmaps() && ni.GetFormat() == Image.Format.Rgba8, $"{ai.GetSize()} {ni.GetSize()} {ni.GetFormat()}");
            var normal = Decode("rock_normal_gl.jpg");
            var rough = Decode("rock_roughness.jpg");
            foreach (var (x, y) in new[] { (0, 0), (511, 300), (1023, 1023) })
            {
                var packed = ni.GetPixel(x, y);
                var n = normal.GetPixel(x, y);
                var r = rough.GetPixel(x, y);
                Expect($"D5 rock texel ({x}, {y}) = normal RG + roughness", packed.R8 == n.R8 && packed.G8 == n.G8 && packed.B8 == r.R8 && packed.A8 == 255,
                       $"{packed} vs {n} / {r}");
            }
            // Normal maps point out of the surface: the mean z of the OpenGL map, rebuilt as the shader does, is near 1.
            double meanX = 0, meanY = 0;
            for (int y = 0; y < 1024; y += 16)
            for (int x = 0; x < 1024; x += 16)
            {
                var c = ni.GetPixel(x, y);
                meanX += c.R * 2 - 1;
                meanY += c.G * 2 - 1;
            }
            meanX /= 64 * 64;
            meanY /= 64 * 64;
            Expect("D5 the rock normal map is balanced (mean tangent xy under 0.05)", Math.Abs(meanX) < 0.05 && Math.Abs(meanY) < 0.05,
                   $"{meanX:0.000}, {meanY:0.000}");
            return $"rock 1024² mean tangent ({meanX:0.000}, {meanY:0.000}), parts switch the uniforms, all off = old program";
        }
        finally
        {
            GroundDetail.SlopeRock = rock;
            GroundDetail.Relief = relief;
            GroundDetail.Macro = macro;
            GroundDetail.FarUndergrowthPattern = farUg;
        }
    }

    /// <summary>D6: the far undergrowth's numbers by hand, and where its terms sit in the program.</summary>
    private static string FarUndergrowthPart()
    {
        foreach (var style in FarUndergrowth.StyleOrder)
        {
            // Every element of every style is at full size up to 12 m (the earliest fade start, the forest's mushrooms),
            // and gone from 90 m on (the reeds' cull; the table's last sample is 92 m): the pattern 0 near, 1 far.
            Near($"D6 {style}: no pattern at 10 m", FarUndergrowth.Fade(style, 10), 0);
            Near($"D6 {style}: full pattern from 92 m", FarUndergrowth.Fade(style, 92), 1);
            double last = -1;
            for (double d = 0; d <= 100; d += 0.5)
            {
                double f = FarUndergrowth.Fade(style, d);
                Expect($"D6 {style}: the pattern only grows with distance", f >= last - 1e-12 && f >= 0 && f <= 1, $"{d} m: {f} after {last}");
                last = f;
                Expect($"D6 {style}: the table follows the exact coverage within 0.03 at {d} m",
                       Math.Abs(f - (1 - FarUndergrowth.Coverage(style, d))) <= 0.03, $"{f} vs {1 - FarUndergrowth.Coverage(style, d)}");
            }
        }
        // The forest's mushrooms (6 %, fade 12 → cull 24) are gone at 24 m while every other forest element starts to shrink
        // at 28 m (grass) or later: the pattern stands at exactly 0.06 from 24 to 28 m — table entries 6 and 7.
        Near("D6 forest at 24 m = the mushrooms' 0.06", FarUndergrowth.Fade("forest", 24), 0.06);
        Near("D6 forest at 26 m = 0.06 (interpolated)", FarUndergrowth.Fade("forest", 26), 0.06);
        Near("D6 forest at 28 m = 0.06", FarUndergrowth.Fade("forest", 28), 0.06);
        // Strength √v: 0.25 → 0.5; 0 → none; over 1 → 1; junk → none.
        Near("D6 strength of 0.25", FarUndergrowth.Strength(0.25), 0.5);
        Near("D6 strength of 0", FarUndergrowth.Strength(0), 0);
        Near("D6 strength of 1.7", FarUndergrowth.Strength(1.7), 1);
        Near("D6 strength of NaN", FarUndergrowth.Strength(double.NaN), 0);
        // Octave: a footprint of 1/4 feature = lod 0 (keep 1); 2^1.5/4 = lod 1.5 → k 1, t 0.5, keep 1/√0.5 = √2.
        var (k0, t0, keep0) = FarUndergrowth.Octave(0.25);
        Expect("D6 octave at one feature per 4 px: level 0", k0 == 0 && t0 == 0 && keep0 == 1, $"{k0} {t0} {keep0}");
        var (k1, t1, keep1) = FarUndergrowth.Octave(Math.Pow(2, 1.5) / 4);
        Expect("D6 octave at lod 1.5: k 1, t 0.5, keep √2", k1 == 1 && Math.Abs(t1 - 0.5) < 1e-12 && Math.Abs(keep1 - Math.Sqrt(2)) < 1e-12,
               $"{k1} {t1} {keep1}");
        // Crossing a level is seamless: the field just below and just above lod 1 (px = 0.5) agrees.
        double worst = 0;
        for (int i = 0; i < 200; i++)
            worst = Math.Max(worst, Math.Abs(FarUndergrowth.Oct(i * 1.37 - 40, i * 0.71 + 3, 0.5 - 1e-9, 11)
                                             - FarUndergrowth.Oct(i * 1.37 - 40, i * 0.71 + 3, 0.5 + 1e-9, 11)));
        Expect("D6 the field is continuous across an octave level", worst < 1e-6, $"{worst}");
        // Speck mean: cover 0.45 · π · 0.16².
        Near("D6 speck mean of cover 0.45", FarUndergrowth.SpeckMean(0.45), 0.45 * Math.PI * 0.0256, 1e-12);
        // A neutral field (all 0.5) and no specks leave the grass colour exactly the ground's.
        var alb = new Scatter.UgRgb(0.2, 0.3, 0.1);
        var neutral = FarUndergrowth.Style(FarUndergrowth.Looks["grass"], alb, 0.5, 0.5, 0.5, 0.5, 0, default);
        Expect("D6 neutral fields keep the ground colour", neutral == alb, $"{neutral}");
        // The program: the tables printed, the pattern before the slope rock, the water fade, no pattern in the old program.
        string dry = GroundShader.Code(false, true), wet = GroundShader.Code(true, true);
        int n = FarUndergrowth.FadeSamples * FarUndergrowth.StyleOrder.Count;
        Expect("D6 the fade table is printed", dry.Contains($"const float GD_UG_FADE[{n}] = float[{n}]("), "");
        Expect("D6 the pattern is laid before the slope rock", dry.IndexOf("alb = gd_far_ug(", StringComparison.Ordinal) is > 0 and var at
               && at < dry.IndexOf("float gd_rock_w =", StringComparison.Ordinal), "");
        Expect("D6 under the water mirror the pattern fades over 0.25 m", wet.Contains("gd_ug_pair, 1.0 - clamp(v_wet / 0.25, 0.0, 1.0));")
               && dry.Contains("gd_ug_pair, 1.0);"), "");
        Expect("D6 the program before stage 3 has no pattern", !GroundShader.Code().Contains("gd_far_ug") && !GroundShader.Code(true).Contains("gd_far_ug"), "");
        return $"far undergrowth fade forest(24 m) {FarUndergrowth.Fade("forest", 24):0.00}, grass(40 m) {FarUndergrowth.Fade("grass", 40):0.00}, "
               + $"meadow(60 m) {FarUndergrowth.Fade("meadow", 60):0.00}";
    }

    private static Image Decode(string name)
    {
        var img = new Image();
        img.LoadJpgFromBuffer(FileAccess.GetFileAsBytes($"{GroundDetail.RockDir}/{name}"));
        img.Convert(Image.Format.Rgba8);
        return img;
    }

    private static byte[] Ramp(int n, bool alongX)
    {
        var b = new byte[n * n * 4];
        for (int y = 0; y < n; y++)
        for (int x = 0; x < n; x++)
        {
            byte v = (byte)(100 + 4 * (alongX ? x : y));
            int o = 4 * (y * n + x);
            b[o] = b[o + 1] = b[o + 2] = v;
            b[o + 3] = 255;
        }
        return b;
    }

    private static void Texel(string what, byte[] bytes, int n, int x, int y, int r, int g, int b)
    {
        int o = 4 * (y * n + x);
        Expect(what, bytes[o] == r && bytes[o + 1] == g && bytes[o + 2] == b && bytes[o + 3] == 255,
               $"got ({bytes[o]}, {bytes[o + 1]}, {bytes[o + 2]}, {bytes[o + 3]}), expected ({r}, {g}, {b}, 255)");
    }

    private static string Hash(string code) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(code)));

    private static void Near(string what, double got, double want, double eps = 1e-9)
        => Expect(what, Math.Abs(got - want) <= eps, $"got {got}, expected {want}");

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"grounddetail {what}: {detail}");
    }
}
