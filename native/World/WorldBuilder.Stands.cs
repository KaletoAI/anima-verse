using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using AnimaNative.Figures;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// The figure ground and stands of a mounted location (Task 29) — the browser's tile fields that sceneRecipe.ts
/// <c>mountShell</c> / <c>mountDetail</c> / <c>reliftScene</c> / <c>setSceneModelTier</c> keep for the figures:
/// <c>tile.surfaces</c>, <c>walkPlates</c>, <c>declaredFloors</c>, <c>modelWalkY</c>, <c>roomFloors</c>,
/// <c>roomLevels</c>, <c>alwaysVisibleRooms</c>, then <c>deriveRoomSpots</c> per room and <c>deriveCorridorCentres</c>.
/// </summary>
public sealed partial class WorldBuilder
{
    /// <summary>
    /// Fill <see cref="LocationSlot.Stands"/> from the slot's scene, its placements and its frame as they stand now, and
    /// derive every room and corridor stand (<see cref="FigureStands.DeriveAll"/>). Called after the mount, after every
    /// re-lift (<see cref="Redatum"/>) and after an interior tier swap. The derived sit / lie lists are kept across calls
    /// (the browser's <c>put</c> never clears them while the detail stays mounted).
    /// </summary>
    public void DeriveStands(LocationSlot slot)
    {
        if (slot.Scene is not { } scene) return;
        using var hitch = AnimaNative.Ui.HitchLog.Time("WorldBuilder.DeriveStands");
        var st = slot.Stands;
        var g = slot.Group.Position;
        st.Frame = new TileFrame(new Overview.Vec3(g.X, g.Y, g.Z), slot.Group.Rotation.Y);
        st.WorldGround = Height is { } h ? h.GroundAt : null;

        // Room names (an entry is also keyed by the room's name), levels and the always-visible set (mountShell's rooms
        // loop: outdoor or always_visible → always visible, under its name too); the corridors' levels.
        st.RoomNames.Clear();
        st.RoomLevels.Clear();
        st.AlwaysVisible.Clear();
        var names = DetailRooms(slot.Loc.Id);
        var outdoor = new HashSet<string>(scene.OutdoorRooms);
        foreach (var room in scene.Rooms)
        {
            var id = room.RoomId;
            if (outdoor.Contains(id) || room.AlwaysVisible)
            {
                st.AlwaysVisible.Add(id);
                outdoor.Add(id);
            }
            st.RoomLevels[id] = room.Level;
            if (names.TryGetValue(id, out var name) && name.Length > 0)
            {
                st.RoomNames[id] = name;
                st.RoomLevels[name] = room.Level;
                if (outdoor.Contains(id)) st.AlwaysVisible.Add(name);
            }
        }
        foreach (var c in scene.Corridors) if (c.RoomId.Length > 0) st.RoomLevels[c.RoomId] = c.Level;

        // The baked lattices of every MOUNTED spec (the building, the outdoor specs and — in the near ring, where the
        // detail is mounted — the indoor ones), each with the lift its placement carries; a spec whose mesh never stood
        // keeps 0, the composed height.
        st.Surfaces.Clear();
        foreach (var rec in slot.Placements)
        {
            var spec = rec.Spec;
            if (spec.Surface is not { } surface) continue;
            st.Surfaces.Add(new PlacedSurface($"{spec.Role}:{spec.Id}:{spec.RoomId}",
                new SurfacePlacement(new P2(spec.AnchorX, spec.AnchorZ), spec.YawDeg, spec.BottomY, spec.MaxM, spec.Measure),
                surface, rec.Node is not null && !rec.IsBuilding ? rec.Lift : 0, spec.Level, spec.RoomId));
        }

        // The plates (declared storeys) with their openings; the building model's declared standing height.
        st.WalkPlates.Clear();
        var roomPlateTop = new Dictionary<string, double>();
        foreach (var plate in scene.Plates)
        {
            st.WalkPlates.Add(new WalkPlate(plate.TopY, plate.Outline.Select(p => new P2(p.X, p.Z)).ToList(),
                                            plate.Holes.Select(r => (IReadOnlyList<P2>)r.Select(p => new P2(p.X, p.Z)).ToList()).ToList()));
            if (plate.RoomId.Length > 0) roomPlateTop[plate.RoomId] = plate.TopY;
        }
        st.ModelWalkY = null;
        foreach (var rec in slot.Placements)
            if (rec.IsBuilding && rec.Node is not null) st.ModelWalkY = rec.Spec.WalkYWorld;

        // A diorama's declared floor moves with its mesh: walk_y_world + its lift (mountModels' walkY map).
        var walkY = new Dictionary<string, double>();
        foreach (var rec in slot.Placements)
            if (rec.Spec.Role == "room" && rec.Spec.WalkYWorld is { } wy && rec.Spec.RoomId.Length > 0
                && rec.Node is not null && !rec.Placeholder)
                walkY[rec.Spec.RoomId] = wy + rec.Lift;
        st.DeclaredFloors.Clear();
        foreach (var room in scene.Rooms)
            if (walkY.TryGetValue(room.RoomId, out var top)) st.DeclaredFloors.Add(new DeclaredFloor(room.RoomId, top, room.Outline));

        // The floors of the rooms: storey 0 from floor_plan, a declared storey from its room outline; the declaration is a
        // room plate, else the overlay's y, outranked by the diorama's walk_y (Map.set keeps the first position).
        var overlayOf = new Dictionary<string, SceneRoomOverlay?>();
        foreach (var r in scene.Rooms) overlayOf[r.RoomId] = r.Overlay;
        var floors = new List<KeyValuePair<string, RoomFloor>>();
        void Set(string id, RoomFloor floor)
        {
            int at = floors.FindIndex(kv => kv.Key == id);
            if (at >= 0) floors[at] = new(id, floor);
            else floors.Add(new(id, floor));
        }
        foreach (var f in scene.FloorPlan)
        {
            if (f.RoomId.Length == 0 || f.PolygonWorld.Length < 3) continue;
            Set(f.RoomId, new RoomFloor { Hull = f.PolygonWorld, Declared = overlayOf.GetValueOrDefault(f.RoomId)?.Y });
        }
        foreach (var r in scene.Rooms)
        {
            if (r.RoomId.Length == 0 || r.Level == 0 || r.Outline.Length < 3) continue;
            Set(r.RoomId, new RoomFloor
            {
                Hull = r.Outline,
                Declared = roomPlateTop.TryGetValue(r.RoomId, out var pt) ? pt : overlayOf.GetValueOrDefault(r.RoomId)?.Y,
            });
        }
        foreach (var (id, floor) in floors)
            if (walkY.TryGetValue(id, out var declared)) floor.Declared = declared;
        st.RoomFloors.Clear();
        st.RoomFloors.AddRange(floors);

        var measured = slot.PropBoxes = MeasurePropBoxes(slot);
        slot.NavFootprints = MeasureNavFootprints(slot, scene, measured);
        st.DeriveAll(roomId => RoomPropBoxes(measured, roomId), slot.Places);
        // Taken before the request: an outline that ends in between must still be followed by one that bakes.
        var waiting = slot.NavFootprints.Where(f => f.Pending).Select(f => f.Outline).Distinct().ToList();
        RequestNavBake(slot);
        if (waiting.Count > 0) _ = BakeWhenOutlinedAsync(slot, waiting);
    }

