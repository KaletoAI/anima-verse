using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using AnimaNative.Embody;
using AnimaNative.Nav;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// The navigation of the near mounts (plan 2026-11-25-client-ausfuehrung-e2, Task 4; decisions 3–6, 8). A location is
/// baked when it turns near and after every <see cref="DeriveStands"/> while it stays near; the source fingerprint
/// decides whether anything is baked at all, a 16-entry memory cache keeps the storey meshes of recent fingerprints.
/// A finished bake becomes a PENDING map; the navigation server's <c>MapChanged</c> arms it (the current locks are
/// applied) and swaps it in once it answers with its current state — so a location never has a frame without a path.
/// The signal is subscribed only while a map is pending (review N-W1). Hand derivations and the check sections
/// N9–N13: native/fixtures/README.md, section "Nav world"; check: <c>--check nav</c>.
/// </summary>
public sealed partial class WorldBuilder
{
    private const int NavCacheSize = 16;

    /// <summary>A navigation was swapped in or released for the slot.</summary>
    public event Action<LocationSlot>? NavChanged;

    /// <summary>One running bake of a slot: the slot generation and fingerprint it started for; Stale = a newer source waits.</summary>
    private sealed class NavJob
    {
        public required int Generation { get; init; }
        public required string Fingerprint { get; init; }
        public bool Stale { get; set; }
    }

    /// <summary>A created map waiting for the server's sync; Armed = the current locks were applied at its first MapChanged.</summary>
    private sealed class PendingNav
    {
        public required LocationSlot Slot { get; init; }
        public required LocationNav Nav { get; init; }
        public bool Armed { get; set; }
    }

    private readonly Dictionary<LocationSlot, NavJob> _navJobs = new();
    private readonly Dictionary<LocationSlot, PendingNav> _navPending = new();
    private readonly Dictionary<string, NavigationMesh[]> _navCache = new();
    private readonly LinkedList<string> _navCacheOrder = new();
    private bool _navSubscribed;
    private NavOverlay? _navOverlay;
    private bool _navOverlayVisible;

    /// <summary>
    /// F9 (Task 7): the <see cref="NavOverlay"/> of the open location is shown. It is rebuilt whenever a navigation is
    /// swapped in or released (<see cref="NavChanged"/>), the locks change (<see cref="SetLocks"/>) or another location
    /// opens (<see cref="SetOpen"/>); hidden, it holds no mesh.
    /// </summary>
    public bool NavOverlayVisible
    {
        get => _navOverlayVisible;
        set
        {
            _navOverlayVisible = value;
            RefreshNavOverlay();
        }
    }

    /// <summary>The overlay node (null until first shown; check O1).</summary>
    internal NavOverlay? NavOverlayNode => _navOverlay is { } n && GodotObject.IsInstanceValid(n) ? n : null;

    /// <summary>Rebuilds the overlay from the open location's navigation, or hides it; created under the locations root on first show.</summary>
    private void RefreshNavOverlay()
    {
        var node = NavOverlayNode;
        if (!_navOverlayVisible)
        {
            if (node is null) return;
            node.Visible = false;
            node.Rebuild(null);
            return;
        }
        if (node is null)
        {
            if (_places is null || !GodotObject.IsInstanceValid(_places)) return;
            node = _navOverlay = new NavOverlay();
            _places.AddChild(node);
        }
        var open = _openPin is { } id && _slots.TryGetValue(id, out var slot) && slot.Open ? slot.Nav : null;
        node.Rebuild(open);
        node.Visible = true;
    }

    /// <summary>A navigation was swapped in or released: the event and the overlay.</summary>
    private void OnNavChanged(LocationSlot slot)
    {
        NavChanged?.Invoke(slot);
        RefreshNavOverlay();
    }

    /// <summary>The MapChanged handler is subscribed (exactly while a map is pending; checks N11/N13).</summary>
    internal bool NavMapChangedSubscribed => _navSubscribed;
    /// <summary>How often the handler saw a pending map (check N13 counts the swap of a fresh map at its first MapChanged).</summary>
    internal int NavArmCalls { get; private set; }
    /// <summary>Bakes whose result was thrown away (released, stopped, remounted or superseded; checks N11/N13).</summary>
    internal int NavBakesDropped { get; private set; }
    /// <summary>A bake of the slot is running.</summary>
    internal bool NavBaking(LocationSlot slot) => _navJobs.ContainsKey(slot);

