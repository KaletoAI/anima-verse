using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Figures;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check rest</c> (part of every <c>--check</c>, review 2026-12-25): the figures of the bridges world twice, once
/// posed every frame and once with a view that sees nobody, frames of 1/64 s: 1 s on the spot, poll 2 (Mia gets up, Bea
/// gets out of bed, Rae walks off), 1.5 s more.
///
///   S1 every frame both stand at the same place with the same facing and play the same clip — orders and positions do
///      not wait;
///   S2 160 frames are 2.5 s = 20 beats of 0.125 s: a resting figure is posed 20 times (one more or less for its phase),
///      the other 160 times;
///   S3 seen again, the next frame shows the same pose: every bone within 0.1° and 1 mm, the clip at the same time;
///   S4 a get-up the server's clock leads (a clip placed anew every frame), 64 frames = 1 s = 8 beats: the resting skeleton
///      changes 8 times (one more or less for its phase), the other in more than half of the frames, and seen again the pose
///      is the same.
/// </summary>
public static class FigureRestCheck
{
    private const double Dt = 1.0 / 64;

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        var dir = Path.Combine(fixtures, "bridges");
        var source = new FixtureSource(dir, fixtures);
        var world = new Node3D { Name = "RestWorld" };
        host.AddChild(world);
        var builder = new WorldBuilder(source, line => GD.Print("[check-rest] " + line), strict: true);
        try
        {
            await builder.BuildAsync(world, "Hall");
            var nothing = new FigureSight(default, new[] { (new Overview.Vec3(0, 1, 0), -1e6) }, null);
            var all = new FigureSight(default, Array.Empty<(Overview.Vec3, double)>(), null);
            FigureSight? sight = nothing;
            async Task<FigureManager> Make(Func<FigureSight?>? see)
            {
                var m = new FigureManager(source, builder.Height!, line => GD.Print("[check-rest] " + line), strict: true)
                {
                    ClipFit = ClipFitMode.OnDemandSync,
                    AutoTick = false, Slots = () => builder.Slots, Sight = see,
                    GroundMoveAt = builder.FigureGroundMove, GroundYAt = builder.FigureGroundY,
                };
                world.AddChild(m);
                await m.InitAsync();
                return m;
            }
            var live = await Make(null);
            var rest = await Make(() => sight);
            async Task Poll(string file)
            {
                foreach (var m in new[] { live, rest })
                    using (var map = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, file)))) await m.Apply(map.RootElement);
            }
            await Poll("worldmap.json");
            var pairs = live.Figures.Values.Select(f => (Live: f, Resting: rest.Figures[f.CharacterName])).ToList();
            Expect("three figures", pairs.Count == 3, $"{pairs.Count}");
            var before = pairs.Select(p => (p.Live.PoseSteps, p.Resting.PoseSteps)).ToList();
            void Frames(int n)
            {
                for (int i = 0; i < n; i++)
                {
                    live.Tick(Dt);
                    rest.Tick(Dt);
                    foreach (var (a, b) in pairs)
                        Expect($"S1 {a.CharacterName} frame {i}", a.Position.DistanceTo(b.Position) < 1e-4 && Math.Abs(a.Yaw - b.Yaw) < 1e-6
                                                                  && a.CurrentKind == b.CurrentKind && a.Bridging == b.Bridging,
                               $"{a.Position} {a.Yaw} {a.CurrentKind} against {b.Position} {b.Yaw} {b.CurrentKind}");
                }
            }
            Frames(64);
            await Poll("worldmap_poll2.json");
            Frames(96);
            Expect("S1 somebody bridged and somebody walked", pairs.Any(p => p.Live.CurrentKind.StartsWith("get-up", StringComparison.Ordinal))
                   && pairs.Any(p => p.Live.CurrentKind == "walking" || p.Live.CurrentKind == "walk" || p.Live.CurrentKind == "start-walk"),
                   string.Join(", ", pairs.Select(p => p.Live.CurrentKind)));
            for (int i = 0; i < pairs.Count; i++)
            {
                int a = pairs[i].Live.PoseSteps - before[i].Item1, b = pairs[i].Resting.PoseSteps - before[i].Item2;
                Expect($"S2 {pairs[i].Live.CharacterName} poses", a == 160 && b is >= 19 and <= 21, $"{a} and {b}");
            }
            sight = all;
            live.Tick(Dt);
            rest.Tick(Dt);
            double worstDeg = 0, worstM = 0;
            void Same(string what, Figure a, Figure b)
            {
                Expect($"{what} {a.CharacterName} clip time", Math.Abs(a.ClipTime - b.ClipTime) < 1e-3, $"{a.ClipTime} against {b.ClipTime}");
                for (int bone = 0; bone < a.Skeleton!.GetBoneCount(); bone++)
                {
                    var (p, q) = (a.Skeleton.GetBonePose(bone), b.Skeleton!.GetBonePose(bone));
                    double deg = Mathf.RadToDeg(p.Basis.GetRotationQuaternion().AngleTo(q.Basis.GetRotationQuaternion()));
                    double m = p.Origin.DistanceTo(q.Origin) * a.Skeleton.GlobalBasis.Scale.X;
                    (worstDeg, worstM) = (Math.Max(worstDeg, deg), Math.Max(worstM, m));
                }
                Expect($"{what} the pose of the first seen frame", worstDeg < 0.1 && worstM < 1e-3, $"{worstDeg:0.000}°, {worstM * 1000:0.000} mm");
            }
            foreach (var (a, b) in pairs) Same("S3", a, b);

            var (up, idle) = pairs.First(p => p.Live.ClipKinds.Any(k => k.StartsWith("get-up", StringComparison.Ordinal)));
            string kind = up.ClipKinds.First(k => k.StartsWith("get-up", StringComparison.Ordinal));
            int Changes(Figure f, bool resting)
            {
                int n = 0;
                var last = Pose(f);
                for (int i = 0; i < 64; i++)
                {
                    f.Resting = resting;
                    Expect("S4 the get-up plays", f.PlayOwnPropDeparture(kind, i / 80.0, 0), kind);
                    f.UpdateFigure(Dt);
                    var now = Pose(f);
                    if (!now.SequenceEqual(last)) n++;
                    last = now;
                }
                f.Resting = false;
                f.PlayOwnPropDeparture(kind, .8, 0);
                f.UpdateFigure(Dt);
                return n;
            }
            int seen = Changes(up, false), unseen = Changes(idle, true);
            Expect("S4 a resting skeleton is posed on its beat only", seen > 32 && unseen is >= 7 and <= 9, $"{seen} and {unseen} of 64 frames");
            Same("S4", up, idle);
            return $"rest S1..S4 ok (led clip {seen} against {unseen} poses, 160 frames, first seen frame within {worstDeg:0.000}° and {worstM * 1000:0.000} mm)";
        }
        finally
        {
            world.QueueFree();
        }
    }

    private static Transform3D[] Pose(Figure f)
        => Enumerable.Range(0, f.Skeleton!.GetBoneCount()).Select(i => f.Skeleton.GetBonePose(i)).ToArray();

    private static void Expect(string what, bool ok, string got)
    {
        if (!ok) throw new InvalidOperationException($"rest {what}: got {got}");
    }
}
