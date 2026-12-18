using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Terrain;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Scatter;

/// <summary>What a layer draws right now: instances in the buffers, the triangles they contribute.</summary>
public readonly record struct LayerCounts(int Meshes, int Instances, long Triangles, int BaseInstances)
{
    public override string ToString() => $"meshes={Meshes} instances={Instances} triangles={Triangles} base={BaseInstances}";
}

/// <summary>
/// The AUTHORED scatter of the painted areas (trees, bushes, rocks) — a port of the scatter half of
/// the browser scene's <c>ground.ts</c> (<c>buildScatter</c> → <c>binProp</c> → <c>mountUrl</c>), drawn
/// with one <see cref="MultiMeshInstance3D"/> per (row, model variant, tier):
///
///   · WHERE: the 64 m cell window of <c>wantedScatterCells</c> around the anchor (k = ceil(cull/64)),
///     each cell sampled by the shared <c>scatterCellInstances</c> (exact C# port), areas bottom to top,
///     one occupancy grid per cell over the whole pass, footprints = location outlines + prop boxes,
///     occluders = the areas painted above, clearance = estimate until the mesh is measured, then a
///     re-sample 250 ms later (<c>noteSpread</c>);
///   · WHAT: the tuft cone until the GLB lands, then the <c>low</c> tier on the cheap buffer and — once an
///     instance is within the far distance — the <c>full</c> tier on its own buffer;
///   · LOD: per instance, <c>instanceTier</c> (hysteresis 35–45 m), <c>instanceVisible</c> (hash thinning
///     to 0.25 at 120 m), <c>inViewCone</c>, the entry-wide sphere test first; buffers re-filled on every
///     pass, uploaded only when the set changed.
///
/// THREADING (Task 26): a window that moved, a re-drape, a measured clearance or a new terrain asks for ONE rebuild
/// (<see cref="Coalescer"/>: requests during a build fold into one follow-up). The sampling — every cell of every row,
/// the occupancy grids, the ground height under each instance, the instance buffers and spheres — runs on a worker
/// from frozen inputs (<see cref="WindowInputs"/>: the areas of this terrain, the footprints, the cells, the clearance
/// ledger and a <see cref="WorldHeight.Snapshot"/>); only the MultiMesh nodes are made on the main thread, where the
/// old props keep drawing until the new ones stand. The boot's first build (<see cref="SetTerrain"/> with
/// <c>inline: true</c>) runs the very same <see cref="SampleWindow"/> inline — before the first picture.
///
/// Task 38 (E4-T3): billboards beyond the cull line run FIRST in each LOD pass (ScatterField.Impostors.cs).
/// Task 39 (E4-T4): along, edge/center and spread rows share the browser's order and occupancy;
/// aligned rows use the decorated stroke axis or the selected polygon edges.
/// </summary>
public partial class ScatterField : Node3D
{
    public const double TuftRadiusM = 0.22, TuftHeightM = 0.8;
    public const double SpreadResampleS = 0.25;
    public const double SwayMaxM = ScatterShaders.SwayMaxM;

    /// <summary>The clearance ledger (<c>propSpread</c>): width per metre of height of each loaded prop URL.
    /// Module-global in the browser, so static here.</summary>
    private static readonly Dictionary<string, double> PropSpread = new();

    private readonly IWorldSource _source;
    private readonly WorldHeight _height;
    private readonly Action<string> _log;
    private readonly Coalescer _build;
    /// <summary>The newest rebuild asked for (<see cref="WhenBuiltAsync"/> waits for it).</summary>
    private Task _lastRequest = Task.CompletedTask;
    /// <summary>Counts every new set of areas (a terrain): a build sampled for an older set is thrown away.</summary>
    private int _areasGen;
    /// <summary>The props of the previous terrain, drawn until the first build of the new one stands.</summary>
    private readonly List<Prop> _retiring = new();
    private TerrainPayload? _payload;
    private List<IReadOnlyList<P2>> _footprints = new();
    private ScatterLodCfg _cfg = ScatterLod.Defaults;

    /// <summary>The detail distances in force (the player's, once the HUD sent them).</summary>
    public ScatterLodCfg Lod => _cfg;
    private List<(int Cx, int Cz)> _cells = new();
    private string _cellSig = "";
    private double _anchorX, _anchorZ;
    private readonly List<AreaScatter> _areas = new();
    private (double X, double Y, double Z)? _lodCam;
    private ScatterViewCone _cone = ScatterLod.ViewCone(0, 1, double.NaN);
    /// <summary>Task 37 (E4-T2): one worker parse per URL and one worker grounding per URL/height, both shared with
    /// in-flight requests. The caches and the measured-spread ledger stay on the main thread.</summary>
    private readonly Dictionary<string, Task<PropMeshData?>> _parses = new();
    private readonly Dictionary<(string Url, double H), Task<GroundedPropMesh?>> _loads = new();
    private readonly Dictionary<string, ShaderMaterial> _materials = new();
    private readonly Dictionary<string, ArrayMesh> _multiSurfaceMeshes = new();
    private readonly Dictionary<double, ArrayMesh> _cones = new();
    private bool _spreadArmed;
    private int _pending;

