using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.Json;
using AnimaNative.Embody;
using AnimaNative.Scatter;

namespace AnimaNative.World;

/// <summary>
/// The parts of the server payloads the S1a skeleton reads, parsed out of
/// <see cref="JsonDocument"/>s. Shapes: docs/schnittstellen-3d.md § A16.5
/// (height field), § B1 (scene recipe); the TypeScript twins live in
/// packages/scene-render/src/types.ts.
/// </summary>
public static class Json
{
    public static double Num(JsonElement e, string name, double fallback = 0)
        => e.ValueKind == JsonValueKind.Object && e.TryGetProperty(name, out var v) ? Num(v, fallback) : fallback;

    public static double Num(JsonElement v, double fallback = 0)
        => v.ValueKind == JsonValueKind.Number && v.TryGetDouble(out var d) && double.IsFinite(d) ? d : fallback;

    public static double? NumOrNull(JsonElement e, string name)
        => e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number
           && v.TryGetDouble(out var d) && double.IsFinite(d) ? d : null;

    /// <summary>A finite number element, else null.</summary>
    public static double? NumOrNull(JsonElement v)
        => v.ValueKind == JsonValueKind.Number && v.TryGetDouble(out var d) && double.IsFinite(d) ? d : null;

    public static string Str(JsonElement e, string name, string fallback = "")
        => e.ValueKind == JsonValueKind.Object && e.TryGetProperty(name, out var v)
           && v.ValueKind == JsonValueKind.String ? v.GetString() ?? fallback : fallback;

    public static bool Bool(JsonElement e, string name)
        => e.ValueKind == JsonValueKind.Object && e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.True;

    public static IEnumerable<JsonElement> Arr(JsonElement e, string name)
        => e.ValueKind == JsonValueKind.Object && e.TryGetProperty(name, out var v)
           && v.ValueKind == JsonValueKind.Array ? v.EnumerateArray() : Enumerable.Empty<JsonElement>();

    public static double[] Vec(JsonElement e, string name)
        => Arr(e, name).Select(x => Num(x)).ToArray();

    public static (double X, double Z)[] Ring(JsonElement ring)
        => ring.ValueKind != JsonValueKind.Array ? Array.Empty<(double, double)>()
           : ring.EnumerateArray()
                 .Where(p => p.ValueKind == JsonValueKind.Array && p.GetArrayLength() >= 2)
                 .Select(p => (Num(p[0]), Num(p[1]))).ToArray();
}

/// <summary>
/// One regular height lattice: <c>heights[j][i]</c> at
/// <c>(origin_x + i·step, origin_z + j·step)</c>, stored row-major.
/// </summary>
public sealed class HeightGrid
{
    public double OriginX { get; }
    public double OriginZ { get; }
    public double Step { get; }
    public int Rows { get; }
    public int Cols { get; }
    public float[] Heights { get; }

    public HeightGrid(double originX, double originZ, double step, int rows, int cols, float[] heights)
    {
        OriginX = originX; OriginZ = originZ; Step = step; Rows = rows; Cols = cols; Heights = heights;
    }

    public float At(int i, int j) => Heights[j * Cols + i];

    /// <summary>
    /// Parse a grid. THE SHAPE COMES FROM THE ARRAY, like
    /// <c>sampleWorldHeight</c>: rows = number of rows, cols = length of the
    /// first row; a missing or non-finite value reads as 0.
    /// </summary>
    public static HeightGrid Parse(JsonElement e, double step)
    {
        var rowsEl = Json.Arr(e, "heights").ToArray();
        int rows = rowsEl.Length;
        int cols = rows > 0 && rowsEl[0].ValueKind == JsonValueKind.Array ? rowsEl[0].GetArrayLength() : 0;
        var h = new float[rows * cols];
        for (int j = 0; j < rows; j++)
        {
            if (rowsEl[j].ValueKind != JsonValueKind.Array) continue;
            int i = 0;
            foreach (var v in rowsEl[j].EnumerateArray())
            {
                if (i >= cols) break;
                h[j * cols + i] = (float)Json.Num(v);
                i++;
            }
        }
        return new HeightGrid(Json.Num(e, "origin_x"), Json.Num(e, "origin_z"), step, rows, cols, h);
    }

    /// <summary>
    /// Bilinear, border-clamped — line for line <c>latticeSample</c>
    /// (packages/scene-render/src/worldHeight.ts) and the server's
    /// <c>heightfield.sample_height</c> (§ A16.5). Fewer than 2×2 points = 0.
    /// </summary>
    public double Sample(double x, double z) => LatticeSample((i, j) => At(i, j), Cols, Rows, OriginX, OriginZ, Step, x, z);

