using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Ground;
using AnimaNative.Scene;
using AnimaNative.Terrain;
using Godot;

namespace AnimaNative.World;

/// <summary>Everything the build produced, for the log line and the check.</summary>
public sealed class WorldStats
{
    public AnchorInfo Anchor = AnchorInfo.Origin;
    /// <summary>The fine height tiles loaded at the boot (the browser's 560 m ring round the anchor).</summary>
    public int Tiles;
    /// <summary>
    /// The CDLOD terrain's first frame (the start camera <see cref="WorldBuilder.StartCameraOffset"/> over the anchor, at
    /// <see cref="WorldBuilder.StatsViewportPx"/>): pieces, wet pieces, draws, triangles (Σ cells² · 2); the field line.
    /// </summary>
    public int TerrainPieces, TerrainWet, TerrainDraws, TerrainTriangles;
    public string TerrainField = "";
    public int Locations, Scenes, Buildings, BuildingsCompressed, BuildingVertices, BuildingIndices;
    /// <summary>Placed locations the browser does not mount at all from this view (ring <c>gone</c>).</summary>
    public int LocationsGone;
    /// <summary>The location opened at the boot (the avatar's; its interior fades in) — "" when none.</summary>
    public string OpenLocation = "";
    public int Failures;
    /// <summary>The scene-recipe primitives, drawn and skipped by reason.</summary>
    public RecipeStats Recipe = new();
    /// <summary>The model specs (recipe <c>models[]</c> incl. buildings + world props), per kind.</summary>
    public ModelStats Models = new();
    public int WorldPropRows;
    /// <summary>The per-fragment cuts of the mount (<see cref="CutMaterials"/>): placements cut, surfaces wearing a cut material, surfaces left uncut.</summary>
    public int CutPlacements, CutSurfaces, CutFallbacks;
    /// <summary>
    /// The water (Wasser v2 K-A has no water mesh — a water body is the terrain lifted onto its mirror): painted
    /// water areas with a carved bed, wet tiles drawn with the water variant, water kinds (look rows), wet lattice
    /// points; <see cref="WaterMode"/> "drawn", "none…" or "off: --no-water".
    /// </summary>
    public int WaterTiles, WaterKinds, WaterTexels, WaterAreas;
    public string WaterMode = "none";
    /// <summary>Task 25: waterfalls drawn, prop water sheets made, placements (scene + world props) with a ghost.</summary>
    public int Waterfalls, PropWaterSheets, WaterGhosts;
    /// <summary>The ground surfaces (Task S3b); Mode "plain" = the S1a vertex colour.</summary>
    public GroundStats Ground = new();
    public List<string> Problems { get; } = new();
    /// <summary>§ B5a over every mounted location: locations reported, numbers checked, deviation rows.</summary>
    public int VerifyLocations, VerifyChecked, VerifyRows;

    public int Primitives => Recipe.Primitives;
    public int Skipped => Recipe.Skipped;

    public string WaterSummary() => WaterMode == "drawn"
        ? $"water[areas={WaterAreas} tiles={WaterTiles} kinds={WaterKinds} wet_texels={WaterTexels}]"
        : $"water[{WaterMode}]";

    public string WaterExtrasSummary() => $"water_extras[falls={Waterfalls} prop_sheets={PropWaterSheets} ghosts={WaterGhosts}]";

    public string Summary() =>
        $"{TerrainSummary()} tiles={Tiles} locations={Locations} gone={LocationsGone} scenes={Scenes} "
        + $"open={(OpenLocation.Length > 0 ? OpenLocation : "-")} buildings={Buildings} "
        + $"buildings_meshopt={BuildingsCompressed} building_vertices={BuildingVertices} building_indices={BuildingIndices} "
        + $"primitives={Primitives} skipped={Skipped} ({Recipe.SkipSummary()}) shell_copies={Recipe.ShellCopies} "
        + $"culled_walls={Recipe.CulledWalls} interior_mounted={Recipe.InteriorMounted} {Models.Summary()} world_props={WorldPropRows} {CutSummary()} "
        + $"failures={Failures} anchor=({Anchor.Position().X:0.###},{Anchor.Position().Y:0.###},{Anchor.Position().Z:0.###}) "
        + $"{WaterSummary()} {WaterExtrasSummary()} {Ground.Summary()} {VerifySummary()}";

    public string TerrainSummary() =>
        $"terrain[pieces={TerrainPieces} wet={TerrainWet} draws={TerrainDraws} triangles={TerrainTriangles} {TerrainField}]";

    public string CutSummary() => $"cuts[placements={CutPlacements} surfaces={CutSurfaces} fallbacks={CutFallbacks}]";

    public string VerifySummary() => $"verify[locations={VerifyLocations} checked={VerifyChecked} rows={VerifyRows}]";
}

/// <summary>
/// One built location (the browser's resident TILE): its group in the world (the pick target — every mesh
/// under it answers <see cref="Loc"/>'s id, as <c>tile.group.userData.locationId</c> does), the facts the
/// overview needs about it (centre, footprint width, reading height, whether it can be opened) and whether
/// it is shown open right now. The location is mounted ONCE (shell, outdoor pieces and its interior held at fade 0);
/// opening and closing only move <see cref="Fade"/> (<see cref="WorldBuilder.TickView"/>).
/// </summary>
public sealed class LocationSlot
{
    public required LocationInfo Loc { get; init; }
    /// <summary>Paket 3: the lights without a model (scene <c>lights[]</c>) mounted for this location — mesh-less records.</summary>
    public List<PlacedModel> LightPlacements { get; init; } = new();
    public required Ring Ring { get; set; }
    /// <summary>Task 44: true only after a committed near stage; never published by an invalidated mount.</summary>
    public bool Ready { get; internal set; }
    internal bool Promoting;
    internal List<MeasuredPrimitive> Measured = new();
    /// <summary>The location group, (pos_x, ground datum, pos_z), turned by yaw (<c>tile.group</c>, <c>tile.center</c>).</summary>
    public required Node3D Group { get; set; }
    /// <summary><c>footprintWidth</c> (<c>tile.width</c>).</summary>
    public double Width { get; init; }
    /// <summary>
    /// <c>tile.height</c>: the vertical extent of the building model(s) or of the far-view shell, else the reading
    /// height of <c>buildPlace</c>. A rebuild that places nothing measurable keeps the last measured value.
    /// </summary>
    public double Height { get; set; }
    /// <summary><see cref="Height"/> came from a model or shell, not from the default.</summary>
    public bool HeightMeasured { get; set; }
    /// <summary><c>openable(tile)</c>: an interior exists and the place is a building, a shell area or a ground model.</summary>
    public bool Openable { get; set; }
    /// <summary>The fade TARGET: the open location (the singleton) fades its interior in, every other one out.</summary>
    public bool Open { get; set; }
    /// <summary>The crossfade and occlusion state of the mounted group.</summary>
    public LocationFade Fade { get; init; } = new();
    /// <summary>
    /// <c>tile.levelFilter</c>: the storey the open view shows — view state, 0 at the mount (buildTile), moved by the
    /// level switch (<see cref="WorldBuilder.SetLevel"/>); every storey is mounted, so a switch rebuilds nothing. The
    /// slot lives as long as the world knows the place, so it is also the per-session memory (main.ts
    /// <c>storeyByPlace</c> only bridges a streamed-out tile, which this client does not have yet).
    /// </summary>
    public int LevelFilter { get; set; }
    /// <summary>The storey passes of the mounted location (room groups, slabs, walls, marks, labels, the switch data).</summary>
    public LocationStoreys Storeys { get; init; } = new();
    /// <summary>The § B5a report of the mount (<c>window.__sceneVerify[loc]</c>).</summary>
    public VerifyReport? Verify { get; set; }
    /// <summary>Bumped when the location is dropped; work for it that finishes later is thrown away.</summary>
    internal int Generation;
    /// <summary>The scene's <c>signature</c> at the mount (the 60 s sweep remounts on a change).</summary>
    public string? Signature { get; init; }
    /// <summary>The payload's <c>area_detail</c> (the interior tier of a closed area scene stays low).</summary>
    public bool AreaDetail { get; init; }
    /// <summary>
    /// Every model spec of the mount with what fills it now (the browser's <c>tile.placedModels</c>): the tier swap
    /// replaces the node in place, the re-lift moves it, the cuts belong to the record.
    /// </summary>
    public List<PlacedModel> Placements { get; init; } = new();
    /// <summary>The tier the building model(s) / the dioramas and props show (<c>buildingTierByLoc</c> / <c>interiorTierByLoc</c>).</summary>
    public string BuildingTier { get; set; } = "low";
    public string InteriorTier { get; set; } = "low";
    /// <summary>The far-view shell copies of a place whose building model did not stand at the mount (dropped when one arrives).</summary>
    public List<MeshInstance3D> FarShell { get; init; } = new();
    /// <summary>Counts every change of the meshes under <see cref="Group"/> (tier swap, re-datum): the pick cache follows it.</summary>
    public int MeshVersion { get; set; }
    /// <summary>The room rectangles (<c>tile.roomRects</c>, tile frame, in <c>roomFloors</c> order) the ambience picks from.</summary>
    public List<KeyValuePair<string, RoomRect>> RoomRects { get; init; } = new();
    /// <summary>The payload's <c>corridors[]</c> (the ambience's corridor fallback, <c>corridorAt</c>).</summary>
    public List<SceneCorridor> Corridors { get; init; } = new();
    /// <summary><c>rooms[].ambience</c> by room id (the first block of an id, <c>rooms.find</c>); null = neutral.</summary>
    public Dictionary<string, SceneAmbience?> RoomAmbience { get; init; } = new();
    /// <summary>
    /// The places data of the mount for the figures (E5) and the embodied mode (E7): markers with their lift, lift stops,
    /// stair flights, vertical targets, corridor stands (<see cref="PlaceInventory"/>); re-lifted with the placements.
    /// </summary>
    public PlaceInventory Places { get; init; } = new();
    /// <summary>The payload's <c>problems[]</c> (<c>scenes.get(loc).problems</c>, toasted for the avatar's location).</summary>
    public IReadOnlyList<SceneProblem> Problems { get; init; } = Array.Empty<SceneProblem>();
    /// <summary>The scene recipe of the mount (the figure stands are derived from it again after every re-lift).</summary>
    public ScenePayload? Scene { get; init; }
    /// <summary>The location's rooms as <c>/world/locations?view=3d</c> lists them (<c>tile.loc.rooms</c>): id → name.</summary>
    public IReadOnlyDictionary<string, string> DetailRooms { get; init; } = new Dictionary<string, string>();
    /// <summary>The location's ground room (id and name, <c>is_ground</c> of the same list) — tiles.ts <c>groundRooms</c>.</summary>
    public IReadOnlySet<string> GroundRooms { get; init; } = new HashSet<string>();

