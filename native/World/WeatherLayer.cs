using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Scene;
using AnimaNative.Sky;
using Godot;
using ShareSet = System.Collections.Generic.IReadOnlyList<(string Id, double Share, AnimaNative.Sky.AtmosphereZone? Zone)>;

namespace AnimaNative.World;

/// <summary>What one frame of the weather reads from the scene. <paramref name="Shares"/> = the atmosphere zones' shares shown
/// at the focus (<see cref="StageZones.Shares"/>), null while no zones are drawn: the world's weather everywhere.</summary>
public readonly record struct WeatherFrame(Vector3 Camera, Vector3 Focus, bool Interior, WorldBuilder? Builder, Godot.Environment? Env,
                                           ShareSet? Shares = null);

/// <summary>
/// Paket 4 (§ A17b <c>atmosphere.weather</c>): the rain and the wet streets on the live scene, all of it from the eased
/// <see cref="Rain"/> / <see cref="Wetness"/>:
///
///   - the five global shader uniforms <c>wx_*</c> (the ground's wet stage, the drops' roof test) and the dry mask of hull
///     footprints and <c>shelter</c> placements round the focus (<see cref="DryMask"/>, D4);
///   - the drops: one GPUParticles3D of up to <see cref="WeatherMath.MaxDrops"/> lit streaks in a box round the camera,
///     killed under a roof, off while the focus is inside a room (D3);
///   - the wet meshes: every outdoor hull / prop material darker and smoother (D5, <see cref="WeatherMath.MeshAlbedo"/>),
///     the originals restored exactly when dry;
///   - the reflections: a soft spot at each lit lamp's mirror point, stretched toward the camera the flatter the view
///     (<see cref="WeatherMath.Streak"/>), and SSR on "full" (D7);
///   - the sound (<see cref="RainSound"/>, D8).
///
/// With atmosphere zones (§ A17d) the weather belongs to a place (<see cref="ZoneWeather"/>): the drops, the sound and SSR
/// follow the shares at the focus, a lamp's streak its own point, a building or prop the place it stands on
/// (<see cref="WetMeshes"/>), and the ground reads a map (<see cref="WetMap"/>,
/// globals <c>wx_zone</c> / <c>wx_zone_geom</c>) with <c>wx_wet</c> / <c>wx_rain</c> as the world's values around it. Without zones
/// there is no map and no texture for one.
///
/// With no weather (<see cref="Spec"/> null) and nothing forced, every uniform stays 0, the meshes untouched, nothing drawn:
/// the frame is the one without Paket 4 (the <c>dry</c> shot set proves it bit for bit).
/// </summary>
public sealed partial class WeatherLayer : Node3D
{
    public WeatherSpec? Spec { get; private set; }
    public RainLevel Level { get; set; } = RainLevel.Of("full");
    /// <summary>Bench / shot switches: <c>no-rain</c> (drops, splashes and sound off, the wet look stays), <c>dry</c> (all off).</summary>
    public bool NoRain { get; set; }
    public bool Dry { get; set; }
    /// <summary><c>--bench-rain</c>: rain 1 and wetness 1 whatever the world says.</summary>
    public bool BenchForce { get; set; }
    /// <summary>Shots and bench: with zones no ramp and the map at once, whatever the frame costs.</summary>
    public bool Instant { get; set; }
    /// <summary>The values drawn now (eased, switches applied), with zones those at the focus.</summary>
    public double Rain { get; private set; }
    public double Wetness { get; private set; }
    public bool Indoor { get; private set; }
    public bool Sheltered { get; private set; }
    public DryMask? Mask { get; private set; }
    public int WetMaterials => _zoned ? _meshes.Materials : _materials.Count;
    public GpuParticles3D Drops => _drops;
    public RainSound Sound => _sound;
    public MultiMeshInstance3D Streaks => _streaks;
    public int StreaksShown { get; private set; }
    public bool SsrOn { get; private set; }
    /// <summary>The three global uniforms as set last (the check reads them here; the RenderingServer getter is editor-only).</summary>
    public (float Wet, float Rain, float Splash) Uniforms { get; private set; }

    /// <summary>The map the ground reads now, null = none (<c>wx_zone_geom</c> 0).</summary>
    public WetMap? Map => MapGeom.Z > 0 ? _map : null;
    /// <summary><c>wx_zone_geom</c> as set last: origin x, z and width, depth in metres.</summary>
    public Vector4 MapGeom { get; private set; }
    public ImageTexture? MapTexture => _mapTex;
    /// <summary>How often the map was filled and uploaded.</summary>
    public int MapFills { get; private set; }

    /// <summary>The map is filled again once a source moved this far, at most every <see cref="MapFillS"/>.</summary>
    public const double MapStep = 1 / 128.0, MapFillS = 0.1;
    /// <summary>With zones: no lamp streak on ground less wet than this.</summary>
    public const double StreakMinWet = 0.01;