    /// <summary>GAME clock of the worldmap (<c>game_time.total_seconds</c>) for reshuffling rows; NaN = none.</summary>
    private double _gameSeconds = double.NaN;
    private string _epochSig = "";
    public double GameSeconds
    {
        get => _gameSeconds;
        set
        {
            _gameSeconds = value;
            string sig = _payload?.EpochSignature(value) ?? "";
            if (sig == _epochSig) return;
            _epochSig = sig;
            if (_areas.Count > 0) RebuildScatter();
        }
    }
    public int Rebuilds { get; private set; }
    /// <summary>Worker builds that were thrown away because a newer terrain arrived while they ran.</summary>
    public int Discarded { get; private set; }
    /// <summary>The last / largest worker time and main-thread mount time of a rebuild (ms).</summary>
    public double LastBuildMs { get; private set; }
    public double MaxBuildMs { get; private set; }
    public double LastApplyMs { get; private set; }
    public double MaxApplyMs { get; private set; }
    /// <summary>A rebuild is on the worker (or waiting for its follow-up).</summary>
    public bool Building => _build.Busy;
    /// <summary>Re-samples because the ground changed under the window (<see cref="Redrape"/>), part of <see cref="Rebuilds"/>.</summary>
    public int Redrapes { get; private set; }
    public int SkippedRows { get; private set; }
    public int LoadFailures { get; private set; }
    /// <summary>Loads in flight, a clearance re-sample armed or a rebuild on the worker.</summary>
    public bool Busy => _pending > 0 || _spreadArmed || _build.Busy;
    public IReadOnlyList<(int Cx, int Cz)> Cells => _cells;

    private sealed class AreaScatter
    {
        public required TerrainAreaInfo Area;
        public required List<P2> Ring;
        public required List<IReadOnlyList<P2>> Occluders;
        public List<Prop> Props = new();
    }

    /// <summary>One <c>ScatterProp</c>: one (row, variant), two buffers, one instance list.</summary>
    public sealed class Prop
    {
        public required int Row;
        /// <summary>Task 39: the row's list identity, independent of its authoring index.</summary>
        public string RowKind = "spread";
        public required int VariantPos;
        public required List<ScatterInstance> Points;
        public required MultiMeshInstance3D LowNode;
        public required MultiMesh Low;
        public MultiMeshInstance3D? HighNode;
        public MultiMesh? High;
        public required int BaseCount;
        public required float[] Src;      // 12 floats per instance (Godot's 3×4 row-major buffer layout)
        public required float[] Pos;      // 3 floats per instance (float32 like the browser's Float32Array)
        public required byte[] Tiers;
        public required byte[] Slots;
        public required float[] LowBuf;
        public float[]? HighBuf;
        public required (double X, double Y, double Z) SphereCenter;
        public required double SphereRadius;
        public required Aabb Box;
        public bool Hidden, Disposed;
        public required string LoUrl, HiUrl;
        public required bool HasHigh;
        public required double TargetH, Sway;
        public string WantLow = "", WantHigh = "", ShownLow = "", ShownHigh = "";
        public int LowTris = 10, HighTris;
        public int LowN, HighN;
        /// <summary>Task 38 (E4-T3): one held bake and one upright quad buffer per (row, variant), independent of mesh hiding.</summary>
        public ImpostorBake? Bake;
        public MultiMesh? Impostor;
        public MultiMeshInstance3D? ImpostorNode;
        public float[]? ImpostorBuf;
        public int ImpostorN;
    }

    public IEnumerable<Prop> Props => _areas.SelectMany(a => a.Props);

    public ScatterField(IWorldSource source, WorldHeight height, Action<string> log, IImpostorSource? impostors = null)
    {
        Name = "Scatter";
        _source = source;
        _height = height;
        _log = log;
        _build = new Coalescer(BuildOnceAsync);
        _impostors = impostors ?? new ImpostorBaker(source, log);
        if (_impostors is ImpostorBaker baker) AddChild(baker);
    }

    /// <summary>
    /// Take over the terrain and the location footprints, then (re)build every area's scatter — on the worker, the old
    /// props drawing until the new ones stand; <paramref name="inline"/> = right here (the boot, before the first picture).
    /// </summary>
    public void SetTerrain(TerrainPayload payload, IEnumerable<P2[]> locationFootprints, bool inline = false)
    {
        _payload = payload;
        _epochSig = payload.EpochSignature(GameSeconds);
        _footprints = locationFootprints.Cast<IReadOnlyList<P2>>().Concat(payload.PropFootprints()).ToList();
        RebuildAreas(inline);
    }

    /// <summary>Completes when every rebuild asked for so far has stood (or failed — the failure is logged).</summary>
    public Task WhenBuiltAsync() => _lastRequest;

    /// <summary><c>setHeightAnchor</c>'s scatter half: move the cell window, re-sample if it changed.</summary>
    public void SetAnchor(double x, double z)
    {
        if (!double.IsFinite(x) || !double.IsFinite(z)) return;
        _anchorX = x;
        _anchorZ = z;
        if (MoveWindow(x, z) && _areas.Count > 0) RebuildScatter();
    }

    private bool MoveWindow(double x, double z)
    {
        var cells = ScatterMath.WantedCells(x, z, _cfg.CullM);
        string sig = $"{_cfg.CullM}|{(cells.Count > 0 ? $"{cells[0].Cx},{cells[0].Cz}" : "")}|{cells.Count}";
        if (sig == _cellSig) return false;
        _cellSig = sig;
        _cells = cells;
        return true;
    }

