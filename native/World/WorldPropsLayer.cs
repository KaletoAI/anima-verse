using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.Water;
using Godot;

namespace AnimaNative.World;

/// <summary>Task 40 (E4-T5), worldProps.ts: one record per authored id, including culled landmarks.
/// The builder owns the 1 Hz beat; sync owns shape/translation, and each asynchronous mount checks the latest wish.
/// Templates remain in ModelCache (worker Parse, main-thread Generate); nodes, sheets and ghosts belong to this layer.</summary>
public partial class WorldPropsLayer : Node3D
{
    public sealed class Record
    {
        public string Id = "";
        public JsonElement Row;
        public SceneModelSpec Spec = null!;
        public byte Tier = 1;
        public double Distance;
        public Node3D? Node;
        public string ShownUrl = "", WantedUrl = "", LightKey = "", WaterKey = "";
        public string? LightId;
        public List<MeshInstance3D> Sheets = new();
        public SubmergedGhost? Ghost;
        /// <summary>Paket 5 D5: the tubes of a neon sign (null = the model is no sign).</summary>
        public SignTubes? Signs;
        /// <summary>Paket 6: a screen's pictures or a hologram's figure (null = nothing moves).</summary>
        public MotionProps? Motion;
        /// <summary>Paket 5: the lit windows of a backdrop building.</summary>
        public WindowGlowBinder? Glow;
        /// <summary>Paket 5: a backdrop building — own tiers up to the far picture, shared materials, a shadow.</summary>
        public bool Building => Row.ValueKind == JsonValueKind.Object && Row.TryGetProperty("building", out _);
        /// <summary>A copy the bench put up (<see cref="AddCopies"/>): no map poll takes it away.</summary>
        public bool Extra;
        public double PlacedX, PlacedZ, PlacedBottom;
        public bool Disposed;
    }
    private readonly Dictionary<string, Record> _records = new();
    public IReadOnlyDictionary<string, Record> Records => _records;
    private readonly ModelCache _cache;
    private readonly WorldHeight _height;
    private readonly PropLightPool? _lights;
    private readonly Action<string> _log;
    private readonly HashSet<Task> _pending = new();
    private readonly Dictionary<string, StandardMaterial3D> _glow = new();
    private string _signature = "";
    private bool _disposed;
    private Vector3? _camera;
    public ScatterLodCfg Lod { get; private set; } = WorldPropMath.LodCfg(ScatterLod.Defaults);
    public ModelStats Stats { get; } = new();
    public event Action? WaterChanged;
    private bool _waterSuppressed;
    /// <summary>Task 40 review: benchmark water suppression survives ticks, redrape and newly synced sheets.
    /// Restoring it derives visibility from the current tier, rather than a stale snapshot of each sheet.</summary>
    public bool WaterSuppressed
    {
        get => _waterSuppressed;
        set { _waterSuppressed = value; foreach (var r in _records.Values) SetSheetVisibility(r); }
    }
    private void SetSheetVisibility(Record r)
    {
        foreach (var sheet in r.Sheets) sheet.Visible = r.Tier != 2 && !_waterSuppressed;
    }

    public WorldPropsLayer(ModelCache cache, WorldHeight height, PropLightPool? lights, Action<string> log)
    {
        Name = "WorldProps"; _cache = cache; _height = height; _lights = lights; _log = log;
    }
    private static string Key(JsonElement row, string key) => row.TryGetProperty(key, out var v) ? v.GetRawText() : "";
    private static string Shape(JsonElement row) => string.Join("|", new[] {
        "prop_id", "max_m", "yaw_deg", "fix_euler", "variant", "variants", "model_variants", "window_glow", "building", "motion"
    }.Select(k => Key(row, k)));

