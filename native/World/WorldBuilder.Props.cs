using System;
using AnimaNative.Api;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Scene;
using AnimaNative.Embody;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// The view-side extras of the mounted placements (Task 18): texture slots (pictures, glass, mirror panes), door props,
/// prop lights and the room ambience under the light focus — sceneRecipe.ts <c>fillSlots</c> / <c>registerDoorProp</c> /
/// <c>reliftPlacement</c>'s light and main.ts' frame hook (<c>engine.lightPool.update</c>, the ambience lines).
/// </summary>
public sealed partial class WorldBuilder
{
    /// <summary>The one prop light pool of the world (null before the build).</summary>
    public PropLightPool? PropLights { get; private set; }
    /// <summary>The mirror passes of the world (null before the build).</summary>
    public MirrorPanes? Mirrors { get; private set; }
    /// <summary>Seed of the flicker phases (the check pins it; the browser uses Math.random).</summary>
    public int? LightSeed { get; init; }

    /// <summary>Every picture load started (the check awaits them).</summary>
    public List<Task> SlotLoads { get; } = new();

    /// <summary><c>fillSlots</c>: the placement's texture slots, its picture loads remembered.</summary>
    private SlotHandle? FillSlots(Node3D placed, SceneModelSpec spec)
    {
        var h = SlotMaterials.Apply(placed, spec, LoadPictureAsync, Mirrors, _log);
        if (h is not null) lock (SlotLoads) SlotLoads.AddRange(h.Loads);
        return h;
    }

    /// <summary>
    /// <c>slotTexture</c>: a slot picture by its payload URL — fetched and decoded per placement (not cached by URL,
    /// like the browser: a texture belongs to the placement that holds it). Null on any failure.
    /// </summary>
    public async Task<ImageTexture?> LoadPictureAsync(string url)
    {
        try
        {
            var bytes = await _source.GetBytesAsync(url);
            var img = await Task.Run(() =>
                {
                    using var parse = (_source as AnimaApi)?.Measurements.Time("texture", "parse");
                    return SurfaceLibrary.Decode(bytes);
                });
            return ImageTexture.CreateFromImage(img);
        }
        catch (Exception e)
        {
            _log($"slot picture {url} failed ({e.Message}) — the surface stays as modelled");
            return null;
        }
    }

    /// <summary>
    /// <c>placementLightPosition(rec.parent ?? tile.group, anchor, bottom_y + lift, light)</c>: the base anchor through the
    /// parent's frame (the location group's transform times the chain under it), plus the light's world offset.
    /// </summary>
    public static Vector3 LightPosition(Node3D group, PlacedModel rec)
    {
        var light = rec.Spec.Light!;
        var frame = group.Transform * ChainTo(rec.Parent, group);
        var p = Scene.PropLights.LightPositionInFrame(CutMaterials.ColumnMajor(frame), rec.Spec.AnchorX, rec.Spec.AnchorZ,
                                                rec.Spec.BottomY + rec.Lift, light.Offset.X, light.Offset.Z, light.HeightM);
        return new Vector3((float)p.X, (float)p.Y, (float)p.Z);
    }

    /// <summary>
    /// Paket 3 D2: the rotation a spot's bearing is turned by — the placement frame of <see cref="LightPosition"/> (the
    /// location's yaw and the chain under it).
    /// </summary>
    public static Basis LightFrame(Node3D group, PlacedModel rec) => (group.Transform * ChainTo(rec.Parent, group)).Basis;

    /// <summary>Paket 3 D6: the camera's position, forward axis and half its vertical field of view, for the effect selection.</summary>
    public static ViewCone? ViewOf(Camera3D? camera)
    {
        if (camera is null || !GodotObject.IsInstanceValid(camera) || !camera.IsInsideTree()) return null;
        var t = camera.GlobalTransform;
        var f = -t.Basis.Z.Normalized();
        return new ViewCone(new Overview.Vec3(t.Origin.X, t.Origin.Y, t.Origin.Z), new Overview.Vec3(f.X, f.Y, f.Z), camera.Fov / 2);
    }

    /// <summary>A location leaves (dropped or remounted): its lights, mirror passes and picture work go with it.</summary>
    private void ReleaseProps(LocationSlot slot)
    {
        foreach (var rec in slot.Placements.Concat(slot.LightPlacements))
            if (rec.LightId is { } id)
            {
                PropLights?.Remove(id);
                rec.LightId = null;
            }
        if (GodotObject.IsInstanceValid(slot.Group)) Mirrors?.DetachUnder(slot.Group);
    }

