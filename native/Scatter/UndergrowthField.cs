using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Terrain;
using AnimaNative.Ground;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Scatter;

/// <summary>One painted shape as the undergrowth reads it (<c>UndergrowthArea</c>).</summary>
public sealed record UndergrowthArea(string Id, string Kind, List<P2> Ring, (double MinX, double MinZ, double MaxX, double MaxZ) Bounds,
                                     double Value, string Color, double SwayM)
{
    /// <summary>Task 39 D6: the layer table index of this kind (unknown kinds use zero, as the browser).</summary>
    public int Layer { get; init; }
    /// <summary>Terrain look stage 4a: the kind's style (<see cref="UndergrowthStyles.Styles"/>).</summary>
    public string Style { get; init; } = UndergrowthStyles.DefaultStyle;
    /// <summary>The mean LINEAR colour of the ground this kind wears (its surface slice, else its kind colour): the base
    /// every instance's body colour starts from, so the layer blends with the ground under it.</summary>
    public UgRgb? Ground { get; init; }
}

/// <summary>
/// The layer nobody authored (§ A9) — port of the browser scene's <c>undergrowth.ts</c>: a window of
/// 64 m cells within <c>UNDERGROWTH_CELL_RADIUS_M</c> of the anchor, each (area, cell) sampled by the shared
/// <c>scatterInstances</c> from its own seed <c>terrain:undergrowth:&lt;area&gt;:&lt;cx&gt;,&lt;cz&gt;</c> at
/// <c>UNDERGROWTH_DENSITY_PER_M2 × meta.undergrowth</c> (the PARENT points — the shared sampler, unchanged).
///
/// Terrain look stage 4a (styles): every parent becomes one element of the kind's style mix
/// (<see cref="UndergrowthStyles.Choose"/> on a hash of its position), and near the camera each parent brings
/// <c>Children</c> clump children of the style's fill mix within <see cref="UndergrowthStyles.ChildRadiusM"/>, re-gated
/// exactly like the parents (area ring, later areas, footprints, top-layer mask, slope rule). One MultiMesh per
/// (cell, area, element, parent/child) — a PART — with a 20-float instance (transform, body colour, accent + fade dice),
/// the element's procedural mesh and texture (<see cref="UndergrowthArt"/>), wind as a share of the kind's sway, and a
/// smooth distance fade in the shader; the CPU drops instances only beyond the element's cull + margin. No shadows cast.
///
/// Task 39 D6: points must also pass the baked top-layer gate. The mask bytes are copied into
/// each worker input, so a streamed replacement cannot change a build already running.
///
/// THREADING (Task 26): the cells a moved anchor, a re-drape or new areas ask for are sampled on a worker (one
/// <see cref="Coalescer"/> build at a time, from frozen areas, footprints and a <see cref="WorldHeight.Snapshot"/>);
/// only the MultiMesh nodes are made on the main thread. A cell whose ground or areas changed keeps drawing its old
/// layers until the new ones stand. The boot's first window (<see cref="SetAnchor"/> with <c>inline: true</c>) runs
/// the same <see cref="SampleCells"/> inline.
/// </summary>
public partial class UndergrowthField : Node3D
{
    private readonly WorldHeight _height;
    private readonly Coalescer _build;
    private LayerMaskWindow? _mask;
    private Dictionary<string, int> _layerOf = new(StringComparer.OrdinalIgnoreCase);
    private Task _lastRequest = Task.CompletedTask;
    /// <summary>Counts every new set of areas: a build sampled for an older set is thrown away.</summary>
    private int _areasGen;
    /// <summary>Cells whose layers are outdated (new ground or areas) → the serial of that marking; they draw until rebuilt.</summary>
    private readonly Dictionary<(int, int), int> _staleAt = new();
    private int _serial;
    private List<UndergrowthArea> _areas = new();
    private List<(IReadOnlyList<P2> Fp, (double, double, double, double) Bounds)> _footprints = new();
    private readonly Dictionary<(int, int), List<CellLayer>> _cells = new();
    /// <summary>The cells standing WITH their clump children (built while within <see cref="UndergrowthStyles.ChildWindowM"/>
    /// of the anchor); a cell that enters or leaves that ring is grown again.</summary>
    private readonly HashSet<(int, int)> _nearCells = new();
    private bool _hasAnchor;
    private double _anchorX, _anchorZ;
    private (double X, double Y, double Z)? _lodCam;
    private static readonly Dictionary<UgElement, (ArrayMesh Mesh, int Tris)> Meshes = new();
    private static readonly Dictionary<UgArt, ImageTexture?> Textures = new();
    private readonly Dictionary<string, ShaderMaterial> _materials = new();
    private IReadOnlyList<UgRgb?> _groundOf = Array.Empty<UgRgb?>();