    private readonly ZoneWeather _weather = new();
    private AtmosphereZones? _zones;
    private WetMap? _map;
    private Task<WetMap?>? _mapJob;
    private ImageTexture? _mapTex;
    /// <summary>The map's texture is older than what it has to show, whatever the ramps say.</summary>
    private bool _mapDue, _mapRain = true;
    private double _mapAgo = double.PositiveInfinity;
    private double _clock;
    private double _scanAgo = double.PositiveInfinity;
    private readonly GpuParticles3D _drops;
    private readonly ShaderMaterial _process, _dropMat;
    private readonly MultiMeshInstance3D _streaks;
    private readonly RainSound _sound;
    private ImageTexture? _maskTex;
    private readonly Dictionary<Material, (Color Albedo, float Rough, double K)> _materials = new();
    /// <summary>The outdoor copy of a material the model cache shares with every placement of the model (indoor ones too):
    /// a wet outdoor prop must not darken its indoor twin. One copy per (source, share), so outdoor placements still batch.</summary>
    private readonly Dictionary<(Material, double), Material> _outdoorCopies = new();
    /// <summary>The placements the material walk goes through, a slice per frame (no full walk in one frame).</summary>
    private readonly List<(Node3D Node, double K)> _walkList = new();
    private int _walkAt;
    /// <summary>The footprint of a hull or shelter node, kept while its transform stays (the mesh walk runs once).</summary>
    private readonly Dictionary<ulong, (Transform3D At, (double, double)[]? Ring, double Top)> _footprints = new();
    private byte[]? _maskBytes;
    private double _appliedMeshWet;
    /// <summary>The meshes while zones are drawn (<see cref="_zoned"/>); then <see cref="_materials"/> is empty.</summary>
    private readonly WetMeshes _meshes;
    private readonly Dictionary<Material, Material> _outdoorSource = new();
    private bool _zoned, _wasRamping;
    internal WetMeshes ByPlace => _meshes;
    private bool _ssrWas;

    public const int MaxStreaks = 32;
    /// <summary>Placements whose meshes the material walk visits per frame.</summary>
    public const int WalkPerFrame = 24;
    /// <summary>
    /// The meta a wet material carries: its dry albedo and roughness. A copy made of it while it is wet (Duplicate copies
    /// metadata; <see cref="CutMaterials.Convert"/> carries it over) is registered with these, not with its wet values —
    /// otherwise the copy would stay dark after the rain. Removed again when the material is dry.
    /// </summary>
    public const string OrigMeta = "wx_orig";

    public WeatherLayer()
    {
        _meshes = new WetMeshes(_weather, _outdoorSource);
        _process = new ShaderMaterial { Shader = new Shader { Code = ProcessShader } };
        _dropMat = new ShaderMaterial { Shader = new Shader { Code = DropShader } };
        var quad = new QuadMesh { Size = new Vector2((float)WeatherMath.DropWidthM, (float)WeatherMath.DropLengthM), Material = _dropMat };
        _drops = new GpuParticles3D
        {
            Name = "RainDrops", Amount = WeatherMath.MaxDrops, Lifetime = WeatherMath.DropLifeS, Preprocess = WeatherMath.DropLifeS,
            LocalCoords = false, ProcessMaterial = _process, DrawPass1 = quad, Emitting = false, Visible = false, AmountRatio = 0,
            Explosiveness = 0, Randomness = 0, FixedFps = 0, Interpolate = false,
            CastShadow = GeometryInstance3D.ShadowCastingSetting.Off,
        };
        AddChild(_drops);
        var plane = new PlaneMesh { Size = new Vector2(1, 1), Material = new ShaderMaterial { Shader = new Shader { Code = StreakShader } } };
        _streaks = new MultiMeshInstance3D
        {
            Name = "RainStreaks", Visible = false, CastShadow = GeometryInstance3D.ShadowCastingSetting.Off,
            Multimesh = new MultiMesh { TransformFormat = MultiMesh.TransformFormatEnum.Transform3D, UseColors = true, InstanceCount = MaxStreaks, VisibleInstanceCount = 0, Mesh = plane },
        };
        AddChild(_streaks);
        _sound = new RainSound { Name = "RainSound" };
        AddChild(_sound);
    }

    /// <summary>The block and the zones of the latest poll: a new target starts that source's 10 s ramp; unchanged ones (the
    /// zones by reference, <see cref="StageZones.Take"/>) change nothing.</summary>
    public void Take(WeatherSpec? spec, AtmosphereZones? zones = null)
    {
        bool same = spec?.Key == Spec?.Key && (spec is null) == (Spec is null) && ReferenceEquals(zones, _zones);
        Spec = spec;
        if (same) return;
        _zones = zones;
        _weather.Take(spec, zones, _clock);
        if (Instant && zones is not null) _weather.Snap();
        MeshesMoved();
        BuildMap();
    }

    /// <summary>Skip the ramp: the targets at once (shots, bench, checks).</summary>
    public void Snap()
    {
        _weather.Snap();
        _mapDue = true;
        MeshesMoved();
    }

    /// <summary>The placements ask for their wetness again, now and once more after the ramp that may have begun.</summary>
    private void MeshesMoved()
    {
        _meshes.Touch();
        _wasRamping = true;
    }

    /// <summary>The checks' and the ramp's clock (seconds since the layer started).</summary>
    public double Clock => _clock;

    /// <summary>Rain and wetness at the shares shown (null = the world's), the switches applied.</summary>
    private (double Rain, double Wetness) ValuesAt(ShareSet? shares)
        => Dry ? (0, 0) : BenchForce ? (1, 1) : shares is null ? _weather.World(_clock) : _weather.At(shares, _clock);