    /// <summary>
    /// <c>roomIdOf(tile, raw)</c>: a room id or name → the room's id over the location's rooms; null without a scene,
    /// for an empty name or a room the location does not have.
    /// </summary>
    public string? RoomIdOf(string? raw)
    {
        if (Scene is null || string.IsNullOrEmpty(raw)) return null;
        foreach (var (id, name) in DetailRooms) if (id == raw || name == raw) return id;
        return null;
    }
    /// <summary><c>tile.isBuilding</c> (<c>!map3d.area_model</c>): the huddle lines up in front of a building, rings an area.</summary>
    public bool IsBuilding { get; init; }
    /// <summary>
    /// The tile's figure ground and stands (E5, <see cref="Figures.FigureStands"/>): the ground ladder, the room floors,
    /// centres, sit / lie surfaces, corridor stands; derived by <see cref="WorldBuilder.DeriveStands"/>.
    /// </summary>
    public Figures.FigureStands Stands { get; } = new();
    /// <summary>The swapped (active) navigation of the near mount (plan E2 Task 4); null outside the near ring.</summary>
    public LocationNav? Nav { get; internal set; }
    /// <summary>Task 10: world-placeable room items mounted under <see cref="Group"/> while in the near ring.</summary>
    public ItemsLayer? Items { get; internal set; }
    /// <summary>The world boxes of every placed prop, measured once per <see cref="WorldBuilder.DeriveStands"/>.</summary>
    internal IReadOnlyList<MeasuredPropBox> PropBoxes { get; set; } = Array.Empty<MeasuredPropBox>();
    /// <summary>The navigation outlines of the furniture, measured once per <see cref="WorldBuilder.DeriveStands"/>.</summary>
    internal IReadOnlyList<MeasuredFootprint> NavFootprints { get; set; } = Array.Empty<MeasuredFootprint>();
    /// <summary>The triangles of furniture meshes no GLB template holds (stand-in boxes, split moving parts), by mesh instance.</summary>
    internal Dictionary<ulong, Nav.MeshFaces> OwnFaces { get; } = new();

    /// <summary>
    /// The tile as the figure placement reads it right now (view state + inventory, npcPlacement.ts <c>PlacementTile</c>).
    /// </summary>
    public Figures.PlacementTile PlacementView() => new()
    {
        Frame = Stands.Frame, Width = Width, IsBuilding = IsBuilding, Fade = Fade.Fade, LevelFilter = LevelFilter,
        AlwaysVisibleRooms = Stands.AlwaysVisible, RoomCenters = Stands.RoomCenters, RoomLevels = Stands.RoomLevels,
        RoomFloors = Stands.RoomFloors.ToDictionary(e => e.Key, e => e.Value),
        RoomMarkers = Places.Markers, RoomSitSpots = Stands.SitSpots, RoomLieSpots = Stands.LieSpots,
        Corridors = Figures.FigureStands.CorridorIds(Places),
        GroundRooms = GroundRooms,
    };
}

/// <summary>
/// One model spec of a mounted scene and what fills it (sceneRecipe.ts <c>PlacedSceneModel</c>): the mesh, the grey
/// placeholder or nothing (a missing mesh keeps its record, so a later tier swap can still bring one), the URL it was
/// loaded from, the § A16.9 lift it stands on and its cut materials.
/// </summary>
public sealed class PlacedModel
{
    public required SceneModelSpec Spec { get; init; }
    /// <summary>The node it hangs in (room group, interior, the location group).</summary>
    public required Node3D Parent { get; init; }
    public Node3D? Node { get; set; }
    public string Url { get; set; } = "";
    /// <summary>The URL a swap is loading right now (<c>rec.wantUrl</c>): a newer wish discards an older answer.</summary>
    public string? WantUrl { get; set; }
    public double Lift { get; set; }
    public bool Placeholder { get; set; }
    public CutHandle? Cut { get; set; }
    /// <summary>The texture slots this placement filled (pictures, glass, mirror panes) — <c>rec.slotMats</c>.</summary>
    public SlotHandle? Slots { get; set; }
    /// <summary>The door-prop record when the spec carries <c>door</c> (<c>tile.doorProps</c>).</summary>
    public DoorProp? Door { get; set; }
    /// <summary>The prop light's source in the pool (<c>rec.lightHandle</c>), registered whether or not a mesh stands.</summary>
    public string? LightId { get; set; }
    /// <summary>The placement's water sheets (<c>rec.waterMeshes</c>), made once and moved with every re-lift.</summary>
    public List<MeshInstance3D>? WaterSheets { get; set; }
    /// <summary>Paket 3 D8: the lit windows of a hull placement (null = none).</summary>
    public WindowGlowBinder? Glow { get; set; }
    /// <summary>Paket 5 D5: the tubes of a neon sign (null = the model is no sign).</summary>
    public SignTubes? Signs { get; set; }
    /// <summary>Paket 6: a screen's pictures or a hologram's figure (null = nothing moves).</summary>
    public MotionProps? Motion { get; set; }
    /// <summary>The underwater ghost of the mesh standing now (<c>rec.ghost</c>); null = never in water.</summary>
    public SubmergedGhost? Ghost { get; set; }
    public bool IsBuilding => Spec.Role == "building";
}

/// <summary>
/// Builds the world from an <see cref="IWorldSource"/> — the server online, the fixtures in <c>--check</c>, a
/// payload dump in <c>--offline</c>; all paths run THIS code.
///
///   1. <c>/play/heightfield</c> overview, <c>/play/worldmap</c> (placement) and <c>/world/locations?view=3d</c>
///   2. the anchor (<see cref="Anchor.FromWorld"/> — the browser bench rule)
///   3. the indexed 2 m tiles within <see cref="TileRadiusM"/> of the anchor (<c>HEIGHT_TILE_RADIUS_M</c>)
///   4. the ground material + its water variant (<see cref="GroundSurfaces"/>), then the CDLOD terrain wearing them
///      (<see cref="TerrainLodNode"/> on <see cref="TerrainField"/>: far pyramid from the overview, near pyramid over the
///      loaded tiles, the world frame = <c>world_bounds</c> ± 60 m, the water lifted in the wet program's vertex stage)
///   5. per placed location in reach (<see cref="LocationView"/>): a group at (pos_x, ground, pos_z) turned by
///      +yaw_deg (§ A1.1); its scene recipe mounted ONCE as the browser mounts it — building model(s), outdoor
///      model specs, the outdoor rooms' primitives, the far-view shell of a place without a model, and its
///      interior (primitives of every storey, in the near ring the indoor model specs, in room groups) held at
///      fade 0 until it is opened (<see cref="SetOpen"/>, crossfaded by <see cref="TickView"/>, which also applies
///      the shown storey, <see cref="SetLevel"/>); then its § B5a verify
///   6. the world props of <c>/play/worldmap</c> (§ A9a)
/// </summary>
public sealed partial class WorldBuilder
{
    /// <summary><c>HEIGHT_TILE_RADIUS_M</c> = <c>FOG_FAR_M</c> + 40 (the browser scene's heightTiles.ts).</summary>
    public const double TileRadiusM = HeightTiles.RadiusM;
    private const int SceneConcurrency = 8;
    /// <summary>Keyframe 0 of the bench path, relative to the anchor: where the static tiers are measured from.</summary>
    public static readonly Vector3 StartCameraOffset = new(0, 24, 40);
    /// <summary><c>WORLD_PROP_LOD_SCALE</c> (worldProps.ts): landmarks keep their tiers 3× as far as scatter.</summary>
    public const double WorldPropLodScale = WorldPropMath.LodScale;

    private readonly IWorldSource _source;
    private readonly Action<string> _log;
    private readonly bool _strict;
    private ModelCache _models = null!;
    private RecipeMaterials _materials = null!;
    private SurfaceLibrary? _library;
    internal SurfaceLibrary? Surfaces => _library;