    private void RebuildAreas(bool inline)
    {
        MoveWindow(_anchorX, _anchorZ);
        // The old terrain's props keep drawing until the new terrain's first build stands (or go now, inline).
        foreach (var a in _areas) _retiring.AddRange(a.Props);
        _areas.Clear();
        _areasGen++;
        if (_payload is null)
        {
            DisposeProps(_retiring);
            return;
        }
        var rings = _payload.Areas.Select(a => ScatterMath.AreaRing(a.Polygon)).ToList();
        SkippedRows = 0;
        for (int i = 0; i < _payload.Areas.Count; i++)
        {
            var ring = rings[i];
            if (ring is null) continue;
            var occluders = new List<IReadOnlyList<P2>>();
            for (int j = i + 1; j < _payload.Areas.Count; j++)
                if (!_payload.Areas[j].Overlay && rings[j] is { } occ) occluders.Add(occ);
            var a = new AreaScatter { Area = _payload.Areas[i], Ring = ring, Occluders = occluders };
            _areas.Add(a);
        }
        if (inline)
        {
            var inputs = Inputs();
            Apply(inputs, SampleWindow(inputs), null);
        }
        else RebuildScatter();
    }

    /// <summary>
    /// The ground under the window changed (a streamed tile batch, a new relief): every prop samples it again
    /// (<c>rebuildAreas</c> → <c>rebuildScatter</c>, props only).
    /// </summary>
    /// <param name="tiles">The changed tile squares (null = everything); the window is re-sampled only when one of its
    /// cells touches one — a batch at the rim of the 560 m ring leaves the props round the anchor as they are.</param>
    public void Redrape(IReadOnlyCollection<(int Tx, int Tz)>? tiles = null, double tileM = 0)
    {
        if (_areas.Count == 0) return;
        if (tiles is not null && !_cells.Any(c => TileTouchesCell(tiles, tileM, c.Cx, c.Cz, ScatterMath.CellM))) return;
        Redrapes++;
        RebuildScatter();
    }

    /// <summary>Does any tile square touch the cell (closed squares: a shared edge counts — <c>floor</c> puts it in either)?</summary>
    public static bool TileTouchesCell(IReadOnlyCollection<(int Tx, int Tz)> tiles, double tileM, int cx, int cz, double cellM)
    {
        double x0 = cx * cellM, z0 = cz * cellM;
        foreach (var (tx, tz) in tiles)
            if (x0 <= (tx + 1) * tileM && x0 + cellM >= tx * tileM && z0 <= (tz + 1) * tileM && z0 + cellM >= tz * tileM) return true;
        return false;
    }

    /// <summary>
    /// <c>rebuildScatter</c>: the window moved (or a clearance was measured, the ground changed) — props only, on the
    /// worker; the props standing now keep drawing until the new ones are mounted.
    /// </summary>
    private void RebuildScatter()
    {
        var request = _build.RequestAsync();
        _lastRequest = Logged(request);
    }

    private async Task Logged(Task build)
    {
        try { await build; }
        catch (Exception e) { _log($"scatter: rebuild failed, the props standing stay: {e.Message}"); }
    }

    /// <summary>
    /// What one rebuild reads, frozen on the main thread: the areas of this terrain (immutable once made), the
    /// footprints, the window's cells, the reshuffle clock, the clearance ledger and the ground.
    /// </summary>
    public sealed record WindowInputs(int AreasGen, IReadOnlyList<AreaScatterInput> Areas, TerrainPayload Payload,
                                      IReadOnlyList<IReadOnlyList<P2>> Footprints, IReadOnlyList<(int Cx, int Cz)> Cells,
                                      double GameSeconds, IReadOnlyDictionary<string, double> Spread, WorldHeight Ground);

    /// <summary>One painted area as the sampler reads it.</summary>
    public sealed record AreaScatterInput(TerrainAreaInfo Area, List<P2> Ring, List<IReadOnlyList<P2>> Occluders);

    private WindowInputs Inputs()
        => new(_areasGen, _areas.Select(a => new AreaScatterInput(a.Area, a.Ring, a.Occluders)).ToList(), _payload!,
               _footprints, _cells.ToList(), GameSeconds, new Dictionary<string, double>(PropSpread), _height.Snapshot());

    /// <summary>One rebuild: inputs frozen here, sampled on a worker, mounted back here unless a newer terrain came.</summary>
    private async Task BuildOnceAsync()
    {
        if (_payload is null) return;
        if (_areas.Count == 0)
        {
            DisposeProps(_retiring);   // a terrain without a single area: nothing to wait for
            return;
        }
        var inputs = Inputs();
        var clock = Stopwatch.StartNew();
        var specs = await Task.Run(() => SampleWindow(inputs));
        double workerMs = clock.Elapsed.TotalMilliseconds;
        if (!IsInstanceValid(this) || inputs.AreasGen != _areasGen)
        {
            Discarded++;
            return;   // a newer terrain is here; its own request is queued behind this one
        }
        Apply(inputs, specs, workerMs);
    }

    /// <summary>The main-thread half: the old props go, the new ones are mounted and binned against the last LOD camera.</summary>
    /// <param name="workerMs">The worker's time; null = the inline boot build (its first shaders and materials are made
    /// here, before the first picture — not counted into the runtime figures).</param>
    private void Apply(WindowInputs inputs, List<List<PropSpec>> specs, double? workerMs)
    {
        using var hitch = Ui.HitchLog.Time("scatter apply");
        var clock = Stopwatch.StartNew();
        DisposeProps(_retiring);
        for (int i = 0; i < _areas.Count; i++)
        {
            var a = _areas[i];
            DisposeProps(a.Props);
            var props = new List<Prop>(specs[i].Count);
            foreach (var spec in specs[i])
            {
                var prop = MakeProp(spec);
                if (_lodCam is { } cam) BinProp(prop, cam);
                else FillAll(prop);
                props.Add(prop);
            }
            a.Props = props;
        }
        Rebuilds++;
        if (workerMs is not double ms) return;
        LastBuildMs = ms;
        MaxBuildMs = Math.Max(MaxBuildMs, ms);
        LastApplyMs = clock.Elapsed.TotalMilliseconds;
        MaxApplyMs = Math.Max(MaxApplyMs, LastApplyMs);
    }