    /// <summary>The air at the shares shown for <see cref="SmallMotion.Air"/>: where the wind blows to, its strength, the rain.</summary>
    public (Vector3 To, double Wind, double Rain) AirAt(ShareSet? shares)
    {
        double rain = ValuesAt(shares).Rain;
        if (shares is null)
        {
            double to = (Spec?.WindDeg ?? 0) * Math.PI / 180;
            return (new Vector3((float)Math.Sin(to), 0, -(float)Math.Cos(to)), Spec?.Wind ?? SmallMotion.CalmWind, rain);
        }
        var (x, z) = _weather.WindAt(shares, SmallMotion.CalmWind);
        double wind = Math.Sqrt(x * x + z * z);
        return (wind > 1e-6 ? new Vector3((float)(x / wind), 0, (float)(z / wind)) : Vector3.Forward, wind, rain);
    }

    public void Tick(double delta, WeatherFrame f)
    {
        _clock += Math.Max(0, delta);
        _weather.Forget(f.Shares ?? Array.Empty<(string, double, AtmosphereZone?)>());
        var (rain, wet) = ValuesAt(f.Shares);
        Rain = rain;
        Wetness = wet;
        Indoor = f.Interior;
        // The weather belongs to a place: elsewhere it may rain although the focus is dry.
        bool zoned = f.Shares is not null && !Dry && !BenchForce;
        bool active = zoned ? _weather.Any(_clock) : rain > 0 || wet > 0;
        SetZoned(f.Shares is not null, active);
        // The dry mask: only while there is weather (a dry world keeps wx_dry_geom at its default).
        _scanAgo += delta;
        if (active && f.Builder is { } b && (_scanAgo > 1.5 || Mask is null || !Mask.Serves(f.Focus.X, f.Focus.Z)))
        {
            _scanAgo = 0;
            Scan(b, f.Focus);
        }
        if (_zoned) WalkZoned(active);
        else if (active) WalkSlice();
        Sheltered = Mask is { } m && m.Covered(f.Focus.X, f.Focus.Z, f.Focus.Y + 1);
        // Indoors the street is not seen wet from inside (the hulls stand round the camera): the wet look goes too.
        double shownWet = Indoor ? 0 : wet;
        double shownRain = Indoor || NoRain ? 0 : rain;
        // The ground: the values outside the map are the world's.
        var (groundRain, groundWet, splash) = (shownRain, shownWet, shownRain > 0);
        if (zoned)
        {
            var world = _weather.World(_clock);
            (groundRain, groundWet) = (Indoor || NoRain ? 0 : world.Rain, Indoor ? 0 : world.Wetness);
            splash = !Indoor && !NoRain && _weather.AnyRain(_clock);
        }
        Uniforms = ((float)groundWet, (float)groundRain, Level.Splashes && splash ? 1f : 0f);
        RenderingServer.GlobalShaderParameterSet("wx_wet", Uniforms.Wet);
        RenderingServer.GlobalShaderParameterSet("wx_rain", Uniforms.Rain);
        RenderingServer.GlobalShaderParameterSet("wx_splash", Uniforms.Splash);
        TickMap(zoned && !Indoor, delta);
        if (_zoned) _meshes.Force = Dry || Indoor ? 0 : BenchForce ? WeatherMath.MeshLevels : null;
        else ApplyMeshes(shownWet);
        TickDrops(f, shownRain);
        TickStreaks(f, shownWet, zoned && !Indoor);
        TickSsr(f, shownWet);
        _sound.Set(NoRain ? 0 : rain, Indoor || Sheltered, delta);
    }

    // ---- the map of the zones' weather ----
    /// <summary>The shares of the map's texels for the zones of this payload: on a worker, the old map stays until they are
    /// there; at once for a shot. No zone apart from the world = no map.</summary>
    private void BuildMap()
    {
        _mapJob = null;
        var which = _weather.Apart(_clock);
        if (_zones is not { } zones || which.Count == 0) _map = null;
        else if (Instant) _map = WetMap.Of(zones, which);
        else _mapJob = Task.Run(() => WetMap.Of(zones, which));
        _mapDue = true;
    }

    private void TickMap(bool on, double delta)
    {
        _mapAgo += delta;
        if (_mapJob is { IsCompleted: true } job)
        {
            _mapJob = null;
            _map = job.IsCompletedSuccessfully ? job.Result : null;
            _mapDue = true;
            if (job.Exception is { } e) GD.PushWarning("[native] weather map failed, the zones' ground keeps the world's weather: " + e.GetBaseException().Message);
        }
        if (!on || _map is not { } map || !_weather.AnyApart(_clock))
        {
            SetMapGeom(Vector4.Zero);
            return;
        }
        if (!_mapDue && _mapRain == NoRain) _mapDue = true;
        if (!_mapDue && _mapAgo >= MapFillS)
        {
            double moved = map.Moved(_weather, _clock);
            _mapDue = moved >= MapStep || (moved > 0 && !_weather.Ramping(_clock));
        }
        if (_mapDue)
        {
            (_mapDue, _mapRain, _mapAgo) = (false, !NoRain, 0);
            MapFills++;
            var image = Image.CreateFromData(map.Cols, map.Rows, false, Image.Format.Rg8, map.Fill(_weather, _clock, _mapRain));
            if (_mapTex is not null && _mapTex.GetWidth() == map.Cols && _mapTex.GetHeight() == map.Rows) _mapTex.Update(image);
            else RenderingServer.GlobalShaderParameterSet("wx_zone", _mapTex = ImageTexture.CreateFromImage(image));
        }
        SetMapGeom(new Vector4((float)map.OriginX, (float)map.OriginZ, (float)map.WidthM, (float)map.DepthM));
    }

