using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using AnimaNative.Scene;
using Godot;
using CoreVec3 = AnimaNative.Overview.Vec3;

namespace AnimaNative.World;

/// <summary>
/// Paket 6 stage 4: the elevated railways of the worldmap (<c>viaducts</c>) and the trains on them. The server gives the finished
/// line, the level deck, the pillars and the timetable; where a train is follows from the motion second alone
/// (<see cref="MotionMath.TrainRuns"/>), so every player sees the same one at the same place.
///
/// The structure is one mesh per 60 m (culling) with one material per viaduct, the pillars one MultiMesh from the ground to the
/// deck. In the overview the deck between the camera and a look point under it is dithered away, so the square stays in sight;
/// embodied the corridor every outdoor material shares does that. A train is one light source (the point of it nearest to the
/// look point), one sound per line, and with moving scenery off the viaduct stands empty.
/// </summary>
public sealed partial class ViaductLayer : Node3D
{
    private const double ChunkM = 60, StepM = 4, MastEveryM = 30, WireY = 5.2;
    private const double HoleRadiusM = 10;

    private sealed class Run
    {
        public required Node3D Node;
        public required MeshInstance3D[] Cars;
        public required MeshInstance3D Spark;
        public string? Light;
    }

    private sealed class Built
    {
        public required ViaductSpec Spec;
        public required Node3D Node;
        public required ShaderMaterial Material;
        public MultiMeshInstance3D? Pillars;
        /// <summary>Where they stand (the engine gives a MultiMesh's transforms back with a renderer only).</summary>
        public Transform3D[] Feet = Array.Empty<Transform3D>();
        public readonly Dictionary<(string Line, long Run), Run> Runs = new();
        public readonly Dictionary<string, (ShaderMaterial Front, ShaderMaterial Mid, ShaderMaterial Rear, TrainMotion Of)> Paint = new();
        public readonly Dictionary<string, TrainSound> Sounds = new();
    }

    private readonly WorldHeight _height;
    private readonly PropLightPool? _lights;
    private readonly Dictionary<string, Built> _built = new();
    private string _raw = "";
    private double _lastMotion = double.NaN, _stood;

    /// <summary>Whether the player wants to hear the ambience.</summary>
    public Func<bool> SoundAllowed { get; set; } = () => true;
    /// <summary>The listener is inside a building.</summary>
    public bool Indoor { get; set; }

    /// <summary>The bench: what a world without a viaduct shows instead (a worldmap with <c>viaducts</c>).</summary>
    public JsonElement? Stand { get; set; }

    public IReadOnlyCollection<string> Ids => _built.Keys;
    /// <summary>The trains on the way: line id, run and how many cars are on the viaduct.</summary>
    public IEnumerable<(string Line, long Run, int Cars, string? Light)> Trains
        => _built.Values.SelectMany(b => b.Runs.Select(r => (r.Key.Line, r.Key.Run, r.Value.Cars.Count(c => c.Visible), r.Value.Light)));
    public TrainSound? SoundOf(string line) => _built.Values.Select(b => b.Sounds.GetValueOrDefault(line)).FirstOrDefault(s => s is not null);
    public ShaderMaterial? MaterialOf(string id) => _built.GetValueOrDefault(id)?.Material;
    public IReadOnlyList<Transform3D> PillarsOf(string id) => _built.GetValueOrDefault(id)?.Feet ?? Array.Empty<Transform3D>();

    public ViaductLayer(WorldHeight height, PropLightPool? lights)
    {
        (_height, _lights) = (height, lights);
        Name = "Viaducts";
    }

    public void SyncWorldMap(JsonElement map)
    {
        if (Stand is { } stand && !(map.ValueKind == JsonValueKind.Object && map.TryGetProperty("viaducts", out _))) map = stand;
        string raw = map.ValueKind == JsonValueKind.Object && map.TryGetProperty("viaducts", out var rows) ? rows.GetRawText() : "";
        if (raw == _raw) return;
        _raw = raw;
        var specs = ViaductSpec.Of(map).ToDictionary(s => s.Id);
        foreach (var id in _built.Keys.Where(id => !specs.TryGetValue(id, out var s) || s.ShapeKey != _built[id].Spec.ShapeKey).ToList()) Drop(id);
        foreach (var spec in specs.Values)
        {
            if (_built.TryGetValue(spec.Id, out var have))
            {
                foreach (var key in have.Runs.Keys.ToList()) DropRun(have, key);
                foreach (var gone in have.Sounds.Keys.Where(k => spec.Trains.All(t => t.Id != k || !t.Sound)).ToList())
                {
                    have.Sounds[gone].QueueFree();
                    have.Sounds.Remove(gone);
                }
                have.Paint.Clear();
                have.Spec = spec;
            }
            else _built[spec.Id] = Build(spec);
        }
        if (_lights is not null) _lights.State.ShakeOf = _built.Values.Any(b => b.Spec.Trains.Any(t => t.ShakeLights)) ? Shake : null;
    }

    /// <summary>The ground under the pillars has moved (the deck's height comes with the next worldmap).</summary>
    public void Redrape()
    {
        foreach (var b in _built.Values) StandPillars(b);
    }

    /// <summary>The dry strip under every deck: a ring per leg with the deck's height.</summary>
    public void AddShelter(AnimaNative.Sky.DryMask mask)
    {
        foreach (var b in _built.Values)
            for (int i = 1; i < b.Spec.Line.Length; i++)
            {
                double s0 = b.Spec.Along[i - 1], s1 = b.Spec.Along[i] - 1e-6, half = b.Spec.WidthM / 2;
                mask.Add(new[] { b.Spec.Beside(s0, -half), b.Spec.Beside(s1, -half), b.Spec.Beside(s1, half), b.Spec.Beside(s0, half) }, b.Spec.DeckY);
            }
    }