    /// <summary>One (cell, area) of the window: the parent points the sampler placed, and the parts drawn from them.</summary>
    public sealed class CellLayer
    {
        public required string AreaId;
        public required (int Cx, int Cz) Cell;
        public required List<ScatterInstance> Points;
        public required List<Part> Parts;
        public int BaseCount => Parts.Sum(p => p.BaseCount);
        public int N => Parts.Sum(p => p.N);
    }

    /// <summary>One element of one layer, parents or children: its own MultiMesh, buffers, sphere and cull.</summary>
    public sealed class Part
    {
        public required UgElement Element;
        public required bool Child;
        public required MultiMeshInstance3D Node;
        public required MultiMesh Mm;
        public required int BaseCount;
        public required float[] Src;   // Floats per instance: 12 transform + 4 colour + 4 custom
        public required float[] Pos;
        public required byte[] Slots;
        public required float[] Buf;
        public required (double X, double Y, double Z) SphereCenter;
        public required double SphereRadius;
        public required double CullM;
        public required int TrisPer;
        public bool Hidden;
        public int N;
    }

    /// <summary>Floats per instance in a part's buffer: Godot's 3×4 rows, the body colour, the accent + fade dice.</summary>
    public const int Floats = 20;

    /// <summary>Cells built (mounted), worker builds thrown away for newer areas, last / largest worker and mount ms.</summary>
    public int CellsBuilt { get; private set; }
    public int Discarded { get; private set; }
    public double LastBuildMs { get; private set; }
    public double MaxBuildMs { get; private set; }
    public double LastApplyMs { get; private set; }
    public double MaxApplyMs { get; private set; }
    /// <summary>A cell build is on the worker (or waiting for its follow-up).</summary>
    public bool Building => _build.Busy;

    public UndergrowthField(WorldHeight height)
    {
        Name = "Undergrowth";
        _height = height;
        _build = new Coalescer(BuildOnceAsync);
    }

    /// <summary>Completes when every cell build asked for so far has stood (or failed — the failure is logged).</summary>
    public Task WhenBuiltAsync() => _lastRequest;

    public IEnumerable<CellLayer> Layers => _cells.Values.SelectMany(l => l);
    public IReadOnlyCollection<(int, int)> CellKeys => _cells.Keys;

    /// <summary>The painted shapes in LIST order (the stacking order the occluders rely on).</summary>
    public static List<UndergrowthArea> AreasOf(TerrainPayload t)
    {
        var list = new List<UndergrowthArea>();
        foreach (var a in t.Areas)
        {
            if (a.Overlay) continue;
            var ring = ScatterMath.AreaRing(a.Polygon);
            if (ring is null) continue;
            double minX = double.PositiveInfinity, minZ = double.PositiveInfinity, maxX = double.NegativeInfinity, maxZ = double.NegativeInfinity;
            foreach (var p in ring) { minX = Math.Min(minX, p.X); maxX = Math.Max(maxX, p.X); minZ = Math.Min(minZ, p.Z); maxZ = Math.Max(maxZ, p.Z); }
            var type = t.TypeOf(a.Kind);
            list.Add(new UndergrowthArea(a.Id, a.Kind, ring, (minX, minZ, maxX, maxZ), type?.Undergrowth ?? 0,
                                         t.KindColor(a.Kind), type?.SwayM ?? 0)
                     { Style = type?.UndergrowthStyle ?? UndergrowthStyles.DefaultStyle });
        }
        return list;
    }

    private static (double, double, double, double) FootprintBox(IReadOnlyList<P2> fp)
    {
        var empty = (double.PositiveInfinity, double.PositiveInfinity, double.NegativeInfinity, double.NegativeInfinity);
        if (fp.Count < 3) return empty;
        double minX = double.PositiveInfinity, minZ = double.PositiveInfinity, maxX = double.NegativeInfinity, maxZ = double.NegativeInfinity;
        foreach (var p in fp)
        {
            if (!double.IsFinite(p.X) || !double.IsFinite(p.Z)) return empty;
            if (p.X < minX) minX = p.X;
            if (p.X > maxX) maxX = p.X;
            if (p.Z < minZ) minZ = p.Z;
            if (p.Z > maxZ) maxZ = p.Z;
        }
        return (minX, minZ, maxX, maxZ);
    }