    private LocationNav? _outdoorNav;

    /// <summary>
    /// Plan E3 Task 11 (spec 5d "Außenwelt"): the world map out in the open — no region, only the avoidance of the figures
    /// walking outside every location. Created at the first use, released with the residency (<see cref="StopNav"/>);
    /// a figure's agent changes between it and a location's map with <see cref="LocationNav.MoveAgentTo"/>.
    /// </summary>
    public LocationNav OutdoorNav => _outdoorNav ??= LocationNav.CreateOutdoor();

    private readonly Dictionary<(string Loc, int Level), (LocationSlot Slot, ScenePayload Scene, TileFrame Frame, List<WallSegment> Segments)>
        _orderWalls = new();

    /// <summary>
    /// Plan E3 Task 11: the walls of the location's storey nearest to the height <paramref name="y"/> (the storeys of its
    /// navigation) in world xz, with the body radius — the wall clamp of an avoided order step. Unlike
    /// <see cref="PlayerWalls"/> it does not depend on the interior being shown: NPCs walk the same walls either way.
    /// Null without a navigation, a scene or walls.
    /// </summary>
    public (IReadOnlyList<WallSegment> Segments, double Radius)? OrderWalls(string locationId, double y)
    {
        if (!_slots.TryGetValue(locationId, out var tile) || tile.Nav is not { } nav || tile.Scene is not { } scene
            || nav.Source.Storeys.Count == 0) return null;
        int level = nav.Source.Storeys.OrderBy(s => Math.Abs(s.FloorY - y)).First().Level;
        var key = (tile.Loc.Id, level);
        var frame = tile.Stands.Frame;
        if (!_orderWalls.TryGetValue(key, out var cache) || cache.Slot != tile || cache.Scene != scene || cache.Frame != frame)
        {
            var segments = Collide.WallSegments(scene, level).Select(s =>
            {
                var a = SceneView.TileToWorld(frame, s.Ax, s.Az);
                var b = SceneView.TileToWorld(frame, s.Bx, s.Bz);
                return new WallSegment(a.X, a.Z, b.X, b.Z);
            }).ToList();
            cache = (tile, scene, frame, segments);
            _orderWalls[key] = cache;
        }
        return cache.Segments.Count == 0 ? null : (cache.Segments, Collide.BodyRadius(scene.K));
    }

    /// <summary>
    /// The swapped navigation of the slot (never a pending one). It stays the same through <see cref="SetLocks"/>, even
    /// while it reports <c>Ready == false</c> until its next iteration (review N-W4).
    /// </summary>
    public LocationNav? NavFor(LocationSlot? slot) => slot?.Nav;

    /// <summary>
    /// Task 6: the outer points of the slot's outside doors (<see cref="NavThreshold.OuterPoint"/>, threshold centre +
    /// outward normal · (t/2 + r)) — where a click walk to a target outside the footprint leaves the navmesh.
    /// </summary>
    public IReadOnlyList<P2> NavOutsideDoors(LocationSlot slot)
        => slot.Nav is { } nav
            ? nav.Source.Thresholds.Where(t => t.Outside && t.OuterPoint is not null).Select(t => t.OuterPoint!.Value).ToList()
            : Array.Empty<P2>();