    private void Drop(string id)
    {
        if (!_built.Remove(id, out var b)) return;
        foreach (var key in b.Runs.Keys.ToList()) DropRun(b, key);
        b.Node.QueueFree();
    }

    private void DropRun(Built b, (string, long) key)
    {
        if (!b.Runs.Remove(key, out var run)) return;
        if (run.Light is { } light) _lights?.Remove(light);
        // Out of the tree at once: a second passed twice (a pinned clock) finds its name free.
        b.Node.RemoveChild(run.Node);
        run.Node.QueueFree();
    }

    public override void _ExitTree()
    {
        if (_lights is not null && IsInstanceValid(_lights)) _lights.State.ShakeOf = null;
    }

    // ---- the frame ----

    private double _motion;

    /// <summary><paramref name="focus"/> is the look point (embodied: the avatar), <paramref name="camera"/> the eye.</summary>
    public void Tick(double dt, double motion, double night, Vector3 focus, Vector3 camera, bool embodied)
    {
        if (_built.Count == 0) return;
        // A frozen world (or a pinned shot) has a picture, but no sound.
        _stood = motion == _lastMotion ? _stood + dt : 0;
        _lastMotion = _motion = motion;
        bool audible = _stood < 0.3 && !MotionProps.Still && SoundAllowed();
        foreach (var b in _built.Values)
        {
            b.Material.SetShaderParameter("va_eye", camera);
            b.Material.SetShaderParameter("va_look", focus);
            b.Material.SetShaderParameter("va_hole", !embodied && focus.Y < b.Spec.DeckY - 1 && camera.Y > b.Spec.DeckY - b.Spec.ThickM ? (float)HoleRadiusM : 0f);
            var alive = new HashSet<(string, long)>();
            foreach (var t in b.Spec.Trains)
            {
                (double Near, Vector3 At, Vector3 Dir)? heard = null;
                if (!MotionProps.Still)
                    foreach (var (k, head) in MotionMath.TrainRuns(t, b.Spec.LengthM, motion))
                    {
                        alive.Add((t.Id, k));
                        if (!b.Runs.TryGetValue((t.Id, k), out var run)) b.Runs[(t.Id, k)] = run = NewRun(b, t, k);
                        Drive(b, t, run, head, motion, night, focus);
                        var (at, dir) = Nearest(b.Spec, t, head, camera);
                        double d = at.DistanceTo(camera);
                        if (heard is null || d < heard.Value.Near) heard = (d, at, dir);
                    }
                if (!t.Sound) continue;
                if (!b.Sounds.TryGetValue(t.Id, out var sound))
                {
                    b.Sounds[t.Id] = sound = new TrainSound { Name = "Sound" + t.Id };
                    b.Node.AddChild(sound);
                }
                double away = heard is { } h && h.Near > .5 ? t.SpeedMps * h.Dir.Dot((h.At - camera) / (float)h.Near) : 0;
                sound.Set(audible && heard is { } now ? TrainSoundMath.Volume(now.Near) * (Indoor ? TrainSoundMath.Muffled : 1) : 0,
                          TrainSoundMath.Pitch(away), heard?.At ?? camera, dt);
            }
            foreach (var gone in b.Runs.Keys.Where(k => !alive.Contains(k)).ToList()) DropRun(b, gone);
        }
    }

    private double Shake(string id, CoreVec3 at)
    {
        double keep = 1;
        foreach (var b in _built.Values)
        {
            if (at.Y > b.Spec.DeckY || b.Runs.Count == 0 || b.Runs.Values.Any(r => r.Light == id)) continue;
            foreach (var t in b.Spec.Trains)
                if (t.ShakeLights && !MotionProps.Still)
                    foreach (var (_, head) in MotionMath.TrainRuns(t, b.Spec.LengthM, _motion))
                    {
                        double d = b.Spec.DistanceToTrain(t, head, at.X, at.Z);
                        if (d < MotionMath.ShakeEndM) keep = Math.Min(keep, MotionMath.TrainShake(t, _motion, d));
                    }
        }
        return keep;
    }

    /// <summary>The point of a train nearest to a place, 2 m over the rails, and the way it is going there.</summary>
    private static (Vector3 At, Vector3 Dir) Nearest(ViaductSpec v, TrainMotion t, double head, Vector3 to)
    {
        double from = Math.Max(0, head - t.Cars * t.CarM), end = Math.Min(v.LengthM, head);
        int n = Math.Max(1, (int)Math.Ceiling((end - from) / 4));
        (double D, double S) best = (double.PositiveInfinity, from);
        for (int i = 0; i <= n; i++)
        {
            double s = from + (end - from) * i / n;
            var (x, z) = v.Beside(t.Reverse ? v.LengthM - s : s, t.OffsetM);
            double d = (x - to.X) * (x - to.X) + (z - to.Z) * (z - to.Z);
            if (d < best.D) best = (d, s);
        }
        double along = t.Reverse ? v.LengthM - best.S : best.S;
        var p = v.At(along);
        var (px, pz) = v.Beside(along, t.OffsetM);
        float sign = t.Reverse ? -1 : 1;
        return (new Vector3((float)px, (float)(v.DeckY + 2), (float)pz), new Vector3((float)p.DirX, 0, (float)p.DirZ) * sign);
    }