    /// <summary>
    /// <c>latticeSample</c>: the bilinear, border-clamped read of any lattice <paramref name="at"/>(i, j) — the one
    /// implementation behind <see cref="Sample"/> and the terrain pyramids (<c>pyramidHeight</c>).
    /// </summary>
    public static double LatticeSample(Func<int, int, double> at, int cols, int rows, double originX, double originZ,
                                       double step, double x, double z)
    {
        if (!(cols >= 2) || !(rows >= 2) || !(step > 0)) return 0;
        double fx = Math.Clamp((x - originX) / step, 0, cols - 1);
        double fz = Math.Clamp((z - originZ) / step, 0, rows - 1);
        int i = Math.Min((int)Math.Floor(fx), cols - 2);
        int j = Math.Min((int)Math.Floor(fz), rows - 2);
        double tx = fx - i, tz = fz - j;
        double north = at(i, j) * (1 - tx) + at(i + 1, j) * tx;
        double south = at(i, j + 1) * (1 - tx) + at(i + 1, j + 1) * tx;
        return north * (1 - tz) + south * tz;
    }
}

/// <summary>
/// One tile's quadtree statistics (§ A16.5, E1 addendum § G2): its height span and the exact vertical error bound
/// per server mip level (<c>err[k]</c> belongs to <c>mip_levels_m[k]</c>). Read the browser's way
/// (<c>ground.ts</c>): <c>Number(min) || 0</c>, <c>Number(max) || 0</c>, <c>(err ?? []).map(Number)</c>.
/// </summary>
public sealed record TileStat(double Min, double Max, double[] Err)
{
    public static TileStat Parse(JsonElement s)
    {
        double Field(string name) => s.ValueKind == JsonValueKind.Object && s.TryGetProperty(name, out var v)
            ? Scene.Js.Or(Scene.Js.Number(v), 0) : 0;
        var err = s.ValueKind == JsonValueKind.Object && s.TryGetProperty("err", out var e) && e.ValueKind == JsonValueKind.Array
            ? e.EnumerateArray().Select(v => Scene.Js.Number(v)).ToArray()
            : Array.Empty<double>();
        return new TileStat(Field("min"), Field("max"), err);
    }

    /// <summary>
    /// A <c>{"tx,tz": {min, max, err}}</c> block of <paramref name="root"/> (<c>tile_stats</c> of the overview and of
    /// <c>GET /play/heightfield/stats</c>), in payload order; absent or not an object = empty.
    /// </summary>
    public static Dictionary<string, TileStat> ParseMap(JsonElement root, string name)
    {
        var stats = new Dictionary<string, TileStat>(StringComparer.Ordinal);
        if (root.ValueKind == JsonValueKind.Object && root.TryGetProperty(name, out var ts) && ts.ValueKind == JsonValueKind.Object)
            foreach (var p in ts.EnumerateObject()) stats[p.Name] = Parse(p.Value);
        return stats;
    }
}

/// <summary><c>GET /play/heightfield</c>: the overview grid, the tile index and the quadtree half (mip levels, tile stats).</summary>
public sealed class HeightfieldOverview
{
    public HeightGrid Grid { get; }
    public double TileM { get; }
    public double TileStepM { get; }
    public HashSet<(int Tx, int Tz)> TileIndex { get; }
    /// <summary>The index in payload order and spelling (<c>new Set(payload.tiles)</c>: the order the stats fill walks).</summary>
    public List<string> TileKeys { get; init; } = new();
    public string Sig { get; }
    /// <summary><c>mip_levels_m</c> (<c>Array.isArray ? map(Number) : []</c>): the metre steps the stats' <c>err</c> lists follow.</summary>
    public double[] MipLevelsM { get; init; } = Array.Empty<double>();
    /// <summary><c>tile_stats</c> by key <c>"tx,tz"</c> (capped by the server at 64; the rest rides in with the tiles).</summary>
    public Dictionary<string, TileStat> TileStats { get; init; } = new(StringComparer.Ordinal);
    /// <summary>
    /// <c>payload.tile_stats_complete === false</c>: the server's cap kept statistics back, so the client fetches the
    /// rest in the background (<c>fillMissingStats</c>). Anything but an explicit <c>false</c> = complete.
    /// </summary>
    public bool StatsIncomplete { get; init; }

    private HeightfieldOverview(HeightGrid grid, double tileM, double tileStepM,
                                HashSet<(int, int)> index, string sig)
    {
        Grid = grid; TileM = tileM; TileStepM = tileStepM; TileIndex = index; Sig = sig;
    }