    /// <summary>
    /// The box measure of <c>deriveRoomSpots</c>, done once per <see cref="DeriveStands"/>: the WORLD bounding box of every
    /// placed prop (a stand-in box too; an object without a mesh has none). The room stands
    /// (<see cref="RoomPropBoxes"/>) reads this list; the navigation reads <see cref="MeasureNavFootprints"/>.
    /// </summary>
    private static List<MeasuredPropBox> MeasurePropBoxes(LocationSlot slot)
    {
        var group = slot.Group;
        var boxes = new List<MeasuredPropBox>();
        foreach (var rec in slot.Placements)
        {
            if (rec.Spec.Role != "prop" || rec.Node is not { } node || !GodotObject.IsInstanceValid(node)) continue;
            var frame = group.Transform * ChainTo(node.GetParent(), group);
            var box = ModelPlacement.Measure(node, frame);
            if (box.Size == Vector3.Zero && box.Position == Vector3.Zero) continue;   // no mesh measured
            var end = box.End;
            boxes.Add(new MeasuredPropBox(rec.Spec, new Overview.Vec3(box.Position.X, box.Position.Y, box.Position.Z),
                                          new Overview.Vec3(end.X, end.Y, end.Z)));
        }
        return boxes;
    }

    /// <summary>The furniture outlines of this world, one per model (<see cref="Nav.PropOutlines"/>).</summary>
    internal Nav.PropOutlines Outlines { get; init; } = new();