    public WorldHeight? Height { get; private set; }
    /// <summary>The GLB cache of the build (free its templates when the world goes).</summary>
    public ModelCache? Models => _models;
    /// <summary>The <c>/world/locations?view=3d</c> rows of the build (names for the anchor's goto match).</summary>
    public IReadOnlyList<LocationInfo> Details { get; private set; } = Array.Empty<LocationInfo>();
    /// <summary>The <c>/play/worldmap</c> payload the build used (the anchor's fallback snapshot).</summary>
    public JsonElement? FirstMap { get; private set; }
    /// <summary>Parsed entry snapshot of <see cref="FirstMap"/>, built once at boot.</summary>
    public Embody.EntryWorld? FirstEntry { get; private set; }
    /// <summary>The ground surfaces of the build (null = plain material).</summary>
    public GroundSurfaces? Ground { get; private set; }
    /// <summary>The CDLOD terrain of the build (null before <see cref="BuildAsync"/> reached it).</summary>
    public TerrainLodNode? Terrain { get; private set; }
    /// <summary>The viewport height the build's terrain stats are selected at (the live rings follow the real one).</summary>
    public const int StatsViewportPx = 1080;
    /// <summary><c>--plain-ground</c>: the plain one-colour terrain (no layer requests at all).</summary>
    public bool PlainGround { get; init; }
    /// <summary><c>--no-water</c>: no lift, no water variant (the browser bench's <c>&amp;water=0</c>).</summary>
    public bool NoWater { get; init; }
    /// <summary>
    /// The § B5a log: true = the full table per mounted location (the browser's <c>?verify=1</c>; always in
    /// <c>--check</c>, <c>--verify</c> in play), false = only a location with deviations is logged.
    /// </summary>
    public bool VerifyFull { get; init; }

    private readonly Dictionary<string, LocationSlot> _slots = new();
    /// <summary>Every placed location id the world has taken in (built or out of reach) — main.ts <c>places</c>.</summary>
    private readonly HashSet<string> _known = new();
    /// <summary>The stream points of the build (avatar, anchor): the rings of revealed locations are measured from them.</summary>
    private List<(double X, double Z)> _points = new();
    private Node3D? _places;
    private Vector3 _tierCamera;
    /// <summary>The avatar's lock verdicts the marks wear (<see cref="SetLocks"/>).</summary>
    private LockState _locks = LockState.None;

    /// <summary>The built locations by id (the browser's resident tiles). Filled by <see cref="BuildAsync"/>.</summary>
    public IReadOnlyDictionary<string, LocationSlot> Slots => _slots;

    /// <summary>A location group left the world (<see cref="DropVanished"/>; the pick cache drops its entry).</summary>
    public event Action<LocationSlot>? Dropped;

    /// <param name="strict">true in <c>--check</c>: any failure aborts; online a broken location is logged and skipped.</param>
    public WorldBuilder(IWorldSource source, Action<string> log, bool strict)
    {
        _source = source;
        _log = log;
        _strict = strict;
        VerifyFull = strict;
    }

    /// <summary>
    /// The world data the start fetches before anything is built (main.ts: <c>Promise.all(getLocations3d,
    /// getWorldMap, getSurfaceTextures)</c> — here the heightfield, the worldmap and the location details; the
    /// surface library follows with the ground). One unit, so a retry repeats all three.
    /// </summary>
    public sealed record BootData(HeightfieldOverview Overview, JsonElement Map, JsonElement Locations);

    /// <summary>
    /// The boot's view of the build: <see cref="Stage"/> hears <c>world</c> (the boot data is in), <c>scenes</c>
    /// (every scene recipe of the start ring is fetched) and <c>tiles</c> (the start ring and the world props
    /// stand) — both only for the own place with <see cref="OwnPlaceFirst"/>; <see cref="Bootstrap"/> wraps the boot data fetch (the
    /// client's retry with its title notes);
    /// <see cref="Locations3d"/> replaces the plain details request (the client's conditional cache).
    /// </summary>
    public sealed class BuildHooks
    {
        public Action<string>? Stage { get; init; }
        public Func<Func<Task<BootData>>, Task<BootData>>? Bootstrap { get; init; }
        public Func<Task<JsonElement>>? Locations3d { get; init; }
        /// <summary>The boot's world map (main.ts <c>api.getWorldMap(showAll)</c>: the stored start view); default the source's.</summary>
        public Func<Task<JsonDocument>>? WorldMap { get; init; }
        /// <summary>The map is there and <see cref="Height"/> stands: what needs no place starts here (clips, figures).</summary>
        public Action<JsonElement>? MapReady { get; init; }
        /// <summary>
        /// The live start: <see cref="BuildAsync"/> comes back as soon as the own place stands (the avatar's, or the one the
        /// start looks at). <c>scenes</c> then means that its recipe is there, <c>tiles</c> that it stands; the recipes and models
        /// of the other places and the world props follow in <see cref="Filled"/>.
        /// </summary>
        public bool OwnPlaceFirst { get; init; }
    }

    /// <summary>Completes when the start ring and the world props stand (or the world has gone) and the stats are final.</summary>
    public Task Filled { get; private set; } = Task.CompletedTask;

    /// <summary>The boot data, the three requests at once (one failure fails the unit).</summary>
    public async Task<BootData> FetchBootDataAsync(Func<Task<JsonElement>>? locations3d = null,
                                                   Func<Task<JsonDocument>>? worldMap = null)
    {
        var hf = Fetch(_source.GetHeightfieldAsync(), root => HeightfieldOverview.Parse(root));
        var map = Fetch(worldMap is not null ? worldMap() : _source.GetWorldMapAsync(), root => root.Clone());
        var loc = locations3d is not null ? locations3d() : Fetch(_source.GetLocations3dAsync(), root => root.Clone());
        await Task.WhenAll(hf, map, loc);
        return new BootData(hf.Result, map.Result, loc.Result);

        static async Task<T> Fetch<T>(Task<JsonDocument> request, Func<JsonElement, T> take)
        {
            using var doc = await request;
            return take(doc.RootElement);
        }
    }

    public async Task<WorldStats> BuildAsync(Node3D root, string? gotoQuery, BuildHooks? hooks = null)
    {
        var stats = new WorldStats();
        var boot = hooks?.Bootstrap is { } wrap
            ? await wrap(() => FetchBootDataAsync(hooks.Locations3d, hooks.WorldMap))
            : await FetchBootDataAsync(hooks?.Locations3d, hooks?.WorldMap);
        var overview = boot.Overview;
        var mapRoot = boot.Map;
        var locations = LocationInfo.ParseList(mapRoot);
        var details = LocationInfo.ParseList(boot.Locations);
        Details = details;
        FirstMap = mapRoot;
        FirstEntry = Embody.EntryWorld.Parse(mapRoot);
        hooks?.Stage?.Invoke("world");
        _log($"heightfield {overview.Grid.Cols}x{overview.Grid.Rows} step {overview.Grid.Step} m, "
             + $"{overview.TileIndex.Count} indexed tiles; worldmap {locations.Count} locations, "
             + $"view=3d {details.Count}");

        stats.Anchor = Anchor.FromWorld(mapRoot, details, overview.Grid, gotoQuery);
        _log($"anchor {stats.Anchor.Position()} ({stats.Anchor.Source}{(stats.Anchor.LocationId is { } id ? ", " + id : "")})");

        var height = Height = new WorldHeight(overview);
        hooks?.MapReady?.Invoke(mapRoot);

        // The view: the avatar opens its location, the stream points are its position and the camera focus.
        var avatar = AvatarOf(mapRoot, locations);
        var anchorXZ = (X: (double)stats.Anchor.X, Z: (double)stats.Anchor.Z);
        var points = new List<(double X, double Z)>();
        if (avatar.Pos is { } ap) points.Add(ap);
        points.Add(anchorXZ);
        _points = points;
        var placed = locations.Where(l => l.IsPlaced).ToList();
        stats.Locations = placed.Count;
        _residencyStats = stats;
        InitResidency(mapRoot, stats.Anchor.LocationId);
        root.TreeExiting += StopResidency;
        foreach (var loc in placed) { _known.Add(loc.Id); _residentPlaces[loc.Id] = loc; }
        SyncStreamPins();
        var jobs = placed.Where(loc => SceneView.RingFor(LocationView.PlaceDistance(loc, _points), Ring.Gone,
                                    IsPinned(loc.Id), LocationView.FogFarM) != Ring.Gone)
                         .OrderBy(loc => LocationView.PlaceDistance(loc, _points)).ToList();
        stats.LocationsGone = placed.Count - jobs.Count;
        // The recipes and the surface library come while the ground is made, the own place's recipe first. A failed recipe
        // stays uncached for the driver's bounded retry; one still under way is joined by the mount that needs it
        // (SceneLibrary.Request).
        var ownIds = OwnPlaces();
        var gate = new SemaphoreSlim(SceneConcurrency);
        var ownRecipes = PrimeScenes(jobs.Where(loc => ownIds.Contains(loc.Id)), gate, stats);
        var otherRecipes = PrimeScenes(jobs.Where(loc => !ownIds.Contains(loc.Id)), gate, stats);
        var files = new SurfaceFiles(_source);
        var surfaces = SurfaceLibrary.LoadAsync(files, _log);

        var keys = height.IndexedTilesNear(stats.Anchor.Position().X, stats.Anchor.Position().Z, TileRadiusM);
        foreach (var batch in HeightTiles.TileBatches(keys))
        {
            using var tileDoc = await _source.GetHeightTilesAsync(batch);
            height.AddTiles(HeightTile.ParseBatch(tileDoc.RootElement));
        }

        // The ground surfaces first (the material and its water variant), then the CDLOD terrain that wears them: the
        // water lift, the wet program and the water mip cap exist only when the variant does (else every piece is the
        // dry program on its bed — the old "wet tile back to its bed").
        stats.Ground = await DressGround(null, height, stats.Anchor, files);
        stats.Tiles = height.Tiles.Count;
        var water = !NoWater && !PlainGround && Ground?.WaterMaterial is not null ? height.WaterRaster() : null;
        using (var generation = (_source as AnimaApi)?.Measurements.Time("terrain", "generate"))
        {
            var field = TerrainField.Build(height, stats.Anchor.X, stats.Anchor.Z, water,
                                           TerrainField.ExtentOf(Overview.OverviewControl.WorldBoundsOf(mapRoot)),
                                           rowOfKind: water is not null ? Ground!.WaterRowOfKind : null);
            var terrain = Terrain = new TerrainLodNode(field, _log);
            root.AddChild(terrain);
            terrain.SetMaterials(Ground?.Material, Ground?.WaterMaterial);
            var startEye = stats.Anchor.Position() + StartCameraOffset;
            var first = field.Select(startEye.X, startEye.Y, startEye.Z, TerrainField.PixelScale(StatsViewportPx, Ui.OverviewCamera.FovDeg));
            stats.TerrainPieces = first.Nodes;
            stats.TerrainWet = first.Wet.Count;
            stats.TerrainDraws = first.Draws;
            stats.TerrainTriangles = first.Triangles;
            stats.TerrainField = $"{field.Summary()} cover={field.Coverage(first):0.######}";
            _log($"terrain: {stats.Tiles} tiles loaded; {stats.TerrainSummary()} (start camera, {StatsViewportPx} px)");
            ApplyWaterOutcome(stats, height);
            // The water beside the terrain's own (Task 25): the falls of the painted rivers; the ghosts follow the water switch.
            SubmergedGhost.Off = NoWater;
            stats.Waterfalls = RebuildWaterfalls(root);

        }
        _library = await surfaces;
        _models = new ModelCache(_source, _log);
        _materials = new RecipeMaterials(_library);

        var camera = _tierCamera = _viewCamera = stats.Anchor.Position() + StartCameraOffset;
        _heightRevision = height.Revision;

        var places = _places = new Node3D { Name = "Locations" };
        root.AddChild(places);
        // The engine's one light pool and the mirror passes, shared by every mount (createPropLightPool, MIRROR_OPTS).
        PropLights = new PropLightPool();
        if (LightSeed is { } seed) PropLights.Seed(seed);
        root.AddChild(PropLights);
        Mirrors = new MirrorPanes();
        root.AddChild(Mirrors);
        await ownRecipes;
        if (hooks?.OwnPlaceFirst != true) await otherRecipes;
        hooks?.Stage?.Invoke("scenes");
        TickStreamRings();
        if (hooks?.OwnPlaceFirst == true)
        {
            CreateWorldProps(root, mapRoot, height);
            await OwnPlaceStands();
            hooks.Stage?.Invoke("tiles");
            Filled = FillLive();
            return stats;
        }
        await FillAsync(() =>
        {
            CreateWorldProps(root, mapRoot, height);
            return WorldProps!.TickAsync(camera);
        }, stats);
        files.Release();
        hooks?.Stage?.Invoke("tiles");
        return stats;

        async Task FillLive()
        {
            try
            {
                var props = WorldProps!.TickAsync(camera);
                await otherRecipes;
                await FillAsync(() => props, stats);
            }
            catch (Exception e) { _log($"the rest of the start ring failed: {e}"); }
            finally { files.Release(); }
        }
    }