    private Run NewRun(Built b, TrainMotion t, long k)
    {
        if (!b.Paint.TryGetValue(t.Id, out var paint))
            b.Paint[t.Id] = paint = (CarMaterial(b.Spec, t, 1), CarMaterial(b.Spec, t, 0), CarMaterial(b.Spec, t, -1), t);
        var node = new Node3D { Name = $"Train{t.Id}_{k}" };
        var mesh = CarMesh(t.CarM);
        var cars = new MeshInstance3D[t.Cars];
        for (int i = 0; i < cars.Length; i++)
        {
            cars[i] = new MeshInstance3D { Mesh = mesh, MaterialOverride = i == 0 ? paint.Front : i == cars.Length - 1 ? paint.Rear : paint.Mid,
                                           GIMode = GeometryInstance3D.GIModeEnum.Disabled };
            node.AddChild(cars[i]);
        }
        // A train of one car has its lamps at both ends.
        if (cars.Length == 1) paint.Front.SetShaderParameter("car_both", true);
        var spark = new MeshInstance3D { Mesh = SparkMesh(), MaterialOverride = SparkMaterial(), Visible = false,
                                         CastShadow = GeometryInstance3D.ShadowCastingSetting.Off, GIMode = GeometryInstance3D.GIModeEnum.Disabled };
        node.AddChild(spark);
        b.Node.AddChild(node);
        string? light = null;
        if (t.Lights && _lights is not null)
            light = _lights.Register(new ScenePropLight(WindowLight, 45, 34, "none", "night", 0, new AnimaNative.Scatter.P2(0, 0), b.Spec.DeckY), Vector3.Zero, "");
        return new Run { Node = node, Cars = cars, Spark = spark, Light = light };
    }

    /// <summary>The colour the windows shine in.</summary>
    public const string WindowLight = "#ffd9a0";

    private void Drive(Built b, TrainMotion t, Run run, double head, double motion, double night, Vector3 focus)
    {
        var v = b.Spec;
        for (int i = 0; i < run.Cars.Length; i++)
        {
            var (rear, front) = v.Car(t, head, i);
            run.Cars[i].Visible = Math.Max(rear, front) > 0 && Math.Min(rear, front) < v.LengthM;
            if (!run.Cars[i].Visible) continue;
            var (rx, rz) = v.Beside(rear, t.OffsetM);
            var (fx, fz) = v.Beside(front, t.OffsetM);
            var ahead = new Vector3((float)(fx - rx), 0, (float)(fz - rz)).Normalized();
            run.Cars[i].Transform = new Transform3D(new Basis(Vector3.Up.Cross(ahead), Vector3.Up, ahead),
                                                    new Vector3((float)((rx + fx) / 2), (float)v.DeckY, (float)((rz + fz) / 2)));
        }
        var paint = b.Paint[t.Id];
        foreach (var m in new[] { paint.Front, paint.Mid, paint.Rear }) m.SetShaderParameter("car_night", (float)night);
        // The pantograph stands on the second car (a train of one: on the only one).
        var bearer = run.Cars[Math.Min(1, run.Cars.Length - 1)];
        bool spark = MotionMath.TrainSpark(t, motion) && bearer.Visible;
        run.Spark.Visible = spark;
        if (spark) run.Spark.Position = bearer.Position + new Vector3(0, (float)WireY, 0);
        if (run.Light is not { } light || _lights is null) return;
        _lights.Move(light, Nearest(v, t, head, focus).At);
        _lights.Drive(light, spark ? new Color("#cfe4ff") : null, spark ? 1.8 : 1);
    }

    // ---- the structure ----

    private Built Build(ViaductSpec spec)
    {
        var node = new Node3D { Name = "Viaduct" + spec.Id };
        AddChild(node);
        var material = new ShaderMaterial { Shader = _structure ??= new Shader { Code = OcclusionShader.Inject(StructureCode) } };
        material.SetShaderParameter("va_style", spec.Style switch { "steel" => 1, "brick" => 2, _ => 0 });
        int chunks = Math.Max(1, (int)Math.Ceiling(spec.LengthM / ChunkM));
        for (int c = 0; c < chunks; c++)
            node.AddChild(new MeshInstance3D
            {
                Name = $"Deck{c}", Mesh = DeckMesh(spec, spec.LengthM * c / chunks, spec.LengthM * (c + 1) / chunks, c == 0, c == chunks - 1),
                MaterialOverride = material, GIMode = GeometryInstance3D.GIModeEnum.Disabled,
            });
        var built = new Built { Spec = spec, Node = node, Material = material };
        if (spec.Pillars.Length > 0)
        {
            built.Pillars = new MultiMeshInstance3D
            {
                Name = "Pillars", MaterialOverride = material, GIMode = GeometryInstance3D.GIModeEnum.Disabled,
                Multimesh = new MultiMesh { TransformFormat = MultiMesh.TransformFormatEnum.Transform3D, Mesh = PillarMesh(), InstanceCount = spec.Pillars.Length },
            };
            node.AddChild(built.Pillars);
            StandPillars(built);
        }
        return built;
    }

    /// <summary>Every pillar from 0.5 m under its ground to the deck's underside.</summary>
    private void StandPillars(Built b)
    {
        if (b.Pillars?.Multimesh is not { } mm) return;
        double top = b.Spec.DeckY - b.Spec.ThickM + .05;
        b.Feet = new Transform3D[b.Spec.Pillars.Length];
        for (int i = 0; i < b.Spec.Pillars.Length; i++)
        {
            var (x, z, yaw) = b.Spec.Pillars[i];
            double foot = Math.Min(_height.GroundAt(x, z) - .5, top - .5);
            float size = (float)b.Spec.PillarSizeM;
            var basis = new Basis(Vector3.Up, (float)(yaw * Math.PI / 180)) * Basis.FromScale(new Vector3(size, (float)(top - foot), size));
            b.Feet[i] = new Transform3D(basis, new Vector3((float)x, (float)foot, (float)z));
            mm.SetInstanceTransform(i, b.Feet[i]);
        }
    }