    /// <summary>New painted shapes: every standing cell is outdated (drawn until its new layers stand).</summary>
    public void SetAreas(List<UndergrowthArea> areas, IEnumerable<IReadOnlyList<P2>> footprints)
    {
        _areas = areas.Select(a =>
        {
            int layer = _layerOf.GetValueOrDefault(a.Kind);
            return a with { Layer = layer, Ground = layer < _groundOf.Count ? _groundOf[layer] : null };
        }).ToList();
        _footprints = footprints.Select(f => (f, FootprintBox(f))).ToList();
        _areasGen++;
        foreach (var key in _cells.Keys) _staleAt[key] = ++_serial;
        _materials.Clear();
        if (_hasAnchor) RefreshCells(false);
    }

    /// <summary>Task 39 D6: a new mask or table invalidates every standing cell and any older worker.
    /// A mask-less world reads layer zero, exactly as topLayerAt(null) does in the browser.</summary>
    /// <param name="groundOf">Terrain look stage 4a: the mean linear ground colour per layer index (null = the kind colour).</param>
    public void SetLayerMask(LayerMaskWindow? mask, IEnumerable<TerrainLayer> layers, IReadOnlyList<UgRgb?>? groundOf = null)
    {
        _mask = mask;
        _groundOf = groundOf ?? Array.Empty<UgRgb?>();
        _layerOf = new(StringComparer.OrdinalIgnoreCase);
        foreach (var l in layers) _layerOf[l.Kind] = l.Index;
        SetAreas(_areas, _footprints.Select(f => f.Fp).ToList());
    }

    /// <summary>
    /// The ground changed under the cells (<c>rebuildAreas</c> → <c>undergrowth.setAreas</c>): every cell is grown again
    /// on the ground that stands now.
    /// </summary>
    /// <param name="tiles">The changed tile squares (null = every cell); only the cells touching one are grown again.</param>
    public void Redrape(IReadOnlyCollection<(int Tx, int Tz)>? tiles = null, double tileM = 0)
    {
        foreach (var key in _cells.Keys)
            if (tiles is null || ScatterField.TileTouchesCell(tiles, tileM, key.Item1, key.Item2, ScatterLod.UgCellM))
                _staleAt[key] = ++_serial;
        if (_hasAnchor) RefreshCells(false);
    }

    /// <summary>
    /// The window follows the anchor: cells that left it go at once, the new ones are sampled on the worker
    /// (<paramref name="inline"/> = right here, the boot's first window).
    /// </summary>
    public void SetAnchor(double x, double z, bool inline = false)
    {
        if (!double.IsFinite(x) || !double.IsFinite(z)) return;
        _anchorX = x;
        _anchorZ = z;
        _hasAnchor = true;
        RefreshCells(inline);
    }

    /// <summary>Drops the cells outside the window; returns the wanted cells that are missing or outdated, in window order.</summary>
    private List<(int Cx, int Cz)> Needed()
    {
        var want = UndergrowthMath.WantedCells(_anchorX, _anchorZ);
        var keep = want.ToHashSet();
        foreach (var key in _cells.Keys.ToList())
            if (!keep.Contains(key)) DropCell(key);
        var near = NearCells();
        return want.Where(k => !_cells.ContainsKey(k) || _staleAt.ContainsKey(k) || _nearCells.Contains(k) != near.Contains(k)).ToList();
    }

    /// <summary>The cells that grow clump children now: those within <see cref="UndergrowthStyles.ChildWindowM"/> of the anchor
    /// (the children are drawn only within <see cref="UndergrowthStyles.ChildCullM"/> + margin of the camera anyway).</summary>
    private HashSet<(int, int)> NearCells()
        => UndergrowthMath.WantedCells(_anchorX, _anchorZ, UndergrowthStyles.ChildWindowM).ToHashSet();

    private void RefreshCells(bool inline)
    {
        var need = Needed();
        if (need.Count == 0) return;
        if (inline)
        {
            var inputs = Inputs(need);
            Apply(inputs, SampleCells(inputs), null);
            return;
        }
        _lastRequest = Logged(_build.RequestAsync());
    }

    private static async Task Logged(Task build)
    {
        try { await build; }
        catch (Exception e) { GD.PushWarning($"[native] undergrowth: cell build failed, the cells standing stay: {e.Message}"); }
    }

    /// <summary>What one cell build reads, frozen on the main thread.</summary>
    public sealed record CellInputs(int AreasGen, int Serial, IReadOnlyList<(int Cx, int Cz)> Keys, IReadOnlyList<UndergrowthArea> Areas,
                                    IReadOnlyList<(IReadOnlyList<P2> Fp, (double, double, double, double) Bounds)> Footprints,
                                    WorldHeight Ground, LayerMaskWindow? Mask = null, IReadOnlySet<(int, int)>? Near = null)
    {
        /// <summary>Whether a cell grows its clump children (no set = every cell does).</summary>
        public bool IsNear((int, int) key) => Near?.Contains(key) ?? true;
    }