    public static HeightfieldOverview Parse(JsonElement root)
    {
        var grid = HeightGrid.Parse(root, Json.Num(root, "step_m", 4.0));
        var index = new HashSet<(int, int)>();
        var keys = new List<string>();
        foreach (var key in Json.Arr(root, "tiles"))
            if (key.ValueKind == JsonValueKind.String && TryTileKey(key.GetString(), out var k) && index.Add(k))
                keys.Add(Terrain.HeightTiles.Key(k.Item1, k.Item2));
        var mips = root.TryGetProperty("mip_levels_m", out var m) && m.ValueKind == JsonValueKind.Array
            ? m.EnumerateArray().Select(v => Scene.Js.Number(v)).ToArray()
            : Array.Empty<double>();
        return new HeightfieldOverview(grid, Json.Num(root, "tile_m", 256.0), Json.Num(root, "tile_step_m", 2.0),
                                       index, Json.Str(root, "sig"))
        {
            MipLevelsM = mips,
            TileKeys = keys,
            TileStats = TileStat.ParseMap(root, "tile_stats"),
            StatsIncomplete = root.TryGetProperty("tile_stats_complete", out var c) && c.ValueKind == JsonValueKind.False,
        };
    }

    /// <summary>Payload spelling of a tile key: <c>"tx,tz"</c>.</summary>
    public static bool TryTileKey(string? s, out (int Tx, int Tz) key)
    {
        key = default;
        var parts = (s ?? "").Split(',');
        if (parts.Length != 2) return false;
        if (!int.TryParse(parts[0], NumberStyles.Integer, CultureInfo.InvariantCulture, out var tx)) return false;
        if (!int.TryParse(parts[1], NumberStyles.Integer, CultureInfo.InvariantCulture, out var tz)) return false;
        key = (tx, tz);
        return true;
    }
}

/// <summary>
/// A location row. From <c>GET /play/worldmap</c> it carries the placement
/// (<c>pos_x/pos_z</c> nullable, <c>yaw_deg</c>), the footprint (<c>boundary</c>, location-local
/// metres, <c>plan_width_m</c>) and <c>map3d</c>; from <c>GET /world/locations?view=3d</c> only id and
/// name (that view has no position — § A1.3: "position and derived geometry come from the world map").
/// </summary>
public sealed record LocationInfo(string Id, string Name, double? PosX, double? PosZ, double YawDeg)
{
    public bool IsPlaced => PosX is double x && double.IsFinite(x) && PosZ is double z && double.IsFinite(z);
    /// <summary><c>boundary</c> (location-local, before the yaw); null when the row has none.</summary>
    public (double X, double Z)[]? Boundary { get; init; }
    /// <summary><c>plan_width_m</c>, else 0.</summary>
    public double PlanWidthM { get; init; }
    /// <summary><c>map3d.style</c> (AV3D-1), "" when absent.</summary>
    public string Map3dStyle { get; init; } = "";
    /// <summary><c>map3d.area_model</c> truthy — <c>isAreaLocation</c> (tiles.ts).</summary>
    public bool AreaModel { get; init; }
    /// <summary>The row's <c>terrain</c> string (AV3D-7), "" when absent.</summary>
    public string Terrain { get; init; } = "";
    /// <summary>
    /// <c>rooms</c> of the <c>/world/locations?view=3d</c> row: room id → name (<c>tile.loc.rooms</c>, the room labels'
    /// text; <c>placeableOf</c> takes them from the detail record). Empty on a world-map row.
    /// </summary>
    public IReadOnlyDictionary<string, string> Rooms { get; init; } = new Dictionary<string, string>();
    /// <summary>
    /// The location's GROUND room (§ A13) — id AND name of the room flagged <c>is_ground</c> in <c>rooms[]</c>
    /// (tiles.ts <c>groundRooms</c>); empty when the row names none. Never the reserved id: that stays the server's.
    /// </summary>
    public IReadOnlySet<string> GroundRooms { get; init; } = new HashSet<string>();
    /// <summary>True when the plot has boundary gates and may only be crossed through them.</summary>
    public bool Fenced { get; init; }
    /// <summary>Boundary gates in world metres (<c>openings[]</c>).</summary>
    public IReadOnlyList<EntryOpening> Gates { get; init; } = Array.Empty<EntryOpening>();
    /// <summary>Outside doors on level 0 in world metres (<c>doors[]</c>).</summary>
    public IReadOnlyList<EntryDoor> Doors { get; init; } = Array.Empty<EntryDoor>();

    public static List<LocationInfo> ParseList(JsonElement root)
        => Json.Arr(root, "locations")
               .Where(l => l.ValueKind == JsonValueKind.Object)
               .Select(Parse)
               .Where(l => l.Id.Length > 0)
               .ToList();

    /// <summary><c>rooms[]</c> → id → name; the first entry of an id wins (<c>rooms.find(r =&gt; r.id === id)</c>).</summary>
    private static Dictionary<string, string> RoomNames(JsonElement l)
    {
        var names = new Dictionary<string, string>();
        foreach (var r in Json.Arr(l, "rooms"))
        {
            if (r.ValueKind != JsonValueKind.Object) continue;
            var id = Json.Str(r, "id");
            if (id.Length > 0 && !names.ContainsKey(id)) names[id] = Json.Str(r, "name");
        }
        return names;
    }

