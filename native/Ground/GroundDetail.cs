using System;
using System.Collections.Generic;
using Godot;

namespace AnimaNative.Ground;

/// <summary>
/// The Graphics tab's "Ground detail" (terrain look stages 3 and 5) on the live ground materials: four parts, each a bench
/// switch of its own — the slope rock (<c>no-slope-rock</c>), the relief normals and roughness derived from the albedo
/// (<c>no-ground-normals</c>), the macro variation with the distance blend (<c>no-ground-macro</c>) and the far undergrowth
/// pattern (<c>no-far-undergrowth</c>, stage 5). While any part is on, a
/// registered material wears the detail program (<see cref="GroundShader.Get"/> with <c>detail</c>) with the parts'
/// <c>gd_*_on</c> uniforms; with all four off it wears the program before stage 3, byte for byte — the setting off
/// is the ground exactly as it was. Swapping the program keeps every uniform value (a <see cref="ShaderMaterial"/>
/// keeps its parameters by name), so the terrain, veil and hemisphere bindings survive it.
///
/// The rock is ONE material shipped with the client (<c>Ground/Rock/</c>, CC0, see SOURCE.txt there): the albedo, and the
/// normal map's xy packed with the roughness into one texture (<see cref="GroundDetailMath.PackRock"/>). The files are
/// read as bytes (<c>importer="keep"</c>), decoded once per process. Missing files leave the rock off and say so.
/// </summary>
public static class GroundDetail
{
    public const string RockDir = "res://Ground/Rock";

    private static readonly List<(WeakReference<ShaderMaterial> Mat, bool Water)> Registered = new();
    private static bool _rock = true, _relief = true, _macro = true, _farUg = true;
    private static Image? _rockAlbedoImg, _rockNrImg;
    private static ImageTexture? _rockAlbedo, _rockNr;
    private static bool _rockTried;

    /// <summary>Why the rock is unavailable (null = loaded or not tried yet).</summary>
    public static string? RockError { get; private set; }

    /// <summary>The slope rock part (bench <c>no-slope-rock</c>).</summary>
    public static bool SlopeRock { get => _rock; set { if (_rock == value) return; _rock = value; ApplyAll(); } }
    /// <summary>The relief normals + roughness part (bench <c>no-ground-normals</c>).</summary>
    public static bool Relief { get => _relief; set { if (_relief == value) return; _relief = value; ApplyAll(); } }
    /// <summary>The macro variation + distance blend part (bench <c>no-ground-macro</c>).</summary>
    public static bool Macro { get => _macro; set { if (_macro == value) return; _macro = value; ApplyAll(); } }

    /// <summary>Terrain look stage 5: the far undergrowth pattern (bench <c>no-far-undergrowth</c>, <see cref="FarUndergrowth"/>).</summary>
    public static bool FarUndergrowthPattern { get => _farUg; set { if (_farUg == value) return; _farUg = value; ApplyAll(); } }

    /// <summary>Whether the detail program is worn (any part on).</summary>
    public static bool On => _rock || _relief || _macro || _farUg;

    /// <summary>The detail program failed to compile here: every material keeps the program before this stage.</summary>
    public static bool Broken { get; set; }

    /// <summary>
    /// Decode the shipped rock files into images (CPU only — the ground build calls it on its worker thread). Once per
    /// process; a failure is remembered in <see cref="RockError"/>.
    /// </summary>
    public static void PrepareRock()
    {
        lock (Registered)
        {
            if (_rockTried) return;
            _rockTried = true;
            try
            {
                var albedo = Decode("rock_albedo.jpg");
                albedo.GenerateMipmaps();
                var normal = Decode("rock_normal_gl.jpg");
                var rough = Decode("rock_roughness.jpg");
                if (normal.GetSize() != rough.GetSize()) throw new FormatException("rock normal and roughness differ in size");
                var size = normal.GetSize();
                var packed = Image.CreateFromData(size.X, size.Y, false, Image.Format.Rgba8,
                    GroundDetailMath.PackRock(normal.GetData(), rough.GetData(), size.X * size.Y));
                packed.GenerateMipmaps();
                _rockAlbedoImg = albedo;
                _rockNrImg = packed;
            }
            catch (Exception e)
            {
                RockError = e.Message;
                GD.PushWarning($"ground detail: rock material unavailable ({e.Message}) — slopes keep their painted kind");
            }
        }
    }