    /// <summary>One (area, cell) layer, sampled and draped, ready to be mounted: its parents and its parts.</summary>
    public sealed record LayerSpec(int AreaIndex, List<ScatterInstance> Points, List<PartSpec> Parts);

    /// <summary>One part's buffers (<see cref="Floats"/> per instance), positions and bounding sphere.</summary>
    public sealed record PartSpec(UgElement Element, bool Child, float[] Src, float[] Pos, (double X, double Y, double Z) Centre, double Radius)
    {
        public int Count => Pos.Length / 3;
    }

    private CellInputs Inputs(List<(int Cx, int Cz)> keys)
        => new(_areasGen, _serial, keys, _areas, _footprints, _height.Snapshot(), _mask?.Snapshot(), NearCells());

    /// <summary>One build: the cells needed NOW, sampled on a worker, mounted here unless newer areas came.</summary>
    private async Task BuildOnceAsync()
    {
        var need = Needed();
        if (need.Count == 0) return;
        var inputs = Inputs(need);
        var clock = Stopwatch.StartNew();
        var specs = await Task.Run(() => SampleCells(inputs));
        double workerMs = clock.Elapsed.TotalMilliseconds;
        if (!IsInstanceValid(this) || inputs.AreasGen != _areasGen)
        {
            Discarded++;
            return;   // newer areas are here; their own request is queued behind this one
        }
        Apply(inputs, specs, workerMs);
    }

    /// <summary>
    /// The main-thread half: a built cell replaces what stands there — unless it left the window meanwhile, or it was
    /// marked outdated AFTER the inputs were frozen (that marking queued its own build).
    /// </summary>
    /// <param name="workerMs">The worker's time; null = the inline boot build (not counted into the runtime figures).</param>
    private void Apply(CellInputs inputs, List<List<LayerSpec>> specs, double? workerMs)
    {
        using var hitch = Ui.HitchLog.Time("undergrowth apply");
        var clock = Stopwatch.StartNew();
        var want = UndergrowthMath.WantedCells(_anchorX, _anchorZ).ToHashSet();
        for (int i = 0; i < inputs.Keys.Count; i++)
        {
            var key = inputs.Keys[i];
            if (!want.Contains(key)) continue;
            bool stale = _staleAt.TryGetValue(key, out int at);
            bool near = inputs.IsNear(key);
            if (_cells.ContainsKey(key) && !stale && _nearCells.Contains(key) == near) continue;
            if (stale && at > inputs.Serial) continue;
            DropCell(key);
            _cells[key] = specs[i].Select(spec => MakeLayer(_areas[spec.AreaIndex], key, spec)).ToList();
            if (near) _nearCells.Add(key);
            CellsBuilt++;
        }
        if (workerMs is not double ms) return;
        LastBuildMs = ms;
        MaxBuildMs = Math.Max(MaxBuildMs, ms);
        LastApplyMs = clock.Elapsed.TotalMilliseconds;
        MaxApplyMs = Math.Max(MaxApplyMs, LastApplyMs);
    }

    private void DropCell((int, int) key)
    {
        _staleAt.Remove(key);
        _nearCells.Remove(key);
        if (!_cells.TryGetValue(key, out var layers)) return;
        foreach (var l in layers)
            foreach (var p in l.Parts) p.Node.QueueFree();
        _cells.Remove(key);
    }

    /// <summary>The instances one (area, cell) grows — sampler + ring filter, no Godot objects.</summary>
    public static List<ScatterInstance> SampleCell(IReadOnlyList<UndergrowthArea> areas, int index, int cx, int cz,
                                                   IReadOnlyList<IReadOnlyList<P2>> nearFootprints, LayerMaskWindow? mask = null)
    {
        var area = areas[index];
        double cell = ScatterLod.UgCellM;
        double x0 = cx * cell, z0 = cz * cell, x1 = x0 + cell, z1 = z0 + cell;
        bool Meets((double MinX, double MinZ, double MaxX, double MaxZ) b) => b.MaxX >= x0 && b.MinX <= x1 && b.MaxZ >= z0 && b.MinZ <= z1;
        var occluders = new List<IReadOnlyList<P2>>();
        for (int j = index + 1; j < areas.Count; j++)
            if (Meets(areas[j].Bounds)) occluders.Add(areas[j].Ring);
        var points = ScatterMath.Instances(new ScatterMath.SampleOptions
        {
            Ring = new[] { new P2(x0, z0), new P2(x1, z0), new P2(x1, z1), new P2(x0, z1) },
            AreaM2 = cell * cell,
            DensityPer100m2 = ScatterLod.UgDensityPer100m2(area.Value),
            Seed = UndergrowthMath.CellSeed(area.Id, cx, cz),
            Footprints = nearFootprints,
            Occluders = occluders,
            MaxPoints = ScatterLod.UgMaxPerCell,
            TriesPerPoint = 1,
        });
        return points.FindAll(p => ScatterMath.PointInRing(p.X, p.Z, area.Ring)
            && LayerCut.TopLayerAt(mask, p.X, p.Z) == area.Layer);
    }