    /// <summary>Task 40: every accepted map, with the browser's signature-and-count fast path; only shape changes replace a node.</summary>
    public void SyncWorldMap(JsonElement map)
    {
        if (_disposed) return;
        var rows = Json.Arr(map, "world_props").ToList();
        string sig = Json.Str(map, "world_props_sig");
        if (sig.Length > 0 && sig == _signature && rows.Count == _records.Values.Count(r => !r.Extra)) { SyncWorldLights(map); return; }
        _signature = sig;
        var seen = new HashSet<string>();
        foreach (var row in rows)
        {
            string id = Json.Str(row, "id");
            if (id.Length == 0 || Json.NumOrNull(row, "x") is not double || Json.NumOrNull(row, "z") is not double) continue;
            seen.Add(id);
            if (!_records.TryGetValue(id, out var r)) _records[id] = r = new Record { Id = id, Row = row.Clone() };
            else if (Shape(r.Row) != Shape(row)) { DropNode(r); r.WantedUrl = ""; }
            r.Row = row.Clone();
            RedrapeOne(r);
        }
        foreach (var id in _records.Keys.Where(id => !seen.Contains(id) && !_records[id].Extra).ToList())
        {
            Drop(_records[id]); _records.Remove(id);
        }
        SyncWorldLights(map);
        WaterChanged?.Invoke();
    }

    /// <summary><c>--bench=kessel-blocks</c>: more placements of buildings the world has, each a row of its own.</summary>
    public void AddCopies(IEnumerable<JsonElement> rows)
    {
        foreach (var row in rows)
        {
            var r = new Record { Id = Json.Str(row, "id"), Row = row.Clone(), Extra = true };
            _records[r.Id] = r;
            RedrapeOne(r);
        }
    }

    /// <summary>What the buildings show: how many per tier, and how many different models and materials that takes.</summary>
    public string BlockSummary()
    {
        var all = _records.Values.Where(r => r.Building).ToList();
        int At(byte tier) => all.Count(r => r.Tier == tier);
        return $"blocks[buildings={all.Count} full={At(0)} low={At(1)} far={At(WorldPropMath.FarTier)} "
               + $"models={all.Where(r => r.Node is not null).Select(r => r.ShownUrl).Distinct().Count()} materials={_cache.SharedMaterials}]";
    }

    /// <summary>Paket 3 (§ A9c): a light standing on the world plane without a model — its row and its handle in the pool.</summary>
    private sealed class FreeLight
    {
        public required string Raw;
        public required ScenePropLight Light;
        public double X, Z, HeightM;
        public string? Handle;
    }

    private readonly Dictionary<string, FreeLight> _freeLights = new();

    /// <summary>How many world lights are registered (§ A9c).</summary>
    public int WorldLightCount => _freeLights.Count;

    /// <summary>
    /// Paket 3 (§ A9c): the worldmap's <c>world_lights</c> rows — an unchanged row keeps its handle, a changed one registers
    /// again, a vanished one leaves; each stands at ground(x, z) + <c>height_m</c>.
    /// </summary>
    private void SyncWorldLights(JsonElement map)
    {
        var seen = new HashSet<string>();
        foreach (var row in Json.Arr(map, "world_lights"))
        {
            string id = Json.Str(row, "id");
            if (id.Length == 0 || Json.NumOrNull(row, "x") is not double x || Json.NumOrNull(row, "z") is not double z) continue;
            if (SceneJson.Light(row) is not { } light) continue;
            seen.Add(id);
            string raw = row.GetRawText();
            if (_freeLights.TryGetValue(id, out var f) && f.Raw == raw) continue;
            if (f?.Handle is { } old) _lights?.Remove(old);
            f = new FreeLight { Raw = raw, Light = light, X = x, Z = z, HeightM = Json.Num(row, "height_m") };
            _freeLights[id] = f;
            if (_lights is not null) f.Handle = _lights.Register(light, FreeLightPos(f), "");
        }
        foreach (var id in _freeLights.Keys.Where(id => !seen.Contains(id)).ToList())
        {
            if (_freeLights[id].Handle is { } h) _lights?.Remove(h);
            _freeLights.Remove(id);
        }
    }

    private Vector3 FreeLightPos(FreeLight f)
        => new((float)f.X, (float)(_height.GroundAt(f.X, f.Z) + f.HeightM), (float)f.Z);