    private void DisposeProps(List<Prop> props)
    {
        foreach (var p in props)
        {
            p.Disposed = true;
            DropImpostor(p);
            p.LowNode.QueueFree();
            p.HighNode?.QueueFree();
        }
        props.Clear();
    }

    private static (double, double, double, double) RingBounds(IReadOnlyList<P2> ring)
    {
        double minX = double.PositiveInfinity, minZ = double.PositiveInfinity;
        double maxX = double.NegativeInfinity, maxZ = double.NegativeInfinity;
        foreach (var p in ring)
        {
            if (p.X < minX) minX = p.X;
            if (p.X > maxX) maxX = p.X;
            if (p.Z < minZ) minZ = p.Z;
            if (p.Z > maxZ) maxZ = p.Z;
        }
        return (minX, minZ, maxX, maxZ);
    }

    private static double? SpreadOf(IReadOnlyDictionary<string, double> ledger, IEnumerable<string> urls)
    {
        double? best = null;
        foreach (var u in urls)
            if (u.Length > 0 && ledger.TryGetValue(u, out var s) && (best is null || s > best)) best = s;
        return best;
    }

    /// <summary>Task 39: one row over the window, with browser verdicts before the whole-row window filter.</summary>
    public static List<ScatterInstance> SampleRow(TerrainAreaInfo area, int index, ScatterEntry entry, IReadOnlyList<P2> ring,
                                                  IReadOnlyList<IReadOnlyList<P2>> occluders,
                                                  IReadOnlyList<IReadOnlyList<P2>> footprints,
                                                  IEnumerable<(int Cx, int Cz)> cells, CellOccupancy occ,
                                                  int variantCount, double clearM, double gameSeconds, bool along = false, IReadOnlyList<P2>? line = null)
    {
        var pts = new List<ScatterInstance>();
        double? epoch = ScatterMath.ReshuffleEpoch(gameSeconds, entry.ReshuffleMin);
        line ??= area.CentreLine;
        var axis = ScatterRows.AreaAxis(line, ring, entry.Sides);
        if (along || entry.Place is "edge" or "center")
        {
            var options = new ScatterRows.Options
            {
                Seed = along ? StrokeMath.AlongSeed(area.Id, index, epoch) : ScatterMath.Seed(area.Id, index, epoch),
                Line = line ?? Array.Empty<P2>(), SpacingM = (along ? entry.SpacingM : entry.MinSpacingM) ?? double.NaN,
                OffsetM = entry.OffsetM, Side = entry.Side, StartM = entry.StartM, JitterM = entry.SpacingJitterM,
                Sides = entry.Sides, Edges = !along && line is not null ? ScatterRows.RibbonSelectedEdges(ring, entry.Sides) : null,
                Footprints = footprints, ClearM = clearM, Occluders = occluders, VariantCount = variantCount, Variant = entry.Variant,
                YawMode = entry.YawMode, YawDeg = entry.YawDeg, AxisAt = axis, Occupied = occ, OccupyR = clearM,
                OccupyTag = along ? StrokeMath.AlongSeed(area.Id, index) : ScatterMath.Seed(area.Id, index),
                PlantAll = along && entry.Blocks,
            };
            var points = along ? StrokeMath.Stations(options) : entry.Place == "edge"
                ? ScatterRows.EdgeInstances(ring, options) : ScatterRows.CenterInstance(ring, options);
            var window = cells.ToHashSet();
            return points.Where(p => window.Contains((ScatterMath.CellAt(p.X), ScatterMath.CellAt(p.Z)))).ToList();
        }
        foreach (var (cx, cz) in cells)
            pts.AddRange(ScatterMath.CellInstances(new ScatterMath.CellOptions
            {
                Ring = ring, Cx = cx, Cz = cz, DensityPer100m2 = entry.DensityPer100m2,
                Seed = ScatterMath.CellSeed(area.Id, index, cx, cz, epoch),
                Footprints = footprints, ClearM = clearM, Occluders = occluders,
                MinSpacingM = entry.MinSpacingM is double s && s > 0 ? s : null,
                VariantCount = variantCount, Variant = entry.Variant,
                YawMode = entry.YawMode, YawDeg = entry.YawDeg,
                AxisAt = axis,
                Occupied = occ.GridOf(cx, cz), OccupyR = clearM, OccupyTag = ScatterMath.Seed(area.Id, index),
            }));
        return pts;
    }

    /// <summary>The tier maps a row may draw (<c>readVariantMaps</c>) with their resolved URLs.</summary>
    public static List<(string LoUrl, string HiUrl)> KindsOf(ScatterEntry entry)
    {
        var maps = entry.ModelVariants is { Count: > 0 } mv ? mv : new List<Dictionary<string, string>> { entry.Variants };
        string model = entry.Model ?? "";
        return maps.Select((v, i) =>
        {
            string fallback = i == 0 ? model : "";
            string lo = TerrainPayload.PickVariant(v, "low");
            string hi = TerrainPayload.PickVariant(v, "full");
            return (lo.Length > 0 ? lo : fallback, hi.Length > 0 ? hi : fallback);
        }).ToList();
    }