    /// <summary>Every (area, cell) layer of the cells in <paramref name="inputs"/> — pure (a worker runs it).</summary>
    public static List<List<LayerSpec>> SampleCells(CellInputs inputs)
    {
        var outList = new List<List<LayerSpec>>(inputs.Keys.Count);
        foreach (var key in inputs.Keys) outList.Add(SampleCellLayers(inputs, key));
        return outList;
    }

    private static List<LayerSpec> SampleCellLayers(CellInputs inputs, (int Cx, int Cz) key)
    {
        var (cx, cz) = key;
        double cell = ScatterLod.UgCellM;
        double x0 = cx * cell, z0 = cz * cell, x1 = x0 + cell, z1 = z0 + cell;
        bool Meets((double MinX, double MinZ, double MaxX, double MaxZ) b) => b.MaxX >= x0 && b.MinX <= x1 && b.MaxZ >= z0 && b.MinZ <= z1;
        var near = inputs.Footprints.Where(f => Meets(f.Bounds)).Select(f => f.Fp).ToList();
        var areas = inputs.Areas;
        var outList = new List<LayerSpec>();
        for (int index = 0; index < areas.Count; index++)
        {
            var area = areas[index];
            if (ScatterLod.UgCellCount(area.Value) < 1) continue;
            if (!Meets(area.Bounds)) continue;
            var sampled = SampleCell(areas, index, cx, cz, near, inputs.Mask);
            var style = UndergrowthStyles.Styles[UndergrowthStyles.StyleOf(area.Style)];
            var occluders = new List<IReadOnlyList<P2>>();
            for (int j = index + 1; j < areas.Count; j++)
                if (Meets(areas[j].Bounds)) occluders.Add(areas[j].Ring);
            var grown = new List<Grown>();
            var kept = new List<ScatterInstance>();
            foreach (var p in sampled)
            {
                var el = UndergrowthStyles.Choose(style.Mix, UndergrowthStyles.ElementHash(p.X, p.Z));
                // Terrain look stage 3: no growth on rock — vegetation thins out between 32° and 45° and is gone beyond;
                // stones and pebbles (Steep) stay where the slope is.
                if (!UndergrowthStyles.Elements[el].Steep && !Ground.GroundDetailMath.KeepsVegetation(inputs.Ground.GroundAt, p.X, p.Z)) continue;
                kept.Add(p);
                grown.Add(new Grown(el, false, p.X, p.Z, UndergrowthStyles.YawFraction(p.Yaw), p.Yaw, UndergrowthMath.Shade(p.X, p.Z)));
                int children = inputs.IsNear(key) ? style.Children : 0;
                for (int k = 0; k < children; k++)
                {
                    var (dx, dz) = UndergrowthStyles.ChildOffset(p.X, p.Z, k);
                    double x = p.X + dx, z = p.Z + dz;
                    if (!ScatterMath.PointInRing(x, z, area.Ring)) continue;
                    if (occluders.Any(o => ScatterMath.PointInRing(x, z, o))) continue;
                    if (near.Any(fp => fp.Count >= 3 && ScatterMath.PointInRing(x, z, fp))) continue;
                    if (LayerCut.TopLayerAt(inputs.Mask, x, z) != area.Layer) continue;
                    var ce = UndergrowthStyles.Choose(style.Fill, UndergrowthStyles.ChildHash(p.X, p.Z, k, 2));
                    if (!UndergrowthStyles.Elements[ce].Steep && !Ground.GroundDetailMath.KeepsVegetation(inputs.Ground.GroundAt, x, z)) continue;
                    grown.Add(new Grown(ce, true, x, z, UndergrowthStyles.ChildHash(p.X, p.Z, k, 3),
                                        2 * Math.PI * UndergrowthStyles.ChildHash(p.X, p.Z, k, 4), UndergrowthStyles.ChildHash(p.X, p.Z, k, 5)));
                }
            }
            if (kept.Count == 0) continue;
            var ground = area.Ground ?? UndergrowthStyles.LinearOfHex(area.Color);
            var parts = grown.GroupBy(gw => (gw.Child, gw.Element)).OrderBy(gr => gr.Key.Child).ThenBy(gr => gr.Key.Element)
                .Select(gr => Drape(inputs.Ground, gr.Key.Element, gr.Key.Child, gr.ToList(), ground)).ToList();
            outList.Add(new LayerSpec(index, kept, parts));
        }
        return outList;
    }