    /// <summary>
    /// Decision 8 with the fix plan's step 1 and B6b blocker boxes: the furniture of the slot (<see cref="NavSource.IsObstacleSpec"/>:
    /// role prop, no door, not walkable, no window) as its real outline — one entry per rectangle of each placement's
    /// <see cref="PropFootprint"/>, measured in the last <see cref="DeriveStands"/>; <c>Level</c> = the spec's storey — plus every
    /// <see cref="BlockBox"/> overlapping the world AABB of the slot's outline as a storey-0 <see cref="NavProp"/> spanning the full
    /// storey-0 walking band (<c>[floor0, floor0 + storey_m]</c>). A placement with nothing in the walking band gives none.
    /// B6b fix round 2, in the same band and after the boxes: every barrier with <c>inside_places: true</c> whose polygon AABB
    /// overlaps the outline AABB grown by the storey-0 floor margin (<see cref="FloorMarginM"/>) as its raw polygon (grown
    /// by 0: the 2D bake's agent radius, 0.25 m, erodes the mesh off it), and the part outside <c>walk_bounds</c>
    /// (<see cref="OutsideBoundsBands"/>). Barriers without <c>inside_places</c> do not block inside the place and stay out.
    /// </summary>
    public IReadOnlyList<NavProp> NavProps(LocationSlot slot)
    {
        var props = slot.NavFootprints.Where(f => f.Footprint is not null)
                        .SelectMany(f => f.Footprint!.Outlines.Select(o => new NavProp(f.Spec.Level, f.Footprint.BottomY, f.Footprint.TopY, o)))
                        .ToList();
        if (Ground is { } ground && SlotOutlineBounds(slot) is { } bounds)
        {
            var blockers = ground.Catalog.Blockers;
            double bottomY = slot.Scene is { } scene
                ? NavSource.StoreyFloorY(scene, slot.Stands.Frame, 0)
                : slot.Stands.Frame.Center.Y;
            double storeyM = slot.Scene is { StoreyM: > 0 } sc ? sc.StoreyM : 3.0;
            double topY = bottomY + storeyM;
            foreach (var box in blockers.BoxesTouching(bounds.MinX, bounds.MinZ, bounds.MaxX, bounds.MaxZ))
            {
                var corners = WalkBlockers.Corners(box);
                if (corners.Length >= 3)
                    props.Add(new NavProp(0, bottomY, topY, corners));
            }
            double m = FloorMarginM;
            double minX = bounds.MinX - m, maxX = bounds.MaxX + m, minZ = bounds.MinZ - m, maxZ = bounds.MaxZ + m;
            foreach (var barrier in blockers.Barriers)
            {
                if (!barrier.InsidePlaces || barrier.Polygon.Count < 3) continue;
                if (barrier.Polygon.Max(q => q.X) < minX || barrier.Polygon.Min(q => q.X) > maxX
                    || barrier.Polygon.Max(q => q.Z) < minZ || barrier.Polygon.Min(q => q.Z) > maxZ) continue;
                props.Add(new NavProp(0, bottomY, topY, barrier.Polygon.ToArray()));
            }
            if (blockers.Bounds is { Count: >= 3 } walkBounds)
                foreach (var band in OutsideBoundsBands(walkBounds, minX, minZ, maxX, maxZ))
                    props.Add(new NavProp(0, bottomY, topY, band));
        }
        return props;
    }

    /// <summary>
    /// How far storey 0's floor can reach past the place outline: the boundary is pushed out by agent radius +
    /// <see cref="NavSource.BoundaryMarginM"/> (0.30 m), a convex corner's mitre up to four times that before it is bevelled
    /// (<see cref="NavSource.OffsetRing"/>) — 1.2 m.
    /// </summary>
    private static double FloorMarginM => 4 * (NavBakeParams.Current.AgentRadius + NavSource.BoundaryMarginM);

    /// <summary>
    /// B6b fix round 2: the ground outside <c>walk_bounds</c> near the rectangle <c>[minX, maxX] × [minZ, maxZ]</c> as
    /// obstruction quads. For every bounds edge that meets the rectangle, a band of width W (the rectangle's diagonal, so
    /// it reaches every point of the rectangle beyond the edge's line) on the edge's outer side (the ring made
    /// counter-clockwise, outer normal <c>(e.z, −e.x)</c> as in <see cref="NavSource.OffsetRing"/>); at a convex corner the
    /// band is lengthened by W along the edge, so the corner's outer wedge is covered too. Exact for convex bounds; at a
    /// concave notch narrower than W a band may also cover ground inside the bounds (conservative: less mesh, never more).
    /// </summary>
    internal static List<P2[]> OutsideBoundsBands(IReadOnlyList<P2> bounds, double minX, double minZ, double maxX, double maxZ)
    {
        var bands = new List<P2[]>();
        var ring = bounds.ToArray();
        int n = ring.Length;
        if (n < 3) return bands;
        double area = 0;
        for (int i = 0; i < n; i++) area += ring[i].X * ring[(i + 1) % n].Z - ring[(i + 1) % n].X * ring[i].Z;
        if (area < 0) Array.Reverse(ring);
        double w = double.Hypot(maxX - minX, maxZ - minZ);
        bool Convex(int i)
        {
            P2 prev = ring[(i - 1 + n) % n], cur = ring[i], next = ring[(i + 1) % n];
            return (cur.X - prev.X) * (next.Z - cur.Z) - (cur.Z - prev.Z) * (next.X - cur.X) > 1e-12;
        }
        for (int i = 0; i < n; i++)
        {
            P2 a = ring[i], b = ring[(i + 1) % n];
            double len = double.Hypot(b.X - a.X, b.Z - a.Z);
            if (len < 1e-9 || !SegmentMeetsRect(a, b, minX, minZ, maxX, maxZ)) continue;
            double ex = (b.X - a.X) / len, ez = (b.Z - a.Z) / len, nx = ez, nz = -ex;
            double back = Convex(i) ? w : 0, ahead = Convex((i + 1) % n) ? w : 0;
            var p0 = new P2(a.X - ex * back, a.Z - ez * back);
            var p1 = new P2(b.X + ex * ahead, b.Z + ez * ahead);
            bands.Add(new[] { p0, p1, new P2(p1.X + nx * w, p1.Z + nz * w), new P2(p0.X + nx * w, p0.Z + nz * w) });
        }
        return bands;
    }