    private static Image Decode(string name)
    {
        var path = $"{RockDir}/{name}";
        var bytes = FileAccess.GetFileAsBytes(path);
        if (bytes is null || bytes.Length == 0) throw new System.IO.FileNotFoundException($"{path} missing or empty");
        var img = new Image();
        var err = img.LoadJpgFromBuffer(bytes);
        if (err != Error.Ok || img.IsEmpty()) throw new FormatException($"{path}: decode failed ({err})");
        img.Convert(Image.Format.Rgba8);
        return img;
    }

    /// <summary>The rock textures (main thread; null = no rock). The images are decoded on first use if nobody did.</summary>
    public static (Texture2D? Albedo, Texture2D? Nr) RockTextures()
    {
        PrepareRock();
        if (_rockAlbedoImg is null || _rockNrImg is null) return (null, null);
        _rockAlbedo ??= ImageTexture.CreateFromImage(_rockAlbedoImg);
        _rockNr ??= ImageTexture.CreateFromImage(_rockNrImg);
        return (_rockAlbedo, _rockNr);
    }

    /// <summary>
    /// A ground material (dry or its water variant) under the switch: the rock textures bound, the program and the part
    /// uniforms of now — and of every later change.
    /// </summary>
    public static void Register(ShaderMaterial mat, bool water)
    {
        var (albedo, nr) = RockTextures();
        if (albedo is not null) mat.SetShaderParameter("gd_rock_albedo", albedo);
        if (nr is not null) mat.SetShaderParameter("gd_rock_nr", nr);
        lock (Registered)
        {
            Registered.RemoveAll(r => !r.Mat.TryGetTarget(out var m) || !GodotObject.IsInstanceValid(m) || m == mat);
            Registered.Add((new WeakReference<ShaderMaterial>(mat), water));
        }
        Apply(mat, water);
    }

    /// <summary>The live registered materials (dead ones dropped), for the bench and the checks.</summary>
    public static List<(ShaderMaterial Mat, bool Water)> Materials()
    {
        var live = new List<(ShaderMaterial, bool)>();
        lock (Registered)
        {
            Registered.RemoveAll(r => !r.Mat.TryGetTarget(out var m) || !GodotObject.IsInstanceValid(m));
            foreach (var (w, water) in Registered)
                if (w.TryGetTarget(out var m)) live.Add((m, water));
        }
        return live;
    }

    /// <summary>The program a material wears now.</summary>
    public static Shader ShaderFor(bool water) => GroundShader.Get(water, On && !Broken);

    private static void Apply(ShaderMaterial mat, bool water)
    {
        var shader = ShaderFor(water);
        if (mat.Shader != shader) mat.Shader = shader;
        mat.SetShaderParameter("gd_rock_on", _rock && RockError is null && _rockAlbedoImg is not null ? 1f : 0f);
        mat.SetShaderParameter("gd_relief_on", _relief ? 1f : 0f);
        mat.SetShaderParameter("gd_macro_on", _macro ? 1f : 0f);
        mat.SetShaderParameter("gd_far_ug_on", _farUg ? 1f : 0f);
    }

    private static void ApplyAll()
    {
        foreach (var (m, water) in Materials()) Apply(m, water);
    }

    /// <summary>A new world: the parts back at their default (Main applies the prefs again); the registry stays weak.</summary>
    public static void Reset()
    {
        _rock = _relief = _macro = _farUg = true;
        ApplyAll();
    }
}
