using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Scatter;
using AnimaNative.Ground;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// The scatter part of <c>--check</c> (Task S3):
///
///   1. the C# sampler against the TS sampler's own output (<c>fixtures/scatter_reference.json</c>, written
///      by the generator plan E3 deleted, frozen since): every instance x/z/yaw within 1e-6, variants equal, the maxPoints
///      case a prefix of the full run; seeds, hashes, shades and the blade texture bytes;
///   2. the fixture world (<c>terrain.json</c>) through the RUNTIME layers: the window cells, footprints,
///      every row's instances before the prop mesh landed (estimated clearance) and after (measured), the
///      per-entry MultiMesh counts after the LOD at the fixture camera, the undergrowth cells, instances and
///      bins — against the reference; then the HAND-DERIVED numbers of <c>fixtures/README.md</c> (window 25
///      cells, 20 undergrowth cells, wanted per cell 41 / 61 / 66, 5909 / 1477 triangles per tree, 12 per
///      tuft, 10 per cone, nothing drawn from a camera 2 km away).
/// </summary>
public static class ScatterCheck
{
    private const double Tol = 1e-6;
    private const int ExpWindowCells = 25;          // k = ceil(120/64) = 2 → 5 × 5
    private const int ExpUndergrowthCells = 20;     // README: 25 candidates minus 5 corners beyond 128 m
    private const int ExpTreesPerCell = 41;         // round(40.96 · 1.0)
    private const int ExpTuftsPerCell = 61;         // round(40.96 · 1.5)
    private const int ExpUndergrowthPerCell = 66;   // round(40.96 · 0.8·100·0.02) = round(65.536)
    private const int ExpFullTris = 5909, ExpLowTris = 1477, ExpConeTris = 10, ExpTuftTris = 12;
    private const string FullUrl = "/assets/props/broadleaf/model.glb?tier=full";
    private const string LowUrl = "/assets/props/broadleaf/model.glb?tier=low";