    /// <summary>A surface under construction. A quad's corners go round its edge; the winding follows from the normal.</summary>
    private sealed class Mesher
    {
        private readonly SurfaceTool _st = new();
        public Mesher() => _st.Begin(Godot.Mesh.PrimitiveType.Triangles);

        public void Quad(Vector3 a, Vector3 b, Vector3 c, Vector3 d, Vector3 normal, Vector2 ua, Vector2 ub, Vector2 uc, Vector2 ud, float kind, float sign = 0)
        {
            var p = new[] { (a, ua), (b, ub), (c, uc), (d, ud) };
            // Godot's front face is clockwise: the cross product of its edges points away from the eye.
            int[] order = (b - a).Cross(c - a).Dot(normal) < 0 ? [0, 1, 2, 0, 2, 3] : [0, 2, 1, 0, 3, 2];
            foreach (int i in order)
            {
                _st.SetNormal(normal);
                _st.SetUV(p[i].Item2);
                _st.SetUV2(new Vector2(kind, sign));
                _st.AddVertex(p[i].Item1);
            }
        }

        /// <summary>A box in the frame (origin, right, up, ahead) with metres as UVs.</summary>
        public void Box(Transform3D at, Vector3 min, Vector3 max, float kind)
        {
            foreach (int axis in new[] { 0, 1, 2 })
                foreach (int side in new[] { 0, 1 })
                {
                    int u = (axis + 1) % 3, w = (axis + 2) % 3;
                    Vector3 P(int iu, int iw)
                    {
                        var q = Vector3.Zero;
                        q[axis] = side == 0 ? min[axis] : max[axis];
                        q[u] = iu == 0 ? min[u] : max[u];
                        q[w] = iw == 0 ? min[w] : max[w];
                        return q;
                    }
                    var n = Vector3.Zero;
                    n[axis] = side == 0 ? -1 : 1;
                    var c = new[] { P(0, 0), P(1, 0), P(1, 1), P(0, 1) };
                    var uv = c.Select(q => axis == 1 ? new Vector2(q.Z, q.X) : axis == 0 ? new Vector2(q.Z, q.Y) : new Vector2(q.X, q.Y)).ToArray();
                    Quad(at * c[0], at * c[1], at * c[2], at * c[3], at.Basis * n, uv[0], uv[1], uv[2], uv[3], kind);
                }
        }

        public ArrayMesh Commit()
        {
            _st.Index();
            _st.GenerateTangents();
            return _st.Commit();
        }
    }