    /// <summary>One instance to draw: element, parent or child, where, its size fraction, yaw and shade dice.</summary>
    private readonly record struct Grown(UgElement Element, bool Child, double X, double Z, double Size, double Yaw, double Shade);

    /// <summary>
    /// One part's buffers. Transform per draw family: cards and solids turn about y by the yaw and scale by h / HRef
    /// (a stone also squashes per axis by its own dice and sinks <see cref="UndergrowthStyles.StoneSink"/> of its height);
    /// the flat patch scales in x/z only, lifts <see cref="UndergrowthStyles.FlatLiftM"/> and is sheared onto the ground's
    /// slope. Colour: <see cref="UndergrowthStyles.Body"/> of the ground colour × the ground's own brightness patches at
    /// that point (the stage-3 macro × the natural-ground tint), the accent, the fade dice.
    /// </summary>
    private static PartSpec Drape(WorldHeight ground, UgElement el, bool child, List<Grown> list, UgRgb groundColour)
    {
        var e = UndergrowthStyles.Elements[el];
        int n = list.Count;
        var src = new float[n * Floats];
        var pos = new float[n * 3];
        for (int i = 0; i < n; i++)
        {
            var g = list[i];
            double h = UndergrowthStyles.Height(e, g.Size), k = h / e.HRefM;
            double c = Math.Cos(g.Yaw), s = Math.Sin(g.Yaw);
            double sx = k, sy = k, sz = k, y = ground.GroundAt(g.X, g.Z);
            double gx = 0, gz = 0;
            if (e.Draw == UgDraw.Flat)
            {
                sy = 1;
                y += UndergrowthStyles.FlatLiftM;
                const double q = 0.5;
                gx = (ground.GroundAt(g.X + q, g.Z) - ground.GroundAt(g.X - q, g.Z)) / (2 * q);
                gz = (ground.GroundAt(g.X, g.Z + q) - ground.GroundAt(g.X, g.Z - q)) / (2 * q);
            }
            else if (e.Art is UgArt.Pebble or UgArt.Stone)
            {
                sx = k * (0.8 + 0.45 * UndergrowthStyles.ChildHash(g.X, g.Z, 7, 0));
                sz = k * (0.8 + 0.45 * UndergrowthStyles.ChildHash(g.X, g.Z, 7, 1));
                sy = k * (0.65 + 0.5 * UndergrowthStyles.ChildHash(g.X, g.Z, 7, 2));
                y -= UndergrowthStyles.StoneSink * h;
            }
            // M = Shear(gx, gz) · RotY(yaw) · Scale(sx, sy, sz), rows of Godot's 3×4 (the old tuft's rotation sense).
            double m00 = c * sx, m01 = 0, m02 = s * sz;
            double m20 = -s * sx, m21 = 0, m22 = c * sz;
            double m10 = gx * m00 + gz * m20, m11 = sy, m12 = gx * m02 + gz * m22;
            int o = i * Floats;
            src[o] = (float)m00; src[o + 1] = (float)m01; src[o + 2] = (float)m02; src[o + 3] = (float)g.X;
            src[o + 4] = (float)m10; src[o + 5] = (float)m11; src[o + 6] = (float)m12; src[o + 7] = (float)y;
            src[o + 8] = (float)m20; src[o + 9] = (float)m21; src[o + 10] = (float)m22; src[o + 11] = (float)g.Z;
            var (mb, _) = Ground.GroundDetailMath.Macro(g.X, g.Z);
            var (nb, nsat) = NaturalGround.TintNoise(g.X, g.Z);
            var (tb, _) = NaturalGround.TintFactors(nb, nsat);
            double accentDice = UndergrowthStyles.AccentHash(g.X, g.Z);
            var body = UndergrowthStyles.Body(e, groundColour, mb * tb, g.Shade, accentDice);
            var acc = UndergrowthStyles.Accent(e, body, accentDice);
            src[o + 12] = (float)body.R; src[o + 13] = (float)body.G; src[o + 14] = (float)body.B; src[o + 15] = 1f;
            src[o + 16] = (float)acc.R; src[o + 17] = (float)acc.G; src[o + 18] = (float)acc.B;
            src[o + 19] = (float)UndergrowthStyles.ChildHash(g.X, g.Z, 6, 0);
            pos[i * 3] = (float)g.X;
            pos[i * 3 + 1] = (float)y;
            pos[i * 3 + 2] = (float)g.Z;
        }
        var (centre, radius) = ScatterField.InstanceSphere(pos, Reach(e));
        return new PartSpec(el, child, src, pos, centre, radius);
    }