    /// <summary><c>rooms[]</c> → the id and (non-empty) name of every room with <c>is_ground: true</c>.</summary>
    private static HashSet<string> GroundRoomsOf(JsonElement l)
    {
        var ground = new HashSet<string>();
        foreach (var r in Json.Arr(l, "rooms"))
        {
            if (r.ValueKind != JsonValueKind.Object || !r.TryGetProperty("is_ground", out var g)
                || g.ValueKind != JsonValueKind.True) continue;
            var id = Json.Str(r, "id");
            if (id.Length == 0) continue;
            ground.Add(id);
            var name = Json.Str(r, "name");
            if (name.Length > 0) ground.Add(name);
        }
        return ground;
    }

    private static List<EntryOpening> GatesOf(JsonElement l)
    {
        var gates = new List<EntryOpening>();
        foreach (var o in Json.Arr(l, "openings"))
        {
            if (o.ValueKind != JsonValueKind.Object) continue;
            var at = Json.Vec(o, "at_world");
            var inward = Json.Vec(o, "inward");
            if (at.Length < 2 || inward.Length < 2) continue;
            gates.Add(new EntryOpening((int)Json.Num(o, "edge"), new P2(at[0], at[1]), new P2(inward[0], inward[1])));
        }
        return gates;
    }

    private static List<EntryDoor> DoorsOf(JsonElement l)
    {
        var doors = new List<EntryDoor>();
        foreach (var d in Json.Arr(l, "doors"))
        {
            if (d.ValueKind != JsonValueKind.Object) continue;
            doors.Add(new EntryDoor(
                Json.Num(d, "x"), Json.Num(d, "z"),
                Json.Num(d, "out_x"), Json.Num(d, "out_z"),
                Json.Num(d, "width_m"), Json.Str(d, "room"), (int)Json.Num(d, "level")));
        }
        return doors;
    }

    public static LocationInfo Parse(JsonElement l)
    {
        l.TryGetProperty("map3d", out var m3);
        var ring = l.TryGetProperty("boundary", out var b) ? Json.Ring(b) : Array.Empty<(double, double)>();
        bool area = m3.ValueKind == JsonValueKind.Object && m3.TryGetProperty("area_model", out var am)
                    && am.ValueKind is not (JsonValueKind.Null or JsonValueKind.False or JsonValueKind.Undefined)
                    && !(am.ValueKind == JsonValueKind.String && am.GetString() == "")
                    && !(am.ValueKind == JsonValueKind.Number && am.GetDouble() == 0);
        return new LocationInfo(Json.Str(l, "id"), Json.Str(l, "name"),
                                Json.NumOrNull(l, "pos_x"), Json.NumOrNull(l, "pos_z"), Json.Num(l, "yaw_deg"))
        {
            Boundary = ring.Length >= 3 ? ring : null,
            PlanWidthM = Json.Num(l, "plan_width_m"),
            Map3dStyle = Json.Str(m3, "style"),
            AreaModel = area,
            Terrain = Json.Str(l, "terrain"),
            Rooms = RoomNames(l),
            GroundRooms = GroundRoomsOf(l),
            Fenced = Json.Bool(l, "fenced"),
            Gates = GatesOf(l),
            Doors = DoorsOf(l),
        };
    }
}

/// <summary>§ B1 <c>plates[]</c>.</summary>
public sealed record ScenePlate(int Level, (double X, double Z)[] Outline, (double X, double Z)[][] Holes,
                                double TopY, double Thickness)
{
    public string RoomId { get; init; } = "";
    public string TextureKind { get; init; } = "";
    /// <summary><c>opacity_role</c>: "upper" = the payload ghosts it (<c>style.upper_floor_opacity</c>).</summary>
    public string OpacityRole { get; init; } = "";
}

/// <summary>§ B1 <c>walls[]</c>.</summary>
public sealed record SceneWall(int Level, (double X, double Z) From, (double X, double Z) To,
                               double BaseY, double Height, double Thickness,
                               bool Glass, bool Leaf, bool DoorProp)
{
    public string RoomId { get; init; } = "";
    public string TextureKind { get; init; } = "";
    public string OpacityRole { get; init; } = "";
    /// <summary>The pane is filled by a window MODEL in <c>models[]</c> (Blender windows v16) — hidden inside like a door-prop leaf.</summary>
    public bool WindowModel { get; init; }
    /// <summary>Task 47 (E7-T2): the wall above a doorway; excluded from floor-plan collision, collide.ts.</summary>
    public bool Lintel { get; init; }
    /// <summary><c>outward_normal</c> (tile frame), (0, 0) when absent.</summary>
    public (double X, double Z) OutwardNormal { get; init; }
}

/// <summary>§ B1 <c>extras[]</c> — a box, centre + own size, optional XYZ Euler in degrees.</summary>
public sealed record SceneExtra(string Kind, double[] Center, double[] Size, double[]? Rotation)
{
    public int? Level { get; init; }
    public string TextureKind { get; init; } = "";
    /// <summary><c>stair</c>: the index into <c>stairs[]</c> (by its <c>id</c>) a <c>stair_*</c> box belongs to; null when absent.</summary>
    public int? Stair { get; init; }
}