    /// <summary>The deck between two arc lengths: a trough of slab, parapets and a tapered underside, the rails, the wires and the masts.</summary>
    private static ArrayMesh DeckMesh(ViaductSpec v, double from, double to, bool first, bool last)
    {
        var m = new Mesher();
        double h = v.WidthM / 2, t = v.ThickM;
        // (right, up) round the section, seen along the line; the slab lies 0.3 m under the rails' top.
        var ring = new (double R, double U)[] { (-h, .9), (-h + .22, .9), (-h + .22, -.3), (h - .22, -.3), (h - .22, .9), (h, .9), (h, -.5), (h * .55, -t), (-h * .55, -t), (-h, -.5) };
        // The corners of the line are stations too, so no leg cuts one.
        var stations = new List<double> { from };
        int n = Math.Max(1, (int)Math.Ceiling((to - from) / StepM));
        stations.AddRange(v.Along.Where(s => s > from + .05 && s < to - .05));
        for (int i = 1; i < n; i++) stations.Add(from + (to - from) * i / n);
        stations.Add(to);
        stations = stations.Distinct().OrderBy(s => s).ToList();
        Vector3 P(double s, double right, double up)
        {
            var (x, z) = Miter(v, s, right);
            return new Vector3((float)x, (float)(v.DeckY + up), (float)z);
        }
        void Strip(double s0, double s1, (double R, double U) a, (double R, double U) b, double ua, float kind)
        {
            var (p0, p1, p2, p3) = (P(s0, a.R, a.U), P(s0, b.R, b.U), P(s1, b.R, b.U), P(s1, a.R, a.U));
            var ahead = (p3 - p0).Normalized();
            // Walking the ring clockwise as seen along the line, outside is to the left of every edge.
            var normal = (p1 - p0).Normalized().Cross(ahead).Normalized();
            double wide = Math.Sqrt((b.R - a.R) * (b.R - a.R) + (b.U - a.U) * (b.U - a.U));
            m.Quad(p0, p1, p2, p3, normal, new((float)s0, (float)ua), new((float)s0, (float)(ua + wide)), new((float)s1, (float)(ua + wide)), new((float)s1, (float)ua), kind);
        }
        void Bar(double s0, double s1, double right, double up, double wide, double high, float kind)
        {
            var c = new (double R, double U)[] { (right - wide / 2, up), (right + wide / 2, up), (right + wide / 2, up - high), (right - wide / 2, up - high) };
            for (int i = 0; i < 4; i++) Strip(s0, s1, c[i], c[(i + 1) % 4], 0, kind);
        }
        for (int k = 1; k < stations.Count; k++)
        {
            double s0 = stations[k - 1], s1 = stations[k], along = 0;
            for (int i = 0; i < ring.Length; i++)
            {
                var (a, b) = (ring[i], ring[(i + 1) % ring.Length]);
                Strip(s0, s1, a, b, along, i == 2 ? 2 : 0);
                along += Math.Sqrt((b.R - a.R) * (b.R - a.R) + (b.U - a.U) * (b.U - a.U));
            }
            foreach (double track in v.Tracks)
            {
                Bar(s0, s1, track - .75, 0, .08, .3, 1);
                Bar(s0, s1, track + .75, 0, .08, .3, 1);
                Bar(s0, s1, track, WireY + .03, .03, .03, 1);
                Bar(s0, s1, track, WireY + .9, .03, .03, 1);
            }
        }
        for (double s = Math.Ceiling((from - MastEveryM / 2) / MastEveryM) * MastEveryM + MastEveryM / 2; s < to; s += MastEveryM)
        {
            var p = v.At(s);
            var ahead = new Vector3((float)p.DirX, 0, (float)p.DirZ);
            // Local x = left of the way (up × ahead).
            var at = new Transform3D(new Basis(Vector3.Up.Cross(ahead), Vector3.Up, ahead), new Vector3((float)p.X, (float)v.DeckY, (float)p.Z));
            float post = (float)(h - .11), reach = (float)(-v.Tracks.Min() + .1);
            m.Box(at, new Vector3(-post - .09f, .9f, -.09f), new Vector3(-post + .09f, (float)WireY + 1.3f, .09f), 1);
            m.Box(at, new Vector3(-post, (float)WireY + .9f, -.05f), new Vector3(reach, (float)WireY + 1f, .05f), 1);
            foreach (double track in v.Tracks) m.Box(at, new Vector3((float)-track - .02f, (float)WireY, -.02f), new Vector3((float)-track + .02f, (float)WireY + .9f, .02f), 1);
        }
        foreach (var (s, there, sign) in new[] { (from, first, -1f), (to, last, 1f) })
            if (there)
            {
                var p = v.At(s);
                var normal = new Vector3((float)p.DirX, 0, (float)p.DirZ) * sign;
                void Face(params int[] i) => m.Quad(P(s, ring[i[0]].R, ring[i[0]].U), P(s, ring[i[1]].R, ring[i[1]].U), P(s, ring[i[2]].R, ring[i[2]].U), P(s, ring[i[3]].R, ring[i[3]].U), normal,
                    new((float)ring[i[0]].R, (float)ring[i[0]].U), new((float)ring[i[1]].R, (float)ring[i[1]].U), new((float)ring[i[2]].R, (float)ring[i[2]].U), new((float)ring[i[3]].R, (float)ring[i[3]].U), 0);
                Face(0, 1, 2, 9); Face(9, 2, 3, 6); Face(3, 4, 5, 6); Face(9, 6, 7, 8);
            }
        return m.Commit();
    }

    /// <summary>A point beside the line whose cross-section at a corner halves the angle, so two legs meet without a gap.</summary>
    private static (double X, double Z) Miter(ViaductSpec v, double s, double right)
    {
        int i = Array.FindIndex(v.Along, a => Math.Abs(a - s) < 1e-6);
        if (i <= 0 || i >= v.Line.Length - 1) return v.Beside(s, right);
        var (a, b) = (v.At(s - 1e-4), v.At(s + 1e-4));
        double nx = -(a.DirZ + b.DirZ), nz = a.DirX + b.DirX, len = Math.Sqrt(nx * nx + nz * nz);
        double half = len / 2; // cos of half the turn
        return (v.Line[i].X + nx / len * right / half, v.Line[i].Z + nz / len * right / half);
    }

    private static ArrayMesh? _pillar, _spark;
    private static readonly Dictionary<double, ArrayMesh> CarMeshes = new();
    private static Shader? _structure, _car, _sparkShader;

    /// <summary>A unit pillar: 1 × 1 at the foot plate, the shaft a little slimmer, a wider head under the deck.</summary>
    private static ArrayMesh PillarMesh()
    {
        if (_pillar is not null && IsInstanceValid(_pillar)) return _pillar;
        var m = new Mesher();
        m.Box(Transform3D.Identity, new Vector3(-.5f, 0, -.5f), new Vector3(.5f, 1, .5f), 3);
        return _pillar = m.Commit();
    }