    private void SetMapGeom(Vector4 geom)
    {
        if (geom == MapGeom) return;
        MapGeom = geom;
        RenderingServer.GlobalShaderParameterSet("wx_zone_geom", geom);
    }

    // ---- the dry mask ----
    private void Scan(WorldBuilder b, Vector3 focus)
    {
        using var hitch = AnimaNative.Ui.HitchLog.Time("WeatherLayer.Scan");
        var mask = new DryMask(focus.X, focus.Z);
        var footprints = new Dictionary<ulong, (Transform3D, (double, double)[]?, double)>();
        void Footprint(Node3D node)
        {
            ulong id = node.GetInstanceId();
            var at = node.GlobalTransform;
            if (!_footprints.TryGetValue(id, out var fp) || fp.At != at) fp = (at, FootprintOf(node, out double top), top);
            footprints[id] = fp;
            if (fp.Ring is { } ring) mask.Add(ring, fp.Top);
        }
        // The list of placements only (no mesh walk here): the materials are visited a slice per frame (WalkSlice).
        _walkList.Clear();
        foreach (var slot in b.Slots.Values)
            foreach (var rec in slot.Placements)
            {
                if (rec.Node is not { } node || !GodotObject.IsInstanceValid(node)) continue;
                bool outdoor = slot.Scene is null || LocationView.IsOutdoor(slot.Scene, rec.Spec.RoomId);
                if (rec.IsBuilding || rec.Spec.Shelter) Footprint(node);
                if (rec.IsBuilding || outdoor) _walkList.Add((node, rec.IsBuilding ? WeatherMath.HullK : WeatherMath.PropK));
            }
        if (b.WorldProps is { } wp)
            foreach (var r in wp.Records.Values)
            {
                if (r.Node is not { } node || !GodotObject.IsInstanceValid(node)) continue;
                if (r.Spec.Shelter) Footprint(node);
                _walkList.Add((node, WeatherMath.PropK));
            }
        if (_zoned) _meshes.Sync(_walkList);
        b.Viaducts?.AddShelter(mask);
        _footprints.Clear();
        foreach (var (id, fp) in footprints) _footprints[id] = fp;
        if (_walkAt >= _walkList.Count) _walkAt = 0;
        Mask = mask;
        var data = new byte[mask.Size * mask.Size * 8];
        for (int i = 0; i < mask.Texels.Length; i++)
        {
            BitConverter.TryWriteBytes(data.AsSpan(i * 8, 4), mask.Texels[i] != 0 ? 1f : 0f);
            BitConverter.TryWriteBytes(data.AsSpan(i * 8 + 4, 4), float.IsFinite(mask.Tops[i]) ? mask.Tops[i] : mask.Tops[i] > 0 ? 1e6f : -1e6f);
        }
        // The same mask again (nothing moved, nothing built): no upload.
        bool same = _maskTex is not null && _maskBytes is not null && data.AsSpan().SequenceEqual(_maskBytes);
        if (!same)
        {
            _maskBytes = data;
            var image = Image.CreateFromData(mask.Size, mask.Size, false, Image.Format.Rgf, data);
            if (_maskTex is null) _maskTex = ImageTexture.CreateFromImage(image); else _maskTex.Update(image);
            RenderingServer.GlobalShaderParameterSet("wx_dry", _maskTex);
        }
        RenderingServer.GlobalShaderParameterSet("wx_dry_geom", new Vector4((float)mask.OriginX, (float)mask.OriginZ, (float)mask.TexelM, mask.Size));
    }

    /// <summary>The next <see cref="WalkPerFrame"/> placements of the walk list: their materials into the registry.</summary>
    private void WalkSlice()
    {
        if (_walkList.Count == 0) return;
        var seen = new HashSet<Material>();
        for (int n = 0; n < Math.Min(WalkPerFrame, _walkList.Count); n++)
        {
            if (_walkAt >= _walkList.Count) _walkAt = 0;
            var (node, k) = _walkList[_walkAt++];
            if (GodotObject.IsInstanceValid(node)) Collect(node, k, seen);
        }
    }

    /// <summary>The whole walk list at once (checks, shots: the frame must show every placement wet).</summary>
    public void WalkAll()
    {
        if (_zoned)
        {
            _meshes.VisitAll(_clock);
            return;
        }
        var seen = new HashSet<Material>();
        foreach (var (node, k) in _walkList)
            if (GodotObject.IsInstanceValid(node)) Collect(node, k, seen);
    }

    internal static void AddFootprint(DryMask mask, Node3D node)
    {
        if (FootprintOf(node, out double top) is { } ring) mask.Add(ring, top);
    }

    /// <summary>The placement's mesh bounds in its own frame → a turned box on the ground with its roof height.</summary>
    internal static (double, double)[]? FootprintOf(Node3D node, out double top)
    {
        top = double.NegativeInfinity;
        var inv = node.GlobalTransform.AffineInverse();
        Aabb? box = null;
        foreach (var mi in Meshes(node))
        {
            var local = inv * mi.GlobalTransform * mi.GetAabb();
            box = box is { } a ? a.Merge(local) : local;
        }
        if (box is not { } bx || bx.Size.X <= 0 || bx.Size.Z <= 0) return null;
        var t = node.GlobalTransform;
        var ring = new (double, double)[4];
        var corners = new[] { new Vector3(bx.Position.X, 0, bx.Position.Z), new Vector3(bx.End.X, 0, bx.Position.Z),
                              new Vector3(bx.End.X, 0, bx.End.Z), new Vector3(bx.Position.X, 0, bx.End.Z) };
        for (int i = 0; i < 4; i++)
        {
            var w = t * corners[i];
            ring[i] = (w.X, w.Z);
            top = Math.Max(top, (t * new Vector3(corners[i].X, bx.End.Y, corners[i].Z)).Y);
        }
        return ring;
    }