/// <summary>§ B1 <c>rooms[]</c>: the visibility fields, plus outline, openings, overlay and ambience.</summary>
public sealed record SceneRoom(string RoomId, int Level, bool AlwaysVisible)
{
    public Scatter.P2[] Outline { get; init; } = Array.Empty<Scatter.P2>();
    public SceneOpening[] Openings { get; init; } = Array.Empty<SceneOpening>();
    public SceneRoomOverlay? Overlay { get; init; }
    public SceneAmbience? Ambience { get; init; }
}

/// <summary>
/// § B1 <c>models[]</c> — the one placement spec of § B2. Numbers are kept as the payload states them (an absent
/// <c>max_m</c> is 0, an absent / non-numeric <c>variant</c> is NaN); the ports apply the browser's own fallbacks
/// (<c>max_m || 1</c>, a non-finite variant index is 0 — see AnimaNative.Scene).
/// </summary>
public sealed record SceneModelSpec(
    string Role, string Id, string Display, bool RoofOnly,
    Dictionary<string, string> Variants, List<Dictionary<string, string>?>? ModelVariants, double Variant,
    double FixX, double FixY, double FixZ, double YawDeg, double MaxM, string Measure,
    double[]? SizeM, double AnchorX, double AnchorZ, double BottomY)
{
    /// <summary>Task 57: stable semantic placement provenance; never infer this identity from prop ID or anchor.</summary>
    public string PlacementId { get; init; } = "";
    public string VariantUid { get; init; } = "";

    public string RoomId { get; init; } = "";
    public int Level { get; init; }
    public bool PlanHull { get; init; }
    /// <summary><c>placeholder_dims</c> {w, d, h} — the box a spec without a loadable mesh keeps (§ A2).</summary>
    public (double W, double D, double H)? PlaceholderDims { get; init; }
    /// <summary><c>cutouts</c>: tile-frame polygons the open interior view cuts out of an area/plan-hull model.</summary>
    public (double X, double Z)[][] Cutouts { get; init; } = Array.Empty<(double, double)[]>();
    /// <summary><c>clip_outline</c>: the room hull a diorama is clipped to (tile frame); empty when absent.</summary>
    public Scatter.P2[] ClipOutline { get; init; } = Array.Empty<Scatter.P2>();
    /// <summary><c>walk_y_world</c>: the declared walking height of a diorama / building; null when absent.</summary>
    public double? WalkYWorld { get; init; }
    /// <summary><c>surface</c>: the model's baked walkable lattice; null when absent.</summary>
    public Scene.SceneSurface? Surface { get; init; }
    public bool Walkable { get; init; }
    public bool WidthEstimated { get; init; }
    /// <summary><c>door</c> (v5): a door prop's opening, hinge, swing and leaf box.</summary>
    public SceneDoor? Door { get; init; }
    /// <summary>Top-level <c>leaf_bbox</c> (the browser reads only <c>door.leaf_bbox</c>).</summary>
    public (Overview.Vec3 Min, Overview.Vec3 Max)? LeafBox { get; init; }
    /// <summary><c>light</c> (v17).</summary>
    public ScenePropLight? Light { get; init; }
    /// <summary>Paket 4 (scene v25 / world props row): the placement keeps the rain off what lies under it (awning, bridge).</summary>
    public bool Shelter { get; init; }
    /// <summary><c>window_glow</c> (v24, a hull's building spec): the lit windows at night; null = dark windows.</summary>
    public Scene.WindowGlowSpec? WindowGlow { get; init; }
    /// <summary><c>motion</c> (Paket 6): what a screen or hologram moves by; null = the model stands still.</summary>
    public Scene.PropMotion? Motion { get; init; }
    /// <summary><c>water.regions</c> (v18); empty when absent.</summary>
    public SceneWaterRegion[] Water { get; init; } = Array.Empty<SceneWaterRegion>();
    /// <summary><c>cut_plane</c>.</summary>
    public SceneCutPlane? CutPlane { get; init; }
    /// <summary><c>slots</c>: material slot name → value.</summary>
    public Dictionary<string, SceneSlotValue> Slots { get; init; } = new();
}