    /// <summary>One car along +z (its front), the rails at y 0: body 2.8 × 3.1 m, a rounded roof, bogies, the pantograph on every car's roof line.</summary>
    private static ArrayMesh CarMesh(double carM)
    {
        if (CarMeshes.TryGetValue(carM, out var have) && IsInstanceValid(have)) return have;
        var m = new Mesher();
        float half = (float)(carM / 2 - .3);
        var ring = new (float X, float Y)[] { (-1.4f, .75f), (-1.4f, 3.2f), (-1.15f, 3.6f), (-.6f, 3.8f), (.6f, 3.8f), (1.15f, 3.6f), (1.4f, 3.2f), (1.4f, .75f) };
        for (int i = 0; i < ring.Length; i++)
        {
            var (a, b) = (ring[i], ring[(i + 1) % ring.Length]);
            var n = new Vector3(-(b.Y - a.Y), b.X - a.X, 0).Normalized();
            float kind = i is 0 or 6 ? 1 : 0;
            m.Quad(new(a.X, a.Y, -half), new(b.X, b.Y, -half), new(b.X, b.Y, half), new(a.X, a.Y, half), n,
                   new(-half, a.Y), new(-half, b.Y), new(half, b.Y), new(half, a.Y), kind, a.X < 0 ? -1 : 1);
        }
        foreach (float side in new[] { -1f, 1f })
            for (int i = 0; i < 3; i++)
            {
                var c = new[] { ring[i], ring[i + 1], ring[6 - i], ring[7 - i] };
                m.Quad(new(c[0].X, c[0].Y, side * half), new(c[1].X, c[1].Y, side * half), new(c[2].X, c[2].Y, side * half), new(c[3].X, c[3].Y, side * half),
                       new Vector3(0, 0, side), new(c[0].X, c[0].Y), new(c[1].X, c[1].Y), new(c[2].X, c[2].Y), new(c[3].X, c[3].Y), 2, side);
            }
        foreach (float z in new[] { -half * .68f, half * .68f })
            m.Box(Transform3D.Identity, new Vector3(-1.1f, .05f, z - 1.4f), new Vector3(1.1f, .75f, z + 1.4f), 3);
        m.Box(Transform3D.Identity, new Vector3(-.45f, .85f, -half - .35f), new Vector3(.45f, 2.9f, -half), 3);
        m.Box(Transform3D.Identity, new Vector3(-.75f, (float)WireY - .08f, -.05f), new Vector3(.75f, (float)WireY - .02f, .05f), 3);
        m.Box(Transform3D.Identity, new Vector3(-.03f, 3.75f, -.03f), new Vector3(.03f, (float)WireY - .05f, .03f), 3);
        return CarMeshes[carM] = m.Commit();
    }

    private static ShaderMaterial CarMaterial(ViaductSpec v, TrainMotion t, int end)
    {
        var m = new ShaderMaterial { Shader = _car ??= new Shader { Code = OcclusionShader.Inject(CarCode) } };
        var (a, b) = (v.At(0), v.At(v.LengthM));
        m.SetShaderParameter("car_from", new Vector4((float)a.X, (float)a.Z, (float)a.DirX, (float)a.DirZ));
        m.SetShaderParameter("car_to", new Vector4((float)b.X, (float)b.Z, (float)b.DirX, (float)b.DirZ));
        m.SetShaderParameter("car_color", Color.FromString(t.Color, new Color("#8a929c")));
        m.SetShaderParameter("car_lit", t.Lights ? 1f : 0f);
        m.SetShaderParameter("car_end", end);
        m.SetShaderParameter("car_seed", t.Seed % 1000);
        return m;
    }

    private static ArrayMesh SparkMesh()
    {
        if (_spark is not null && IsInstanceValid(_spark)) return _spark;
        var st = new SurfaceTool();
        st.CreateFrom(new QuadMesh { Size = new Vector2(2.4f, 2.4f) }, 0);
        return _spark = st.Commit();
    }

    private static ShaderMaterial SparkMaterial() => new() { Shader = _sparkShader ??= new Shader { Code = SparkCode } };

    /// <summary>Concrete, painted steel or brick, by world metres; kinds: 0 structure, 1 metal, 2 track bed, 3 pillar.</summary>
    public const string StructureCode = """
shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx;

""" + Ground.GroundShader.WeatherHere + """
uniform int va_style = 0;
uniform vec3 va_eye = vec3(0.0);
uniform vec3 va_look = vec3(0.0);
uniform float va_hole = 0.0;

varying vec3 va_world;
varying vec3 va_face;

float va_hash(vec2 p) {
	return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453);
}

float va_noise(vec2 p) {
	vec2 i = floor(p);
	vec2 f = fract(p);
	f = f * f * (3.0 - 2.0 * f);
	return mix(mix(va_hash(i), va_hash(i + vec2(1.0, 0.0)), f.x), mix(va_hash(i + vec2(0.0, 1.0)), va_hash(i + vec2(1.0, 1.0)), f.x), f.y);
}

void vertex() {
	va_world = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	va_face = normalize((MODEL_MATRIX * vec4(NORMAL, 0.0)).xyz);
}

void fragment() {
	int kind = int(UV2.x + 0.5);
	// A pillar is stretched: its metres come from the world, not from its own box.
	vec2 at = kind == 3 ? vec2(abs(va_face.x) > abs(va_face.z) ? va_world.z : va_world.x, va_world.y) : UV;
	float grain = 0.6 * va_noise(at * 0.7) + 0.4 * va_noise(at * 5.0);
	float streak = va_noise(vec2(at.x * 2.5, at.y * 0.15));
	vec3 tint;
	float rough = 0.88;
	float metal = 0.0;
	if (kind == 1) {
		tint = vec3(0.16, 0.165, 0.175) * (0.8 + 0.4 * grain);
		rough = 0.45;
		metal = 0.7;
	} else if (kind == 2) {
		tint = vec3(0.13, 0.12, 0.11) * (0.6 + 0.8 * va_noise(at * 9.0));
	} else if (va_style == 1) {
		tint = mix(vec3(0.17, 0.22, 0.24), vec3(0.26, 0.15, 0.09), smoothstep(0.55, 0.8, grain * 0.6 + streak * 0.4));
		float girder = step(0.94, fract(at.x / 2.0));
		tint *= 1.0 - 0.35 * girder;
		rough = 0.55;
		metal = 0.4;
	} else if (va_style == 2) {
		float row = floor(at.y / 0.08);
		vec2 brick = vec2(at.x / 0.25 + 0.5 * mod(row, 2.0), at.y / 0.08);
		vec2 in_brick = fract(brick);
		float joint = max(1.0 - smoothstep(0.02, 0.06, min(in_brick.x, 1.0 - in_brick.x) * 0.5), 1.0 - smoothstep(0.05, 0.14, min(in_brick.y, 1.0 - in_brick.y)));
		// Beyond the eye's reach the joints fade into the wall's mean colour.
		joint *= 1.0 - smoothstep(0.3, 0.9, fwidth(at.y) / 0.08);
		tint = mix(vec3(0.33, 0.15, 0.11) * (0.7 + 0.5 * va_hash(floor(brick))), vec3(0.32, 0.30, 0.28), 0.8 * joint) * (0.75 + 0.4 * grain);
	} else {
		tint = vec3(0.40, 0.39, 0.37) * (0.72 + 0.4 * grain) * (1.0 - 0.25 * streak);
		float gap = 1.0 - smoothstep(0.01, 0.03, abs(fract(at.x / 6.0) - 0.5) * 6.0 - 2.96);
		tint *= mix(0.55, 1.0, kind == 3 ? 1.0 : gap);
	}
	float open_sky = clamp(va_face.y, 0.0, 1.0);
	float wet = wx_here(va_world.xz).x * mix(0.35, 1.0, open_sky);
	ALBEDO = tint * mix(1.0, 0.6, wet);
	ROUGHNESS = mix(rough, 0.25, wet);
	METALLIC = metal;
	SPECULAR = 0.4;
	if (va_hole > 0.0) {
		vec3 way = va_look - va_eye;
		float t = clamp(dot(va_world - va_eye, way) / max(dot(way, way), 1e-6), 0.0, 1.0);
		float hide = 1.0 - smoothstep(va_hole * 0.6, va_hole, distance(va_world, va_eye + way * t));
		vec2 cell = mod(floor(FRAGCOORD.xy), 4.0);
		vec2 lo = mod(cell, 2.0);
		vec2 hi = mod(floor(cell / 2.0), 2.0);
		float threshold = (abs(lo.y - lo.x) * 8.0 + lo.y * 4.0 + abs(hi.y - hi.x) * 2.0 + hi.y + 0.5) / 16.0;
		if (hide > threshold) discard;
	}
}
""";