    /// <summary>The segment a → b meets the closed rectangle (Liang–Barsky clip).</summary>
    private static bool SegmentMeetsRect(P2 a, P2 b, double minX, double minZ, double maxX, double maxZ)
    {
        double t0 = 0, t1 = 1, dx = b.X - a.X, dz = b.Z - a.Z;
        bool Clip(double p, double q)
        {
            if (Math.Abs(p) < 1e-15) return q >= 0;
            double r = q / p;
            if (p < 0) { if (r > t1) return false; if (r > t0) t0 = r; }
            else { if (r < t0) return false; if (r < t1) t1 = r; }
            return true;
        }
        return Clip(-dx, a.X - minX) && Clip(dx, maxX - a.X) && Clip(-dz, a.Z - minZ) && Clip(dz, maxZ - a.Z);
    }

    private static Overview.BoundsXZ? SlotOutlineBounds(LocationSlot slot)
    {
        IReadOnlyList<P2>? boundary = slot.Loc.Boundary is { Length: >= 3 } locB
            ? SceneView.SanitizePolygon(locB.Select(p => new P2(p.X, p.Z)).ToArray())
            : null;
        boundary ??= slot.Scene is { } scene ? SceneView.SanitizePolygon(scene.Boundary) : null;
        return SceneView.TileWorldBounds(slot.Stands.Frame, boundary);
    }

    /// <summary>
    /// Decision 5: bake the slot's navigation if its source changed. Not near or nothing walkable → released; the same
    /// fingerprint as the active (or pending) map → nothing; a bake running → it is marked stale when the source differs
    /// from its own; else a cache hit or a new bake, which ends as a pending map (<see cref="OnNavMapChanged"/>).
    /// While a furniture outline is still being computed nothing is baked: the source is not known yet, and
    /// <see cref="BakeWhenOutlinedAsync"/> asks again.
    /// </summary>
    internal void RequestNavBake(LocationSlot slot)
    {
        if (_residencyStopped || slot.Ring != Ring.Near || slot.Scene is not { } scene || Height is null)
        {
            ReleaseNav(slot);
            return;
        }
        if (slot.NavFootprints.Any(f => f.Pending))
        {
            // A running bake is for an older source; the request that follows the outlines clears the mark if it is the same.
            if (_navJobs.TryGetValue(slot, out var older)) older.Stale = true;
            return;
        }
        var p = NavBakeParams.Current;
        var src = NavSource.Build(scene, slot.Stands.Frame, slot.Places, NavProps(slot), slot.IsBuilding, p);
        if (src.IsEmpty)
        {
            ReleaseNav(slot);
            return;
        }
        if (_navJobs.TryGetValue(slot, out var job))
        {
            job.Stale = job.Fingerprint != src.Fingerprint;
            return;
        }
        if (slot.Nav?.Fingerprint == src.Fingerprint)
        {
            DropPending(slot);   // a newer source came back to the active one
            return;
        }
        if (_navPending.TryGetValue(slot, out var pending) && pending.Nav.Fingerprint == src.Fingerprint) return;

        var watch = Stopwatch.StartNew();
        LogNavProps(slot);
        if (CachedNav(src.Fingerprint) is { } meshes)
        {
            LogBake(slot, src, watch, hit: true);
            AddPending(slot, src, meshes, p);
            return;
        }
        var started = new NavJob { Generation = slot.Generation, Fingerprint = src.Fingerprint };
        _navJobs[slot] = started;
        _ = BakeAsync(slot, src, p, started, watch);
    }