/// <summary>The scene recipe of one location, reduced to what the native client draws.</summary>
public sealed class ScenePayload
{
    public List<ScenePlate> Plates { get; } = new();
    public List<SceneWall> Walls { get; } = new();
    public List<SceneExtra> Extras { get; } = new();
    public List<SceneModelSpec> Models { get; } = new();
    /// <summary>Paket 3 (v24) <c>lights[]</c>: the lights without a model, as specs without a mesh (role "light").</summary>
    public List<SceneModelSpec> Lights { get; } = new();
    public List<SceneRoom> Rooms { get; } = new();
    public HashSet<string> OutdoorRooms { get; } = new();
    public Dictionary<string, string> Style { get; } = new();
    public Dictionary<string, double> StyleNumbers { get; } = new();
    public double K { get; private set; } = 1;
    public bool AreaDetail { get; private set; }
    public string Signature { get; private set; } = "";
    public double ExtentM { get; private set; }
    /// <summary><c>storey_m</c>: the storey height (labels, level switch).</summary>
    public double StoreyM { get; private set; }
    /// <summary><c>boundary</c> (ignored by the browser, which takes the world-map row's); null when absent.</summary>
    public Scatter.P2[]? Boundary { get; private set; }
    public List<SceneLevel> Levels { get; } = new();
    public List<SceneStairs> Stairs { get; } = new();
    public List<SceneFloor> FloorPlan { get; } = new();
    public List<SceneMarker> Markers { get; } = new();
    public List<SceneDoorway> Doorways { get; } = new();
    public List<SceneCorridor> Corridors { get; } = new();
    public List<SceneProblem> Problems { get; } = new();
    public List<SceneBoundaryOpening> BoundaryOpenings { get; } = new();
    public SceneFigures? Figures { get; private set; }
    /// <summary><c>floor_plan</c> or <c>markers</c> non-empty — part of <c>hasInterior</c> (mountShell).</summary>
    public bool HasFloorPlanOrMarkers => FloorPlanCount > 0 || MarkerCount > 0;
    /// <summary>The lengths of <c>floor_plan</c> and <c>markers</c> (the raw array lengths — <c>hasInterior</c> reads them).</summary>
    public int FloorPlanCount { get; private set; }
    public int MarkerCount { get; private set; }

    /// <summary><c>floorYof(level)</c>: the declared floor height of a storey, 0 when it is not declared.</summary>
    public double FloorY(int level) => Levels.FirstOrDefault(l => l.Level == level)?.FloorY ?? 0;

    /// <summary><c>floorYof.get(level)</c>: the declared floor height, null when the storey is not declared.</summary>
    public double? FloorYOrNull(int level) => Levels.FirstOrDefault(l => l.Level == level)?.FloorY;