    /// <summary>Kinds: 0 roof and floor, 1 side (windows and doors), 2 end, 3 undergear.</summary>
    public const string CarCode = """
shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx;

""" + Ground.GroundShader.WeatherHere + """
uniform vec4 car_from = vec4(0.0);
uniform vec4 car_to = vec4(0.0);
uniform vec4 car_color : source_color = vec4(0.5, 0.5, 0.5, 1.0);
uniform float car_lit = 1.0;
uniform float car_night = 1.0;
uniform int car_end = 0;
uniform bool car_both = false;
uniform int car_seed = 0;

varying vec3 car_world;

float car_hash(vec2 p) {
	return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453);
}

float box_in(vec2 p, vec2 low, vec2 high) {
	vec2 inside = step(low, p) * step(p, high);
	return inside.x * inside.y;
}

void vertex() {
	car_world = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

void fragment() {
	int kind = int(UV2.x + 0.5);
	vec3 tint = vec3(0.30, 0.31, 0.33);
	float rough = 0.4;
	float metal = 0.5;
	vec3 shine = vec3(0.0);
	float power = car_lit * mix(0.45, 1.0, car_night);
	if (kind == 1) {
		tint = mix(vec3(0.52, 0.54, 0.57), car_color.rgb, step(UV.y, 1.55) + step(3.0, UV.y));
		float bay = floor(UV.x / 1.5);
		vec2 pane = vec2(fract(UV.x / 1.5) * 1.5, UV.y);
		bool door = mod(bay + 1.0, 4.0) < 0.5;
		float glass = door ? box_in(pane, vec2(0.2, 1.3), vec2(0.7, 2.85)) + box_in(pane, vec2(0.8, 1.3), vec2(1.3, 2.85)) : box_in(pane, vec2(0.12, 1.75), vec2(1.38, 2.8));
		if (door) tint = mix(tint, vec3(0.36, 0.38, 0.41), box_in(pane, vec2(0.1, 0.8), vec2(1.4, 3.0)));
		float own = car_hash(vec2(bay + float(car_seed), UV2.y + 3.0));
		// People at the windows: a darker shoulder line in half of the panes.
		float head = step(own, 0.55) * (1.0 - smoothstep(0.13, 0.17, length((pane - vec2(0.45 + 0.6 * own, 2.22)) * vec2(1.0, 0.85))));
		float body = step(own, 0.55) * box_in(pane, vec2(0.22 + 0.6 * own, 1.7), vec2(0.68 + 0.6 * own, 2.06));
		vec3 room = mix(vec3(1.0, 0.62, 0.30), vec3(1.0, 0.80, 0.52), smoothstep(1.7, 2.8, UV.y)) * (1.0 - 0.75 * max(head, body));
		tint = mix(tint, vec3(0.02, 0.025, 0.03), glass);
		rough = mix(rough, 0.08, glass);
		metal *= 1.0 - glass;
		shine = room * glass * 1.15 * power;
	} else if (kind == 2) {
		tint = car_color.rgb;
		bool front = UV2.y > 0.0;
		bool nose = (front && car_end == 1) || (!front && (car_end == -1 || car_both));
		if (nose) {
			float screen = box_in(vec2(abs(UV.x), UV.y), vec2(0.0, 1.95), vec2(1.15, 3.1));
			float lamp = 1.0 - smoothstep(0.13, 0.17, distance(vec2(abs(UV.x), UV.y), vec2(0.95, 1.25)));
			tint = mix(tint, vec3(0.02, 0.025, 0.03), screen);
			rough = mix(rough, 0.08, screen);
			shine = (front ? vec3(1.0, 0.95, 0.85) * 9.0 : vec3(1.0, 0.05, 0.03) * 5.0) * lamp * car_lit + vec3(1.0, 0.8, 0.5) * 0.25 * screen * power;
		}
	} else if (kind == 3) {
		tint = vec3(0.05);
		rough = 0.8;
	}
	float wet = wx_here(car_world.xz).x * 0.7;
	ALBEDO = tint * mix(1.0, 0.75, wet);
	ROUGHNESS = mix(rough, 0.18, wet);
	METALLIC = metal;
	EMISSION = shine;
	// Cars come out of the line's start and leave at its end.
	if (dot(car_world.xz - car_from.xy, car_from.zw) < 0.0 || dot(car_world.xz - car_to.xy, car_to.zw) > 0.0) discard;
}
""";