    /// <summary>
    /// Fix plan step 1: the <see cref="PropFootprint"/> of every placement the navigation looks at
    /// (<see cref="NavSource.IsObstacleSpec"/>), for the band <c>storey floor + climb … storey floor + agent height</c>
    /// (<see cref="NavSource.StoreyFloorY"/>), in the frame of the placement's yaw node (its x axis after the prop's and the
    /// location's yaw). The outline itself is the model's (<see cref="Outlines"/>): equal placements share one, a large model
    /// is rastered on a worker, and until then the entry is <see cref="MeasuredFootprint.Pending"/>.
    /// </summary>
    private List<MeasuredFootprint> MeasureNavFootprints(LocationSlot slot, ScenePayload scene, IReadOnlyList<MeasuredPropBox> boxes)
    {
        var group = slot.Group;
        var p = Nav.NavBakeParams.Current;
        var result = new List<MeasuredFootprint>();
        var seen = new HashSet<ulong>();
        foreach (var rec in slot.Placements)
        {
            if (!Nav.NavSource.IsObstacleSpec(rec.Spec) || rec.Node is not { } node || !GodotObject.IsInstanceValid(node)) continue;
            var xf = group.Transform * ChainTo(node.GetParent(), group) * node.Transform;
            var basis = (node.GetNodeOrNull<Node3D>("Yaw") is { } yaw ? xf * yaw.Transform : xf).Basis;
            var axis = new P2(basis.X.X, basis.X.Z);
            // The placement's own frame: the world basis with the yaw turned back, the origin at the node.
            var (e1, e2) = Nav.PropFootprint.Axes(axis);
            var back = new Basis(new Vector3((float)e1.X, 0, (float)e2.X), Vector3.Up, new Vector3((float)e1.Z, 0, (float)e2.Z));
            var parts = new List<Nav.FacePart>();
            CollectFaces(slot, node, new Transform3D(back * xf.Basis, Vector3.Zero), parts, seen);
            if (parts.Count == 0) continue;   // no mesh: no outline (as the box measure skips it)

            double floor = Nav.NavSource.StoreyFloorY(scene, slot.Stands.Frame, rec.Spec.Level);
            double low = floor + p.AgentMaxClimb, high = floor + p.AgentHeight;
            var origin = new Overview.Vec3(xf.Origin.X, xf.Origin.Y, xf.Origin.Z);
            var outline = Outlines.Of(parts, low - origin.Y, high - origin.Y);
            var box = boxes.FirstOrDefault(b => ReferenceEquals(b.Spec, rec.Spec));
            double aabb = box is null ? 0 : (box.Max.X - box.Min.X) * (box.Max.Z - box.Min.Z);
            result.Add(new MeasuredFootprint(rec.Spec, outline, axis, origin, low, high, aabb));
        }
        foreach (var stale in slot.OwnFaces.Keys.Where(k => !seen.Contains(k)).ToList()) slot.OwnFaces.Remove(stale);
        return result;
    }