    public static ScenePayload Parse(JsonElement root)
    {
        var s = new ScenePayload
        {
            K = Json.Num(root, "k", 1), AreaDetail = Truthy(root, "area_detail"),
            FloorPlanCount = Json.Arr(root, "floor_plan").Count(), MarkerCount = Json.Arr(root, "markers").Count(),
            Signature = Json.Str(root, "signature"), ExtentM = Json.Num(root, "extent_m"), StoreyM = Json.Num(root, "storey_m"),
        };
        if (root.TryGetProperty("boundary", out var bnd) && bnd.ValueKind == JsonValueKind.Array)
            s.Boundary = Json.Ring(bnd).Select(p => new Scatter.P2(p.X, p.Z)).ToArray();
        if (root.TryGetProperty("figures", out var fig) && fig.ValueKind == JsonValueKind.Object)
            s.Figures = new SceneFigures(Json.Num(fig, "base_height_m_world"), Json.Num(fig, "stand_clearance"));
        foreach (var e in Json.Arr(root, "levels")) if (e.ValueKind == JsonValueKind.Object) s.Levels.Add(SceneJson.Level(e));
        foreach (var e in Json.Arr(root, "stairs")) if (e.ValueKind == JsonValueKind.Object) s.Stairs.Add(SceneJson.Stairs(e));
        foreach (var e in Json.Arr(root, "floor_plan")) if (e.ValueKind == JsonValueKind.Object) s.FloorPlan.Add(SceneJson.Floor(e));
        foreach (var e in Json.Arr(root, "markers")) if (e.ValueKind == JsonValueKind.Object) s.Markers.Add(SceneJson.Marker(e));
        foreach (var e in Json.Arr(root, "doorways")) if (e.ValueKind == JsonValueKind.Object) s.Doorways.Add(SceneJson.Doorway(e));
        foreach (var e in Json.Arr(root, "corridors")) if (e.ValueKind == JsonValueKind.Object) s.Corridors.Add(SceneJson.Corridor(e));
        foreach (var e in Json.Arr(root, "problems")) if (e.ValueKind == JsonValueKind.Object) s.Problems.Add(SceneJson.Problem(e));
        foreach (var e in Json.Arr(root, "boundary_openings"))
            if (e.ValueKind == JsonValueKind.Object) s.BoundaryOpenings.Add(SceneJson.BoundaryOpening(e));
        if (root.TryGetProperty("style", out var style) && style.ValueKind == JsonValueKind.Object)
            foreach (var p in style.EnumerateObject())
            {
                if (p.Value.ValueKind == JsonValueKind.String) s.Style[p.Name] = p.Value.GetString()!;
                else if (p.Value.ValueKind == JsonValueKind.Number) s.StyleNumbers[p.Name] = p.Value.GetDouble();
            }
        foreach (var p in Json.Arr(root, "plates"))
            s.Plates.Add(new ScenePlate((int)Json.Num(p, "level"),
                                        p.TryGetProperty("outline", out var o) ? Json.Ring(o) : Array.Empty<(double, double)>(),
                                        Json.Arr(p, "holes").Select(Json.Ring).ToArray(),
                                        Json.Num(p, "top_y"), Json.Num(p, "thickness"))
            {
                RoomId = Json.Str(p, "room_id"), TextureKind = Json.Str(p, "texture_kind"),
                OpacityRole = Json.Str(p, "opacity_role"),
            });
        foreach (var w in Json.Arr(root, "walls"))
        {
            var from = Json.Vec(w, "from");
            var to = Json.Vec(w, "to");
            // A wall without both ends keeps its flags (the look reads them) and stands at (0, 0) → (0, 0): length 0,
            // which the builder counts as degenerate.
            if (from.Length < 2 || to.Length < 2) { from = new double[] { 0, 0 }; to = new double[] { 0, 0 }; }
            var n = Json.Vec(w, "outward_normal");
            s.Walls.Add(new SceneWall((int)Json.Num(w, "level"), (from[0], from[1]), (to[0], to[1]),
                                      Json.Num(w, "base_y"), Json.Num(w, "height"), Json.Num(w, "thickness"),
                                      Json.Bool(w, "glass"), Json.Bool(w, "leaf"), Json.Bool(w, "door_prop"))
            {
                RoomId = Json.Str(w, "room_id"), TextureKind = Json.Str(w, "texture_kind"),
                OpacityRole = Json.Str(w, "opacity_role"), WindowModel = Json.Bool(w, "window_model"), Lintel = Json.Bool(w, "lintel"),
                OutwardNormal = n.Length >= 2 ? (n[0], n[1]) : (0, 0),
            });
        }
        foreach (var e in Json.Arr(root, "extras"))
        {
            double[]? rot = e.TryGetProperty("rotation", out var r) && r.ValueKind == JsonValueKind.Array
                ? r.EnumerateArray().Select(x => Json.Num(x)).ToArray() : null;
            s.Extras.Add(new SceneExtra(Json.Str(e, "kind"), Json.Vec(e, "center"), Json.Vec(e, "size"), rot)
            {
                Level = Json.NumOrNull(e, "level") is double lv ? (int)lv : null,
                TextureKind = Json.Str(e, "texture_kind"),
                Stair = Json.NumOrNull(e, "stair") is double st ? (int)st : null,
            });
        }
        foreach (var r in Json.Arr(root, "rooms"))
            if (Json.Str(r, "room_id") is { Length: > 0 } id)
                s.Rooms.Add(new SceneRoom(id, (int)Json.Num(r, "level"), Json.Bool(r, "always_visible"))
                {
                    Outline = SceneJson.Ring(r, "outline"),
                    Openings = Json.Arr(r, "openings").Where(o => o.ValueKind == JsonValueKind.Object).Select(SceneJson.Opening).ToArray(),
                    Overlay = SceneJson.Overlay(r),
                    Ambience = SceneJson.Ambience(r),
                });
        foreach (var o in Json.Arr(root, "outdoor_rooms"))
            if (o.ValueKind == JsonValueKind.String && o.GetString() is { Length: > 0 } id) s.OutdoorRooms.Add(id);
        foreach (var m in Json.Arr(root, "models"))
            s.Models.Add(ParseModel(m));
        // Paket 3 (v24): the lights without a model, in the frame of a prop spec (role "light", no mesh).
        foreach (var m in Json.Arr(root, "lights"))
            if (m.ValueKind == JsonValueKind.Object && ParseModel(m) is { Light: not null } light)
                s.Lights.Add(light);
        return s;
    }

    /// <summary>JS truthiness of one field (<c>!!scene.area_detail</c>).</summary>
    private static bool Truthy(JsonElement e, string name)
        => e.TryGetProperty(name, out var v) && v.ValueKind switch
        {
            JsonValueKind.True => true,
            JsonValueKind.Number => v.GetDouble() != 0,
            JsonValueKind.String => v.GetString()!.Length > 0,
            JsonValueKind.Object or JsonValueKind.Array => true,
            _ => false,
        };

    private static Dictionary<string, string> UrlMap(JsonElement e)
    {
        var d = new Dictionary<string, string>();
        if (e.ValueKind == JsonValueKind.Object)
            foreach (var p in e.EnumerateObject())
                if (p.Value.ValueKind == JsonValueKind.String) d[p.Name] = p.Value.GetString()!;
        return d;
    }