    /// <summary>The bounding-sphere padding of a part: the tallest instance's reach (a fern spreads ~1 × h, a card 0.65 × h).</summary>
    public static double Reach(UgElementSpec e) => e.HMax * 1.2 + 0.5;

    /// <summary>The CPU cull of a part: the element's (or the children's) fade end plus the LOD margin.</summary>
    public static double CullOf(UgElementSpec e, bool child)
        => (child ? Math.Min(UndergrowthStyles.ChildCullM, e.CullM) : e.CullM) + UndergrowthStyles.CullMarginM;

    /// <summary>Main thread: the MultiMeshes and nodes of one sampled layer.</summary>
    private CellLayer MakeLayer(UndergrowthArea area, (int, int) key, LayerSpec spec)
    {
        var parts = new List<Part>();
        foreach (var ps in spec.Parts)
        {
            var e = UndergrowthStyles.Elements[ps.Element];
            var (mesh, tris) = MeshOf(e);
            int n = ps.Count;
            var mm = new MultiMesh
            {
                TransformFormat = MultiMesh.TransformFormatEnum.Transform3D,
                UseColors = true,
                UseCustomData = true,
                Mesh = mesh,
            };
            mm.InstanceCount = n;
            mm.VisibleInstanceCount = 0;
            mm.CustomAabb = ScatterField.SphereBox(ps.Centre, ps.Radius);
            var node = new MultiMeshInstance3D
            {
                Name = $"Ug_{key.Item1}_{key.Item2}_{area.Id}_{ps.Element}{(ps.Child ? "_near" : "")}",
                Multimesh = mm,
                MaterialOverride = MaterialFor(area, e, ps.Child),
                CastShadow = GeometryInstance3D.ShadowCastingSetting.Off,
                // The hemisphere pair is the shader's term here (ScatterShaders): the pair lights skip this layer.
                Layers = World.HemiUniforms.Layer,
                Visible = false,
            };
            AddChild(node);
            parts.Add(new Part
            {
                Element = ps.Element, Child = ps.Child, Node = node, Mm = mm, BaseCount = n, Src = ps.Src, Pos = ps.Pos,
                Slots = Enumerable.Repeat((byte)1, n).ToArray(), Buf = new float[n * Floats],
                SphereCenter = ps.Centre, SphereRadius = ps.Radius, CullM = CullOf(e, ps.Child), TrisPer = tris,
            });
        }
        var layer = new CellLayer { AreaId = area.Id, Cell = key, Points = spec.Points, Parts = parts };
        if (_lodCam is { } cam) BinLayer(layer, cam);
        return layer;
    }

    private ShaderMaterial MaterialFor(UndergrowthArea area, UgElementSpec e, bool child)
    {
        string key = $"{area.SwayM}|{e.Id}|{child}";
        if (_materials.TryGetValue(key, out var m)) return m;
        double cull = child ? Math.Min(UndergrowthStyles.ChildCullM, e.CullM) : e.CullM;
        double fade = child ? Math.Min(UndergrowthStyles.ChildFadeM, e.FadeM) : e.FadeM;
        m = ScatterShaders.Undergrowth(e, TextureOf(e.Art), area.SwayM, fade, cull);
        _materials[key] = m;
        return m;
    }

    /// <summary>The art's texture (built once per process; null for the solids).</summary>
    private static ImageTexture? TextureOf(UgArt art)
    {
        if (Textures.TryGetValue(art, out var t)) return t;
        var tex = UndergrowthArt.Texture(art);
        t = tex is null ? null
            : ImageTexture.CreateFromImage(Image.CreateFromData(tex.W, tex.H, true, Image.Format.Rgba8, tex.Bytes));
        Textures[art] = t;
        return t;
    }