    /// <summary>The avatar's place, the opened one and the one the start looks at; not where a journey leads.</summary>
    private HashSet<string> OwnPlaces()
        => _streamPins.Where(p => p.Key != "travel").Select(p => p.Value).OfType<string>().ToHashSet(StringComparer.Ordinal);

    /// <summary>The current pass of every own place (<see cref="OwnPlaces"/>) has ended; a place
    /// that failed is retried later and holds nobody up.</summary>
    private async Task OwnPlaceStands()
    {
        foreach (var id in OwnPlaces())
            while (Residency.HasJob(id)) await Residency.CurrentJob(id);
    }

    /// <summary>What the start waits for, or what follows it (<see cref="BuildHooks.OwnPlaceFirst"/>): the start ring, the world
    /// props, the final numbers.</summary>
    /// <param name="props">Asked for once the places stand: the first pass of the world props (a live start has it under way).</param>
    private async Task FillAsync(Func<Task> props, WorldStats stats)
    {
        await WhenResidencyIdle();
        await SnapshotLocationModels(stats);
        await props();
        if (_residencyStopped) return;
        stats.WorldPropRows = WorldProps!.Records.Count;
        WorldProps.Stats.Culled = WorldProps.Records.Values.Count(r => r.Tier == 2);
        lock (stats) Merge(stats.Models, WorldProps.Stats);
        _log($"recipe: {stats.Recipe.Primitives} primitives drawn ({stats.Recipe.Plates} plates, {stats.Recipe.Walls} walls, "
             + $"{stats.Recipe.Extras} extras; {stats.Recipe.ShellCopies} far-shell copies), {stats.Recipe.Skipped} skipped "
             + $"({stats.Recipe.SkipSummary()}); surfaces {_library!.Loaded} loaded / {_library.Failed} failed; "
             + $"{_materials.Count} materials");
        _log($"models: {stats.Models.Summary()}; {_models.Loaded} GLBs loaded ({_models.Bytes / 1048576.0:0.0} MiB), "
             + $"{_models.Failed} failed, {_models.Neutralized} materials' metalness neutralised; {stats.CutSummary()}");
        (stats.PropWaterSheets, stats.WaterGhosts) = WaterParts;
        _log($"water: {stats.WaterSummary()} {stats.WaterExtrasSummary()}");
        _residencyStats = new WorldStats(); // Boot accounting is a snapshot; live churn has its own ledger.
    }

    /// <summary>The avatar's row: location (opened), room (its storey) and position (a stream point).</summary>
    private static (string? LocationId, string? RoomId, (double X, double Z)? Pos) AvatarOf(
        JsonElement map, List<LocationInfo> locations)
    {
        var name = Json.Str(map, "avatar");
        if (name.Length == 0) return (null, null, null);
        foreach (var c in Json.Arr(map, "characters"))
        {
            if (Json.Str(c, "name") != name) continue;
            var loc = Json.Str(c, "location_id");
            (double, double)? pos = null;
            if (c.TryGetProperty("pos", out var p) && p.ValueKind == JsonValueKind.Object
                && Json.NumOrNull(p, "x") is double x && Json.NumOrNull(p, "z") is double z)
                pos = (x, z);
            else if (locations.FirstOrDefault(l => l.Id == loc) is { IsPlaced: true } row)
                pos = (row.PosX!.Value, row.PosZ!.Value);
            return (loc.Length > 0 ? loc : null, Json.Str(c, "room_id"), pos);
        }
        return (null, null, null);
    }

    /// <summary>
    /// The ground surfaces. Never fatal: any failure keeps the plain material and is logged (and reported in
    /// <see cref="GroundStats.Reason"/>), online and in <c>--check</c> alike.
    /// </summary>
    private async Task<GroundStats> DressGround(Node3D? terrain, WorldHeight height, AnchorInfo anchor, SurfaceFiles files)
    {
        var (stats, ground) = await DressGroundAsync(_source, terrain, height, anchor, _log, PlainGround, !NoWater, files);
        Ground = ground;
        return stats;
    }

    /// <summary>The one ground step (also driven directly by the check's fallback cases, which hand a <paramref name="terrain"/>
    /// whose geometry children get the material; the CDLOD terrain takes it through <see cref="TerrainLodNode.SetMaterials"/>).</summary>
    public static async Task<(GroundStats Stats, GroundSurfaces? Ground)> DressGroundAsync(
        IWorldSource source, Node3D? terrain, WorldHeight height, AnchorInfo anchor, Action<string> log, bool plain,
        bool water = true, SurfaceFiles? files = null)
    {
        if (plain) return (new GroundStats { Reason = "--plain-ground" }, null);
        try
        {
            var ground = await GroundSurfaces.LoadAsync(source, height, anchor.X, anchor.Z, log, water, files: files);
            if (terrain is not null) ground.ApplyTo(terrain.GetChildren().OfType<GeometryInstance3D>());
            return (ground.Stats, ground);
        }
        catch (Exception e)
        {
            log($"ground surfaces failed, keeping the plain material: {e.Message}");
            return (new GroundStats { Reason = e.Message }, null);
        }
    }

    /// <summary>
    /// A ground built again during play (a new <c>terrain_sig</c>, a mask re-index): it replaces the standing one on the
    /// terrain's programs (its water variant comes with the next field rebuild that carries water).
    /// </summary>
    public void ReplaceGround(GroundSurfaces ground)
    {
        Ground = ground;
        Terrain?.SetMaterials(ground.Material, ground.WaterMaterial);
        Waterfalls?.Rebuild(ground.Catalog);
        if (WaterExtrasSuppressed) ground.WaterMaterial?.SetShaderParameter("tw_ripple_on", 0f);
        foreach (var slot in _slots.Values)
            if (slot.Ring == Ring.Near) RequestNavBake(slot);
    }

    /// <summary>What became of the water: drawn by the wet program, or why not.</summary>
    private void ApplyWaterOutcome(WorldStats stats, WorldHeight height)
    {
        int wetTiles = height.Tiles.Count(t => t.Water is { } w && w.Wet > 0);
        if (NoWater) { stats.WaterMode = "off: --no-water"; return; }
        if (wetTiles == 0) { stats.WaterMode = "none"; return; }
        if (PlainGround) { stats.WaterMode = "none: plain ground"; return; }
        if (Ground?.WaterMaterial is null) { stats.WaterMode = "none: water variant unavailable"; return; }
        stats.WaterMode = "drawn";
        stats.WaterTiles = wetTiles;
        stats.WaterKinds = Ground.Stats.WaterKinds;
        stats.WaterTexels = height.Tiles.Sum(t => t.Water?.Wet ?? 0);
        stats.WaterAreas = Ground.Stats.WaterAreas;
    }