    /// <summary>One (row, variant) of the window, sampled and draped, ready to be mounted.</summary>
    public sealed record PropSpec(int Row, int VariantPos, List<ScatterInstance> Points, double H, string Color, double Sway,
                                  string LoUrl, string HiUrl, double TargetH, float[] Src, float[] Pos,
                                  (double X, double Y, double Z) Centre, double Radius)
    {
        /// <summary>Task 39: row list identity; along index zero and scatter index zero are separate rows.</summary>
        public string RowKind { get; init; } = "spread";
    }

    /// <summary>
    /// <c>buildScatter</c> for every area of the window, bottom to top with ONE occupancy grid per cell over the whole
    /// pass — pure: no Godot object, no field of this node (a worker runs it on <paramref name="inputs"/>).
    /// </summary>
    public static List<List<PropSpec>> SampleWindow(WindowInputs inputs)
    {
        var grids = new Dictionary<(int, int), OccupancyGrid>();
        var outList = new List<List<PropSpec>>(inputs.Areas.Count);
        foreach (var a in inputs.Areas) outList.Add(SampleArea(inputs, a, grids));
        return outList;
    }

    private static List<PropSpec> SampleArea(WindowInputs inputs, AreaScatterInput a, Dictionary<(int, int), OccupancyGrid> grids)
    {
        var outList = new List<PropSpec>();
        var payload = inputs.Payload;
        var type = payload.TypeOf(a.Area.Kind);
        double sway = type?.SwayM ?? 0;
        var (rMinX, rMinZ, rMaxX, rMaxZ) = RingBounds(a.Ring);
        var cells = inputs.Cells.Where(c =>
        {
            double x0 = c.Cx * ScatterMath.CellM, z0 = c.Cz * ScatterMath.CellM;
            return rMaxX >= x0 && rMinX <= x0 + ScatterMath.CellM && rMaxZ >= z0 && rMinZ <= z0 + ScatterMath.CellM;
        }).ToList();
        if (cells.Count == 0) return outList;
        var occ = new CellOccupancy(grids);
        string color = payload.KindColor(a.Area.Kind);
        var line = a.Area.CentreLine;
        var rows = new List<(ScatterEntry Entry, int Index, string Kind)>();
        if (line is not null)
            rows.AddRange(a.Area.Along.Select((e, i) => (e, i, "along")).Where(r => !string.IsNullOrEmpty(r.e.Model)));
        rows.AddRange(a.Area.Scatter.Select((e, i) => (e, i, e.Place ?? "spread")).Where(r => r.Item3 is "edge" or "center"));
        rows.AddRange(a.Area.Scatter.Select((e, i) => (e, i, "spread")).Where(r => r.e.Place is not ("edge" or "center")));
        foreach (var (entry, index, kind) in rows)
        {
            // JS truthiness: an empty model string is the built-in tuft too.
            double h = !string.IsNullOrEmpty(entry.Model) ? ScatterLod.TargetH(entry.PropHeightM) : TuftHeightM;
            var kinds = KindsOf(entry);
            var spread = SpreadOf(inputs.Spread, kinds.SelectMany(k => new[] { k.HiUrl, k.LoUrl }));
            double clearM = ScatterMath.ClearM(h, spread is double s ? s * h : null);
            var buckets = kinds.Select(_ => new List<ScatterInstance>()).ToList();
            foreach (var p in SampleRow(a.Area, index, entry, a.Ring, a.Occluders, inputs.Footprints, cells, occ,
                                        kinds.Count, clearM, inputs.GameSeconds, kind == "along", line))
            {
                // Terrain look stage 3: the spread scatter thins out on rock slopes and is gone on cliffs (32°–45°, the
                // ground's rock band). Rows along a line, edges and centres are authored structures and stay.
                if (kind == "spread" && !Ground.GroundDetailMath.KeepsVegetation(inputs.Ground.GroundAt, p.X, p.Z)) continue;
                int v = p.Variant ?? 0;
                (v >= 0 && v < buckets.Count ? buckets[v] : buckets[0]).Add(p);
            }
            double entrySway = ScatterLod.Sway(sway, entry.SwayFactor);
            double sink = ScatterLod.GroundOffset(entry.GroundOffsetM);
            for (int v = 0; v < kinds.Count; v++)
            {
                if (buckets[v].Count == 0) continue;
                outList.Add(Drape(inputs.Ground, index, v, buckets[v], h, color, entrySway, sink, kinds[v].LoUrl,
                                  kinds[v].HiUrl, ScatterLod.TargetH(entry.PropHeightM)) with { RowKind = kind });
            }
        }
        return outList;
    }

    /// <summary>The instance buffers of one (row, variant): Godot's 3×4 rows on the ground plus the sink, and the sphere.</summary>
    private static PropSpec Drape(WorldHeight ground, int row, int variantPos, List<ScatterInstance> points, double h,
                                  string color, double sway, double sink, string loUrl, string hiUrl, double targetH)
    {
        int n = points.Count;
        var src = new float[n * 12];
        var pos = new float[n * 3];
        for (int i = 0; i < n; i++)
        {
            var p = points[i];
            double y = ground.GroundAt(p.X, p.Z) + sink;
            float c = (float)Math.Cos(p.Yaw), s = (float)Math.Sin(p.Yaw);
            int o = i * 12;
            src[o] = c; src[o + 1] = 0; src[o + 2] = s; src[o + 3] = (float)p.X;
            src[o + 4] = 0; src[o + 5] = 1; src[o + 6] = 0; src[o + 7] = (float)y;
            src[o + 8] = -s; src[o + 9] = 0; src[o + 10] = c; src[o + 11] = (float)p.Z;
            pos[i * 3] = (float)p.X;
            pos[i * 3 + 1] = (float)y;
            pos[i * 3 + 2] = (float)p.Z;
        }
        var (centre, radius) = InstanceSphere(pos, h + SwayMaxM);
        return new PropSpec(row, variantPos, points, h, color, sway, loUrl, hiUrl, targetH, src, pos, centre, radius);
    }