    /// <summary>
    /// The visible rooms the lights read (main.ts <c>visibleLightRooms</c>): every room group whose own flag is on —
    /// the storey filter's verdict, not the crossfade (a lamp in a closed house still lights, like in the browser).
    /// </summary>
    public HashSet<string> VisibleLightRooms()
    {
        var rooms = new HashSet<string>();
        foreach (var slot in _slots.Values)
        {
            if (!GodotObject.IsInstanceValid(slot.Group)) continue;
            foreach (var rg in slot.Storeys.Rooms.Values)
                if (GodotObject.IsInstanceValid(rg.Node) && rg.Node.Visible) rooms.Add($"{slot.Loc.Id}:{rg.Id}");
        }
        return rooms;
    }

    /// <summary>
    /// The prop half of main.ts' frame hook: <c>engine.lightPool.update(dt, lightFocus, nightFactor, visibleLightRooms)</c>,
    /// the mirror passes of this frame (three's render hooks) and avatar-distance door swing in every mode (Task 51).
    /// <paramref name="motion"/> is the motion second the screens and holograms are shown at (Paket 6).
    /// </summary>
    public void TickProps(double dt, Camera3D? camera, Vector3 focus, double night, Vector3? avatar = null, string avatarRoom = "", string groundRoom = "",
                          string? insideLoc = null, double motion = 0, bool embodied = false)
    {
        using var hitch = AnimaNative.Ui.HitchLog.Time("WorldBuilder.TickProps");
        if (PropLights is { Visible: true } pool) pool.Tick(dt, focus, night, VisibleLightRooms(), ViewOf(camera));
        foreach (var slot in _slots.Values)
        {
            double glow = GlowNight(slot.Loc.Id, insideLoc, night);
            foreach (var rec in slot.Placements)
            {
                rec.Glow?.SetNight(glow);
                rec.Signs?.Tick(dt, PropLights, rec.LightId);
                rec.Motion?.Tick(motion, PropLights, rec.LightId);
            }
        }
        WorldProps?.TickGlow(dt, night, motion);
        Flights?.Tick(dt, motion, night, camera?.GlobalPosition ?? focus);
        Viaducts?.Tick(dt, motion, night, focus, camera?.GlobalPosition ?? focus, avatar is not null && embodied);
        if (camera is not null) Mirrors?.Tick(camera);
        // Task 51 / E7-T6 §0.9: avatar proximity in ALL modes; light/camera focus never stands for the avatar.
        foreach (var slot in _slots.Values)
        {
            var room = slot.RoomIdOf(avatarRoom) ?? (avatarRoom == groundRoom ? groundRoom : "");
            int level = slot.Stands.RoomLevels.TryGetValue(room, out int own) ? own
                : room.Length > 0 && room != groundRoom ? slot.LevelFilter : 0;
            var local = avatar is { } p ? SceneView.WorldToTile(slot.Stands.Frame, p.X, p.Z) : (AnimaNative.Scatter.P2?)null;
            var locks = slot.Loc.Id == _locks.Loc ? _locks.Rooms : null;
            foreach (var rec in slot.Placements)
                if (rec.Door is { } door)
                {
                    double distance = local is { } at ? double.Hypot(at.X-door.At.X, at.Z-door.At.Z) : double.PositiveInfinity;
                    DoorProps.Tick(door, dt, DoorSwing.DoorDistance(door.Level, level, distance), Locks.DoorwayLock(door.Rooms, locks, room) is null);
                }
        }
    }

    /// <summary>
    /// The night the lit windows of a location take (acceptance Paket 4 H1): the world's night — except for the location
    /// the look point stands inside a room of (<paramref name="insideLoc"/>): its windows glow for the street only, from
    /// inside they are plain glass with the outside behind them.
    /// </summary>
    public static double GlowNight(string locId, string? insideLoc, double night) => locId == insideLoc ? 0 : night;

    /// <summary>The local mesh box of a building node, measured once per node (the mesh walk is not per frame).</summary>
    private readonly Dictionary<ulong, Aabb?> _buildingBoxes = new();