    /// <summary>
    /// The scene recipes of these locations, as many at a time as the <paramref name="gate"/> lets through: id → the
    /// payload (null for a 404). A failed request is counted and logged here (online) and has no entry.
    /// </summary>
    private async Task PrimeScenes(IEnumerable<LocationInfo> locs, SemaphoreSlim gate, WorldStats stats)
    {
        await Task.WhenAll(locs.Select(async loc =>
        {
            await gate.WaitAsync();
            try { await _scenes.Request(loc.Id); }
            catch (Exception e)
            {
                stats.Failures++;
                stats.Problems.Add($"{loc.Id}: {e.Message}");
                _log($"location {loc.Id} ({loc.Name}) failed: {e.Message}");
            }
            finally { gate.Release(); }
        }));
    }

    /// <summary>
    /// Task 44 gone→far: build a detached shell at low/low, including building and outdoor model records,
    /// recipe primitives on every storey, room groups, labels and world-frame boundary marks. Indoor model
    /// records and door overlays belong to MountDetailAsync. The caller checks alive before publishing this
    /// shell and releases the entire ownership ledger on rollback; this method also releases a partial build
    /// on exceptions. Opening only sets the crossfade target, while readiness belongs to the near commit.
    /// </summary>
    private async Task<LocationSlot> BuildShellAsync(LocationInfo loc, ScenePayload scene, WorldHeight height,
                                                    WorldStats stats, bool wantOpen, Func<bool> alive)
    {
        const Ring ring = Ring.Far;
        stats.Scenes++;
        if (Math.Abs(scene.K - 1) > 1e-9)
            _log($"location {loc.Id}: scene k={scene.K} (contract says 1) — drawn unscaled");

        double x = loc.PosX!.Value, z = loc.PosZ!.Value;
        double datum = height.GroundAt(x, z);
        var group = new Node3D
        {
            Name = $"Loc_{loc.Id}",
            Position = new Vector3((float)x, (float)datum, (float)z),
            Rotation = new Vector3(0, (float)(loc.YawDeg * Math.PI / 180.0), 0),
        };
        group.SetMeta("location_id", loc.Id);

        var (isBuilding, natureSite) = LocationView.Kind(loc);
        var buildings = scene.Models.Where(m => m.Role == "building").ToList();
        bool shellArea = scene.AreaDetail || buildings.Any(m => m.Display == "shell_area");
        bool groundModel = buildings.Any(m => m.Display == "ground");
        bool hasInterior = SceneView.HasInterior(scene.Plates.Count, scene.FloorPlanCount, scene.Walls.Count, scene.Extras.Count,
                                                 scene.MarkerCount, scene.Models.Select(m => m.Role));
        // openable(tile) + the singleton: only the location the caller opens fades in.
        bool openable = SceneView.Openable(hasInterior, isBuilding, shellArea, groundModel);
        bool open = wantOpen && openable;
        if (open) stats.OpenLocation = loc.Id;
        const int levelFilter = 0;
        var outdoor = LocationView.OutdoorRoomIds(scene);

        double width = LocationView.FootprintWidth(loc);
        const string buildingTier = "low", interiorTier = "low";
        // Everything this place will show is asked for at once, not piece by piece: the far editions the shell stands on, and
        // on its way to the near ring also the editions its next step mounts (MountDetailAsync, SwapTierAsync).
        RequestModels(group, buildings, buildingTier);
        if (Residency.Target(loc.Id) == Ring.Near)
        {
            RequestModels(group, buildings, LocationView.BuildingTier(Ring.Near, _viewCamera.DistanceTo(group.Position), width));
            RequestModels(group, scene.Models.Where(m => m.Role != "building"), LocationView.InteriorTier(Ring.Near, scene.AreaDetail, open));
        }
        var models = new ModelStats();
        var fade = new LocationFade { ShellArea = shellArea };
        var interior = hasInterior ? new Node3D { Name = "Interior" } : null;
        if (interior is not null) group.AddChild(interior);
        fade.Interior = interior;
        // The room groups (mountShell step 5): an outdoor / always-visible room off the tile, every other one in the
        // interior group; the first entry of an id wins (as roomLevel does).
        var storeys = new LocationStoreys
        {
            Buttons = StoreyView.HasLevelSwitch(scene.Levels) ? StoreyView.SwitchButtons(scene.Levels) : new List<LevelButton>(),
            Elevator = StoreyView.ElevatorAnchor(scene.Extras),
            StoreyM = scene.StoreyM,
            FloorY = scene.FloorYOrNull,
            HasBasement = StoreyView.HasBasement(scene.Levels),
        };
        var placements = new List<PlacedModel>();
        // Paket 3: the lights without a model (scene lights[]) of this mount — records without a mesh, owned like placements.
        var lightRecs = new List<PlacedModel>();
        try
        {
            foreach (var r in scene.Rooms)
            {
                if (storeys.Rooms.ContainsKey(r.RoomId)) continue;
                bool od = outdoor.Contains(r.RoomId);
                var parentNode = od ? group : interior;
                if (parentNode is null) continue;   // no interior: nothing would ever hang in it
                var node = new Node3D { Name = "Room_" + NodeName(r.RoomId) };
                parentNode.AddChild(node);
                storeys.Rooms[r.RoomId] = new LocationStoreys.RoomGroup(r.RoomId, node, r.Level, od);
            }
            // parentFor(room) of mountModels: the room's group, else the tile for an outdoor spec, else the interior.
            Node3D? ParentFor(string roomId, bool isOut)
                => roomId.Length > 0 && storeys.Rooms.TryGetValue(roomId, out var rg) ? rg.Node : isOut ? group : interior;
            var verify = new SceneVerifier();

            // ── Building model(s): all mounted; a fading one is a roof part, its cutouts (a kept plan hull / ground model,
            //    or any building spec that carries them) open with the fade. ──
            bool solidBuildingPlaced = false;
            Aabb? buildingBox = null;
            foreach (var spec in buildings)
            {
                var node = await SceneModels.PlaceAsync(_models, spec, buildingTier, "building", group, 0, models, _materials, alive, DistanceOf(group, spec));
                var rec = new PlacedModel
                {
                    Spec = spec, Parent = group, Node = node, Url = ModelVariants.PickModelVariant(spec, buildingTier),
                    Placeholder = node is not null && SceneModels.IsPlaceholder(node),
                };
                placements.Add(rec);
                if (node is null) continue;
                if (!spec.RoofOnly) solidBuildingPlaced = true;
                var nb = ModelPlacement.Measure(node, Transform3D.Identity);
                buildingBox = buildingBox is { } bb ? bb.Merge(nb) : nb;
                ApplyBuildingModel(group, fade, rec);
                if (spec.Display != "ground" && !spec.PlanHull && open) models.Faded++;
                if (rec.Url.Length > 0 && (await _models.GetAsync(rec.Url)) is { } t)
                {
                    stats.Buildings++;
                    if (t.Compressed) stats.BuildingsCompressed++;
                    stats.BuildingVertices += t.Counts.Vertices;
                    stats.BuildingIndices += t.Counts.Indices;
                }
            }

            // ── The other specs: outdoor ones off the tile; indoor ones into their room groups (near ring, every storey). ──
            var jobs = new List<Task>();
            foreach (var spec in scene.Models.Where(m => m.Role != "building"))
            {
                bool isOut = LocationView.IsOutdoor(scene, spec.RoomId);
                if (!isOut)
                {
                    // mountDetail runs for the near ring only; its parentFor(room) is the room group or the interior.
                    models.Interior++;
                    continue;
                }
                var parent = ParentFor(spec.RoomId, isOut)!;
                double lift = GroundLift(group, spec, height, datum);
                var rec = new PlacedModel { Spec = spec, Parent = parent, Url = ModelVariants.PickModelVariant(spec, interiorTier), Lift = lift };
                placements.Add(rec);
                jobs.Add(PlaceAndRecord(rec));
            }
            await Task.WhenAll(jobs);

            async Task PlaceAndRecord(PlacedModel rec)
            {
                var node = await SceneModels.PlaceAsync(_models, rec.Spec, interiorTier, SceneModels.KindOf(rec.Spec), rec.Parent,
                                                        rec.Lift, models, _materials, alive, DistanceOf(group, rec.Spec));
                rec.Node = node;
                rec.Placeholder = node is not null && SceneModels.IsPlaceholder(node);
                if (node is not null && !rec.Placeholder)
                {
                    // The moving parts first (they become meshes of their own), then the texture slots (fillSlots): the cuts
                    // below clone what they find, slot materials included.
                    rec.Motion = MotionProps.Apply(node, rec.Spec.Motion);
                    rec.Slots = FillSlots(node, rec.Spec);
                    rec.Signs = SignTubes.Apply(node);
                    // A door prop joins the swing list (registerDoorProp) — its leaf hangs in its pivot, shut.
                    rec.Door = DoorProps.Register(scene, rec.Spec, node);
                }
                // The depth cut (also on a stand-in box) and the room clip (meshes only), after the node hangs in place.
                if (node is not null) rec.Cut = CutPlacement(group, rec);
            }
            // The prop lights (reliftPlacement): every non-building record with a light, whether a mesh stands or not, at its
            // base anchor through its parent's frame plus the light's own offset; keyed to its room unless outdoors.
            foreach (var rec in placements)
                if (!rec.IsBuilding && rec.Spec.Light is { } light && PropLights is { } pool)
                {
                    var roomKey = rec.Spec.RoomId.Length > 0 && !LocationView.IsOutdoor(scene, rec.Spec.RoomId) ? $"{loc.Id}:{rec.Spec.RoomId}" : "";
                    rec.LightId = pool.Register(light, LightPosition(group, rec), roomKey, LightFrame(group, rec));
                }
            // Paket 3 (v24): the outdoor lights without a model, through the very placement frame of a prop light; the indoor
            // ones are mounted with the near detail (MountDetailAsync), like indoor props.
            foreach (var spec in scene.Lights.Where(l => LocationView.IsOutdoor(scene, l.RoomId)))
            {
                var rec = new PlacedModel { Spec = spec, Parent = ParentFor(spec.RoomId, true)!, Lift = GroundLift(group, spec, height, datum) };
                lightRecs.Add(rec);
                if (PropLights is { } pool) rec.LightId = pool.Register(spec.Light!, LightPosition(group, rec), "", LightFrame(group, rec));
            }
            foreach (var rec in placements)
                if (rec.Cut is { } h)
                {
                    stats.CutPlacements++;
                    stats.CutSurfaces += h.Entries.Count;
                    stats.CutFallbacks += h.Fallbacks;
                }

            // ── Recipe primitives by layer: outdoor rooms, the interior, the far-view shell of a modelless place. ──
            bool farShell = !solidBuildingPlaced
                            && SceneView.FarShellSource(isBuilding, natureSite, scene.AreaDetail, false,
                                                        scene.Plates.Count, scene.Walls.Count) == "recipe";
            var kinds = scene.Plates.Select(p => p.TextureKind).Concat(scene.Walls.Select(w => w.TextureKind))
                             .Concat(scene.Extras.Select(e => e.TextureKind)).Where(k => k.Length > 0).Append("floor");
            await _library!.PreloadAsync(kinds);
            if (!alive()) throw new OperationCanceledException("Residency shell invalidated");
            var (layers, rs) = RecipeMeshes.Build(scene, new RecipeView(open, levelFilter, farShell), _materials, "Recipe");
            foreach (var piece in layers.Pieces)
            {
                // Every non-outdoor piece implies an interior (hasInterior counts plates, walls and extras).
                var parent = ParentFor(piece.Unit.Room, piece.Unit.Outdoor) ?? group;
                parent.AddChild(piece.Mesh);
                if (piece.Unit.Outdoor) fade.OutdoorCull.Add(piece.Mesh);
                storeys.Add(piece);
            }
            foreach (var m in layers.Shell)
            {
                group.AddChild(m);
                fade.RoofParts.Add(m);
            }
            // The overlays: door marks (a building's thresholds, near ring — buildDoorMarks), boundary marks (every
            // resident, world frame — buildBoundaryMarks), the room names (not on an area location).
            var frame0 = new TileFrame(new Overview.Vec3(x, datum, z), group.Rotation.Y);
            storeys.BuildBoundaryMarks(loc.Id, frame0, scene, height.GroundAt);
            if (!StoreyView.AreaLocation(natureSite, isBuilding, scene.AreaDetail, scene.Models))
                AddRoomLabels(storeys, scene, DetailRooms(loc.Id));
            // tile.height: the building model(s) measured (a roof-only part together with the rest, as
            // `box.expandByObject(tile.shell)` reads it), else the far shell, else buildPlace's reading height.
            double? measured = buildingBox is { } box && box.Size.Y > 0 ? box.Size.Y : null;
            if (measured is null && farShell)
            {
                Aabb? shellBox = null;
                foreach (var m in layers.Shell)
                    if (m.Mesh is { } mesh)
                    {
                        var b = m.Transform * mesh.GetAabb();
                        shellBox = shellBox is { } sb ? sb.Merge(b) : b;
                    }
                if (shellBox is { } sh && sh.Size.Y > 0) measured = sh.Size.Y;
            }

            // ── § B5a: every mounted primitive and placement against its spec, in the tile frame. ──
            var frame = group.Transform;
            var origin = new Overview.Vec3(group.Position.X, group.Position.Y, group.Position.Z);
            double yaw = group.Rotation.Y;
            foreach (var mp in layers.Measured)
                verify.Primitive(mp.Name, WorldBox(mp.Local, frame), origin, yaw, mp.Targets);
            verify.Total = placements.Count;
            foreach (var rec in placements) VerifyPlacement(verify, rec.Spec, rec.Node, rec.Lift, group, origin, yaw);
            var report = verify.Report(loc.Id);
            LogVerify(report);

            fade.Collect(group);
            // The placements' water LAST (sceneRecipe.ts: after the clip and the cut, which clone what they traverse): the
            // sheets in their parents, the ghosts of whatever stands under a mirror.
            var raster = height.WaterRaster();
            foreach (var rec in placements) RefreshPlacementWater(group, rec, raster);
            int sheets = placements.Sum(r => r.WaterSheets?.Count ?? 0), ghosts = placements.Count(r => r.Ghost is not null);
            if (sheets > 0 || ghosts > 0)
                _log($"location {loc.Id} ({loc.Name}): {sheets} prop water sheet(s) "
                     + $"[{string.Join(", ", placements.Where(r => r.WaterSheets is { Count: > 0 }).Select(r => $"{r.Spec.Id} storey {r.Spec.Level}"))}], "
                     + $"{ghosts} underwater ghost(s)");
            storeys.Apply(levelFilter, 0, openable, fade);
            storeys.ApplyLocks(_locks, loc.Id);
            lock (stats)
            {
                stats.Recipe.Add(rs);
                Merge(stats.Models, models);
                stats.VerifyLocations++;
                stats.VerifyChecked += report.Checked;
                stats.VerifyRows += report.Rows.Count;
            }
            var places = PlaceInventory.Compose(scene, frame0, DetailRooms(loc.Id), height.GroundAt);
            if (VerifyFull) _log($"location {loc.Id} ({loc.Name}) {PlacesSummary(places, scene.Problems)}");
            if (rs.Primitives > 0 || open)
                _log($"location {loc.Id} ({loc.Name}): ring={ring.ToString().ToLowerInvariant()}{(open ? $" OPEN storey {levelFilter}" : "")}"
                     + $"{(farShell ? " far-shell" : "")} — {rs.Primitives} primitives, skipped {rs.SkipSummary()}, "
                     + $"interior mounted {rs.InteriorMounted}; {models.Summary()}");
            var slot = new LocationSlot
            {
                Loc = loc, Ring = ring, Group = group, Width = width, Openable = openable, Open = open,
                Scene = scene, IsBuilding = isBuilding, Measured = layers.Measured,
                Height = measured ?? Overview.EventPinRule.DefaultPlaceHeight(isBuilding, natureSite, LocationView.DetectStyle(loc)),
                HeightMeasured = measured is not null,
                Fade = fade, LevelFilter = levelFilter, Verify = report, Storeys = storeys,
                Signature = scene.Signature, AreaDetail = scene.AreaDetail, Placements = placements, LightPlacements = lightRecs,
                BuildingTier = buildingTier, InteriorTier = interiorTier, FarShell = layers.Shell.ToList(),
                RoomRects = StoreyView.RoomHulls(scene).Select(h => (h.Key, Rect: Ambience.RoomRectOf(h.Value)))
                                      .Where(r => r.Rect is not null).Select(r => new KeyValuePair<string, RoomRect>(r.Key, r.Rect!.Value)).ToList(),
                Corridors = scene.Corridors.ToList(),
                DetailRooms = DetailRooms(loc.Id),
                GroundRooms = DetailGroundRooms(loc.Id),
                RoomAmbience = scene.Rooms.GroupBy(r => r.RoomId).ToDictionary(g => g.Key, g => g.First().Ambience),
                // mountShell's places part (markers, lift stops, flights, vertical targets, corridor stands) in the frame
                // the group stands in now; the re-datum carries it (Redatum → PlaceInventory.Relift).
                Places = places,
                Problems = scene.Problems.ToList(),
            };
            DeriveStands(slot);
            return slot;
        }
        catch
        {
            foreach (var rec in placements) ReleasePlacement(rec);
            foreach (var rec in lightRecs) ReleasePlacement(rec);
            if (GodotObject.IsInstanceValid(group))
            {
                if (Mirrors is { } mirrors && GodotObject.IsInstanceValid(mirrors)) mirrors.DetachUnder(group);
                group.Free();
            }
            if (storeys.BoundaryMarks is { } marks && GodotObject.IsInstanceValid(marks)) marks.Free();
            throw;
        }
    }