    /// <summary>Main thread: the cone stand-in, its buffer and node for one sampled (row, variant).</summary>
    private Prop MakeProp(PropSpec spec)
    {
        var (row, variantPos, points, h, color, sway) = (spec.Row, spec.VariantPos, spec.Points, spec.H, spec.Color, spec.Sway);
        var (src, pos, centre, radius) = (spec.Src, spec.Pos, spec.Centre, spec.Radius);
        var (loUrl, hiUrl, targetH) = (spec.LoUrl, spec.HiUrl, spec.TargetH);
        int n = points.Count;
        var box = SphereBox(centre, radius);
        if (!_cones.TryGetValue(h, out var cone)) _cones[h] = cone = PropMesh.Cone(TuftRadiusM, h);
        string tuftKey = $"tuft|{color}|{sway:0.00}|{h}";
        if (!_materials.TryGetValue(tuftKey, out var tuftMat)) _materials[tuftKey] = tuftMat = ScatterShaders.Tuft(color, sway, h);
        var low = NewMultiMesh(cone, n, box);
        var lowNode = new MultiMeshInstance3D
        {
            Name = $"ScatterLow_{row}_{variantPos}",
            Multimesh = low,
            MaterialOverride = tuftMat,
            CastShadow = GeometryInstance3D.ShadowCastingSetting.Off,
            // The hemisphere pair is the shader's term here (ScatterShaders): the pair lights skip this layer.
            Layers = World.HemiUniforms.Layer,
            Visible = false,
        };
        AddChild(lowNode);
        // Vegetation shadows: the shadows-only twin on the same buffer (VegetationShadows).
        VegetationShadows.Attach(lowNode);
        return new Prop
        {
            Row = row, RowKind = spec.RowKind, VariantPos = variantPos, Points = points,
            LowNode = lowNode, Low = low, BaseCount = n, Src = src, Pos = pos,
            Tiers = Enumerable.Repeat((byte)1, n).ToArray(),
            Slots = Enumerable.Repeat((byte)2, n).ToArray(),
            LowBuf = new float[n * 12],
            SphereCenter = centre, SphereRadius = radius, Box = box,
            LoUrl = loUrl, HiUrl = hiUrl, HasHigh = hiUrl.Length > 0 && hiUrl != loUrl,
            TargetH = targetH, Sway = sway,
        };
    }

    private static MultiMesh NewMultiMesh(Mesh mesh, int count, Aabb box, bool colors = false)
    {
        var mm = new MultiMesh
        {
            TransformFormat = MultiMesh.TransformFormatEnum.Transform3D,
            UseColors = colors,
            Mesh = mesh,
        };
        mm.InstanceCount = count;
        mm.VisibleInstanceCount = 0;
        // Like the browser's fixed instance sphere: the AABB is set, never recomputed per upload.
        mm.CustomAabb = box;
        return mm;
    }

    public static Aabb SphereBox((double X, double Y, double Z) c, double r)
        => new(new Vector3((float)(c.X - r), (float)(c.Y - r), (float)(c.Z - r)), Vector3.One * (float)(2 * r));

    public static ((double X, double Y, double Z) Centre, double Radius) InstanceSphere(float[] pos, double pad)
    {
        double minX = double.PositiveInfinity, minY = double.PositiveInfinity, minZ = double.PositiveInfinity;
        double maxX = double.NegativeInfinity, maxY = double.NegativeInfinity, maxZ = double.NegativeInfinity;
        for (int i = 0; i < pos.Length; i += 3)
        {
            if (pos[i] < minX) minX = pos[i];
            if (pos[i] > maxX) maxX = pos[i];
            if (pos[i + 1] < minY) minY = pos[i + 1];
            if (pos[i + 1] > maxY) maxY = pos[i + 1];
            if (pos[i + 2] < minZ) minZ = pos[i + 2];
            if (pos[i + 2] > maxZ) maxZ = pos[i + 2];
        }
        var centre = ((minX + maxX) / 2, (minY + maxY) / 2, (minZ + maxZ) / 2);
        double dx = maxX - minX, dy = maxY - minY, dz = maxZ - minZ;
        return (centre, Math.Sqrt(dx * dx + dy * dy + dz * dz) / 2 + pad);
    }

    private static void Upload(MultiMesh mm, float[] buf) => RenderingServer.MultimeshSetBuffer(mm.GetRid(), buf);

    private void FillAll(Prop p)
    {
        p.Hidden = false;
        Array.Fill(p.Tiers, (byte)1);
        Array.Fill(p.Slots, (byte)1);
        Array.Copy(p.Src, p.LowBuf, p.Src.Length);
        p.LowN = p.BaseCount;
        p.Low.VisibleInstanceCount = p.BaseCount;
        p.LowNode.Visible = p.BaseCount > 0;
        Upload(p.Low, p.LowBuf);
        MountUrl(p, p.LoUrl, false);
    }