    /// <summary>
    /// One <c>model_variants</c> entry as <c>list[i] || spec.variants</c> reads it: a falsy entry (null, false, 0,
    /// "") is missing (null → the plain variants), an object is its URL map, any other truthy value an empty map.
    /// </summary>
    private static Dictionary<string, string>? VariantEntry(JsonElement e) => e.ValueKind switch
    {
        JsonValueKind.Object => UrlMap(e),
        JsonValueKind.Null or JsonValueKind.False or JsonValueKind.Undefined => null,
        JsonValueKind.Number => e.GetDouble() == 0 ? null : new Dictionary<string, string>(),
        JsonValueKind.String => e.GetString()!.Length == 0 ? null : new Dictionary<string, string>(),
        _ => new Dictionary<string, string>(),
    };

    /// <summary>One placement spec; shared by the recipe's <c>models[]</c> and the world props (§ A9a).</summary>
    public static SceneModelSpec ParseModel(JsonElement m)
    {
        m.TryGetProperty("fix_euler", out var fix);
        var anchor = Json.Vec(m, "anchor");
        var size = Json.Vec(m, "size_m");
        List<Dictionary<string, string>?>? mv = null;
        if (m.TryGetProperty("model_variants", out var mvEl) && mvEl.ValueKind == JsonValueKind.Array)
            mv = mvEl.EnumerateArray().Select(VariantEntry).ToList();
        (double, double, double)? ph = null;
        if (m.TryGetProperty("placeholder_dims", out var pd) && pd.ValueKind == JsonValueKind.Object)
            ph = (Json.Num(pd, "w"), Json.Num(pd, "d"), Json.Num(pd, "h"));
        return new SceneModelSpec(
            Json.Str(m, "role"), Json.Str(m, "id"), Json.Str(m, "display", "shell"), Json.Bool(m, "roof_only"),
            m.TryGetProperty("variants", out var v) ? UrlMap(v) : new Dictionary<string, string>(),
            mv, Scene.Js.Number(m.TryGetProperty("variant", out var vr) ? vr : null),
            Json.Num(fix, "x"), Json.Num(fix, "y"), Json.Num(fix, "z"),
            Json.Num(m, "yaw_deg"), Json.Num(m, "max_m"), Json.Str(m, "measure", "xyz"),
            size.Length >= 2 ? size : null,
            anchor.Length >= 1 ? anchor[0] : 0, anchor.Length >= 2 ? anchor[1] : 0,
            Json.Num(m, "bottom_y"))
        {
            RoomId = Json.Str(m, "room_id"),
            PlacementId = Json.Str(m, "placement_id"), VariantUid = Json.Str(m, "variant_uid"),
            Level = (int)Json.Num(m, "level"),
            PlanHull = Json.Bool(m, "plan_hull"),
            PlaceholderDims = ph,
            Cutouts = Json.Arr(m, "cutouts").Select(Json.Ring).Where(r => r.Length >= 3).ToArray(),
            ClipOutline = SceneJson.Ring(m, "clip_outline"),
            WalkYWorld = Json.NumOrNull(m, "walk_y_world"),
            Surface = SceneJson.Surface(m),
            Walkable = Json.Bool(m, "walkable"),
            WidthEstimated = Json.Bool(m, "width_estimated"),
            Door = SceneJson.Door(m),
            LeafBox = SceneJson.TopLeafBox(m),
            Light = SceneJson.Light(m),
            Shelter = Json.Bool(m, "shelter"),
            WindowGlow = Scene.WindowGlowSpec.Of(m),
            Motion = Scene.PropMotion.Of(m),
            Water = SceneJson.Water(m),
            CutPlane = SceneJson.CutPlane(m),
            Slots = SceneJson.Slots(m),
        };
    }
}

/// <summary>One fine tile of <c>/play/heightfield/tiles</c> (256 m at 2 m step, edges shared).</summary>
public sealed record HeightTile((int Tx, int Tz) Key, HeightGrid Grid)
{
    /// <summary>The tile's water field (Wasser v2 K-A, § A16.5 point 3), null on a dry tile.</summary>
    public Ground.WaterTileField? Water { get; init; }
    /// <summary>The tile's own quadtree statistics (<c>grid.stats</c>), null when the wire carries none.</summary>
    public TileStat? Stats { get; init; }

    public static List<HeightTile> ParseBatch(JsonElement root)
    {
        double step = Json.Num(root, "step_m", 2.0);
        var list = new List<HeightTile>();
        if (!root.TryGetProperty("tiles", out var tiles) || tiles.ValueKind != JsonValueKind.Object) return list;
        foreach (var p in tiles.EnumerateObject())
            if (HeightfieldOverview.TryTileKey(p.Name, out var key))
            {
                var grid = HeightGrid.Parse(p.Value, step);
                var stats = p.Value.TryGetProperty("stats", out var st) && st.ValueKind is not (JsonValueKind.Null or JsonValueKind.Undefined)
                    ? TileStat.Parse(st) : null;
                list.Add(new HeightTile(key, grid) { Water = Ground.WaterTileField.Parse(p.Value, grid), Stats = stats });
            }
        return list;
    }
}