    /// <summary>The places data of a mount in one line (the <c>--verify</c> / <c>--check</c> log).</summary>
    public static string PlacesSummary(PlaceInventory p, IReadOnlyList<SceneProblem> problems)
    {
        var entries = p.Entries().ToList();
        return $"places[markers={entries.Count} prop={entries.Count(e => e.Fixed)} slots={entries.Sum(e => e.Slots.Length)} "
               + $"stops={p.ElevatorStops.Count} flights={p.Stairs.Count} targets={p.VerticalTargets.Count} "
               + $"corridors={p.Corridors.Count} stands={p.Corridors.Count(c => c.Stand is not null)} "
               + $"problems={problems.Count} toastable={problems.Count(q => q.Scope != "editor")}]";
    }

    /// <summary>The room names of a location: its <c>/world/locations?view=3d</c> row's <c>rooms</c> (empty when unknown).</summary>
    private IReadOnlyDictionary<string, string> DetailRooms(string id)
    {
        foreach (var d in Details) if (d.Id == id) return d.Rooms;
        return new Dictionary<string, string>();
    }

    /// <summary>The ground room of a location: its <c>/world/locations?view=3d</c> row's <c>is_ground</c> room (empty when unknown).</summary>
    private IReadOnlySet<string> DetailGroundRooms(string id)
    {
        foreach (var d in Details) if (d.Id == id) return d.GroundRooms;
        return new HashSet<string>();
    }