    /// <summary>
    /// <c>setScatterLod(cfg)</c> of the browser scene's ground.ts: the player's detail distances. A new cull
    /// distance is a new cell window (re-sampled when it changed); every placed instance is re-binned against the
    /// camera of the last LOD pass at once, not on the next beat.
    /// </summary>
    public void SetLod(ScatterLodCfg cfg)
    {
        _cfg = cfg;
        if (MoveWindow(_anchorX, _anchorZ) && _areas.Count > 0) RebuildScatter();
        if (_lodCam is not { } cam) return;
        foreach (var a in _areas)
            foreach (var p in a.Props) BinProp(p, cam);
    }

    /// <summary>One LOD pass (<c>tickScatterLod</c>): the camera, its forward direction and lens.</summary>
    public void Tick(double camX, double camY, double camZ, double fwdX, double fwdZ, double vFovDeg, double aspect)
    {
        using var hitch = AnimaNative.Ui.HitchLog.Time("ScatterField.tick");
        _lodCam = (camX, camY, camZ);
        _cone = ScatterLod.ViewCone(fwdX, fwdZ, ScatterLod.HorizontalFovRad(vFovDeg, aspect));
        foreach (var a in _areas)
            foreach (var p in a.Props) BinProp(p, _lodCam.Value);
    }

    /// <summary>Task 38 (E4-T3): <c>binImpostors</c> precedes even the entry-wide mesh sphere early return.</summary>
    private void BinProp(Prop p, (double X, double Y, double Z) cam)
    {
        BinImpostors(p, cam);
        var cfg = _cfg;
        double cdx = cam.X - p.SphereCenter.X, cdy = cam.Y - p.SphereCenter.Y, cdz = cam.Z - p.SphereCenter.Z;
        if (Math.Sqrt(cdx * cdx + cdy * cdy + cdz * cdz) - p.SphereRadius > cfg.CullM)
        {
            if (p.Hidden) return;
            p.Hidden = true;
            Array.Fill(p.Tiers, (byte)2);
            Array.Fill(p.Slots, (byte)2);
            p.LowN = 0;
            p.Low.VisibleInstanceCount = 0;
            p.LowNode.Visible = false;
            if (p.High is not null) { p.HighN = 0; p.High.VisibleInstanceCount = 0; p.HighNode!.Visible = false; }
            return;
        }
        p.Hidden = false;
        bool hasFarHalf = p.LoUrl.Length > 0;
        double cull2 = cfg.CullM * cfg.CullM;
        var hiBuf = p.High is not null ? p.HighBuf : null;
        int loN = 0, hiN = 0;
        bool loDirty = false, hiDirty = false;
        double minD = double.PositiveInfinity;
        for (int i = 0; i < p.BaseCount; i++)
        {
            double dx = p.Pos[i * 3] - cam.X, dy = p.Pos[i * 3 + 1] - cam.Y, dz = p.Pos[i * 3 + 2] - cam.Z;
            double d2 = dx * dx + dy * dy + dz * dz;
            byte tier = 2, slot = 2;
            if (d2 <= cull2)
            {
                double d = Math.Sqrt(d2);
                if (d < minD) minD = d;
                byte prev = p.Tiers[i];
                tier = ScatterLod.InstanceTier(d, hasFarHalf && prev == 2 ? (byte)1 : prev, cfg);
                if (tier != 2 && ScatterLod.InstanceVisible(i, d, cfg)
                    && ScatterLod.InViewCone(dx, dz, _cone.FwdX, _cone.FwdZ, _cone.CosHalf))
                    slot = tier == 0 && hiBuf is not null ? (byte)0 : (byte)1;
            }
            p.Tiers[i] = tier;
            byte was = p.Slots[i];
            if (was != slot)
            {
                p.Slots[i] = slot;
                if (slot == 0 || was == 0) hiDirty = true;
                if (slot == 1 || was == 1) loDirty = true;
            }
            if (slot == 0 && hiBuf is not null) { Array.Copy(p.Src, i * 12, hiBuf, hiN * 12, 12); hiN++; }
            else if (slot == 1) { Array.Copy(p.Src, i * 12, p.LowBuf, loN * 12, 12); loN++; }
        }
        p.LowN = loN;
        p.Low.VisibleInstanceCount = loN;
        p.LowNode.Visible = loN > 0;
        if (loDirty) Upload(p.Low, p.LowBuf);
        if (p.High is not null)
        {
            p.HighN = hiN;
            p.High.VisibleInstanceCount = hiN;
            p.HighNode!.Visible = hiN > 0;
            if (hiDirty) Upload(p.High, p.HighBuf!);
        }
        if (minD <= cfg.CullM) MountUrl(p, p.LoUrl, false);
        if (p.HasHigh && minD <= cfg.FarM) MountUrl(p, p.HiUrl, true);
    }

    private void MountUrl(Prop p, string url, bool high)
    {
        if (url.Length == 0) return;
        if ((high ? p.WantHigh : p.WantLow) == url) return;
        if (high) p.WantHigh = url; else p.WantLow = url;
        _ = LoadAndMount(p, url, high);
    }

    private Task<GroundedPropMesh?> LoadData(string url, double targetH)
    {
        if (_loads.TryGetValue((url, targetH), out var t)) return t;
        t = LoadDataInner(url, targetH);
        _loads[(url, targetH)] = t;
        return t;
    }

    private async Task<GroundedPropMesh?> LoadDataInner(string url, double targetH)
    {
        if (!_parses.TryGetValue(url, out var parse)) _parses[url] = parse = ParseInner(url);
        return await parse is { } data ? await PropMesh.GroundAsync(data, targetH) : null;
    }