    /// <summary>
    /// The location whose building the camera stands inside (its mesh box in the building's own frame holds the eye) —
    /// the windows' "inside" when no room of an open location is under the look point (an overview camera, a shot);
    /// null outside every building.
    /// </summary>
    public string? BuildingAt(Vector3 eye)
    {
        foreach (var slot in _slots.Values)
            foreach (var rec in slot.Placements)
            {
                if (!rec.IsBuilding || rec.Node is not { } node || !GodotObject.IsInstanceValid(node)) continue;
                ulong id = node.GetInstanceId();
                if (!_buildingBoxes.TryGetValue(id, out var box)) _buildingBoxes[id] = box = LocalBox(node);
                if (box is { } b && b.HasPoint(node.GlobalTransform.AffineInverse() * eye)) return slot.Loc.Id;
            }
        return null;
    }

    private static Aabb? LocalBox(Node3D node)
    {
        var inv = node.GlobalTransform.AffineInverse();
        Aabb? box = null;
        void Visit(Node n)
        {
            if (n is MeshInstance3D mi && mi.Mesh is not null)
            {
                var local = inv * mi.GlobalTransform * mi.GetAabb();
                box = box is { } a ? a.Merge(local) : local;
            }
            foreach (var c in n.GetChildren()) Visit(c);
        }
        Visit(node);
        return box;
    }

    /// <summary>
    /// The room ambience under the light focus (main.ts): in the OPEN location only, the smallest room rectangle under
    /// the focus (<c>roomAt</c>), else the storey corridor (<c>corridorAt</c>); that room's <c>ambience</c>, null = neutral.
    /// </summary>
    /// <summary>
    /// The look point stands inside a room of the open location that is not its ground (§ A17b rule 5: the outdoor fog
    /// gives way there). The ground room and "no room" are outdoors.
    /// </summary>
    public bool InteriorAt(string? openId, Vector3 focus)
    {
        if (RoomAt(openId, focus, shownStorey: false) is not { Length: > 0 } room) return false;
        return !DetailGroundRooms(openId!).Contains(room);
    }

    /// <summary>
    /// The point whose atmosphere zone counts (§ A17d): the look point, but inside a room of the open location that
    /// location's centre — a house at a zone's border has one look in all its rooms. Place = its id then, else null.
    /// </summary>
    public (Vector3 At, bool Inside, string? Place) ZonePointAt(string? openId, Vector3 focus)
        => InteriorAt(openId, focus) ? (_slots[openId!].Group.Position, true, openId) : (focus, false, null);

    public SceneAmbience? AmbienceAt(string? openId, Vector3 focus)
    {
        if (openId is null || !_slots.TryGetValue(openId, out var slot)) return null;
        var room = RoomAt(openId, focus, shownStorey: false);
        return room is not null && slot.RoomAmbience.TryGetValue(room, out var a) ? a : null;
    }

    /// <summary>
    /// The room id under &lt;paramref name="focus"/&gt; in the OPEN location: the smallest room rectangle
    /// (&lt;c&gt;roomAt&lt;/c&gt;), else the storey corridor (&lt;c&gt;corridorAt&lt;/c&gt;); null = no room there or nothing open.
    /// The room ambience and the spectator's listening room (HUD field &lt;c&gt;focusRoom&lt;/c&gt;) both read it.
    /// &lt;paramref name="shownStorey"/&gt;: only rooms and the corridor of the storey the open view shows
    /// (&lt;c&gt;LevelFilter&lt;/c&gt;) — the spectator hears the floor it looks at, not a smaller room below it.
    /// </summary>
    public string? RoomAt(string? openId, Vector3 focus, bool shownStorey)
    {
        if (openId is null || !_slots.TryGetValue(openId, out var slot) || !GodotObject.IsInstanceValid(slot.Group)) return null;
        var g = slot.Group.Position;
        var frame = new TileFrame(new Overview.Vec3(g.X, g.Y, g.Z), slot.Group.Rotation.Y);
        var p = SceneView.WorldToTile(frame, focus.X, focus.Z);
        if (!shownStorey)
            return Ambience.RoomAtRects(slot.RoomRects, p.X, p.Z) ?? Ambience.CorridorAtOutline(slot.Corridors, p.X, p.Z);
        int level = slot.LevelFilter;
        var rects = slot.RoomRects.Where(r => !slot.Stands.RoomLevels.TryGetValue(r.Key, out int lv) || lv == level);
        return Ambience.RoomAtRects(rects, p.X, p.Z)
            ?? Ambience.CorridorAtOutline(slot.Corridors.Where(c => c.Level == level), p.X, p.Z);
    }
}