    /// <summary>
    /// mountShell step 16: one label per room group whose room has a non-empty name, at the room rectangle's centre
    /// (<see cref="StoreyView.RoomHulls"/> / <see cref="StoreyView.RectCentre"/>, else the tile origin), its storey's
    /// floor + min(1.5, 0.8·storey_m) up, in the room's group.
    /// </summary>
    private static void AddRoomLabels(LocationStoreys storeys, ScenePayload scene, IReadOnlyDictionary<string, string> names)
    {
        var hulls = StoreyView.RoomHulls(scene);
        foreach (var rg in storeys.Rooms.Values)
        {
            if (!names.TryGetValue(rg.Id, out var name) || name.Length == 0) continue;
            var centre = hulls.TryGetValue(rg.Id, out var hull) ? StoreyView.RectCentre(hull) : null;
            var p = StoreyView.RoomLabelPosition(centre, scene.FloorYOrNull(rg.Level), scene.StoreyM);
            storeys.Labels.Add(new RoomLabel(rg.Id, name, rg.Node, new Vector3((float)p.X, (float)p.Y, (float)p.Z)));
        }
    }

    /// <summary>A room id as a node name (Godot refuses <c>. : @ / " %</c> in names).</summary>
    private static string NodeName(string id)
    {
        var chars = id.ToCharArray();
        for (int i = 0; i < chars.Length; i++)
            if (chars[i] is '.' or ':' or '@' or '/' or '"' or '%') chars[i] = '_';
        return new string(chars);
    }

    /// <summary>A box of the location frame in the world (three's <c>Box3.applyMatrix4</c>: the AABB of the 8 corners).</summary>
    public static VBox WorldBox(VBox local, Transform3D frame)
    {
        var a = frame * new Aabb(new Vector3((float)local.Min.X, (float)local.Min.Y, (float)local.Min.Z),
                                 new Vector3((float)(local.Max.X - local.Min.X), (float)(local.Max.Y - local.Min.Y),
                                             (float)(local.Max.Z - local.Min.Z)));
        return ToVBox(a);
    }

    private static VBox ToVBox(Aabb a) => new(new Overview.Vec3(a.Position.X, a.Position.Y, a.Position.Z),
                                              new Overview.Vec3(a.End.X, a.End.Y, a.End.Z));

    /// <summary>
    /// <c>verify.placement</c> / <c>verify.skip</c> of one spec (mountModels): nothing placed → the <c>geladen</c> row;
    /// a mesh or placeholder → its world box and the outer node's world position against the spec (with its
    /// storey-0 lift); a real mesh with a baked <c>surface</c> (not <c>fit</c>) also gets <c>surface_scale</c> (the
    /// outer scale against <c>surfaceScale</c>) and <c>surface_box</c> (the fix group's box against the bake's).
    /// </summary>
    public static void VerifyPlacement(SceneVerifier v, SceneModelSpec spec, Node3D? node, double lift, Node3D group,
                                       Overview.Vec3 origin, double yaw)
    {
        if (node is null) { v.Skip(spec); return; }
        v.Placed++;
        var frame = group.Transform * ChainTo(node.GetParent(), group);
        if (!SceneModels.IsPlaceholder(node) && spec.Surface is { } surface && spec.Measure != "fit")
        {
            var obj = $"{spec.Role}:{spec.Id}";
            v.Check(obj, "surface_scale", node.Transform.Basis.Scale.X,
                    SurfaceHeight.Scale(surface, new SurfacePlacement(new Scatter.P2(spec.AnchorX, spec.AnchorZ), spec.YawDeg,
                                                                      spec.BottomY, spec.MaxM, spec.Measure)));
            if (FixGroupBox(node) is { } fb) v.Check(obj, "surface_box", SceneVerifier.SurfaceBoxDeviation(fb, surface), 0);
        }
        var box = ModelPlacement.Measure(node, frame);
        var p = frame * node.Position;
        v.Placement(ToVBox(box), new Overview.Vec3(p.X, p.Y, p.Z), spec, origin, yaw, lift);
    }

    /// <summary>
    /// <c>fixGroupBox</c>: the box of the fix group's meshes in the FIT frame (yaw and outer scale stripped, the
    /// fix kept), its re-seat on the centre taken back out — the box the bake describes. Null without meshes.
    /// </summary>
    public static VBox? FixGroupBox(Node3D placed)
    {
        if (placed.GetChildCount() == 0 || placed.GetChild(0).GetChildCount() == 0) return null;
        if (placed.GetChild(0).GetChild(0) is not Node3D fit || fit.GetChildCount() == 0 || fit.GetChild(0) is not Node3D fix) return null;
        var box = ModelPlacement.Measure(fix, Transform3D.Identity);
        if (box.Size == Vector3.Zero) return null;
        var b = ToVBox(box);
        var o = fix.Position;
        return new VBox(new Overview.Vec3(b.Min.X - o.X, b.Min.Y - o.Y, b.Min.Z - o.Z), new Overview.Vec3(b.Max.X - o.X, b.Max.Y - o.Y, b.Max.Z - o.Z));
    }

    /// <summary>The transform from <paramref name="node"/>'s frame up to (not including) <paramref name="ancestor"/>.</summary>
    private static Transform3D ChainTo(Node? node, Node3D ancestor)
    {
        var xf = Transform3D.Identity;
        for (var n = node; n is not null && n != ancestor; n = n.GetParent())
            if (n is Node3D n3) xf = n3.Transform * xf;
        return xf;
    }

    /// <summary>The verify log: the full table with <see cref="VerifyFull"/>, otherwise only a location that deviates.</summary>
    private void LogVerify(VerifyReport report)
    {
        if (!VerifyFull && report.Clean) return;
        _log(report.Headline());
        foreach (var line in report.Table()) _log(line);
    }

    /// <summary>
    /// <c>openLocation</c> / <c>closeOpenLocation</c> as the fade TARGET of one built location — nothing is rebuilt;
    /// <see cref="TickView"/> crossfades it (the caller keeps the singleton, <c>OpenView</c>). Returns whether the
    /// location exists and can take that state.
    /// </summary>
    public bool SetOpen(string id, bool open)
    {
        // Desired open state outlives a resident slot while the driver rebuilds it.
        if (!open && _openPin == id)
            _openPin = _slots.Values.FirstOrDefault(s => s.Loc.Id != id && s.Open)?.Loc.Id;
        if (!_slots.TryGetValue(id, out var slot)) return false;
        if (open && !slot.Openable) return false;
        if (open) _openPin = id;
        if (slot.Open == open) return true;
        slot.Open = open;
        _log($"location {id} ({slot.Loc.Name}) {(open ? "opens" : "closes")} (crossfade)");
        RefreshNavOverlay();
        return true;
    }

    /// <summary>
    /// The per-frame view pass of main.ts' frame hook: every openable location steps its crossfade towards its
    /// target (<c>applyTileFade</c>); every location applies its shown storey (<see cref="LocationStoreys.Apply"/>:
    /// <c>applyLevelDisplay</c>, the storey half of <c>applyWallCulling</c>, <c>applyRoomVisibility</c>, the door
    /// marks); the ground opens over a basement while one is shown (<see cref="BasementHoleOf"/>); the open location,
    /// once past fade 0.4, makes every taller neighbour between the camera and its centre fade out
    /// (<see cref="SceneView.NeighbourOccludes"/>, <c>applyTileOcclusion</c>).
    /// </summary>
    public void TickView(double dt, Vector3 camera)
    {
        using var hitch = AnimaNative.Ui.HitchLog.Time("WorldBuilder.TickView");
        LocationSlot? open = null;
        LocationSlot? basement = null;
        // One mark over all locations each: a mark below 2 ms is not kept, and many small ones make a hitch too.
        using (AnimaNative.Ui.HitchLog.Time("LocationFade"))
            foreach (var slot in _slots.Values)
            {
                if (!slot.Openable || !GodotObject.IsInstanceValid(slot.Group)) continue;
                slot.Fade.Step(dt, slot.Open);
                if (slot.Open && slot.Fade.Fade > 0.4) open = slot;
                // The ground opens over a basement only while a storey below ground is the displayed one.
                if (StoreyView.BasementOpen(slot.Storeys.HasBasement, slot.Fade.Fade, slot.LevelFilter)) basement = slot;
            }
        using (AnimaNative.Ui.HitchLog.Time("Storeys.Apply"))
            foreach (var slot in _slots.Values)
            {
                if (!GodotObject.IsInstanceValid(slot.Group)) continue;
                // applyLevelDisplay / applyWallCulling (openable, fade > 0.03), applyRoomVisibility and the door marks (all).
                slot.Storeys.Apply(slot.LevelFilter, slot.Openable ? slot.Fade.Fade : 0, slot.Openable, slot.Fade);
                slot.Items?.SyncVisibility();
            }
        Ground?.SetHole(basement is null ? null : BasementHoleOf(basement, camera));
        var cam = new Scatter.P2(camera.X, camera.Z);
        using (AnimaNative.Ui.HitchLog.Time("LocationFade"))
            foreach (var slot in _slots.Values)
            {
                if (!GodotObject.IsInstanceValid(slot.Group)) continue;
                bool hide = open is not null && SceneView.NeighbourOccludes(cam,
                    new Scatter.P2(open.Group.Position.X, open.Group.Position.Z),
                    new Neighbour(slot.Group.Position.X, slot.Group.Position.Z, slot.Width, slot.Height), slot == open);
                slot.Fade.StepOcclusion(slot.Group, hide, dt);
            }
        _residencyTimers?.Pump();
        StepModelClock(dt, camera);
        using (AnimaNative.Ui.HitchLog.Time("model mounts")) _models?.Mounts.Pump();
    }