    internal static IEnumerable<MeshInstance3D> Meshes(Node root)
    {
        if (root is MeshInstance3D mi && mi.Mesh is not null) yield return mi;
        foreach (var child in root.GetChildren())
            foreach (var m in Meshes(child)) yield return m;
    }

    // ---- the wet meshes ----
    /// <summary>The check's way in: a node's materials into the registry as a live scan would put them.</summary>
    internal void RegisterForCheck(Node3D node, double k)
    {
        _walkList.Add((node, k));
        if (_zoned) _meshes.Sync(_walkList);
        else Collect(node, k, new HashSet<Material>());
    }

    /// <summary>
    /// The change between one wetness for all and a wetness per place, at once and in both directions: what one side hung up
    /// is dry or taken off before the other begins.
    /// </summary>
    private void SetZoned(bool on, bool active)
    {
        if (on == _zoned) return;
        if (on)
        {
            ApplyMeshes(0);
            _materials.Clear();
            _zoned = true;
            _meshes.Sync(_walkList);
            _meshes.VisitAll(_clock);
            return;
        }
        _meshes.Clear();
        _zoned = false;
        ApplyMeshes(Indoor ? 0 : Wetness);
        if (active) WalkAll();
    }

    /// <summary>With zones: a slice of the placements, also when the rain is over until the last one is dry; all of them when
    /// something moved and the picture is a shot or a bench.</summary>
    private void WalkZoned(bool active)
    {
        bool ramping = _weather.Ramping(_clock);
        if (ramping || _wasRamping) _meshes.Touch();
        _wasRamping = ramping;
        if (!active && _meshes.WetPlacements == 0) return;
        if (Instant && _meshes.Due) _meshes.VisitAll(_clock);
        else _meshes.Walk(_clock, WalkPerFrame);
    }

    /// <summary>
    /// A placement's materials into the registry. A surface without an override of its own wears the model cache's
    /// SHARED material: it gets the outdoor copy instead (finding 2 — an indoor placement of the same model stays dry). A
    /// cut twin (<see cref="CutMaterials.Convert"/>: a ShaderMaterial with <c>albedo</c> / <c>roughness</c>) is registered
    /// like a BaseMaterial3D (finding 1 — every hull with doors or windows wears one).
    /// </summary>
    private void Collect(Node3D node, double k, HashSet<Material> seen)
    {
        foreach (var mi in Meshes(node))
            for (int s = 0; s < mi.Mesh.GetSurfaceCount(); s++)
            {
                var m = mi.GetActiveMaterial(s);
                if (m is null) continue;
                if (m is BaseMaterial3D && mi.MaterialOverride is null && mi.GetSurfaceOverrideMaterial(s) is null)
                {
                    m = OutdoorCopy(m, k);
                    mi.SetSurfaceOverrideMaterial(s, m);
                }
                if (!seen.Add(m) || _materials.ContainsKey(m) || !TryReadDry(m, out var albedo, out var rough)) continue;
                _materials[m] = (albedo, rough, k);
                Wet(m, _materials[m], _appliedMeshWet);
            }
    }

    private Material OutdoorCopy(Material shared, double k)
    {
        if (_outdoorCopies.TryGetValue((shared, k), out var copy) && GodotObject.IsInstanceValid(copy)) return copy;
        copy = (Material)shared.Duplicate();
        _outdoorCopies[(shared, k)] = copy;
        _outdoorSource[copy] = shared;
        return copy;
    }

    /// <summary><see cref="TryRead"/>, for a wet material (<see cref="OrigMeta"/>) the values it has when dry.</summary>
    internal static bool TryReadDry(Material m, out Color albedo, out float rough)
    {
        if (!TryRead(m, out albedo, out rough)) return false;
        if (m.HasMeta(OrigMeta) && m.GetMeta(OrigMeta).AsGodotArray() is { Count: 2 } orig)
            (albedo, rough) = (orig[0].AsColor() with { A = albedo.A }, (float)orig[1].AsDouble());
        return true;
    }

    /// <summary>The albedo and roughness of a registrable material: a BaseMaterial3D's own, a cut twin's uniforms.</summary>
    internal static bool TryRead(Material m, out Color albedo, out float rough)
    {
        switch (m)
        {
            case BaseMaterial3D b:
                (albedo, rough) = (b.AlbedoColor, b.Roughness);
                return true;
            case ShaderMaterial sm:
                var a = sm.GetShaderParameter("albedo");
                var r = sm.GetShaderParameter("roughness");
                if (a.VariantType == Variant.Type.Color && r.VariantType is Variant.Type.Float or Variant.Type.Int)
                {
                    (albedo, rough) = (a.AsColor(), (float)r.AsDouble());
                    return true;
                }
                break;
        }
        (albedo, rough) = (default, 0);
        return false;
    }

    private static void Write(Material m, Color albedo, float rough)
    {
        if (m is BaseMaterial3D b)
        {
            b.AlbedoColor = albedo;
            b.Roughness = rough;
        }
        else if (m is ShaderMaterial sm)
        {
            sm.SetShaderParameter("albedo", albedo);
            sm.SetShaderParameter("roughness", rough);
        }
    }