    /// <summary>Task 40: horizontal distance (camera altitude never enters), hysteresis and ×3 preferences.
    /// Tier 2 hides sheets and mesh, while the light remains registered. Awaitable for boot and offline proof.</summary>
    public Task TickAsync(Vector3 camera)
    {
        if (_disposed) return Task.CompletedTask;
        _camera = camera;
        foreach (var r in _records.Values)
        {
            double dx = r.Spec.AnchorX - camera.X, dz = r.Spec.AnchorZ - camera.Z;
            r.Distance = Math.Sqrt(dx * dx + dz * dz);
            r.Tier = r.Building ? WorldPropMath.BuildingTier(r.Distance, r.Tier, Lod) : ScatterLod.InstanceTier(r.Distance, r.Tier, Lod);
            if (r.Node is not null) r.Node.Visible = r.Tier != 2;
            SetSheetVisibility(r);
            if (r.Tier != 2) RequestMount(r, TierUrl(r));
        }
        return WhenIdleAsync();
    }
    /// <summary>A building without a far picture (one from before stage 4) keeps its low tier out there.</summary>
    private static string TierUrl(Record r)
    {
        if (r.Tier == WorldPropMath.FarTier && r.Spec.Variants?.TryGetValue("far", out var far) == true && far.Length > 0) return far;
        return ModelVariants.PickModelVariant(r.Spec, r.Tier == 0 ? "full" : "low");
    }
    public Task WhenIdleAsync() => Task.WhenAll(_pending.ToArray());
    private void RequestMount(Record r, string url)
    {
        if (url.Length == 0) return;
        // Returning to the shown URL must cancel an older in-flight wish as well.
        if (url == r.ShownUrl) { r.WantedUrl = url; return; }
        if (url == r.WantedUrl) return;
        r.WantedUrl = url;
        var task = MountAsync(r, url);
        _pending.Add(task);
        _ = ForgetAsync(task);
    }
    private async Task ForgetAsync(Task task) { try { await task; } finally { _pending.Remove(task); } }
    private async Task MountAsync(Record r, string url)
    {
        try
        {
            var template = await _cache.GetAsync(url, r.Building, distance: () => r.Distance);
            if (template is not null) await _cache.Mounts.Turn(() => r.Distance);
            if (_disposed || r.Disposed || r.WantedUrl != url) return;
            if (template is null) { r.WantedUrl = r.ShownUrl; return; }
            RedrapeOne(r);
            var placed = ModelPlacement.Place(ModelCache.Instance(template), r.Spec);
            SceneModels.CastNone(placed);
            if (r.Building)
            {
                if (r.Tier != WorldPropMath.FarTier) FacadeParts.CastBody(placed);
                FacadeParts.Mounted(placed);
            }
            DropNode(r);
            r.Node = placed; r.ShownUrl = url;
            r.Motion = MotionProps.Apply(placed, r.Spec.Motion);
            r.Signs = SignTubes.Apply(placed);
            r.Motion?.Tick(_motionTime, _lights, r.LightId);
            r.Glow = WindowGlowBinder.Apply(placed, r.Spec.WindowGlow, r.Building ? _glow : null);
            r.Glow?.SetNight(_night);
            r.PlacedX = r.Spec.AnchorX; r.PlacedZ = r.Spec.AnchorZ; r.PlacedBottom = r.Spec.BottomY;
            placed.Visible = r.Tier != 2;
            AddChild(placed);
            Stats.Placed["world"]++;
            if (r.Tier == 0) Stats.Full++; else Stats.Low++;
            Stats.Vertices += template.Counts.Vertices; Stats.Indices += template.Counts.Indices;
            if (template.Compressed) Stats.Compressed++;
            RefreshGhost(r);
            WaterChanged?.Invoke();
        }
        catch (Exception e) { r.WantedUrl = r.ShownUrl; _log($"world prop {r.Id}: {e.Message}"); }
    }