    /// <summary>
    /// <c>terrainGround.setHole(basementHole(tileWorldBounds(tile), tile.center, camera, tile.width))</c>: the open
    /// location's footprint as a world rectangle, grown towards the camera by up to one width; null without a boundary.
    /// </summary>
    public static double[]? BasementHoleOf(LocationSlot slot, Vector3 camera)
    {
        var g = slot.Group.Position;
        var frame = new TileFrame(new Overview.Vec3(g.X, g.Y, g.Z), slot.Group.Rotation.Y);
        var boundary = slot.Loc.Boundary?.Select(p => new Scatter.P2(p.X, p.Z)).ToArray();
        if (SceneView.TileWorldBounds(frame, boundary) is not { } bounds) return null;
        return SceneView.BasementHole(bounds, new Scatter.P2(g.X, g.Z), new Scatter.P2(camera.X, camera.Z), slot.Width);
    }

    /// <summary>
    /// The level switch's click (<c>tile.levelFilter = lv</c>): the storey the location shows from the next frame on —
    /// nothing is rebuilt or fetched. Returns false for an unknown location or a storey its payload does not declare.
    /// </summary>
    public bool SetLevel(string id, int level)
    {
        if (!_slots.TryGetValue(id, out var slot)) return false;
        if (slot.Storeys.Buttons.Count > 0 && slot.Storeys.Buttons.All(b => b.Level != level)) return false;
        if (slot.LevelFilter == level) return true;
        slot.LevelFilter = level;
        _log($"location {id} ({slot.Loc.Name}) shows storey {level}");
        return true;
    }

    /// <summary>
    /// The avatar's lock verdicts changed (the HUD's <c>lockedRooms</c> / <c>lockedLoc</c> / <c>lockedLocations</c>, or
    /// the room it stands in): every location repaints its door marks and shows or hides its boundary marks
    /// (main.ts: repainted only on a real change; the caller compares); the navigation takes the locks and the F9 overlay
    /// shows them.
    /// </summary>
    public void SetLocks(LockState locks)
    {
        _locks = locks;
        foreach (var slot in _slots.Values)
        {
            if (GodotObject.IsInstanceValid(slot.Group)) slot.Storeys.ApplyLocks(locks, slot.Loc.Id);
            ApplyNavLocks(slot);
        }
        RefreshNavOverlay();
    }

    /// <summary>
    /// The room labels to draw this frame (a source of the label overlay): every label of a location whose labels are
    /// on (<see cref="StoreyView.LabelsOn"/>) and whose room group is shown in the tree (interior up, the storey
    /// filter, the neighbour occlusion all take it along).
    /// </summary>
    public IEnumerable<Ui.IOverlayLabel> VisibleRoomLabels()
    {
        foreach (var slot in _slots.Values)
        {
            if (slot.Storeys.Labels.Count == 0 || !GodotObject.IsInstanceValid(slot.Group)) continue;
            if (!StoreyView.LabelsOn(slot.Openable, slot.Fade.Fade)) continue;
            foreach (var label in slot.Storeys.Labels)
                if (label.Parent.IsVisibleInTree()) yield return label;
        }
    }

    // ---- locations that come and go while one plays (main.ts revealLocations / dropVanished) ----------

    /// <summary>
    /// The placed locations of a worldmap snapshot the world has not taken in yet (main.ts: <c>placeableOf(map)</c>
    /// minus <c>places</c>) — a place the avatar has just discovered, or what the admin's unfiltered view adds.
    /// </summary>
    /// <summary>Every place the world has taken in, built or not (main.ts <c>places</c>): the location labels' set.</summary>
    public IReadOnlyCollection<string> Known => _known;

    public List<LocationInfo> FreshOf(JsonElement map)
        => LocationInfo.ParseList(map).Where(l => l.IsPlaced && !_known.Contains(l.Id)).ToList();

    /// <summary>
    /// Task 44 / revealLocations: register fresh places, then wish their rings through the driver using live
    /// probes and pins. Out-of-reach places remain known. The view predicate guards only this reveal's queued
    /// work, then expires; every awaited mount checks it before publication. Returns the net groups added.
    /// </summary>
    public async Task<int> RevealAsync(JsonElement map, Func<bool> stillValid)
    {
        if (_places is null || Height is null || _library is null || _residencyStopped || !stillValid()) return 0;
        var fresh = FreshOf(map);
        _streamMap = map.Clone();
        int before = _slots.Count;
        foreach (var loc in fresh)
        {
            _known.Add(loc.Id);
            _residentPlaces[loc.Id] = loc;
            _revealValidity[loc.Id] = stillValid;
        }
        TickStreamRings();
        await WhenResidencyIdle();
        foreach (var loc in fresh)
            if (_revealValidity.TryGetValue(loc.Id, out var validity) && ReferenceEquals(validity, stillValid))
                _revealValidity.Remove(loc.Id);
        return Math.Max(0, _slots.Count - before);
    }

    /// <summary>Task 44: invalidate the driver before teardown; rediscovery waits for its whole previous lifecycle.</summary>
    public List<string> DropVanished(JsonElement map)
    {
        var keep = LocationInfo.ParseList(map).Where(l => l.IsPlaced).Select(l => l.Id).ToHashSet();
        if (AvatarOf(map, new List<LocationInfo>()).LocationId is { } here) keep.Add(here);
        _streamMap = map.Clone();
        var gone = _known.Where(id => !keep.Contains(id)).ToList();
        foreach (var id in gone)
        {
            _known.Remove(id); _residentPlaces.Remove(id); _revealValidity.Remove(id);
            _rebuilding.Remove(id); _rebuildValidity.Remove(id);
            Residency.Drop(id);
            _scenes.Forget(id);
        }
        if (gone.Count > 0) _log($"dropped {gone.Count} location(s) the view no longer carries: {string.Join(", ", gone)}");
        return gone;
    }

    /// <summary>
    /// A re-synced <c>/world/locations?view=3d</c> (main.ts <c>applyLocations</c>): the detail rows (names, rooms)
    /// are replaced. Rebuilding a built location whose details changed is not ported (no live tile rebuild yet).
    /// </summary>
    public void TakeDetails(JsonElement locations) => Details = LocationInfo.ParseList(locations);

    /// <summary>
    /// § A16.9 <see cref="StoreyGround.Lift"/>: a level-0 spec moves onto the ground under its own anchor (turned into
    /// the world by the tile frame, <see cref="SceneView.TileToWorld"/>).
    /// </summary>
    private static double GroundLift(Node3D group, SceneModelSpec spec, WorldHeight height, double datum)
    {
        var frame = new TileFrame(new Overview.Vec3(group.Position.X, group.Position.Y, group.Position.Z), group.Rotation.Y);
        var w = SceneView.TileToWorld(frame, spec.AnchorX, spec.AnchorZ);
        return StoreyGround.Lift(spec.Level, w.X, w.Z, datum, height.GroundAt);
    }

    private static void Merge(ModelStats into, ModelStats m)
    {
        foreach (var k in ModelStats.Kinds) into.Placed[k] += m.Placed[k];
        into.Placeholders += m.Placeholders; into.Missing += m.Missing; into.Interior += m.Interior;
        into.Storey += m.Storey; into.Faded += m.Faded; into.Culled += m.Culled;
        into.Vertices += m.Vertices; into.Indices += m.Indices; into.Compressed += m.Compressed;
        into.Full += m.Full; into.Low += m.Low;
    }

    /// <summary>
    /// The world props (§ A9a, worldProps.ts): one placement per row through § B2 with <c>measure: "xyz"</c>;
    /// bottom = ground + <c>offset_y</c> + <c>ground_offset_m</c> (<c>worldPropBottom</c>); tier by
    /// <c>instanceTier(distance to the camera, 'low', scatter LOD × 3)</c>, hidden beyond 360 m; the variant by
    /// <c>pickModelVariant</c> (the row's <c>variant</c> first, then the tier).
    /// </summary>
    private void CreateWorldProps(Node3D root, JsonElement map, WorldHeight height)
    {
        WorldProps = new WorldPropsLayer(_models, height, PropLights, _log);
        root.AddChild(WorldProps);
        Viaducts = new ViaductLayer(height, PropLights);
        root.AddChild(Viaducts);
        Viaducts.SyncWorldMap(map);
        Flights = new FlightLayer(height, PropLights, _models);
        root.AddChild(Flights);
        Flights.SyncWorldMap(map);
        WorldProps.WaterChanged += SyncWorldPropWater;
        WorldProps.SyncWorldMap(map);
    }

    /// <summary>Task 40: the sole runtime path replacing the static boot-only world props.</summary>
    public WorldPropsLayer? WorldProps { get; private set; }

    /// <summary>Paket 6 stage 4: the elevated railways and their trains.</summary>
    public ViaductLayer? Viaducts { get; private set; }

    /// <summary>Paket 6 stage 5: drones, flying cars, blimps.</summary>
    public FlightLayer? Flights { get; private set; }

    /// <summary><c>worldPropSceneSpec</c>: role prop, measure fixed to xyz, max_m || 1, anchor (x, z) in world metres.</summary>
    public static SceneModelSpec WorldPropSpec(JsonElement wp, double x, double z, double bottom)
    {
        return WorldPropMath.SceneSpec(wp, bottom) with { AnchorX = x, AnchorZ = z };
    }
}