    private void ApplyMeshes(double wet)
    {
        if (Math.Abs(wet - _appliedMeshWet) < 0.004 && !(wet == 0 && _appliedMeshWet != 0)) return;
        _appliedMeshWet = wet;
        foreach (var (m, o) in _materials.ToList())
        {
            if (!GodotObject.IsInstanceValid(m)) { _materials.Remove(m); continue; }
            Wet(m, o, wet);
        }
    }

    internal static void Wet(Material m, (Color Albedo, float Rough, double K) o, double w)
    {
        if (!TryRead(m, out var now, out _)) return;
        if (w <= 0)
        {
            Write(m, new Color(o.Albedo.R, o.Albedo.G, o.Albedo.B, now.A), o.Rough);
            if (m.HasMeta(OrigMeta)) m.RemoveMeta(OrigMeta);
            return;
        }
        m.SetMeta(OrigMeta, new Godot.Collections.Array { o.Albedo, o.Rough });
        float f = (float)WeatherMath.MeshAlbedo(1, w, o.K);
        Write(m, new Color(o.Albedo.R * f, o.Albedo.G * f, o.Albedo.B * f, now.A), (float)WeatherMath.MeshRoughness(o.Rough, w, o.K));
    }

    // ---- the drops ----
    /// <summary>The box centre: a point at most 18 m from the camera toward its target, so a high overview camera still
    /// sees drops over the ground it looks at.</summary>
    public static Vector3 DropCentre(Vector3 camera, Vector3 focus)
    {
        var d = focus - camera;
        float len = d.Length();
        return len <= (float)WeatherMath.VolumeHalfM ? focus : camera + d / len * (float)WeatherMath.VolumeHalfM;
    }

    /// <summary>The drops' drift in m/s at the shares shown; a source without weather brings none.</summary>
    internal (double X, double Z) DriftAt(ShareSet shares)
    {
        var (x, z) = _weather.WindAt(shares);
        return (x * WeatherMath.MaxDriftMs, z * WeatherMath.MaxDriftMs);
    }

    private void TickDrops(WeatherFrame f, double rain)
    {
        int n = WeatherMath.Drops(rain, Level);
        bool on = n > 0;
        if (_drops.Emitting != on) _drops.Emitting = on;
        _drops.Visible = on;
        if (!on) return;
        _drops.AmountRatio = (float)n / WeatherMath.MaxDrops;
        var c = DropCentre(f.Camera, f.Focus);
        var (dx, dz) = f.Shares is null ? Spec?.Drift() ?? (0, 0) : DriftAt(f.Shares);
        _process.SetShaderParameter("wx_centre", c);
        _process.SetShaderParameter("wx_drift", new Vector2((float)dx, (float)dz));
        _dropMat.SetShaderParameter("wx_drift", new Vector2((float)dx, (float)dz));
        float h = (float)WeatherMath.VolumeHalfM, hh = (float)WeatherMath.VolumeHeightM;
        _drops.VisibilityAabb = new Aabb(c - new Vector3(h + 8, hh, h + 8), new Vector3(2 * h + 16, 2 * hh, 2 * h + 16));
    }

    // ---- the reflections ----
    /// <summary>A lamp's streak: as wet as the ground at its mirror point when the weather is <paramref name="zoned"/> (none under
    /// <see cref="StreakMinWet"/>), else as <paramref name="wet"/>.</summary>
    internal StreakShape? StreakOf(Vector3 lamp, double groundY, Vector3 cam, double energy, double wet, bool zoned)
    {
        if (!zoned) return WeatherMath.Streak(lamp.X, lamp.Y, lamp.Z, groundY, cam.X, cam.Y, cam.Z, energy, wet);
        // Where the streak lies does not depend on the wetness, its brightness is proportional to it.
        if (WeatherMath.Streak(lamp.X, lamp.Y, lamp.Z, groundY, cam.X, cam.Y, cam.Z, energy, 1) is not { } full) return null;
        double here = _weather.AtPoint(full.X, full.Z, _clock).Wetness;
        return here < StreakMinWet ? null : full with { Gain = full.Gain * here };
    }

    private void TickStreaks(WeatherFrame f, double wet, bool zoned)
    {
        var mm = _streaks.Multimesh;
        int n = 0;
        if ((zoned ? _weather.Any(_clock) : wet > 0) && Level.Streaks && f.Builder?.PropLights is { } pool && GodotObject.IsInstanceValid(pool) && pool.Visible && f.Builder.Height is { } height)
        {
            var cam = f.Camera;
            foreach (var lamp in pool.Lamps.Cast<Light3D>().Concat(pool.Spots))
            {
                if (n >= MaxStreaks) break;
                if (!lamp.Visible || lamp.LightEnergy <= 0) continue;
                var p = lamp.GlobalPosition;
                double gy = height.GroundAt(p.X, p.Z);
                if (p.Y - gy > 14) continue;
                if (StreakOf(p, gy, cam, lamp.LightEnergy, wet, zoned) is not { } shape) continue;
                // The reflection lies on the ground at the mirror point: none where that ground is dry (a roof, a shelter).
                if (Mask is { } m && m.DryAt(shape.X, shape.Z)) continue;
                mm.SetInstanceTransform(n, StreakTransform(shape, height.GroundAt(shape.X, shape.Z)));
                var col = lamp.LightColor * (float)shape.Gain;
                mm.SetInstanceColor(n, new Color(col.R, col.G, col.B, 1));
                n++;
            }
        }
        mm.VisibleInstanceCount = n;
        _streaks.Visible = n > 0;
        StreaksShown = n;
    }