    public static async Task<string> RunAsync(Node3D world, FixtureSource source, WorldHeight height, string dir)
    {
        await CheckParseThreads(source);
        CheckMultiSurfaceGrounding();
        await ImpostorCheck.RunAsync(world, source, height);
        await WorldPropCheck.RunAsync(world, source, height, dir);
        using var refDoc = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, "scatter_reference.json")));
        var root = refDoc.RootElement;
        int cases = CheckCases(root);
        CheckPure(root);
        string fixture = await CheckFixture(root.GetProperty("fixture"), world, source, height);
        string rows = CheckE4Rows(root.GetProperty("e4"), height, dir);
        await CheckPlacementChanges(world, height, dir, root.GetProperty("e4"));
        CheckMaskGate(height);
        await CheckBlockingRowsAndOverlays(world, height, dir);
        return $"cases={cases} {fixture} | {rows} D4/D5/D6=pass B6b=pass";
    }

    /// <summary>
    /// B6b scatter rules (hand derivations in native/fixtures/README.md, "Hard walk blockers — scatter"):
    /// 1) Along row on (0, 0)-(30, 0), spacing 6, offset 0 -> 5 stations at x = 3, 9, 15, 21, 27; non-overlay occluder
    ///    [12..24]×[-5..5] covers x = 15 and x = 21: with blocks = true all 5 stations survive, without blocks only 3 (3, 9, 27).
    /// 2) Meadow [0..40]² with 16 edge tufts (perimeter 160, spacing 10, start 5) + spread tufts + undergrowth (0.02):
    ///    an overlay [−5..45]² above it changes neither scatter nor undergrowth instance counts (and grows no undergrowth of its
    ///    own, while keeping its own 2 along fence stations on (0, 20)-(20, 20) at spacing 10), whereas a non-overlay occluder
    ///    over [−5..45]² clears all 0.
    /// </summary>
    private static async Task CheckBlockingRowsAndOverlays(Node3D world, WorldHeight height, string dir)
    {
        var localSource = new FixtureSource(dir);
        async Task Settle(ScatterField f)
        {
            ulong start = Time.GetTicksMsec();
            do await world.ToSignal(world.GetTree(), SceneTree.SignalName.ProcessFrame);
            while (f.Busy && Time.GetTicksMsec() - start < 10000);
            Expect("B6b scatter settles", !f.Busy, "still busy after 10 seconds");
        }
        static TerrainPayload ParseTerrain(string json)
        {
            using var doc = JsonDocument.Parse(json);
            return TerrainPayload.Parse(doc.RootElement);
        }
        string AlongJson(bool blocks) => $$$"""
            {
              "default_kind": "grass",
              "types": [
                {"kind": "grass", "color": "#448844", "meta": {}},
                {"kind": "dirt", "color": "#886644", "meta": {}}
              ],
              "areas": [
                {
                  "id": "wall-line",
                  "kind": "grass",
                  "polygon": [[0,-2],[30,-2],[30,2],[0,2]],
                  "meta": {
                    "stroke": {
                      "points": [[0,0],[30,0]],
                      "width_m": 4,
                      "along": [
                        {"model": "{{{LowUrl}}}", "spacing_m": 6, "offset_m": 0, "blocks": {{{(blocks ? "true" : "false")}}}}
                      ]
                    }
                  }
                },
                {
                  "id": "road-cross",
                  "kind": "dirt",
                  "polygon": [[12,-5],[24,-5],[24,5],[12,5]],
                  "meta": {}
                }
              ]
            }
            """;

        var field = new ScatterField(localSource, height, _ => { });
        world.AddChild(field);
        try
        {
            field.SetAnchor(0, 0);
            field.SetTerrain(ParseTerrain(AlongJson(blocks: true)), Array.Empty<P2[]>(), inline: true);
            await Settle(field);
            var blockedPts = field.Props.Where(p => p.RowKind == "along").SelectMany(p => p.Points).ToList();
            Eq("B6b blocking along under occluder keeps all 5 stations", blockedPts.Count, 5);
            Expect("B6b blocking along stations X",
                   blockedPts.Select(p => p.X).SequenceEqual(new[] { 3.0, 9.0, 15.0, 21.0, 27.0 }),
                   string.Join(",", blockedPts.Select(p => p.X)));

            field.SetTerrain(ParseTerrain(AlongJson(blocks: false)), Array.Empty<P2[]>(), inline: true);
            await Settle(field);
            var unblockedPts = field.Props.Where(p => p.RowKind == "along").SelectMany(p => p.Points).ToList();
            Eq("B6b non-blocking along under occluder keeps 3 stations", unblockedPts.Count, 3);
            Expect("B6b non-blocking along stations X",
                   unblockedPts.Select(p => p.X).SequenceEqual(new[] { 3.0, 9.0, 27.0 }),
                   string.Join(",", unblockedPts.Select(p => p.X)));

            const string MeadowArea = """
                {
                  "id": "meadow",
                  "kind": "grass",
                  "polygon": [[0,0],[40,0],[40,40],[0,40]],
                  "meta": {
                    "scatter": [
                      {"model": "", "place": "edge", "min_spacing_m": 10, "offset_m": 1},
                      {"model": "", "density_per_100m2": 2.5}
                    ]
                  }
                }
                """;
            var baseTerrain = ParseTerrain($$$"""
                {
                  "default_kind": "grass",
                  "types": [
                    {"kind": "grass", "color": "#448844", "meta": {"undergrowth": 0.02}},
                    {"kind": "tape", "color": "#cc3333", "meta": {"overlay": true, "undergrowth": 0.5}},
                    {"kind": "dirt", "color": "#886644", "meta": {}}
                  ],
                  "areas": [{{{MeadowArea}}}]
                }
                """);
            field.SetTerrain(baseTerrain, Array.Empty<P2[]>(), inline: true);
            await Settle(field);
            var baseEdge = field.Props.Where(p => p.RowKind == "edge").SelectMany(p => p.Points).ToList();
            var baseSpread = field.Props.Where(p => p.RowKind == "spread").SelectMany(p => p.Points).ToList();
            Eq("B6b meadow edge count (160 m / 10 m)", baseEdge.Count, 16);
            Expect("B6b meadow spread non-empty", baseSpread.Count > 0, $"{baseSpread.Count}");
            var ugBaseAreas = UndergrowthField.AreasOf(baseTerrain);
            Eq("B6b meadow undergrowth area count", ugBaseAreas.Count, 1);
            var baseUg = UndergrowthField.SampleCell(ugBaseAreas, 0, 0, 0, Array.Empty<IReadOnlyList<P2>>());
            Expect("B6b meadow undergrowth non-empty", baseUg.Count > 0, $"{baseUg.Count}");

            var overlayTerrain = ParseTerrain($$$"""
                {
                  "default_kind": "grass",
                  "types": [
                    {"kind": "grass", "color": "#448844", "meta": {"undergrowth": 0.02}},
                    {"kind": "tape", "color": "#cc3333", "meta": {"overlay": true, "undergrowth": 0.5}}
                  ],
                  "areas": [
                    {{{MeadowArea}}},
                    {"id": "barrier", "kind": "tape", "polygon": [[-5,-5],[45,-5],[45,45],[-5,45]], "meta": {}}
                  ]
                }
                """);
            field.SetTerrain(overlayTerrain, Array.Empty<P2[]>(), inline: true);
            await Settle(field);
            var overEdge = field.Props.Where(p => p.RowKind == "edge").SelectMany(p => p.Points).ToList();
            var overSpread = field.Props.Where(p => p.RowKind == "spread").SelectMany(p => p.Points).ToList();
            Expect("B6b overlay leaves edge instances unchanged", overEdge.SequenceEqual(baseEdge), $"{overEdge.Count} vs {baseEdge.Count}");
            Expect("B6b overlay leaves spread instances unchanged", overSpread.SequenceEqual(baseSpread), $"{overSpread.Count} vs {baseSpread.Count}");
            var ugOverAreas = UndergrowthField.AreasOf(overlayTerrain);
            Eq("B6b overlay excluded from undergrowth areas", ugOverAreas.Count, 1);
            var overUg = UndergrowthField.SampleCell(ugOverAreas, 0, 0, 0, Array.Empty<IReadOnlyList<P2>>());
            Expect("B6b overlay leaves undergrowth instances unchanged", overUg.SequenceEqual(baseUg), $"{overUg.Count} vs {baseUg.Count}");

            var overlayFenceTerrain = ParseTerrain($$$"""
                {
                  "default_kind": "grass",
                  "types": [
                    {"kind": "grass", "color": "#448844", "meta": {"undergrowth": 0.02}},
                    {"kind": "tape", "color": "#cc3333", "meta": {"overlay": true}}
                  ],
                  "areas": [
                    {{{MeadowArea}}},
                    {
                      "id": "barrier-fence",
                      "kind": "tape",
                      "polygon": [[0,19],[20,19],[20,21],[0,21]],
                      "meta": {
                        "stroke": {
                          "points": [[0,20],[20,20]],
                          "width_m": 2,
                          "along": [{"model": "{{{LowUrl}}}", "spacing_m": 10, "offset_m": 0, "blocks": true}]
                        }
                      }
                    }
                  ]
                }
                """);
            field.SetTerrain(overlayFenceTerrain, Array.Empty<P2[]>(), inline: true);
            await Settle(field);
            var fencePts = field.Props.Where(p => p.RowKind == "along").SelectMany(p => p.Points).ToList();
            Eq("B6b overlay keeps its own 2 along stations", fencePts.Count, 2);
            Expect("B6b overlay along stations X", fencePts.Select(p => p.X).SequenceEqual(new[] { 5.0, 15.0 }),
                   string.Join(",", fencePts.Select(p => p.X)));

            var occludedTerrain = ParseTerrain($$$"""
                {
                  "default_kind": "grass",
                  "types": [
                    {"kind": "grass", "color": "#448844", "meta": {"undergrowth": 0.02}},
                    {"kind": "dirt", "color": "#886644", "meta": {}}
                  ],
                  "areas": [
                    {{{MeadowArea}}},
                    {"id": "paved", "kind": "dirt", "polygon": [[-5,-5],[45,-5],[45,45],[-5,45]], "meta": {}}
                  ]
                }
                """);
            field.SetTerrain(occludedTerrain, Array.Empty<P2[]>(), inline: true);
            await Settle(field);
            Eq("B6b non-overlay occluder clears scatter", field.Props.Count(), 0);
            var ugOccAreas = UndergrowthField.AreasOf(occludedTerrain);
            Eq("B6b non-overlay occluder clears undergrowth", UndergrowthField.SampleCell(ugOccAreas, 0, 0, 0, Array.Empty<IReadOnlyList<P2>>()).Count, 0);
        }
        finally
        {
            field.QueueFree();
        }
    }

    /// <summary>Task 39: the production worker sampler against both unchanged E4 epochs, with estimated
    /// clearance. Same 1e-6 position/yaw tolerance and exact variants/counts as the original scatter check.</summary>
    private static string CheckE4Rows(JsonElement e4, WorldHeight height, string dir)
    {
        using var doc = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, "e4_terrain.json")));
        var terrain = TerrainPayload.Parse(doc.RootElement);
        var areas = terrain.Areas.Select(a => new ScatterField.AreaScatterInput(a, ScatterMath.AreaRing(a.Polygon)!, new())).ToList();
        var counts = new List<string>();
        foreach (var epoch in e4.GetProperty("epochs").EnumerateArray())
        {
            var inputs = new ScatterField.WindowInputs(0, areas, terrain, Array.Empty<IReadOnlyList<P2>>(),
                ScatterMath.WantedCells(0, 0, 120), epoch.GetProperty("gameSeconds").GetDouble(), new Dictionary<string, double>(), height.Snapshot());
            var specs = ScatterField.SampleWindow(inputs);
            var n = new List<int>();
            foreach (var row in epoch.GetProperty("rows").EnumerateArray())
            {
                int areaIndex = terrain.Areas.FindIndex(a => a.Id == row.GetProperty("area").GetString());
                var points = specs[areaIndex].Where(p => p.Row == row.GetProperty("index").GetInt32()
                    && p.RowKind == row.GetProperty("kind").GetString()).SelectMany(p => p.Points).ToList();
                ComparePoints($"E4 {inputs.GameSeconds} {row.GetProperty("kind")}", points, row.GetProperty("points"));
                n.Add(points.Count);
            }
            counts.Add(string.Join("/", n));
        }
        return "e4[along/edge/center=" + string.Join(";", counts) + "]";
    }

    /// <summary>Task 39 D4/D5: exercise the mounted layers, including no-op polls, epoch rollover,
    /// footprint-only movement and restore. These triggers must rebuild even with unchanged terrain_sig.</summary>
    private static async Task CheckPlacementChanges(Node3D world, WorldHeight height, string dir, JsonElement e4)
    {
        // This regression owns its request journal; GroundCheck verifies the main world's mask requests later.
        var source = new FixtureSource(dir);
        async Task Settle(ScatterField field)
        {
            ulong start = Time.GetTicksMsec();
            do await world.ToSignal(world.GetTree(), SceneTree.SignalName.ProcessFrame);
            while (field.Busy && Time.GetTicksMsec() - start < 10000);
            Expect("placement builds settle", !field.Busy, "still busy after 10 seconds");
        }
        using var rowsDoc = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, "e4_terrain.json")));
        var field = new ScatterField(source, height, _ => { }); world.AddChild(field);
        field.GameSeconds = 14465;
        field.SetTerrain(TerrainPayload.Parse(rowsDoc.RootElement), Array.Empty<P2[]>(), inline: true);
        await Settle(field);
        void Rows(JsonElement epoch)
        {
            foreach (var r in epoch.GetProperty("rows").EnumerateArray())
                ComparePoints("runtime epoch " + epoch.GetProperty("gameSeconds"),
                    field.Props.Where(p => p.RowKind == r.GetProperty("kind").GetString() && p.Row == r.GetProperty("index").GetInt32())
                        .SelectMany(p => p.Points).ToList(), r.GetProperty("points"));
        }
        var epochs = e4.GetProperty("epochs"); Rows(epochs[0]);
        int before = field.Rebuilds;
        field.GameSeconds = 21599;
        Expect("D4 same epoch no rebuild", !field.Building && field.Rebuilds == before, $"{before} -> {field.Rebuilds}");
        field.GameSeconds = 21665;
        await field.WhenBuiltAsync();
        Expect("D4 epoch rebuild", field.Rebuilds > before, $"{before} -> {field.Rebuilds}"); Rows(epochs[1]);
        field.QueueFree();

        using var mapDoc = await source.GetWorldMapAsync();
        var layer = await ScatterLayer.CreateAsync(source, height, mapDoc.RootElement, () => Vector3.Zero, _ => { });
        world.AddChild(layer); layer.SetProcess(false); await Settle(layer.Field);
        layer.SyncWorldMap(mapDoc.RootElement);
        before = layer.Field.Rebuilds; int ugBefore = layer.Undergrowth.CellsBuilt;
        layer.SyncWorldMap(mapDoc.RootElement);
        Expect("D5 same footprint no rebuild", !layer.Field.Building && layer.Field.Rebuilds == before && !layer.Undergrowth.Building, "unchanged poll rebuilt");
        var moved = System.Text.Json.Nodes.JsonNode.Parse(mapDoc.RootElement.GetRawText())!;
        // Move every footprint outside the sampled window; keep terrain_sig unchanged.
        foreach (var loc in moved["locations"]!.AsArray()) loc!["pos_x"] = 2000;
        using var movedDoc = JsonDocument.Parse(moved.ToJsonString());
        layer.SyncWorldMap(movedDoc.RootElement);
        await layer.Field.WhenBuiltAsync(); await layer.Undergrowth.WhenBuiltAsync();
        Expect("D5 footprint-only rebuilds both", layer.Field.Rebuilds > before && layer.Undergrowth.CellsBuilt > ugBefore, "one layer did not rebuild");
        var changed = layer.Digest();
        layer.SyncWorldMap(mapDoc.RootElement);
        await layer.Field.WhenBuiltAsync(); await layer.Undergrowth.WhenBuiltAsync();
        Expect("D5 footprint restore changes placement", layer.Digest() != changed, "footprint changes left placement unchanged");
        // Follow the production BindGround -> RefreshMask -> SetLayerMask path, including windows
        // received after binding. A uniform forest mask accepts the wood; a path mask rejects it.
        var ground = await GroundSurfaces.LoadAsync(source, height, 0, 0, _ => { }, water: false);
        LayerMaskWindow Uniform(byte layerIndex) => new() { IdSize = 1, SdSize = 1, IdStep = 1024, SdStep = 1024,
            Id = new byte[] { layerIndex, layerIndex }, Sd = new byte[] { 0 }, SdCodesPerM = 1 };
        var acceptedMask = Uniform(1);
        ground.SetLayerWindow(acceptedMask, GroundSurfaces.WindowImages(acceptedMask));
        layer.BindGround(() => ground);
        await layer.Undergrowth.WhenBuiltAsync();
        Expect("D6 bound live ground accepts matching kind", layer.Undergrowth.Counts().BaseInstances > 0, "matching mask grew nothing");
        int builtBefore = layer.Undergrowth.CellsBuilt;
        layer._Process(0);
        Expect("D6 same window no rebuild", !layer.Undergrowth.Building && layer.Undergrowth.CellsBuilt == builtBefore, "unchanged mask rebuilt");
        var deniedMask = Uniform(2);
        ground.SetLayerWindow(deniedMask, GroundSurfaces.WindowImages(deniedMask));
        layer._Process(0);
        await layer.Undergrowth.WhenBuiltAsync();
        Expect("D6 streamed window rebuilds", layer.Undergrowth.CellsBuilt > builtBefore && layer.Undergrowth.Counts().BaseInstances == 0, "live mask swap left tufts standing");
        ground.SetLayerWindow(acceptedMask, GroundSurfaces.WindowImages(acceptedMask));
        layer._Process(0);
        await layer.Undergrowth.WhenBuiltAsync();
        Expect("D6 restored mask regrows", layer.Undergrowth.Counts().BaseInstances > 0, "restored mask did not regrow");
        var replacement = await GroundSurfaces.LoadAsync(source, height, 0, 0, _ => { }, water: false);
        replacement.SetLayerWindow(acceptedMask, GroundSurfaces.WindowImages(acceptedMask));
        builtBefore = layer.Undergrowth.CellsBuilt;
        ground = replacement; // Same window reference: the ground/table identity must trigger this rebuild.
        layer._Process(0);
        await layer.Undergrowth.WhenBuiltAsync();
        Expect("D6 replacement ground rebuilds", layer.Undergrowth.CellsBuilt > builtBefore, "replacement ground ignored");
        layer.QueueFree();
    }

    /// <summary>Task 39 D6: a synthetic mask disagrees with the polygon on half a cell; the real worker
    /// sampler must honor it. Mutating the live bytes afterwards cannot change frozen input results.</summary>
    private static void CheckMaskGate(WorldHeight height)
    {
        var ring = ScatterMath.CellRing(0, 0).ToList();
        var area = new UndergrowthArea("mask-probe", "grass", ring, (0, 0, 64, 64), 0.02, "#448844", 0) { Layer = 1 };
        var mask = new LayerMaskWindow { IdSize = 2, SdSize = 1, IdStep = 32, SdStep = 64, SdCodesPerM = 1,
            Id = new byte[] { 1, 1, 2, 2, 1, 1, 2, 2 }, Sd = new byte[] { 0 } };
        var inputs = new UndergrowthField.CellInputs(0, 0, new[] { (0, 0) }, new[] { area },
            Array.Empty<(IReadOnlyList<P2>, (double, double, double, double))>(), height.Snapshot(), mask.Snapshot());
        var kept = UndergrowthField.SampleCells(inputs)[0].SelectMany(l => l.Points).ToList();
        var all = UndergrowthField.SampleCell(new[] { area with { Layer = 0 } }, 0, 0, 0, Array.Empty<IReadOnlyList<P2>>());
        Expect("D6 mask subtracts raster disagreement", kept.Count > 0 && kept.Count < all.Count && kept.All(p => p.X < 32), $"{kept.Count}/{all.Count}");
        Array.Fill(mask.Id, (byte)2);
        Expect("D6 frozen mask survives live mutation", kept.SequenceEqual(UndergrowthField.SampleCells(inputs)[0].SelectMany(l => l.Points)), "worker read live mask bytes");
        Expect("D6 wrong layer grows nothing", UndergrowthField.SampleCell(new[] { area with { Layer = 3 } }, 0, 0, 0,
            Array.Empty<IReadOnlyList<P2>>(), inputs.Mask).Count == 0, "wrong mask kind accepted");
    }

    /// <summary>Task 37 (E4-T2): observe the real glTF callbacks, so a main-thread parse regresses the check even
    /// when its geometry is unchanged. Scene generation and the awaiting caller must still run on the main thread.</summary>
    private static async Task CheckParseThreads(FixtureSource source)
    {
        int main = System.Environment.CurrentManagedThreadId;
        using var probe = new PropParseThreadProbe();
        PropParseThreadProbe.Parsed.Clear();
        PropParseThreadProbe.Generated.Clear();
        GltfDocument.RegisterGltfDocumentExtension(probe);
        var cache = new ModelCache(source, _ => { });
        try
        {
            var prop = await PropMesh.LoadAsync(source, LowUrl, 8);
            Expect("prop parse on worker", prop is not null && PropParseThreadProbe.Parsed.Count == 1 && PropParseThreadProbe.Parsed.All(t => t != main),
                   $"main={main}, parse={string.Join(",", PropParseThreadProbe.Parsed)}");
            Expect("prop continuation on main", System.Environment.CurrentManagedThreadId == main && PropParseThreadProbe.Generated.IsEmpty,
                   "scatter generated nodes or resumed off main");
            PropParseThreadProbe.Parsed.Clear();
            var model = await cache.GetAsync("/play/locations/loc-house/model?tier=full");
            Expect("model parse on worker", model is not null && PropParseThreadProbe.Parsed.Count == 1 && PropParseThreadProbe.Parsed.All(t => t != main),
                   $"main={main}, parse={string.Join(",", PropParseThreadProbe.Parsed)}");
            Expect("model generation on main", PropParseThreadProbe.Generated.Count == 1 && PropParseThreadProbe.Generated.All(t => t == main)
                   && System.Environment.CurrentManagedThreadId == main, $"main={main}, generate={string.Join(",", PropParseThreadProbe.Generated)}");
        }
        finally
        {
            cache.FreeAll();
            GltfDocument.UnregisterGltfDocumentExtension(probe);
        }
    }

    /// <summary>Multi-surface prop (e.g. opaque bark + alpha-cutout foliage): all surfaces survive into one
    /// grounded ArrayMesh scaled together to targetH, and each surface gets its own scatter shader flags.</summary>
    private static void CheckMultiSurfaceGrounding()
    {
        var barkMat = new StandardMaterial3D { AlbedoColor = new Color(0.4f, 0.25f, 0.1f) };
        var leafMat = new StandardMaterial3D
        {
            AlbedoColor = new Color(0.2f, 0.6f, 0.2f),
            Transparency = BaseMaterial3D.TransparencyEnum.AlphaScissor,
            AlphaScissorThreshold = 0.43f,
            CullMode = BaseMaterial3D.CullModeEnum.Disabled,
        };
        var data = new PropMeshData
        {
            Surfaces = new[]
            {
                new PropSurfaceData
                {
                    Vertices = new[] { new Vector3(-0.5f, 1f, 0), new Vector3(0.5f, 1f, 0), new Vector3(0, 5f, 0) },
                    Indices = new[] { 0, 1, 2 },
                    Material = barkMat,
                },
                new PropSurfaceData
                {
                    Vertices = new[] { new Vector3(-2f, 4f, 0), new Vector3(2f, 4f, 0), new Vector3(0, 9f, 0) },
                    Indices = new[] { 0, 1, 2 },
                    Material = leafMat,
                },
            },
        };
        var (mesh, bounds) = PropMesh.Grounded(data, 10.0);
        Expect("multi-surface count", mesh.GetSurfaceCount() == 2, $"got {mesh.GetSurfaceCount()}");
        Expect("multi-surface grounded height", Math.Abs(bounds.Position.Y) < 1e-4 && Math.Abs(bounds.Size.Y - 10.0) < 1e-4,
            $"pos.y={bounds.Position.Y}, size.y={bounds.Size.Y}");
        var s0 = ScatterShaders.FromGltf(barkMat, 0.2, 10.0);
        var s1 = ScatterShaders.FromGltf(leafMat, 0.2, 10.0);
        Expect("multi-surface distinct shaders", s0.Shader != s1.Shader, "bark and leaf shared one shader");
        Expect("leaf shader alpha_cut", s1.Shader!.Code.Contains("ALPHA_SCISSOR_THRESHOLD") && s1.Shader.Code.Contains("cull_disabled"),
            "leaf shader missing alpha_cut or cull_disabled");
        Expect("bark shader opaque", !s0.Shader!.Code.Contains("ALPHA_SCISSOR_THRESHOLD") && s0.Shader.Code.Contains("cull_back"),
            "bark shader should stay opaque cull_back");
    }

    // ---- 1. reference vectors -------------------------------------------------------------------

    private static List<P2> Ring(JsonElement e) => e.EnumerateArray().Select(p => new P2(p[0].GetDouble(), p[1].GetDouble())).ToList();

    private static double? Opt(JsonElement o, string name)
        => o.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetDouble() : null;

    private static string? OptStr(JsonElement o, string name)
        => o.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;

    private static void ComparePoints(string what, IReadOnlyList<ScatterInstance> got, JsonElement want)
    {
        int n = want.GetArrayLength();
        Expect($"{what} count", got.Count == n, $"got {got.Count}, expected {n}");
        int i = 0;
        foreach (var w in want.EnumerateArray())
        {
            var g = got[i];
            double wx = w[0].GetDouble(), wz = w[1].GetDouble(), wy = w[2].GetDouble();
            int? wv = w[3].ValueKind == JsonValueKind.Null ? null : w[3].GetInt32();
            if (Math.Abs(g.X - wx) > Tol || Math.Abs(g.Z - wz) > Tol || Math.Abs(g.Yaw - wy) > Tol || g.Variant != wv)
                throw new InvalidOperationException(
                    $"{what} instance {i}: got ({g.X}, {g.Z}, {g.Yaw}, {g.Variant?.ToString() ?? "-"}), "
                    + $"expected ({wx}, {wz}, {wy}, {wv?.ToString() ?? "-"})");
            i++;
        }
    }

    private static int CheckCases(JsonElement root)
    {
        var byName = new Dictionary<string, List<ScatterInstance>>();
        int n = 0;
        foreach (var c in root.GetProperty("cases").EnumerateArray())
        {
            string name = c.GetProperty("name").GetString()!;
            List<ScatterInstance> got;
            if (c.GetProperty("kind").GetString() == "instances")
            {
                var ring = Ring(c.GetProperty("ring"));
                double area = ScatterMath.PolygonArea(ring);
                Expect($"{name} areaM2", Math.Abs(area - c.GetProperty("areaM2").GetDouble()) < 1e-9, $"{area}");
                var fps = new List<IReadOnlyList<P2>>();
                if (c.TryGetProperty("footprints", out var f))
                    foreach (var fp in f.EnumerateArray()) fps.Add(Ring(fp));
                if (c.TryGetProperty("prop_boxes", out var pb))
                    foreach (var b in pb.EnumerateArray())
                        fps.Add(ScatterMath.PropBoxFootprint(b.GetProperty("x").GetDouble(), b.GetProperty("z").GetDouble(),
                                                             b.GetProperty("yaw_deg").GetDouble(), b.GetProperty("half_w").GetDouble(),
                                                             b.GetProperty("half_d").GetDouble())!);
                var occ = new List<IReadOnlyList<P2>>();
                if (c.TryGetProperty("occluders", out var o))
                    foreach (var r in o.EnumerateArray()) occ.Add(Ring(r));
                int? maxPoints = Opt(c, "maxPoints") is double mp ? (int)mp : null;
                double density = c.GetProperty("density").GetDouble();
                Expect($"{name} wanted", ScatterMath.WantedCount(area, density, maxPoints) == c.GetProperty("wanted").GetInt32(),
                       $"{ScatterMath.WantedCount(area, density, maxPoints)}");
                got = ScatterMath.Instances(new ScatterMath.SampleOptions
                {
                    Ring = ring, AreaM2 = area, DensityPer100m2 = density, Seed = c.GetProperty("seed").GetString()!,
                    Footprints = fps, ClearM = Opt(c, "clearM"), Occluders = occ, MinSpacingM = Opt(c, "minSpacingM"),
                    MaxPoints = maxPoints,
                });
            }
            else
            {
                double? epoch = ScatterMath.ReshuffleEpoch(c.GetProperty("epoch_total_s").GetDouble(), Opt(c, "reshuffle_min"));
                string seed = ScatterMath.CellSeed(c.GetProperty("area_id").GetString()!, c.GetProperty("index").GetInt32(),
                                                   c.GetProperty("cx").GetInt32(), c.GetProperty("cz").GetInt32(), epoch);
                Expect($"{name} seed", seed == c.GetProperty("seed").GetString(), seed);
                var grids = new Dictionary<(int, int), OccupancyGrid>();
                var occ = new CellOccupancy(grids);
                foreach (var pf in c.GetProperty("prefill").EnumerateArray())
                    occ.GridOf(1, 0).Add(pf[0].GetDouble(), pf[1].GetDouble(), pf[2].GetDouble(), pf[3].GetString());
                got = ScatterMath.CellInstances(new ScatterMath.CellOptions
                {
                    Ring = Ring(c.GetProperty("ring")), Cx = c.GetProperty("cx").GetInt32(), Cz = c.GetProperty("cz").GetInt32(),
                    DensityPer100m2 = c.GetProperty("density").GetDouble(), Seed = seed,
                    MinSpacingM = Opt(c, "minSpacingM"), VariantCount = Opt(c, "variantCount"), Variant = Opt(c, "variant"),
                    YawMode = OptStr(c, "yawMode"), YawDeg = Opt(c, "yawDeg"),
                    Occupied = occ.GridOf(1, 0), OccupyR = Opt(c, "occupyR"), OccupyTag = OptStr(c, "occupyTag"),
                });
            }
            ComparePoints($"case {name}", got, c.GetProperty("points"));
            if (OptStr(c, "prefix_of") is { } full)
            {
                var whole = byName[full];
                Expect($"{name} is a prefix of {full}", got.Count <= whole.Count && got.Select((p, i) => p == whole[i]).All(b => b),
                       "differs from the fuller run");
            }
            byName[name] = got;
            n++;
        }
        Expect("cases ≥ 6", n >= 6, $"{n}");
        return n;
    }

    private static void CheckPure(JsonElement root)
    {
        foreach (var h in root.GetProperty("hashes").EnumerateArray())
        {
            double got = ScatterLod.InstanceHash(h[0].GetInt32());
            Expect($"instanceHash({h[0].GetInt32()})", got == h[1].GetDouble(), $"got {got}, expected {h[1].GetDouble()}");
        }
        foreach (var s in root.GetProperty("shades").EnumerateArray())
        {
            double got = UndergrowthMath.Shade(s[0].GetDouble(), s[1].GetDouble());
            Expect($"undergrowthShade({s[0]}, {s[1]})", got == s[2].GetDouble(), $"got {got}, expected {s[2].GetDouble()}");
        }
        foreach (var s in root.GetProperty("seeds").EnumerateArray())
        {
            uint got = ScatterMath.SeedHash(s[0].GetString()!);
            Expect($"seedHash({s[0]})", got == s[1].GetUInt32(), $"got {got}, expected {s[1].GetUInt32()}");
        }
        // Terrain look stage 4a: the reference's "texture" block (the one-tuft blade texture) is no longer read — the
        // art is UndergrowthArt now, checked by native/tests/UndergrowthArtTests.cs.
    }

    // ---- 2. the fixture world through the runtime layers ----------------------------------------

    private static async Task<string> CheckFixture(JsonElement fx, Node3D world, FixtureSource source, WorldHeight height)
    {
        var anchor = fx.GetProperty("anchor");
        double ax = anchor.GetProperty("x").GetDouble(), az = anchor.GetProperty("z").GetDouble();
        var cam = fx.GetProperty("camera");
        var cp = cam.GetProperty("pos");
        var cf = cam.GetProperty("fwd");
        double vfov = cam.GetProperty("vfov_deg").GetDouble(), aspect = cam.GetProperty("aspect").GetDouble();

        using var mapDoc = await source.GetWorldMapAsync();
        var anchorPos = new Vector3((float)ax, (float)height.GroundAt(ax, az), (float)az);
        var layer = await ScatterLayer.CreateAsync(source, height, mapDoc.RootElement.Clone(), () => anchorPos,
                                                   line => GD.Print("[check] " + line));
        world.AddChild(layer);
        var field = layer.Field;
        var ug = layer.Undergrowth;

        // Window cells and footprints.
        var wantCells = fx.GetProperty("cells").EnumerateArray().Select(c => (c[0].GetInt32(), c[1].GetInt32())).ToList();
        Expect("window cells", field.Cells.SequenceEqual(wantCells), string.Join(";", field.Cells));
        Eq("window cells (hand)", field.Cells.Count, ExpWindowCells);
        using var terrainDoc = await source.GetTerrainAsync();
        var terrain = TerrainPayload.Parse(terrainDoc.RootElement);
        var fps = TerrainPayload.LocationFootprints(mapDoc.RootElement).Concat(terrain.PropFootprints()).ToList();
        var wantFps = fx.GetProperty("footprints").EnumerateArray().Select(Ring).ToList();
        Expect("footprints", fps.Count == wantFps.Count
                             && fps.Zip(wantFps).All(p => p.First.Length == p.Second.Count
                                 && p.First.Zip(p.Second).All(q => Math.Abs(q.First.X - q.Second.X) < 1e-9
                                                                   && Math.Abs(q.First.Z - q.Second.Z) < 1e-9)),
               $"{fps.Count} vs {wantFps.Count}");
        Eq("wanted trees per cell", ScatterMath.WantedCount(4096, 1.0, ScatterMath.MaxPerCell), ExpTreesPerCell);
        Eq("wanted tufts per cell", ScatterMath.WantedCount(4096, 1.5, ScatterMath.MaxPerCell), ExpTuftsPerCell);
        Eq("wanted undergrowth per cell", ScatterLod.UgCellCount(0.02), ExpUndergrowthPerCell);

        // Before any mesh: the estimated clearance (h · 0.5), tufts on the cheap buffer.
        CompareRows("estimate", field, fx.GetProperty("estimate"));
        Expect("estimate: nothing measured yet", ScatterField.MeasuredSpread(FullUrl) is null, "spread already known");
        Expect("estimate: cone stand-ins", field.Props.All(p => p.LowTris == ExpConeTris && p.High is null), "a mesh is mounted");

        // The LOD pass at the fixture camera starts the downloads; wait for both tiers + the re-sample.
        field.Tick(cp[0].GetDouble(), cp[1].GetDouble(), cp[2].GetDouble(), cf[0].GetDouble(), cf[2].GetDouble(), vfov, aspect);
        int rebuildsBefore = field.Rebuilds;
        ulong start = Time.GetTicksMsec();
        do await world.ToSignal(world.GetTree(), SceneTree.SignalName.ProcessFrame);
        while (field.Busy && Time.GetTicksMsec() - start < 60000);
        Expect("scatter loads settle", !field.Busy, "still busy after 60 s");
        Eq("prop load failures", field.LoadFailures, 0);
        // One re-sample per measured URL that lands after the previous one fired — at least one.
        Expect("clearance re-sample ran", field.Rebuilds >= rebuildsBefore + 1, $"rebuilds {field.Rebuilds} (before {rebuildsBefore})");
        var spreads = fx.GetProperty("measured_spread");
        foreach (var url in new[] { FullUrl, LowUrl })
        {
            double got = ScatterField.MeasuredSpread(url) ?? double.NaN;
            double want = spreads.GetProperty(url).GetDouble();
            Expect($"spread {url}", Math.Abs(got - want) < 1e-5, $"got {got}, expected {want}");
        }
        CompareRows("measured", field, fx.GetProperty("measured"));
        int lowN = 0, highN = 0;
        CompareBins(field, fx.GetProperty("measured"), ref lowN, ref highN);
        var tree = field.Props.Single(p => p.Row == 0);
        var tuft = field.Props.Single(p => p.Row == 1);
        Eq("tree full-tier triangles", tree.HighTris, ExpFullTris);
        Eq("tree low-tier triangles", tree.LowTris, ExpLowTris);
        Eq("built-in tuft triangles (cone)", tuft.LowTris, ExpConeTris);
        Expect("tree tiers mounted", tree.ShownLow == LowUrl && tree.ShownHigh == FullUrl, $"{tree.ShownLow} / {tree.ShownHigh}");
        Expect("tree multimesh counts", tree.Low.VisibleInstanceCount == tree.LowN && tree.High!.VisibleInstanceCount == tree.HighN,
               $"{tree.Low.VisibleInstanceCount}/{tree.High?.VisibleInstanceCount}");
        var sc = field.Counts();
        long expTris = (long)tree.LowN * ExpLowTris + (long)tree.HighN * ExpFullTris + (long)tuft.LowN * ExpConeTris;
        Expect("scatter counts", sc.Instances == lowN + highN && sc.Triangles == expTris, $"{sc} vs {lowN + highN} / {expTris}");

        // Undergrowth: cells, instances per (cell, area), bins at the camera.
        var wantUg = fx.GetProperty("undergrowth");
        var cellsGot = UndergrowthMath.WantedCells(ax, az);
        var cellsWant = wantUg.EnumerateArray().Select(c => c.GetProperty("key").GetString()!).ToList();
        Expect("undergrowth cells", cellsGot.Select(c => UndergrowthMath.CellKey(c.Cx, c.Cz)).SequenceEqual(cellsWant),
               string.Join(";", cellsGot));
        Eq("undergrowth cells (hand)", cellsGot.Count, ExpUndergrowthCells);
        var (ugLayers, ugInst, ugVisible, uc) = CheckUndergrowth("", ug, wantUg, cp);

        // 3. Task 26 — the worker build. A moved window must not be sampled in the frame that moved it: SetAnchor returns
        // with the old props still standing and a build on the worker. Then a coalesced follow-up, a build thrown away
        // for a newer terrain (the same terrain set again) and the way back: the window the WORKER built at the anchor
        // must be the reference again, instance for instance, bin for bin (the inline boot build above is the same
        // function, so this is the before/after proof of the move off the main thread).
        var worker = await CheckWorker(fx, field, ug, terrain, mapDoc.RootElement, ax, az, cp, cf, vfov, aspect, wantUg);

        // A camera 2 km away: every entry fails its sphere test, nothing is drawn (hand).
        field.Tick(2000, 50, 2000, 1, 0, vfov, aspect);
        ug.Tick(2000, 50, 2000);
        var far = field.Counts();
        var farU = ug.Counts();
        Expect("far camera: nothing drawn", far.Instances == 0 && farU.Instances == 0 && field.Props.All(p => p.Hidden)
                                           && !field.Props.Any(p => p.LowNode.Visible || (p.HighNode?.Visible ?? false)),
               $"{far} / {farU}");

        layer.QueueFree();
        return $"scatter_rows={field.Props.Count()} scatter_base={sc.BaseInstances} scatter_drawn={sc.Instances} "
               + $"(low {lowN}, full {highN}) scatter_tris={sc.Triangles} | undergrowth_cells={ug.CellKeys.Count} "
               + $"layers={ugLayers} base={ugInst} drawn={ugVisible} tris={uc.Triangles} | {worker}";
    }

    /// <summary>The undergrowth against the reference at the fixture camera: layers, points, bins, counts.</summary>
    private static (int Layers, int Base, int Visible, LayerCounts Counts) CheckUndergrowth(string phase, UndergrowthField ug,
                                                                                           JsonElement wantUg, JsonElement cp)
    {
        Eq($"{phase}undergrowth cells built", ug.CellKeys.Count, ExpUndergrowthCells);
        ug.Tick(cp[0].GetDouble(), cp[1].GetDouble(), cp[2].GetDouble());
        int ugLayers = 0, ugInst = 0, ugVisible = 0;
        long ugTris = 0;
        foreach (var c in wantUg.EnumerateArray())
        {
            var key = c.GetProperty("key").GetString()!;
            var parts = key.Split(',');
            var cell = (int.Parse(parts[0]), int.Parse(parts[1]));
            var got = ug.Layers.Where(l => l.Cell == cell).ToList();
            var want = c.GetProperty("layers");
            Eq($"{phase}undergrowth layers in {key}", got.Count, want.GetArrayLength());
            int i = 0;
            foreach (var w in want.EnumerateArray())
            {
                var l = got[i++];
                Expect($"{phase}undergrowth {key} area", l.AreaId == w.GetProperty("area").GetString(), l.AreaId);
                ComparePoints($"{phase}undergrowth {key}", l.Points, w.GetProperty("points"));
                Expect($"{phase}undergrowth {key} shade", UndergrowthMath.Shade(l.Points[0].X, l.Points[0].Z) == w.GetProperty("shade0").GetDouble(), "differs");
                Expect($"{phase}undergrowth {key} per-cell ceiling", l.Points.Count <= ExpUndergrowthPerCell, $"{l.Points.Count}");
                // Terrain look stage 4a — the reference's "visible" and "height0" belong to the one-tuft layer and are not
                // read. Instead, independently of the field: the fixture kinds carry no style, so every parent is the
                // grass mix's pick of its own position hash, the parent parts hold exactly the reference points, the
                // clump children are at most Children (4) per parent, and every part draws exactly the instances that lie
                // within its cull (fade end + 10 m) of the camera.
                var style = UndergrowthStyles.Styles["grass"];
                var wantEl = l.Points.GroupBy(p => UndergrowthStyles.Choose(style.Mix, UndergrowthStyles.ElementHash(p.X, p.Z)))
                    .ToDictionary(gr => gr.Key, gr => gr.Count());
                var gotEl = l.Parts.Where(p => !p.Child).ToDictionary(p => p.Element, p => p.BaseCount);
                Expect($"{phase}undergrowth {key} parent elements", wantEl.Count == gotEl.Count && wantEl.All(kv => gotEl.GetValueOrDefault(kv.Key) == kv.Value),
                       $"want {string.Join(",", wantEl)} got {string.Join(",", gotEl)}");
                int children = l.Parts.Where(p => p.Child).Sum(p => p.BaseCount);
                Expect($"{phase}undergrowth {key} children", children <= style.Children * l.Points.Count
                       && l.Parts.Where(p => p.Child).All(p => style.Fill.Any(f => f.El == p.Element)), $"{children}");
                foreach (var p in l.Parts)
                {
                    double cull = UndergrowthField.CullOf(UndergrowthStyles.Elements[p.Element], p.Child);
                    int inside = 0;
                    for (int q = 0; q < p.BaseCount; q++)
                    {
                        double dx = p.Pos[q * 3] - cp[0].GetDouble(), dy = p.Pos[q * 3 + 1] - cp[1].GetDouble(), dz = p.Pos[q * 3 + 2] - cp[2].GetDouble();
                        if (dx * dx + dy * dy + dz * dz <= cull * cull) inside++;
                    }
                    Eq($"{phase}undergrowth {key} {p.Element}{(p.Child ? " near" : "")} drawn at the camera", p.N, inside);
                    Eq($"{phase}undergrowth {key} {p.Element} multimesh count", p.Mm.VisibleInstanceCount, p.N);
                    ugTris += (long)p.N * UndergrowthField.MeshTris(p.Element);
                }
                ugLayers++;
                ugInst += l.BaseCount;
                ugVisible += l.N;
            }
        }
        var uc = ug.Counts();
        Expect($"{phase}undergrowth counts", uc.Instances == ugVisible && uc.Triangles == ugTris && uc.BaseInstances == ugInst,
               $"{uc}");
        return (ugLayers, ugInst, ugVisible, uc);
    }

    /// <summary>
    /// Task 26: the window moves one cell east (+64 m) and back, through the worker; in between the same terrain is set
    /// again while a build runs (that build is thrown away, the follow-up builds the new set). Hand facts: the window
    /// is 5 × 5 cells (k = 2), so +64 m swaps one column of 5; the undergrowth window (radius 128 m round the anchor)
    /// keeps 20 cells and its east/west edge columns trade places.
    /// </summary>
    private static async Task<string> CheckWorker(JsonElement fx, ScatterField field, UndergrowthField ug, TerrainPayload terrain,
                                                  JsonElement map, double ax, double az, JsonElement cp, JsonElement cf,
                                                  double vfov, double aspect, JsonElement wantUg)
    {
        Expect("worker: idle before the move", !field.Building && !ug.Building, "a build is already running");
        var before = field.Props.ToList();
        var cellsBefore = ug.CellKeys.ToHashSet();
        int rebuilds0 = field.Rebuilds, built0 = ug.CellsBuilt, discarded0 = field.Discarded;
        field.SetAnchor(ax + ScatterMath.CellM, az);
        ug.SetAnchor(ax + ScatterMath.CellM, az);
        // Nothing sampled in this frame: the old props stand, the build is on the worker; the undergrowth dropped the
        // column that left (west) and waits for the new one (east).
        Expect("worker: the move returns before the window is rebuilt",
               field.Building && field.Rebuilds == rebuilds0 && field.Props.SequenceEqual(before) && before.All(p => !p.Disposed),
               $"building={field.Building} rebuilds {field.Rebuilds} vs {rebuilds0}");
        Expect("worker: undergrowth east column still missing", ug.Building && ug.CellKeys.Count < ExpUndergrowthCells
                                                               && ug.CellKeys.All(cellsBefore.Contains),
               $"{ug.CellKeys.Count} cells");
        // The same terrain again while the first build runs: that build is thrown away (Discarded), the old props draw on.
        field.SetTerrain(terrain, TerrainPayload.LocationFootprints(map));
        Expect("worker: the old props draw until the new terrain's build stands", before.All(p => !p.Disposed), "disposed early");
        await field.WhenBuiltAsync();
        await ug.WhenBuiltAsync();
        Expect("worker: the in-flight build of the old terrain was thrown away", field.Discarded == discarded0 + 1,
               $"discarded {field.Discarded - discarded0}");
        Expect("worker: the old props went when the new ones stood", before.All(p => p.Disposed), "an old prop survived");
        Eq("worker: undergrowth cells after the move", ug.CellKeys.Count, ExpUndergrowthCells);
        Expect("worker: the window moved one column east", field.Cells.SequenceEqual(ScatterMath.WantedCells(ax + ScatterMath.CellM, az, field.Lod.CullM))
                                                          && field.Cells.Min(c => c.Cx) == ScatterMath.WantedCells(ax, az, field.Lod.CullM).Min(c => c.Cx) + 1,
               string.Join(";", field.Cells));

        // Two moves in a row: the second folds into ONE follow-up behind the first.
        int rebuilds1 = field.Rebuilds;
        field.SetAnchor(ax + 2 * ScatterMath.CellM, az);
        field.SetAnchor(ax, az);
        ug.SetAnchor(ax, az);
        await field.WhenBuiltAsync();
        await ug.WhenBuiltAsync();
        Eq("worker: two moves = two builds (the second coalesced behind the first)", field.Rebuilds - rebuilds1, 2);

        // Back at the anchor: the worker's window is the reference, instance for instance.
        CompareRows("worker", field, fx.GetProperty("measured"));
        field.Tick(cp[0].GetDouble(), cp[1].GetDouble(), cp[2].GetDouble(), cf[0].GetDouble(), cf[2].GetDouble(), vfov, aspect);
        int lowN = 0, highN = 0;
        CompareBins(field, fx.GetProperty("measured"), ref lowN, ref highN);
        var (layers, baseN, visible, _) = CheckUndergrowth("worker: ", ug, wantUg, cp);
        // Task 26c: every scatter / undergrowth node carries the hemisphere as its shader term — on the layer the pair
        // lights skip, its material bound to the stage's value.
        var nodes = field.GetChildren().Concat(ug.GetChildren()).OfType<MultiMeshInstance3D>().ToList();
        var bound = World.HemiUniforms.Materials();
        Expect("worker: scatter nodes on the hemisphere layer with a bound term", nodes.Count > 0
               && nodes.All(n => n.Layers == World.HemiUniforms.Layer && n.MaterialOverride is ShaderMaterial sm && bound.Contains(sm)),
               $"{nodes.Count(n => n.Layers != World.HemiUniforms.Layer)} of {nodes.Count} off the layer");
        // Terrain look stage 1: every authored prop node (cone/low and full tier) has its shadows-only twin on the same
        // buffer and material, off the hemisphere layer; the undergrowth casts nothing.
        var propNodes = field.Props.SelectMany(p => new[] { p.LowNode, p.HighNode }).OfType<MultiMeshInstance3D>().ToList();
        Expect("worker: every scatter prop node has its shadow proxy (same multimesh and material, shadows only, no hemisphere layer)",
               propNodes.Count > 0 && propNodes.All(n => Scatter.VegetationShadows.ProxyOf(n) is { } px && px.Multimesh == n.Multimesh
                   && px.MaterialOverride == n.MaterialOverride && (px.Layers & World.HemiUniforms.Layer) == 0
                   && px.CastShadow == GeometryInstance3D.ShadowCastingSetting.ShadowsOnly
                   && n.CastShadow == GeometryInstance3D.ShadowCastingSetting.Off),
               $"{propNodes.Count(n => Scatter.VegetationShadows.ProxyOf(n) is null)} of {propNodes.Count} without a proxy");
        Expect("worker: the undergrowth has no shadow proxy", ug.GetChildren().OfType<MultiMeshInstance3D>()
               .All(n => Scatter.VegetationShadows.ProxyOf(n) is null), "");
        return $"worker[rebuilds={field.Rebuilds - rebuilds0} discarded={field.Discarded - discarded0} drawn={lowN + highN} "
               + $"ug_cells_built={ug.CellsBuilt - built0} ug_layers={layers} ug_base={baseN} ug_drawn={visible} "
               + $"build_ms={field.MaxBuildMs:0.#} mount_ms={field.MaxApplyMs:0.##}]";
    }

    private static void CompareRows(string phase, ScatterField field, JsonElement areas)
    {
        foreach (var a in areas.EnumerateArray())
            foreach (var r in a.GetProperty("rows").EnumerateArray())
            {
                int index = r.GetProperty("index").GetInt32();
                var props = field.Props.Where(p => p.Row == index).OrderBy(p => p.VariantPos).ToList();
                // One variant per row in the fixture: the prop's instance list IS the row's.
                var got = props.SelectMany(p => p.Points).ToList();
                ComparePoints($"{phase} row {index}", got, r.GetProperty("points"));
            }
    }

    private static void CompareBins(ScatterField field, JsonElement areas, ref int lowN, ref int highN)
    {
        foreach (var a in areas.EnumerateArray())
            foreach (var r in a.GetProperty("rows").EnumerateArray())
            {
                int index = r.GetProperty("index").GetInt32();
                foreach (var pr in r.GetProperty("props").EnumerateArray())
                {
                    var p = field.Props.Single(x => x.Row == index && x.VariantPos == pr.GetProperty("variant").GetInt32());
                    var bins = pr.GetProperty("bins");
                    Eq($"row {index} low buffer at the camera", p.LowN, bins.GetProperty("low").GetInt32());
                    Eq($"row {index} full buffer at the camera", p.HighN, bins.GetProperty("high").GetInt32());
                    lowN += p.LowN;
                    highN += p.HighN;
                }
            }
    }

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"{what}: {detail}");
    }

    private static void Eq(string what, long got, long want) => Expect(what, got == want, $"got {got}, expected {want}");
}