    /// <summary>
    /// Waits for the outlines (<paramref name="waiting"/>) the last <see cref="DeriveStands"/> left to a worker, then asks
    /// for the bake — unless the slot was derived again, unmounted or freed meanwhile (the newer call waits for its own
    /// outlines). An outline that failed is logged and leaves its placement without one.
    /// </summary>
    private async System.Threading.Tasks.Task BakeWhenOutlinedAsync(LocationSlot slot, IReadOnlyList<PropOutlines.Outline> waiting)
    {
        var footprints = slot.NavFootprints;
        int generation = slot.Generation;
        var watch = Stopwatch.StartNew();
        try
        {
            await System.Threading.Tasks.Task.WhenAll(waiting.Select(o => o.Done));
        }
        catch (Exception e)
        {
            _log($"[nav] outlines loc={slot.Loc.Id} failed: {e.Message}");
        }
        if (!ReferenceEquals(slot.NavFootprints, footprints) || slot.Generation != generation) return;
        _log(FormattableString.Invariant($"[nav] outlines loc={slot.Loc.Id} props={footprints.Count} computed={waiting.Count} ms={watch.Elapsed.TotalMilliseconds:0.#}"));
        RequestNavBake(slot);
    }

    private async System.Threading.Tasks.Task BakeAsync(LocationSlot slot, NavSourceData src, NavBakeParams p, NavJob job, Stopwatch watch)
    {
        NavigationMesh[] meshes;
        try
        {
            var ground = Height;
            meshes = await NavBake.BakeStoreysAsync(src, p, ground is null ? null : ground.GroundAt);
        }
        catch (Exception e)
        {
            bool mine = _navJobs.TryGetValue(slot, out var cur) && cur == job;
            if (mine) _navJobs.Remove(slot);
            _log($"[nav] bake loc={slot.Loc.Id} failed: {e.Message}");
            // A newer source waited for this bake (final review E2, M-2): bake it now; the failed source is not retried.
            if (mine && job.Stale) RequestNavBake(slot);
            return;
        }
        RememberNav(src.Fingerprint, meshes);
        LogBake(slot, src, watch, hit: false);
        // Only the job still registered for the slot may publish; a release or a newer job replaced it otherwise.
        if (!_navJobs.TryGetValue(slot, out var current) || current != job)
        {
            NavBakesDropped++;
            return;
        }
        _navJobs.Remove(slot);
        if (_residencyStopped || slot.Generation != job.Generation || slot.Ring != Ring.Near
            || !_slots.TryGetValue(slot.Loc.Id, out var live) || live != slot)
        {
            NavBakesDropped++;
            return;
        }
        if (job.Stale)
        {
            NavBakesDropped++;
            RequestNavBake(slot);   // the source changed while this bake ran: bake the newest one
            return;
        }
        AddPending(slot, src, meshes, p);
    }

    /// <summary>Releases the slot's active and pending navigation and forgets a running bake (its result is dropped).</summary>
    internal void ReleaseNav(LocationSlot slot)
    {
        _navJobs.Remove(slot);
        DropPending(slot);
        if (slot.Nav is { } nav)
        {
            slot.Nav = null;
            nav.Free();
            OnNavChanged(slot);
        }
    }

    /// <summary>
    /// The navigation server synced a map (decision 4). A pending map is armed at its first MapChanged — the current
    /// locks applied — and swapped in as soon as it is ready: at once when the locks changed nothing, else at the next
    /// MapChanged after the change. The old map is freed; with nothing pending the handler unsubscribes.
    /// </summary>
    private void OnNavMapChanged(Rid map)
    {
        var entry = _navPending.Values.FirstOrDefault(e => e.Nav.Map == map);
        if (entry is null) return;
        NavArmCalls++;
        var slot = entry.Slot;
        if (!entry.Armed)
        {
            entry.Armed = true;
            entry.Nav.ApplyLocks(_locks.RoomsFor(slot.Loc.Id), _locks.AvatarRoom);
        }
        if (!entry.Nav.Ready) return;
        _navPending.Remove(slot);
        var old = slot.Nav;
        slot.Nav = entry.Nav;
        // Plan E3 Task 11: the figures' avoidance agents go over to the new map (AgentSetMap) before the old one is freed.
        old?.MoveAgentsTo(entry.Nav);
        old?.Free();
        OnNavChanged(slot);
        SyncNavSubscription();
    }