    /// <summary>A streak shape as the unit plane's transform: centred on the mirror point 3 cm over the ground, its local Z
    /// along the direction toward the camera (length), its X across (width).</summary>
    public static Transform3D StreakTransform(StreakShape s, double groundY)
    {
        var dir = new Vector3((float)s.DirX, 0, (float)s.DirZ);
        var side = new Vector3(dir.Z, 0, -dir.X);
        return new Transform3D(new Basis(side * (float)s.Width, Vector3.Up, dir * (float)s.Length),
                               new Vector3((float)s.X, (float)groundY + 0.03f, (float)s.Z));
    }

    private void TickSsr(WeatherFrame f, double wet)
    {
        bool want = Level.Ssr && wet > 0.05 && f.Env is not null;
        if (want == SsrOn || f.Env is not { } env) return;
        if (want)
        {
            _ssrWas = env.SsrEnabled;
            env.SsrEnabled = true;
            env.SsrMaxSteps = 48;
            env.SsrDepthTolerance = 0.3f;
        }
        else env.SsrEnabled = _ssrWas;
        SsrOn = want;
    }

    public override void _ExitTree()
    {
        ApplyMeshes(0);
        _meshes.Clear();
        RenderingServer.GlobalShaderParameterSet("wx_wet", 0f);
        RenderingServer.GlobalShaderParameterSet("wx_rain", 0f);
        RenderingServer.GlobalShaderParameterSet("wx_splash", 0f);
        RenderingServer.GlobalShaderParameterSet("wx_dry_geom", new Vector4(0, 0, 1, 0));
        SetMapGeom(Vector4.Zero);
    }

    // ---- the shaders ----
    /// <summary>The drops: born at random in the box round <c>wx_centre</c>, falling at <see cref="WeatherMath.FallMs"/> with
    /// the wind's drift; a drop under a roof of the dry mask is hidden (alpha 0) for the rest of its life. Each time a drop is
    /// due it is born with the chance <c>AMOUNT_RATIO</c>, so on average <see cref="WeatherMath.Drops"/> of them fall.</summary>
    public static readonly string ProcessShader = $@"shader_type particles;
global uniform sampler2D wx_dry;
global uniform vec4 wx_dry_geom;
uniform vec3 wx_centre = vec3(0.0);
uniform vec2 wx_drift = vec2(0.0);

float wx_rand(inout uint s) {{
	s = s * 747796405u + 2891336453u;
	uint w = ((s >> ((s >> 28u) + 4u)) ^ s) * 277803737u;
	return float((w >> 22u) ^ w) / 4294967295.0;
}}
bool wx_covered(vec3 p) {{
	if (wx_dry_geom.w < 0.5) return false;
	vec2 uv = (p.xz - wx_dry_geom.xy) / (wx_dry_geom.z * wx_dry_geom.w);
	if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) return false;
	vec2 t = texelFetch(wx_dry, ivec2(uv * wx_dry_geom.w), 0).rg;
	return t.r > 0.5 && p.y < t.g;
}}
void start() {{
	uint s = NUMBER * 1664525u + RANDOM_SEED;
	float h = {L(WeatherMath.VolumeHalfM)};
	float hh = {L(WeatherMath.VolumeHeightM)};
	vec3 r = vec3(wx_rand(s), wx_rand(s), wx_rand(s));
	TRANSFORM = mat4(1.0);
	TRANSFORM[3].xyz = wx_centre + vec3((r.x * 2.0 - 1.0) * h, (r.y - 0.25) * hh, (r.z * 2.0 - 1.0) * h);
	VELOCITY = vec3(wx_drift.x, -{L(WeatherMath.FallMs)}, wx_drift.y);
	COLOR = vec4(1.0);
	// The node's AmountRatio only sets this value; the shader has to leave the rest of the drops out.
	if (wx_rand(s) > AMOUNT_RATIO) ACTIVE = false;
}}
void process() {{
	if (COLOR.a > 0.5 && wx_covered(TRANSFORM[3].xyz)) COLOR.a = 0.0;
}}
";

    /// <summary>The drop: a thin quad along the fall direction, turned to the camera round it, lit by the real lights (so a
    /// drop under a lamp is bright and one in the dark nearly gone).</summary>
    public static readonly string DropShader = $@"shader_type spatial;
render_mode blend_mix, depth_draw_never, cull_disabled, shadows_disabled, skip_vertex_transform;
uniform vec2 wx_drift = vec2(0.0);
void vertex() {{
	vec3 axis = normalize(vec3(wx_drift.x, -{L(WeatherMath.FallMs)}, wx_drift.y));
	vec3 pos = MODEL_MATRIX[3].xyz;
	vec3 to_cam = normalize(CAMERA_POSITION_WORLD - pos);
	vec3 side = normalize(cross(axis, to_cam));
	vec3 world = pos + side * VERTEX.x - axis * VERTEX.y;
	VERTEX = (VIEW_MATRIX * vec4(world, 1.0)).xyz;
	NORMAL = (VIEW_MATRIX * vec4(to_cam, 0.0)).xyz;
}}
void fragment() {{
	float across = 1.0 - abs(UV.x * 2.0 - 1.0);
	float along = smoothstep(0.0, 0.3, UV.y) * smoothstep(1.0, 0.6, UV.y);
	ALBEDO = vec3(0.78, 0.82, 0.88);
	ROUGHNESS = 0.2;
	SPECULAR = 0.7;
	EMISSION = vec3(0.012);
	ALPHA = 0.32 * across * along * COLOR.a;
}}
";

    /// <summary>A lamp's reflection on the wet ground: additive, the lamp's colour × the shape's gain, a soft ellipse —
    /// brightest at the mirror point, fading to nothing at every edge, the ends included.</summary>
    public static readonly string StreakShader = @"shader_type spatial;