    /// <summary>The triangles of an element's mesh, from the pure art (independent of the mounted ArrayMesh).</summary>
    public static int MeshTris(UgElement el)
    {
        var e = UndergrowthStyles.Elements[el];
        return UndergrowthArt.Mesh(e.Art, e.HRefM).Triangles;
    }

    /// <summary>The element's mesh at its reference height (built once per process) and its triangle count.</summary>
    public static (ArrayMesh Mesh, int Tris) MeshOf(UgElementSpec e)
    {
        if (Meshes.TryGetValue(e.Id, out var hit)) return hit;
        var g = UndergrowthArt.Mesh(e.Art, e.HRefM);
        int nv = g.Pos.Length / 3;
        var verts = new Vector3[nv];
        var normals = new Vector3[nv];
        var uvs = new Vector2[nv];
        for (int i = 0; i < nv; i++)
        {
            verts[i] = new Vector3(g.Pos[i * 3], g.Pos[i * 3 + 1], g.Pos[i * 3 + 2]);
            normals[i] = new Vector3(g.Normal[i * 3], g.Normal[i * 3 + 1], g.Normal[i * 3 + 2]);
            // Row 0 of the art is the foot (v = 0), and Godot's v = 0 is row 0 of the Image: the uv goes over unchanged.
            uvs[i] = new Vector2(g.Uv[i * 2], g.Uv[i * 2 + 1]);
        }
        var arrays = new Godot.Collections.Array();
        arrays.Resize((int)Mesh.ArrayType.Max);
        arrays[(int)Mesh.ArrayType.Vertex] = verts;
        arrays[(int)Mesh.ArrayType.Normal] = normals;
        arrays[(int)Mesh.ArrayType.TexUV] = uvs;
        arrays[(int)Mesh.ArrayType.Index] = g.Index;
        var mesh = new ArrayMesh();
        mesh.AddSurfaceFromArrays(Mesh.PrimitiveType.Triangles, arrays);
        hit = (mesh, g.Triangles);
        Meshes[e.Id] = hit;
        return hit;
    }

    public void Tick(double camX, double camY, double camZ)
    {
        using var hitch = AnimaNative.Ui.HitchLog.Time("UndergrowthField.tick");
        _lodCam = (camX, camY, camZ);
        foreach (var layers in _cells.Values)
            foreach (var l in layers) BinLayer(l, _lodCam.Value);
    }

    private static void BinLayer(CellLayer l, (double X, double Y, double Z) cam)
    {
        foreach (var p in l.Parts) BinPart(p, cam);
    }

    /// <summary>Sphere test, then per instance the cull (fade end + margin — inside it the shader fades); upload only
    /// on change. No thinning: the shader shrinks every instance smoothly instead.</summary>
    private static void BinPart(Part l, (double X, double Y, double Z) cam)
    {
        double cdx = cam.X - l.SphereCenter.X, cdy = cam.Y - l.SphereCenter.Y, cdz = cam.Z - l.SphereCenter.Z;
        if (Math.Sqrt(cdx * cdx + cdy * cdy + cdz * cdz) - l.SphereRadius > l.CullM)
        {
            if (l.Hidden) return;
            l.Hidden = true;
            Array.Fill(l.Slots, (byte)1);
            l.N = 0;
            l.Mm.VisibleInstanceCount = 0;
            l.Node.Visible = false;
            return;
        }
        l.Hidden = false;
        double cull2 = l.CullM * l.CullM;
        int n = 0;
        bool dirty = false;
        for (int i = 0; i < l.BaseCount; i++)
        {
            double dx = l.Pos[i * 3] - cam.X, dy = l.Pos[i * 3 + 1] - cam.Y, dz = l.Pos[i * 3 + 2] - cam.Z;
            byte slot = dx * dx + dy * dy + dz * dz <= cull2 ? (byte)0 : (byte)1;
            if (l.Slots[i] != slot) { l.Slots[i] = slot; dirty = true; }
            if (slot == 0) { Array.Copy(l.Src, i * Floats, l.Buf, n * Floats, Floats); n++; }
        }
        l.N = n;
        l.Mm.VisibleInstanceCount = n;
        l.Node.Visible = n > 0;
        if (dirty) RenderingServer.MultimeshSetBuffer(l.Mm.GetRid(), l.Buf);
    }

    public LayerCounts Counts()
    {
        int meshes = 0, inst = 0, baseN = 0;
        long tris = 0;
        foreach (var l in Layers)
            foreach (var p in l.Parts)
            {
                baseN += p.BaseCount;
                if (p.N > 0) { meshes++; inst += p.N; tris += (long)p.N * p.TrisPer; }
            }
        return new LayerCounts(meshes, inst, tris, baseN);
    }
}