    private const string SparkCode = """
shader_type spatial;
render_mode unshaded, blend_add, depth_draw_never, cull_disabled, shadows_disabled, skip_vertex_transform;

uniform float sp_power = 6.0;

void vertex() {
	VERTEX = (MODELVIEW_MATRIX * vec4(0.0, 0.0, 0.0, 1.0)).xyz + vec3(VERTEX.xy, 0.0);
}

void fragment() {
	vec2 p = UV - 0.5;
	float r = length(p) * 2.0;
	float ray = pow(max(0.0, 1.0 - abs(p.x * p.y) * 90.0), 3.0) * (1.0 - smoothstep(0.2, 1.0, r));
	ALBEDO = vec3(0.65, 0.82, 1.0) * sp_power * (exp(-r * r * 30.0) + 0.3 * ray * exp(-r * 3.0));
}
""";
}

/// <summary>The rumble of one line's nearest train (or another <c>sound</c>: a flight path's hum): a loop at the train, its volume and pitch set by <see cref="TrainSoundMath"/>.</summary>
public sealed partial class TrainSound(Func<AudioStreamWav>? sound = null) : Node3D
{
    public double Volume { get; private set; }
    public double Pitch { get; private set; } = 1;
    private AudioStreamPlayer3D? _player;

    public void Set(double volume, double pitch, Vector3 at, double delta)
    {
        double k = 1 - Math.Exp(-Math.Max(0, delta) / 0.25);
        Volume = volume <= 0 && Volume < 0.002 ? 0 : Volume + (volume - Volume) * k;
        Pitch = Volume <= 0 ? pitch : Pitch + (pitch - Pitch) * k;
        if (Volume <= 0)
        {
            if (_player is { Playing: true }) _player.Stop();
            return;
        }
        if (_player is null)
        {
            // Distance and Doppler are ours; the engine only places it left or right.
            _player = new AudioStreamPlayer3D { Stream = sound?.Invoke() ?? (_loop ??= Loop()), AttenuationModel = AudioStreamPlayer3D.AttenuationModelEnum.Disabled,
                                                AttenuationFilterCutoffHz = 20500, DopplerTracking = AudioStreamPlayer3D.DopplerTrackingEnum.Disabled };
            AddChild(_player);
        }
        _player.GlobalPosition = at;
        _player.VolumeLinear = (float)Volume;
        _player.PitchScale = (float)Pitch;
        if (!_player.Playing && AudioServer.GetDriverName() != "Dummy") _player.Play();
    }

    private static AudioStreamWav? _loop;

    /// <summary>3 s of 22.05 kHz mono: a low rumble, the hum of the motors and the double knock of the bogies at the rail joints; the
    /// end is faded into the start. Fixed seed.</summary>
    public static AudioStreamWav Loop()
    {
        const int rate = 22050, fade = rate / 5, n = rate * 3 + fade;
        var rng = new Random(815);
        var s = new float[n];
        double low = 0, mid = 0;
        for (int i = 0; i < n; i++)
        {
            double white = rng.NextDouble() * 2 - 1, t = (double)i / rate;
            low = (low + white * .06) * .992;
            mid += (white - mid) * .12;
            s[i] = (float)(low * 1.1 + mid * .35 + .05 * Math.Sin(2 * Math.PI * 110 * t) + .03 * Math.Sin(2 * Math.PI * 221 * t));
        }
        for (double beat = 0.1; beat < 3.1; beat += .75)
            foreach (double knock in new[] { beat, beat + .14 })
                for (int j = 0, at = (int)(knock * rate); j < 2600 && at + j < n; j++)
                    s[at + j] += (float)(Math.Exp(-j / 420.0) * (.5 * Math.Sin(2 * Math.PI * 82 * j / rate) + .22 * (rng.NextDouble() * 2 - 1)));
        for (int i = 0; i < fade; i++)
        {
            double t = (double)i / fade;
            s[i] = (float)(s[i] * t + s[n - fade + i] * (1 - t));
        }
        var data = new byte[(n - fade) * 2];
        for (int i = 0; i < n - fade; i++)
        {
            short v = (short)Math.Clamp(s[i] * .7 * short.MaxValue, short.MinValue, short.MaxValue);
            data[2 * i] = (byte)(v & 0xff);
            data[2 * i + 1] = (byte)((v >> 8) & 0xff);
        }
        return new AudioStreamWav { Format = AudioStreamWav.FormatEnum.Format16Bits, MixRate = rate, Stereo = false, Data = data,
                                    LoopMode = AudioStreamWav.LoopModeEnum.Forward, LoopBegin = 0, LoopEnd = n - fade };
    }
}