    /// <summary>The locks of <see cref="SetLocks"/> on every active and pending map (decision 3: the one lock path).</summary>
    private void ApplyNavLocks(LocationSlot slot)
    {
        var rooms = _locks.RoomsFor(slot.Loc.Id);
        slot.Nav?.ApplyLocks(rooms, _locks.AvatarRoom);
        if (_navPending.TryGetValue(slot, out var pending)) pending.Nav.ApplyLocks(rooms, _locks.AvatarRoom);
    }

    /// <summary>Review N-W1: StopResidency drops every bake, pending and active map, the subscription and the cache.</summary>
    private void StopNav()
    {
        _navJobs.Clear();
        foreach (var slot in _slots.Values.ToArray()) ReleaseNav(slot);
        foreach (var slot in _navPending.Keys.ToArray()) DropPending(slot);
        SyncNavSubscription();
        _navCache.Clear();
        _navCacheOrder.Clear();
        _orderWalls.Clear();
        _outdoorNav?.Free();
        _outdoorNav = null;
    }

    /// <summary>
    /// The baked meshes become the slot's pending map. A failure while creating the map is logged and leaves the slot
    /// with its active map (final review E2, M-2: it used to vanish in the discarded bake task).
    /// </summary>
    private void AddPending(LocationSlot slot, NavSourceData src, NavigationMesh[] meshes, NavBakeParams p)
    {
        DropPending(slot);
        LocationNav nav;
        try
        {
            nav = LocationNav.Create(src, meshes, p);
        }
        catch (Exception e)
        {
            _log($"[nav] map loc={slot.Loc.Id} failed: {e.Message}");
            return;
        }
        _navPending[slot] = new PendingNav { Slot = slot, Nav = nav };
        SyncNavSubscription();
    }

    private void DropPending(LocationSlot slot)
    {
        if (!_navPending.Remove(slot, out var pending)) return;
        pending.Nav.Free();
        SyncNavSubscription();
    }

    /// <summary>Subscribed exactly while a map is pending.</summary>
    private void SyncNavSubscription()
    {
        bool want = _navPending.Count > 0;
        if (want == _navSubscribed) return;
        if (want) NavigationServer3D.MapChanged += OnNavMapChanged;
        else NavigationServer3D.MapChanged -= OnNavMapChanged;
        _navSubscribed = want;
    }

    private NavigationMesh[]? CachedNav(string fingerprint)
    {
        if (!_navCache.TryGetValue(fingerprint, out var meshes)) return null;
        _navCacheOrder.Remove(fingerprint);
        _navCacheOrder.AddFirst(fingerprint);
        return meshes;
    }

    private void RememberNav(string fingerprint, NavigationMesh[] meshes)
    {
        if (_navCache.ContainsKey(fingerprint)) _navCacheOrder.Remove(fingerprint);
        _navCache[fingerprint] = meshes;
        _navCacheOrder.AddFirst(fingerprint);
        while (_navCacheOrder.Count > NavCacheSize)
        {
            _navCache.Remove(_navCacheOrder.Last!.Value);
            _navCacheOrder.RemoveLast();
        }
    }

    /// <summary>
    /// Fix plan step 0, one line per bake: the location's yaw (the frame of the tile, degrees), the furniture placements the
    /// navigation looks at, the summed area of their old world AABBs and of their footprint rectangles (m²) — the AABB grows
    /// with the yaw of prop and location, the footprint does not.
    /// </summary>
    private void LogNavProps(LocationSlot slot)
    {
        var inv = System.Globalization.CultureInfo.InvariantCulture;
        double aabb = slot.NavFootprints.Sum(f => f.AabbArea), real = slot.NavFootprints.Sum(f => f.Footprint?.Area ?? 0);
        _log(string.Format(inv, "[nav] props loc={0} yaw_deg={1:0.##} props={2} aabb_m2={3:0.##} footprint_m2={4:0.##}",
                           slot.Loc.Id, slot.Stands.Frame.Yaw * 180 / Math.PI, slot.NavFootprints.Count, aabb, real));
    }

    private void LogBake(LocationSlot slot, NavSourceData src, Stopwatch watch, bool hit)
        => _log($"[nav] bake loc={slot.Loc.Id} storeys={src.Storeys.Count} "
                + $"thresholds={src.Thresholds.Count} links={src.Links.Count} ms={watch.Elapsed.TotalMilliseconds:0.#} "
                + $"cache={(hit ? "hit" : "miss")}");
}