    /// <summary>
    /// Every mesh under <paramref name="node"/> with its way into the frame <paramref name="xf"/> maps into (the node's own
    /// transform included). The triangles come with the GLB template (<see cref="ModelCache.FacesOf"/>); only a mesh without
    /// one — a stand-in box, a moving part split off its model — is read from the engine, once while it stands.
    /// </summary>
    private void CollectFaces(LocationSlot slot, Node node, Transform3D xf, List<Nav.FacePart> parts, HashSet<ulong> seen)
    {
        var mesh = node switch
        {
            MeshInstance3D mi => mi.Mesh,
            ImporterMeshInstance3D imi => imi.Mesh?.GetMesh(),
            _ => null,
        };
        if (mesh is not null)
        {
            var faces = _models.FacesOf(mesh);
            if (faces is null)
            {
                ulong id = mesh.GetInstanceId();
                seen.Add(id);
                if (!slot.OwnFaces.TryGetValue(id, out faces))
                {
                    var read = mesh.GetFaces();
                    slot.OwnFaces[id] = faces = new Nav.MeshFaces(MemoryMarshal.Cast<Vector3, float>(read).ToArray(),
                                                                  Enumerable.Range(0, read.Length).ToArray());
                }
            }
            if (faces.Triangles > 0)
            {
                Basis b = xf.Basis;
                parts.Add(new Nav.FacePart(faces, new Mat3(b.X.X, b.Y.X, b.Z.X, b.X.Y, b.Y.Y, b.Z.Y, b.X.Z, b.Y.Z, b.Z.Z),
                                           new Overview.Vec3(xf.Origin.X, xf.Origin.Y, xf.Origin.Z)));
            }
        }
        foreach (var child in node.GetChildren())
            if (child is Node3D c) CollectFaces(slot, c, xf * c.Transform, parts, seen);
    }

    /// <summary><c>roomProps</c>: the measured boxes of the room's props.</summary>
    private static List<SpotBox> RoomPropBoxes(IReadOnlyList<MeasuredPropBox> measured, string roomId)
        => measured.Where(b => b.Spec.RoomId == roomId).Select(b => new SpotBox(b.Min, b.Max)).ToList();
}

/// <summary>One placed prop's measured world box (<see cref="WorldBuilder.DeriveStands"/>).</summary>
internal sealed record MeasuredPropBox(SceneModelSpec Spec, Overview.Vec3 Min, Overview.Vec3 Max);

/// <summary>
/// One furniture placement for the navigation: its model's outline and where it stands, plus its old AABB area (log).
/// </summary>
internal sealed class MeasuredFootprint
{
    private readonly P2 _axis;
    private readonly Overview.Vec3 _origin;
    private readonly double _low, _high;
    private Nav.PropFootprint.Result? _placed;

    public MeasuredFootprint(SceneModelSpec spec, Nav.PropOutlines.Outline outline, P2 axis, Overview.Vec3 origin, double low, double high, double aabbArea)
    {
        (Spec, Outline, AabbArea) = (spec, outline, aabbArea);
        (_axis, _origin, _low, _high) = (axis, origin, low, high);
    }

    public SceneModelSpec Spec { get; }
    public Nav.PropOutlines.Outline Outline { get; }
    public double AabbArea { get; }
    /// <summary>The outline is still being computed.</summary>
    public bool Pending => !Outline.Ready;
    /// <summary>The outline in the world (null: nothing in the walking band, or still pending).</summary>
    public Nav.PropFootprint.Result? Footprint
        => _placed ??= Outline.Value is { } own ? Nav.PropFootprint.Placed(own, _axis, _origin, _low, _high) : null;
}