    /// <summary>Task 40: a height revision translates existing nodes by the bottom difference, relifts sheets and re-gates ghosts.</summary>
    public void Redrape()
    {
        foreach (var r in _records.Values) RedrapeOne(r);
        foreach (var f in _freeLights.Values)
            if (f.Handle is { } h) _lights?.Move(h, FreeLightPos(f));
        WaterChanged?.Invoke();
    }
    private void RedrapeOne(Record r)
    {
        var foot = WorldPropMath.GroundPoint(r.Row);
        double x = Json.Num(r.Row, "x"), z = Json.Num(r.Row, "z"), ground = _height.GroundAt(foot.X, foot.Z);
        r.Spec = WorldPropMath.SceneSpec(r.Row, WorldPropMath.Bottom(r.Row, ground));
        string lightKey = Key(r.Row, "light");
        if (r.LightKey != lightKey)
        {
            if (r.LightId is { } id) _lights?.Remove(id);
            r.LightId = null; r.LightKey = lightKey;
        }
        if (r.Spec.Light is { } light && _lights is not null)
        {
            var pos = new Vector3((float)(x + light.Offset.X), (float)(r.Spec.BottomY + light.HeightM), (float)(z + light.Offset.Z));
            if (r.LightId is { } id) _lights.Move(id, pos); else r.LightId = _lights.Register(light, pos, "");
        }
        string waterKey = Key(r.Row, "water");
        if (r.WaterKey != waterKey)
        {
            DropSheets(r); r.WaterKey = waterKey;
            r.Sheets = PropWaterSheets.Build(r.Spec.Water, this, ground);
        }
        PropWaterSheets.Relift(r.Sheets, r.Spec.Water, ground);
        SetSheetVisibility(r);
        if (r.Node is not { } node) return;
        node.Position += new Vector3((float)(x - r.PlacedX), (float)(r.Spec.BottomY - r.PlacedBottom), (float)(z - r.PlacedZ));
        r.PlacedX = x; r.PlacedZ = z; r.PlacedBottom = r.Spec.BottomY;
        RefreshGhost(r);
    }
    private void RefreshGhost(Record r)
    {
        if (r.Node is null) return;
        var level = WaterGates.PlacementGhostCut(_height.WaterRaster(), r.Spec.AnchorX, r.Spec.AnchorZ, r.Spec.BottomY);
        if (r.Ghost is null && level is not null) r.Ghost = new SubmergedGhost(r.Node);
        r.Ghost?.Set(level);
    }
    private double _night;
    private double _motionTime;
    /// <summary>One frame of every standing sign's tubes, of the backdrop buildings' lit windows (Paket 5) and of the screens
    /// and holograms at motion second <paramref name="motion"/> (Paket 6).</summary>
    public void TickGlow(double dt, double night, double motion = 0)
    {
        _night = night;
        _motionTime = motion;
        foreach (var r in _records.Values)
        {
            r.Signs?.Tick(dt, _lights, r.LightId);
            r.Glow?.SetNight(night);
            r.Motion?.Tick(motion, _lights, r.LightId);
        }
    }

    public void SetLod(ScatterLodCfg cfg) { Lod = WorldPropMath.LodCfg(cfg); if (_camera is { } cam) _ = TickAsync(cam); }
    private static void DropNode(Record r)
    {
        r.Ghost?.Dispose(); r.Ghost = null;
        if (r.Node is { } node) { node.GetParent()?.RemoveChild(node); node.QueueFree(); }
        r.Node = null; r.ShownUrl = ""; r.Signs = null; r.Glow = null; r.Motion = null;
    }
    private static void DropSheets(Record r)
    {
        foreach (var sheet in r.Sheets) { sheet.GetParent()?.RemoveChild(sheet); sheet.QueueFree(); }
        r.Sheets.Clear();
    }
    private void Drop(Record r)
    {
        r.Disposed = true; DropNode(r); DropSheets(r);
        if (r.LightId is { } id) _lights?.Remove(id);
    }
    public override void _ExitTree()
    {
        _disposed = true;
        foreach (var r in _records.Values) Drop(r);
        _records.Clear();
        foreach (var f in _freeLights.Values) if (f.Handle is { } h) _lights?.Remove(h);
        _freeLights.Clear();
    }
}