    private async Task<PropMeshData?> ParseInner(string url)
    {
        try { return await PropMesh.ParseAsync(_source, url); }
        catch (Exception e)
        {
            LoadFailures++;
            _log($"scatter prop {url} failed: {e.Message}");
            return null;
        }
    }

    private async Task LoadAndMount(Prop p, string url, bool high)
    {
        _pending++;
        try
        {
            var data = await LoadData(url, p.TargetH);
            if (data is null)
            {
                // A load that never mounted must not pin the wish (`abandon`).
                if (high ? p.WantHigh == url : p.WantLow == url) { if (high) p.WantHigh = ""; else p.WantLow = ""; }
                return;
            }
            if (p.Disposed || (high ? p.WantHigh : p.WantLow) != url) return;
            NoteSpread(url, data.Bounds);
            string baseKey = $"{url}|{p.Sway:0.00}|{p.TargetH}";
            if (data.Materials.Length <= 1)
            {
                if (!_materials.TryGetValue(baseKey, out var mat))
                    _materials[baseKey] = mat = ScatterShaders.FromGltf(
                        data.Materials.Length > 0 ? data.Materials[0] : null, p.Sway, p.TargetH);
                Place(p, url, high, data.Mesh, mat, data.Triangles);
            }
            else
            {
                if (!_multiSurfaceMeshes.TryGetValue(baseKey, out var boundMesh))
                {
                    boundMesh = (ArrayMesh)data.Mesh.Duplicate(false);
                    for (int s = 0; s < data.Materials.Length; s++)
                    {
                        string sKey = $"{baseKey}|s{s}";
                        if (!_materials.TryGetValue(sKey, out var sMat))
                            _materials[sKey] = sMat = ScatterShaders.FromGltf(data.Materials[s], p.Sway, p.TargetH);
                        boundMesh.SurfaceSetMaterial(s, sMat);
                    }
                    _multiSurfaceMeshes[baseKey] = boundMesh;
                }
                Place(p, url, high, boundMesh, null, data.Triangles);
            }
        }
        finally { _pending--; }
    }

    private void Place(Prop p, string url, bool high, Mesh mesh, Material? mat, int tris)
    {
        if (high)
        {
            if (p.High is null)
            {
                p.High = NewMultiMesh(mesh, p.BaseCount, p.Box);
                p.HighBuf = new float[p.BaseCount * 12];
                p.HighNode = new MultiMeshInstance3D
                {
                    Name = $"ScatterHigh_{p.Row}_{p.VariantPos}",
                    Multimesh = p.High,
                    MaterialOverride = mat,
                    CastShadow = GeometryInstance3D.ShadowCastingSetting.Off,
                    // The hemisphere pair is the shader's term here (ScatterShaders): the pair lights skip this layer.
                    Layers = World.HemiUniforms.Layer,
                    Visible = false,
                };
                AddChild(p.HighNode);
                VegetationShadows.Attach(p.HighNode);
            }
            else
            {
                p.High.Mesh = mesh;
                p.HighNode!.MaterialOverride = mat;
                VegetationShadows.Sync(p.HighNode);
            }
            p.ShownHigh = url;
            p.HighTris = tris;
        }
        else
        {
            p.Low.Mesh = mesh;
            p.LowNode.MaterialOverride = mat;
            VegetationShadows.Sync(p.LowNode);
            p.ShownLow = url;
            p.LowTris = tris;
        }
        if (_lodCam is { } cam) BinProp(p, cam);
    }

    /// <summary><c>noteSpread</c>: file the measured width/height; a changed value re-samples once, 250 ms later.</summary>
    private void NoteSpread(string url, Aabb b)
    {
        double height = b.Size.Y;
        if (!(height > 1e-6)) return;
        double width = Math.Max(b.Size.X, b.Size.Z);
        if (!double.IsFinite(width) || width <= 0) return;
        double spread = width / height;
        if (PropSpread.TryGetValue(url, out var prev) && Math.Abs(prev - spread) < 1e-6) return;
        PropSpread[url] = spread;
        if (_areas.Count == 0 || _spreadArmed || !IsInsideTree()) return;
        _spreadArmed = true;
        GetTree().CreateTimer(SpreadResampleS).Timeout += () =>
        {
            // The tree's timer outlives this node (back to the title reloads the scene).
            if (!IsInstanceValid(this) || !IsInsideTree()) return;
            _spreadArmed = false;
            if (_areas.Count > 0) RebuildScatter();
        };
    }

    /// <summary>The measured spread of a URL, if any (for the check).</summary>
    public static double? MeasuredSpread(string url) => PropSpread.TryGetValue(url, out var s) ? s : null;

    /// <summary>The clearance ledger's URLs, sorted (the digest's context: the window depends on what was measured).</summary>
    public static IReadOnlyList<string> MeasuredUrls() => PropSpread.Keys.OrderBy(k => k, StringComparer.Ordinal).ToList();

    public LayerCounts Counts()
    {
        int meshes = 0, inst = 0, baseN = 0;
        long tris = 0;
        foreach (var p in Props)
        {
            baseN += p.BaseCount;
            if (p.LowN > 0) { meshes++; inst += p.LowN; tris += (long)p.LowN * p.LowTris; }
            if (p.HighN > 0) { meshes++; inst += p.HighN; tris += (long)p.HighN * p.HighTris; }
            if (p.ImpostorN > 0) { meshes++; inst += p.ImpostorN; tris += (long)p.ImpostorN * 2; }
        }
        return new LayerCounts(meshes, inst, tris, baseN);
    }
}