render_mode blend_add, unshaded, depth_draw_never, cull_disabled, shadows_disabled, fog_disabled;
uniform float wx_gain = 1.0;
void fragment() {
	vec2 q = UV * 2.0 - 1.0;
	float a = pow(clamp(1.0 - length(q), 0.0, 1.0), 1.6);
	ALBEDO = COLOR.rgb * a * wx_gain;
}
";
    private static string L(double v) => v.ToString("0.0#####", System.Globalization.CultureInfo.InvariantCulture);
}

/// <summary>
/// The rain sound (D8, requirement 4): a 4 s loop of noise made once in memory (no file), its volume following the rain
/// (<see cref="WeatherMath.Volume"/>, eased like the ambience), a lowpass on its own bus closing to
/// <see cref="WeatherMath.MuffledCutoffHz"/> indoors or under a shelter. Silent and stopped without rain.
/// </summary>
public sealed partial class RainSound : Node
{
    public const string Bus = "Rain";
    public double Volume { get; private set; }
    public double Cutoff { get; private set; } = WeatherMath.OpenCutoffHz;
    public Func<bool> Allowed { get; set; } = () => true;
    private AudioStreamPlayer? _player;
    private AudioEffectLowPassFilter? _lowpass;

    public void Set(double rain, bool muffled, double delta)
    {
        double target = Allowed() ? WeatherMath.Volume(rain) : 0;
        double k = 1 - Math.Exp(-Math.Max(0, delta) / 0.6);
        Volume = target <= 0 && Volume < 0.002 ? 0 : Volume + (target - Volume) * k;
        double cut = muffled ? WeatherMath.MuffledCutoffHz : WeatherMath.OpenCutoffHz;
        Cutoff += (cut - Cutoff) * k;
        if (Volume <= 0)
        {
            if (_player is { Playing: true }) _player.Stop();
            return;
        }
        EnsurePlayer();
        _player!.VolumeLinear = (float)Volume;
        _lowpass!.CutoffHz = (float)Cutoff;
        if (!_player.Playing && AudioServer.GetDriverName() != "Dummy") _player.Play();
    }

    private void EnsurePlayer()
    {
        if (_player is not null) return;
        if (AudioServer.GetBusIndex(Bus) < 0)
        {
            AudioServer.AddBus();
            int index = AudioServer.BusCount - 1;
            AudioServer.SetBusName(index, Bus);
            AudioServer.SetBusSend(index, "Master");
            AudioServer.AddBusEffect(index, new AudioEffectLowPassFilter { CutoffHz = (float)WeatherMath.OpenCutoffHz, Resonance = 0.5f });
        }
        _lowpass = AudioServer.GetBusEffect(AudioServer.GetBusIndex(Bus), 0) as AudioEffectLowPassFilter;
        _player = new AudioStreamPlayer { Bus = Bus, Stream = Loop(), VolumeLinear = 0 };
        AddChild(_player);
    }

    /// <summary>
    /// 4 s of 22.05 kHz mono: a soft brown hiss (the wash) plus sparse short clicks (single drops), the end faded into the
    /// start so the loop has no seam. Fixed seed: the same bytes every start.
    /// </summary>
    public static AudioStreamWav Loop()
    {
        const int rate = 22050, n = rate * 4, fade = rate / 5;
        var rng = new Random(4711);
        var s = new float[n];
        double brown = 0, hp = 0, prev = 0;
        for (int i = 0; i < n; i++)
        {
            double white = rng.NextDouble() * 2 - 1;
            brown = (brown + white * 0.08) * 0.985;
            hp = 0.7 * (hp + white - prev);
            prev = white;
            s[i] = (float)(brown * 1.6 + hp * 0.18);
        }
        for (int d = 0; d < 260; d++)
        {
            int at = rng.Next(n - 400);
            double amp = 0.15 + rng.NextDouble() * 0.35;
            for (int j = 0; j < 300; j++) s[at + j] += (float)(amp * Math.Exp(-j / 40.0) * (rng.NextDouble() * 2 - 1));
        }
        for (int i = 0; i < fade; i++)
        {
            double t = (double)i / fade;
            s[i] = (float)(s[i] * t + s[n - fade + i] * (1 - t));
        }
        var data = new byte[(n - fade) * 2];
        for (int i = 0; i < n - fade; i++)
        {
            short v = (short)Math.Clamp(s[i] * 0.6 * short.MaxValue, short.MinValue, short.MaxValue);
            data[2 * i] = (byte)(v & 0xff);
            data[2 * i + 1] = (byte)((v >> 8) & 0xff);
        }
        return new AudioStreamWav { Format = AudioStreamWav.FormatEnum.Format16Bits, MixRate = rate, Stereo = false, Data = data,
                                    LoopMode = AudioStreamWav.LoopModeEnum.Forward, LoopBegin = 0, LoopEnd = n - fade };
    }

    public override void _ExitTree()
    {
        int index = AudioServer.GetBusIndex(Bus);
        if (index >= 0) AudioServer.RemoveBus(index);
    }
}
