using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using AnimaNative.Figures;
using AnimaNative.Overview;
using AnimaNative.Tests.Vectors;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// The adapters of shared/test-vectors/channel_rules.json and channel_frame.json (generated from the TypeScript by
/// scripts/export_channel_vectors.mjs, whose docstring derives the simple cases by hand and describes every shape).
/// <code>
///   TS fn                    C#
///   channelCoords            Channels.Coords                    inZone               Channels.InZone
///   allowedRadius            Channels.AllowedRadius             effectiveChannelRadius  Channels.EffectiveRadius
///   channelForPart           Channels.ForPart                   radialGuidanceAngle  Channels.RadialGuidanceAngle
///   depthJoint / depthScale  Channels.DepthJoint / DepthScale   stepEngagement       Channels.StepEngagement
///   channelGate              Channels.Gate                      suppressedIds        Channels.SuppressedIds
///   mouthApproach            ContactTarget.MouthApproach        regionWeights        Channels.RegionWeights
///   bindChannels             ChannelBinding.Bind + Update       mouthChannel         ContactTarget.MouthChannel
///   targetFrame              ContactTarget.TargetFrameOf        orientAlong          ContactTarget.OrientAlong
///   bodySphere / reachSphere PartnerFrame.BodySphere / ReachSphere
///   selectPartners           PartnerFrame.SelectPartners        planPartnerFrame     PartnerFrame.Plan
///   bendLimitsOf / bendLimitAt / bendShares / bendGate / rootAngleOf   ChainBend.LimitsOf / LimitAt / Shares / Gate / RootAngleOf
///   solveChainBend           ChainBend.Solve                    rootTurnOf           ChainBend.RootTurnOf
///   bodyFrameOf              ChainBend.BodyFrameOf              findContact          ChainBend.FindContact
///   contactSample            ChainBend.SampleOf                 bendSample           ChainBend.BendOf
///   pairFrame                PairFrameAdapter.Run (SecondaryMotion.Update with partners, ApplyRootAngle, BendChain)
///   partnerCapsules / broadPhase / nearestCapsules / chainPartners / contactAnglePair / releasedAngle   PartnerContact.*
///   mouthPassHeight / mouthOpenFor   MouthOpen.PassHeight / OpenFor      mouthDrive   MouthOpen.Fold over the mouth's occupants
///   jawOpen                  MouthOpenState + MouthOpen.JawAxis / JawFull / JawPose
///   openingBand / openedDistance / openingWeight / openingCandidates / openingDisplacement / channelOpening / openingReach
///                            ChannelOpening.Band / OpenedDistance / Weight / Candidates / Displace / Apply / Reach
///   openingPatch             ChannelOpeningBinding (Bind, Changed, Apply, Restore) on OpeningMesh
///   channelReadout           ChannelReadout.Of                  readoutReports       ReadoutReporter
/// </code>
/// </summary>
internal static class ChannelVectorAdapters
{
    internal static double N(JsonNode? n) => VectorCompare.Num(n);
    internal static V3 Vec(JsonNode? n) => new(N(n![0]), N(n[1]), N(n[2]));
    internal static JsonArray Arr(V3 v) => new(v.X, v.Y, v.Z);
    internal static JsonArray Strs(IEnumerable<string> s) => new(s.Select(x => (JsonNode?)x).ToArray());
    internal static List<string> StrList(JsonNode? n) => n is null ? new List<string>() : ((JsonArray)n).Select(x => x!.GetValue<string>()).ToList();
    internal static Affine Mat(JsonNode? n) => MotionMath.FromElements(((JsonArray)n!).Select(x => N(x)).ToArray());
    internal static Affine Trs(JsonNode? n)
    {
        var (p, q, s) = RigMath.Decompose(Mat(n));
        return RigMath.Compose(p, q, s);
    }

    internal static ChannelNow Ch(JsonNode? n)
    {
        var o = (JsonObject)n!;
        return new ChannelNow(o["id"]!.GetValue<string>(), Vec(o["o"]), Vec(o["u"]), N(o["depth"]), N(o["r"]), N(o["coneDeg"]), N(o["funnel"]),
            StrList(o["accepts"]), N(o["minLength"]), N(o["compressMin"]), o["kinds"] is null ? null : StrList(o["kinds"]), StrList(o["suppress"]));
    }

    internal static JsonNode? ChJson(ChannelNow? c) => c is null ? null : new JsonObject
    {
        ["id"] = c.Id, ["o"] = Arr(c.O), ["u"] = Arr(c.U), ["depth"] = c.Depth, ["r"] = c.R, ["coneDeg"] = c.ConeDeg, ["funnel"] = c.Funnel,
        ["accepts"] = Strs(c.Accepts), ["minLength"] = c.MinLength, ["compressMin"] = c.CompressMin,
        ["kinds"] = c.Kinds is null ? null : Strs(c.Kinds), ["suppress"] = Strs(c.Suppress),
    };

    internal static JsonNode? BendJson(BendResult? b, bool full = true)
    {
        if (b is null) return null;
        var o = new JsonObject();
        if (full)
        {
            o["points"] = new JsonArray(b.Points.Select(p => (JsonNode?)Arr(p)).ToArray());
            o["turns"] = new JsonArray(b.Turns.Select(t => (JsonNode?)new JsonObject
                { ["joint"] = t.Joint, ["q"] = new JsonArray(t.Q.X, t.Q.Y, t.Q.Z, t.Q.W) }).ToArray());
        }
        o["deg"] = b.Deg; o["wantDeg"] = b.WantDeg; o["limitDeg"] = b.LimitDeg;
        if (full) o["maxDeg"] = b.MaxDeg;
        o["gate"] = b.Gate; o["rootDeg"] = b.RootDeg; o["innerDeg"] = b.InnerDeg; o["atLimit"] = b.AtLimit;
        return o;
    }

    internal static TargetBones Bones(JsonNode? n)
    {
        var tb = new TargetBones();
        foreach (var (k, v) in (JsonObject)n!) if (v is not null) Assert.True(tb.Set(k, Vec(v)), "unknown bone " + k);
        return tb;
    }

    private static Sphere Sph(JsonNode? n) => new(Vec(n!["c"]), N(n["r"]));
    private static JsonNode? SphJson(Sphere? s) => s is { } v ? new JsonObject { ["c"] = Arr(v.C), ["r"] = v.R } : null;
    internal static BendLimits Limits(JsonNode? n) => new(N(n!["raised"]!["totalDeg"]), N(n["resting"]!["totalDeg"]));

    internal sealed class TestChain : IOpChain
    {
        public string Op { get; init; } = "";
        public double Raised { get; init; }
        public List<V3> Pts { get; init; } = new();
        public int Segments => Math.Max(0, Pts.Count - 1);
        public V3 Point(int i) => Pts[i];
    }

    private static List<TestChain> Chains(JsonNode? entering)
        => ((JsonArray)entering!["chains"]!).Select(c =>
        {
            var segs = (JsonArray)c!["segments"]!;
            var pts = segs.Select(s => Vec(s!["a"])).ToList();
            if (segs.Count > 0) pts.Add(Vec(segs[^1]!["b"]));
            return new TestChain { Op = c["op"]?.GetValue<string>() ?? "", Raised = c["raised"] is { } r ? N(r) : 0, Pts = pts };
        }).ToList();

    private static List<ChannelNow> RecvChannels(JsonNode? receiving)
        => ((JsonArray?)receiving!["channels"] ?? new JsonArray()).Select(c => new ChannelNow(c!["id"]!.GetValue<string>(),
            c["o"] is { } o ? Vec(o) : V3.Zero, c["u"] is { } u ? Vec(u) : new V3(0, 0, 1), 0, 0, 0, 0, StrList(c["accepts"]), 0, 0, null,
            new List<string>())).ToList();

    private static List<TargetFrame> RecvTargets(JsonNode? receiving)
        => ((JsonArray?)receiving!["targets"] ?? new JsonArray()).Select(c => new TargetFrame(c!["id"]!.GetValue<string>(),
            c["o"] is { } o ? Vec(o) : V3.Zero, c["u"] is { } u ? Vec(u) : new V3(0, 0, 1), 0)).ToList();

    /// <summary>The rig of a fixture: bones by index, bind locals decomposed and recomposed like three.</summary>
    internal static MotionRig Rig(JsonArray bones, out Affine[] bindLocal)
    {
        var rig = new MotionRig(bones.Select(b => b!["name"]!.GetValue<string>()).ToList(),
                                bones.Select(b => b!["parent"] is { } p ? (int)N(p) : -1).ToList());
        for (int i = 0; i < bones.Count; i++) rig.Local[i] = Trs(bones[i]!["matrix"]);
        rig.UpdateWorld();
        bindLocal = rig.Local.ToArray();
        return rig;
    }

    /// <summary>A fixture mesh as a body skin over every bone in order (three reads Float32 attributes).</summary>
    internal static ChannelSkin Skin(JsonNode mesh, Affine[] inverses)
    {
        double[] F(string k) => ((JsonArray)mesh[k]!).Select(x => (double)(float)N(x)).ToArray();
        return new ChannelSkin(F("positions"), ((JsonArray)mesh["indices"]!).Select(x => (int)N(x)).ToArray(), F("weights"),
                               inverses.Select((inv, i) => new BodyJoint(i, inv)).ToArray());
    }

    internal static Dictionary<string, int> HeadBones(MotionRig rig)
    {
        var head = new Dictionary<string, int>();
        for (int i = 0; i < rig.Count; i++)
        {
            var k = BoneNames.Norm(rig.Names[i]);
            if (k is "head" or "headtop_end" or "lefteye" or "righteye") head.TryAdd(k, i);
        }
        return head;
    }

    internal static ChannelBinding? BindOn(MotionRig rig, Affine[] inverses, IEnumerable<JsonNode> bodyMeshes, CollisionPayload? payload)
    {
        var joints = new Dictionary<string, BodyJoint>();
        for (int i = 0; i < rig.Count; i++) joints.TryAdd(BoneNames.Norm(rig.Names[i]), new BodyJoint(i, inverses[i]));
        return ChannelBinding.Bind(payload, joints, bodyMeshes.Select(m => Skin(m, inverses)).ToList(), HeadBones(rig), Affine.Identity,
                                   n => rig.World[n], Affine.Identity, Affine.Identity);
    }

    private static JsonNode? BindChannels(JsonNode? node)
    {
        var d = (JsonObject)node!;
        var rig = Rig((JsonArray)d["bones"]!, out _);
        var inverses = rig.World.Select(w => w.Inverted()).ToArray();
        var body = ((JsonArray)d["meshes"]!).Where(m => m!["garment"] is null || !m["garment"]!.GetValue<bool>()).Select(m => m!);
        var binding = BindOn(rig, inverses, body, CollisionPayload.Parse(SecondaryVectorAdapters.Element(d["payload"]!)));
        if (binding is null) return null;
        foreach (var e in (JsonArray?)d["pose"] ?? new JsonArray()) rig.Local[(int)N(e![0])] = Trs(e[1]);
        rig.UpdateWorld();
        binding.Update(n => rig.World[n], Affine.Identity, Affine.Identity);
        return new JsonArray(binding.Channels.Select(ChJson).ToArray());
    }

    private static CapsuleNow Cap(JsonNode? c) => new(Vec(c!["a"]), Vec(c["b"]), N(c["r"]));
    private static List<CapsuleNow> Caps(JsonNode? n) => ((JsonArray)n!).Select(Cap).ToList();
    private static JsonArray Ints(IEnumerable<int> v) => new(v.Select(x => (JsonNode?)x).ToArray());
    private static List<OpeningSegment> Segs(JsonNode? n) => ((JsonArray)n!).Select(s => new OpeningSegment(Vec(s!["a"]), Vec(s["b"]), N(s["r"]))).ToList();
    private static OpeningOptions Opts(JsonNode? n) => n is null ? default
        : new OpeningOptions(n["margin"] is { } m ? N(m) : null, n["falloff"] is { } f ? N(f) : null, n["band"] is { } b ? N(b) : null);
    private static double? Opt(JsonNode? n) => n is null ? null : N(n);

    /// <summary>The depth pair of the contactAnglePair fixture: a tip on a circle of radius L in the xy plane against spheres.</summary>
    private struct SphereDepth : IPairDepth
    {
        public double L;
        public List<Sphere> Own, Partner;
        private static double Depth(V3 tip, List<Sphere> spheres)
        {
            double d = 0;
            foreach (var s in spheres)
            {
                double x = tip.X - s.C.X, y = tip.Y - s.C.Y, z = tip.Z - s.C.Z;
                d = Math.Max(d, s.R - Math.Sqrt(x * x + y * y + z * z));
            }
            return d;
        }
        public (double Own, double Partner) At(double angle)
        {
            var tip = new V3(L * Math.Cos(angle), L * Math.Sin(angle), 0);
            return (Depth(tip, Own), Depth(tip, Partner));
        }
    }

    private static JsonNode? JawOpen(JsonArray a)
    {
        var d = a[0]!;
        bool jaw = d["jaw"]!.GetValue<bool>(), morph = d["morph"]!.GetValue<bool>();
        if (!jaw && !morph) return null;
        var bind = Trs(d["bind"]);
        var rest = RigMath.Decompose(bind).Item2;
        var axis = MouthOpen.JawAxis(bind);
        double full = MouthOpen.JawFull(Opt(d["deg"]));
        var anim = new Quat(N(a[1]![0]), N(a[1]![1]), N(a[1]![2]), N(a[1]![3]));
        var state = new MouthOpenState();
        var list = new JsonArray();
        foreach (var v in (JsonArray)a[2]!)
        {
            state.SetContact(N(v));
            var q = jaw && state.WriteJaw ? MouthOpen.JawPose(rest, axis, state.Value, full) : anim;
            list.Add(new JsonObject { ["value"] = state.Value, ["q"] = new JsonArray(q.X, q.Y, q.Z, q.W), ["morph"] = morph ? state.Value : null });
        }
        return list;
    }

    private static JsonNode? OpeningPatch(JsonNode? node)
    {
        var d = (JsonObject)node!;
        var rig = Rig((JsonArray)d["bones"]!, out _);
        var pos = rig.Local.Select(RigMath.Decompose).ToArray();
        var position = pos.Select(t => t.Item1).ToArray();
        var rotation = pos.Select(t => t.Item2).ToArray();
        var scale = pos.Select(t => t.Item3).ToArray();
        var inverses = rig.World.Select(w => w.Inverted()).ToArray();
        var m = d["mesh"]!;
        float[] F(string k) => ((JsonArray)m[k]!).Select(x => (float)N(x)).ToArray();
        int[] I(string k) => ((JsonArray)m[k]!).Select(x => (int)N(x)).ToArray();
        var mesh = new OpeningMesh { RestPos = F("positions"), RestNrm = F("normals"), Triangles = I("triangles"), Slots = 4, SkinIndex = I("indices"), SkinWeight = F("weights") };
        void Frame()
        {
            rig.UpdateWorld();
            mesh.BoneWorld = rig.World.ToArray();
            mesh.BindToWorld = rig.World.Select((w, i) => w.Times(inverses[i])).ToArray();
        }
        Frame();
        var channels = (JsonArray)d["channels"]!;
        var meshes = new[] { mesh };
        var bindings = channels.Select(c => ChannelOpeningBinding.Bind(meshes, Ch(c))).ToArray();
        var steps = new JsonArray();
        foreach (var step in (JsonArray)d["steps"]!)
        {
            foreach (var e in (JsonArray?)step!["pose"] ?? new JsonArray()) rotation[(int)N(e![0])] = new Quat(N(e[1]), N(e[2]), N(e[3]), N(e[4]));
            foreach (var e in (JsonArray?)step["move"] ?? new JsonArray()) position[(int)N(e![0])] = new V3(N(e[1]), N(e[2]), N(e[3]));
            for (int i = 0; i < rig.Count; i++) rig.Local[i] = RigMath.Compose(position[i], rotation[i], scale[i]);
            Frame();
            var results = new JsonArray();
            foreach (var ap in (JsonArray?)step["apply"] ?? new JsonArray())
            {
                int ci = (int)N(ap!["channel"]);
                var b = bindings[ci];
                if (b is null) { results.Add(null); continue; }
                var ch = Ch(channels[ci]);
                if (ap["at"]?["r"] is { } r) ch = ch with { R = N(r) };
                var segs = Segs(ap["segments"]);
                bool changed = false, applied = false;
                (double MaxPush, int Moved, int Visited) got = (0, 0, 0);
                if (segs.Count == 0) b.Restore();
                else if (changed = b.Changed(ch, segs)) { got = b.Apply(ch, segs); applied = true; }
                results.Add(new JsonObject { ["changed"] = changed, ["applied"] = applied, ["maxPush"] = got.MaxPush, ["moved"] = got.Moved, ["visited"] = got.Visited });
            }
            var p = mesh.Open ? mesh.Pos! : mesh.RestPos;
            var nrm = mesh.Open ? mesh.Nrm! : mesh.RestNrm!;
            var world = new JsonArray();
            for (int v = 0; v < mesh.VertexCount; v++)
            {
                double x = 0, y = 0, z = 0;
                for (int j = 0; j < 4; j++)
                {
                    double w = mesh.SkinWeight[4 * v + j];
                    if (w == 0) continue;
                    var q = mesh.BindToWorld[mesh.SkinIndex[4 * v + j]].Apply(p[3 * v], p[3 * v + 1], p[3 * v + 2]);
                    x += w * q.X; y += w * q.Y; z += w * q.Z;
                }
                world.Add(x); world.Add(y); world.Add(z);
            }
            steps.Add(new JsonObject
            {
                ["results"] = results, ["open"] = mesh.Open,
                ["positions"] = new JsonArray(p.Select(x => (JsonNode?)(double)x).ToArray()),
                ["normals"] = new JsonArray(nrm.Select(x => (JsonNode?)(double)x).ToArray()),
                ["world"] = world,
            });
        }
        var result = new JsonObject { ["candidates"] = Ints(bindings.Select(b => b?.Candidates ?? 0)), ["steps"] = steps };
        foreach (var b in bindings) b?.Dispose();
        Assert.Null(mesh.Pos);   // the clone is freed once no binding holds it
        return result;
    }

    private static JsonNode? ReadoutReports(JsonArray a)
    {
        var scenes = (JsonObject)a[1]!;
        var sent = new JsonArray();
        double now = 0;
        var reporter = new ReadoutReporter((scene, rows) => sent.Add(new JsonObject
        {
            ["t"] = now, ["scene_id"] = scene,
            ["readouts"] = new JsonArray(rows.Select(r => (JsonNode?)new JsonObject
            {
                ["receiver"] = r.Receiver, ["channel"] = r.Channel, ["entering"] = r.Entering, ["insertion_of_depth"] = r.InsertionOfDepth,
                ["part_radius_m"] = r.PartRadiusM, ["rest_radius_m"] = r.RestRadiusM, ["depth_m"] = r.DepthM, ["reaches"] = r.Reaches,
            }).ToArray()),
        }), receiver => scenes[receiver]?.GetValue<string>() ?? "", a[2] is { } iv ? N(iv) : ReadoutReporter.IntervalMs);
        foreach (var f in (JsonArray)a[0]!)
        {
            now = N(f!["t"]);
            reporter.Feed(((JsonArray)f["readouts"]!).Select(r => new ChannelReadoutRow(r!["receiver"]!.GetValue<string>(), r["channel"]!.GetValue<string>(),
                r["entering"]!.GetValue<string>(), 1, new ChannelReadoutValues(N(r["depthM"]), N(r["restRadiusM"]), 0, N(r["insertionOfDepth"]), 0, 1, 0, 0, 0, 0, 0,
                    N(r["partRadiusM"])))).ToList(), now);
        }
        return sent;
    }

    public static readonly Dictionary<string, Func<JsonArray, JsonNode?>> Dispatch = new()
    {
        ["partnerCapsules"] = a =>
        {
            var regions = StrList(a[1]);
            return Ints(PartnerContact.PartnerCapsules(a[0]!.GetValue<string>() == "hair", Enumerable.Range(0, regions.Count).ToList(), i => regions[i]));
        },
        ["broadPhase"] = a => Ints(PartnerContact.BroadPhase(Vec(a[0]), N(a[1]), Caps(a[2]))),
        ["nearestCapsules"] = a => Ints(PartnerContact.NearestCapsules(Sph(a[0]), Caps(a[1]), (int)N(a[2]))),
        ["chainPartners"] = a =>
        {
            var list = new PartnerList();
            foreach (var c in Caps(a[0])) { list.Keys.Add("P:c" + list.N); list.Nows.Add(c); }
            var into = new List<int>();
            int n = PartnerContact.ChainPartners(list, Vec(a[1]), N(a[2]), (int)N(a[3]), into, new List<double>());
            return Ints(into.Take(n));
        },
        ["contactAnglePair"] = a =>
        {
            var depth = new SphereDepth { L = N(a[0]), Own = ((JsonArray)a[1]!).Select(Sph).ToList(), Partner = ((JsonArray)a[2]!).Select(Sph).ToList() };
            return PartnerContact.ContactAnglePair(ref depth, depth.At(0), N(a[3])) is { } angle ? angle : null;
        },
        ["releasedAngle"] = a => PartnerContact.ReleasedAngle(N(a[0]), N(a[1]), N(a[2])),
        ["mouthPassHeight"] = a => MouthOpen.PassHeight(Opt(a[0]?["open_height"]), Opt(a[0]?["teeth_gap"])),
        ["mouthOpenFor"] = a => MouthOpen.OpenFor(N(a[0]), N(a[1])),
        ["mouthDrive"] = a =>
        {
            double value = 0;
            foreach (var occ in (JsonArray)a[0]!)
            {
                if (occ!["channel"]!.GetValue<string>() != ContactTarget.MouthChannelId) continue;
                double r = 0;
                foreach (var sr in (JsonArray)occ["radii"]!) r = Math.Max(r, N(sr));
                value = MouthOpen.Fold(value, N(occ["w"]), occ["approach"] is { } ap ? N(ap) : 0, r, N(a[1]));
            }
            return value;
        },
        ["jawOpen"] = JawOpen,
        ["openingBand"] = a => ChannelOpening.Band(N(a[0]), Opt(a[1]), a[2] is { } cr ? N(cr) : 0),
        ["openedDistance"] = a => ChannelOpening.OpenedDistance(N(a[0]), N(a[1]), Opts(a[2]), a[3] is { } cr ? N(cr) : 0),
        ["openingWeight"] = a => ChannelOpening.Weight(N(a[0]), Ch(a[1]), a[2] is { } f ? N(f) : ChannelOpening.FalloffM),
        ["openingCandidates"] = a => Ints(ChannelOpening.Candidates(((JsonArray)a[0]!).Select(x => (float)N(x)).ToArray(), Ch(a[1]),
            a[2] is { } f ? N(f) : ChannelOpening.FalloffM, a[3] is { } s ? N(s) : ChannelOpening.SlackM)),
        ["openingDisplacement"] = a => ChannelOpening.Displace(Vec(a[0]), Ch(a[1]), Segs(a[2]), Opts(a[3]), out var push) > 0 ? Arr(push) : null,
        ["channelOpening"] = a =>
        {
            var cand = ((JsonArray)a[1]!).Select(x => (int)N(x)).ToList();
            var into = new double[cand.Count * 3];
            var got = ChannelOpening.Apply(((JsonArray)a[0]!).Select(x => (float)N(x)).ToArray(), cand, Ch(a[2]), Segs(a[3]), into, Opts(a[4]));
            return new JsonObject { ["displacements"] = new JsonArray(into.Select(x => (JsonNode?)x).ToArray()), ["maxPush"] = got.MaxPush, ["moved"] = got.Moved };
        },
        ["openingReach"] = a =>
        {
            var r = ChannelOpening.Reach(Segs(a[0]), Ch(a[1]), Opts(a[2]));
            return new JsonObject { ["sMin"] = r.SMin, ["sMax"] = r.SMax, ["rhoMax"] = r.RhoMax };
        },
        ["openingPatch"] = a => OpeningPatch(a[0]),
        ["channelReadout"] = a => ChannelReadout.Of(Vec(a[0]!["o"]), Vec(a[0]!["u"]), N(a[0]!["depth"]), N(a[0]!["r"]), Segs(a[1]), a[2] is { } k ? N(k) : 1) is { } v
            ? new JsonObject
            {
                ["depthM"] = v.DepthM, ["restRadiusM"] = v.RestRadiusM, ["insertionM"] = v.InsertionM, ["insertionOfDepth"] = v.InsertionOfDepth,
                ["insertionOfLength"] = v.InsertionOfLength, ["compressK"] = v.CompressK, ["stretchM"] = v.StretchM, ["stretchDiameterM"] = v.StretchDiameterM,
                ["stretchRatio"] = v.StretchRatio, ["stretchAtM"] = v.StretchAtM, ["stretchOpeningM"] = v.StretchOpeningM, ["partRadiusM"] = v.PartRadiusM,
            }
            : null,
        ["readoutReports"] = ReadoutReports,
        ["channelCoords"] = a => { var (s, rho) = Channels.Coords(Vec(a[0]), Ch(a[1])); return new JsonObject { ["s"] = s, ["rho"] = rho }; },
        ["inZone"] = a =>
        {
            ChannelGrow? grow = a[3] is { } g ? new ChannelGrow(N(g["h"]), g["deg"] is { } dg ? N(dg) : 0,
                                                                g["pastBottom"] is { } pb && pb.GetValue<bool>()) : null;
            return Channels.InZone(N(a[0]), N(a[1]), Ch(a[2]), grow) switch
            { ChannelZone.Cylinder => "cylinder", ChannelZone.Funnel => "funnel", _ => null };
        },
        ["allowedRadius"] = a => Channels.AllowedRadius(N(a[0]), Ch(a[1]), N(a[2])),
        ["effectiveChannelRadius"] = a => Channels.EffectiveRadius(N(a[0]), N(a[1])),
        ["channelForPart"] = a => ChJson(Channels.ForPart(Ch(a[0]), N(a[1]))),
        ["radialGuidanceAngle"] = a => Channels.RadialGuidanceAngle(Vec(a[0]), Vec(a[1]), Ch(a[2]), N(a[3])) is { } g
            ? new JsonObject { ["angle"] = g.Angle, ["axis"] = Arr(g.Axis) } : null,
        ["depthJoint"] = a => Channels.DepthJoint(((JsonArray)a[0]!).Select(x => N(x)).ToList()),
        ["depthScale"] = a => Channels.DepthScale(N(a[0]), N(a[1]), Ch(a[2]), N(a[3])),
        ["stepEngagement"] = a =>
        {
            var state = new Engagement(a[0]!["engaged"]!.GetValue<bool>(), N(a[0]!["w"]));
            var ch = Ch(a[2]);
            var list = new JsonArray();
            foreach (var input in (JsonArray)a[1]!)
            {
                double lever = N(input!["leverAngleDeg"]);
                state = Channels.StepEngagement(state, input["gate"]!.GetValue<bool>(), input["tipInZone"]!.GetValue<bool>(),
                    input["tipInGrownZone"]!.GetValue<bool>(), lever >= 1e9 ? double.PositiveInfinity : lever, ch, N(a[3]));
                list.Add(new JsonObject { ["engaged"] = state.Engaged, ["w"] = state.W });
            }
            return list;
        },
        ["channelGate"] = a => Channels.Gate(a[0]!["op"]?.GetValue<string>(), N(a[0]!["length"]), Ch(a[1]), a[2]?["id"]?.GetValue<string>(),
            a[3] is { } p ? new PartnerInteraction(p["id"]!.GetValue<string>(), p["kind"]!.GetValue<string>()) : null),
        ["suppressedIds"] = a => Strs(Channels.SuppressedIds(Vec(a[0]), Ch(a[1]))),
        ["mouthApproach"] = a => ContactTarget.MouthApproach(N(a[0]), N(a[1]), N(a[2]), N(a[3]!["r"]), N(a[3]!["funnel"]), N(a[3]!["coneDeg"])),
        ["regionWeights"] = a =>
        {
            var got = Channels.RegionWeights(((JsonArray)a[0]!).Select(x => N(x)).ToArray(), ((JsonArray)a[1]!).Select(x => (int)N(x)).ToArray(),
                ((JsonArray)a[2]!).Select(x => N(x)).ToArray(), Vec(a[3]), (int)N(a[4]), a[5] is { } m ? N(m) : double.PositiveInfinity);
            return got is null ? null : new JsonArray(got.OrderBy(e => e.Joint).Select(e => (JsonNode?)new JsonArray(e.Joint, e.Weight)).ToArray());
        },
        ["bindChannels"] = a => BindChannels(a[0]),
        ["mouthChannel"] = a => ChJson(ContactTarget.MouthChannel(Bones(a[0]), StrList(a[1]))),
        ["targetFrame"] = a => ContactTarget.TargetFrameOf(a[0]!.GetValue<string>(), Bones(a[1])) is { } f
            ? new JsonObject { ["id"] = f.Id, ["o"] = Arr(f.O), ["u"] = Arr(f.U), ["r"] = f.R } : null,
        ["orientAlong"] = a => Arr(ContactTarget.OrientAlong(a[0]!.GetValue<string>(), Vec(a[1]), Vec(a[2]), Vec(a[3]))),
        ["bodySphere"] = a => SphJson(PartnerFrame.BodySphere(((JsonArray)a[0]!).Select(c => new CapsuleNow(Vec(c!["a"]), Vec(c["b"]), N(c["r"]))).ToList())),
        ["reachSphere"] = a => SphJson(PartnerFrame.ReachSphere(Sph(a[0]), N(a[1]), a[2] is { } h ? ((JsonArray)h).Select(Sph).ToList() : null)),
        ["selectPartners"] = a => Strs(PartnerFrame.SelectPartners(Sph(a[0]), StrList(a[1]),
            ((JsonArray)a[2]!).Select(c => (c!["name"]!.GetValue<string>(), Sph(c["body"]))).ToList(), (int)N(a[3]))),
        ["planPartnerFrame"] = a =>
        {
            var asked = new List<string>();
            var figures = ((JsonArray)a[0]!).Select(f =>
            {
                string name = f!["name"]!.GetValue<string>();
                Sphere? body = f["body"] is { } b ? Sph(b) : null, reach = f["reach"] is { } r ? Sph(r) : null;
                return new FrameFigure { Name = name, Root = Vec(f["root"]), BindRadius = N(f["bindRadius"]), Reader = f["reader"]!.GetValue<bool>(),
                    Lever = N(f["lever"]), Members = StrList(f["members"]),
                    Body = () => { asked.Add(name + ":body"); return body; }, Reach = () => { asked.Add(name + ":reach"); return reach; } };
            }).ToList();
            var plan = PartnerFrame.Plan(figures, (int)N(a[1]));
            return new JsonObject { ["plan"] = new JsonArray(plan.Select(e => (JsonNode?)new JsonArray(e.Reader, Strs(e.Partners))).ToArray()),
                                    ["asked"] = Strs(asked) };
        },
        ["bendLimitsOf"] = a =>
        {
            var l = ChainBend.LimitsOf(a[0] is null ? default : SecondaryVectorAdapters.Element(a[0]!));
            return new JsonObject { ["raised"] = new JsonObject { ["totalDeg"] = l.RaisedTotalDeg }, ["resting"] = new JsonObject { ["totalDeg"] = l.RestingTotalDeg } };
        },
        ["bendLimitAt"] = a => ChainBend.LimitAt(Limits(a[0]), N(a[1])),
        ["bendShares"] = a => new JsonArray(ChainBend.Shares((int)N(a[0]), N(a[1])).Select(x => (JsonNode?)x).ToArray()),
        ["bendGate"] = a => ChainBend.Gate(N(a[0])),
        ["rootAngleOf"] = a =>
        {
            var r = ChainBend.RootAngleOf(a[0] is null ? default : SecondaryVectorAdapters.Element(a[0]!));
            return new JsonObject { ["pitchDeg"] = r.PitchDeg, ["yawDeg"] = r.YawDeg };
        },
        ["solveChainBend"] = a => BendJson(ChainBend.Solve(((JsonArray)a[0]!).Select(Vec).ToList(), Vec(a[1]), Vec(a[2]), N(a[3]),
            a[4]?["channel"] is { } c && c.GetValue<bool>(), a[4]?["raised"] is { } r ? N(r) : null)),
        ["rootTurnOf"] = a => ChainBend.RootTurnOf(((JsonArray)a[0]!).Select(Vec).ToList(), new BendFrame(Vec(a[1]!["side"]), Vec(a[1]!["up"])),
                a[2] is { } ang ? new RootAngle(N(ang["pitchDeg"]), N(ang["yawDeg"])) : null) is { } g
            ? new JsonObject { ["q"] = new JsonArray(g.Q.X, g.Q.Y, g.Q.Z, g.Q.W), ["points"] = new JsonArray(g.Points.Select(p => (JsonNode?)Arr(p)).ToArray()) }
            : null,
        ["bodyFrameOf"] = a => ChainBend.BodyFrameOf(Vec(a[0]), Vec(a[1]), Vec(a[2]), Vec(a[3])) is { } f
            ? new JsonObject { ["side"] = Arr(f.Side), ["up"] = Arr(f.Up) } : null,
        ["findContact"] = a => ChainBend.FindContact(Chains(a[0]), RecvChannels(a[1]), RecvTargets(a[1]), a[2]!.GetValue<string>()) is { } h
            ? new JsonObject { ["chain"] = h.Chain, ["channel"] = h.Channel } : null,
        ["contactSample"] = a => ChainBend.SampleOf(Chains(a[0]), RecvChannels(a[1]), RecvTargets(a[1]),
                ((int)N(a[2]!["chain"]), a[2]!["channel"]!.GetValue<string>())) is { } s
            ? new JsonObject { ["tip"] = Arr(s.Tip), ["base"] = Arr(s.Base), ["o"] = Arr(s.O), ["u"] = Arr(s.U),
                ["chain"] = new JsonArray(s.Chain.Select(p => (JsonNode?)Arr(p)).ToArray()), ["raised"] = s.Raised, ["channel"] = s.Channel }
            : null,
        ["bendSample"] = a =>
        {
            var chain = ((JsonArray)a[0]!["chain"]!).Select(Vec).ToArray();
            var s = new ContactSample(chain[^1], chain[0], Vec(a[0]!["o"]), Vec(a[0]!["u"]), chain, N(a[0]!["raised"]), a[0]!["channel"]!.GetValue<bool>());
            var bend = ChainBend.BendOf(s, Limits(a[1]));
            return new JsonObject { ["chain"] = new JsonArray((bend?.Points ?? chain).Select(p => (JsonNode?)Arr(p)).ToArray()), ["bend"] = BendJson(bend) };
        },
        ["pairFrame"] = a => PairFrameAdapter.Run(a[0]),
    };
}

/// <summary>shared/test-vectors/channel_rules.json: the pure rules of the channel guidance and the chain bend.</summary>
public class ChannelRulesVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("channel_rules"));
    public static TheoryData<string> Cases => VectorFile.Labels("channel_rules");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, ChannelVectorAdapters.Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(ChannelVectorAdapters.Dispatch));

    [Fact]
    public void AllCasesAreConsumed() => Assert.Equal(292, File.Value.Cases.Count);

    /// <summary>The payload reader keeps the channels, the mouth and a capsule's surface radius; every value by hand.</summary>
    [Fact]
    public void PayloadCarriesChannelsMouthAndSurfaceRadius()
    {
        var p = CollisionPayload.Parse(JsonDocument.Parse("{\"version\":9,\"capsules\":[{\"id\":\"x\",\"a\":\"A\",\"b\":\"B\",\"r\":0.01,"
            + "\"r_surface\":0.012,\"region\":\"attached_part\"},{\"id\":\"y\",\"a\":\"A\",\"b\":\"A\",\"r\":0.1,\"region\":\"torso\"}],"
            + "\"channels\":[{\"id\":\"pkg:c\",\"a\":\"Hips\",\"b\":\"Hips\",\"a_pos\":[0,1,0],\"b_pos\":[0,1,0.1],\"r\":0.02,\"cone_deg\":30,"
            + "\"funnel\":0.04,\"accepts\":[\"attached_part\"],\"min_length\":0.5,\"compress_min\":0.6,\"interaction_kinds\":[\"hug\"],"
            + "\"suppress\":[\"hips\",\"y\"]},{\"id\":\"broken\",\"a\":\"Hips\",\"b\":\"Hips\",\"r\":0.02}],"
            + "\"mouth\":{\"a\":\"Head\",\"a_pos\":[0,1.6,0.1],\"b_pos\":[0,1.6,0.05]}}").RootElement)!;
        Assert.Equal(0.012, p.Capsules[0].RSurface);
        Assert.Null(p.Capsules[1].RSurface);
        var c = Assert.Single(p.Channels);
        Assert.Equal(("pkg:c", "Hips", new V3(0, 1, 0), new V3(0, 1, 0.1), 0.02, 30.0, 0.04, 0.5, 0.6), (c.Id, c.A, c.APos, c.BPos, c.R, c.ConeDeg, c.Funnel, c.MinLength, c.CompressMin));
        Assert.Equal(new[] { "attached_part" }, c.Accepts);
        Assert.Equal(new[] { "hug" }, c.InteractionKinds);
        Assert.Equal(new[] { "hips", "y" }, c.Suppress);
        Assert.Equal(new MouthRecord("Head", new V3(0, 1.6, 0.1), new V3(0, 1.6, 0.05)), p.Mouth);
        var bare = CollisionPayload.Parse(JsonDocument.Parse("{\"version\":9,\"capsules\":[]}").RootElement)!;
        Assert.Empty(bare.Channels);
        Assert.Null(bare.Mouth);
    }
}


/// <summary>
/// <c>pairFrame</c> of scripts/export_channel_vectors.mjs: the two-phase frame of frameLoop.ts for an entering and a
/// receiving figure — both posed, the receiving figure's channels snapshot once, the entering figure's secondary
/// motion with that partner, its root angle, then the chain bend.
/// </summary>
internal static class PairFrameAdapter
{
    private static double N(JsonNode? n) => VectorCompare.Num(n);

    private sealed class Fig
    {
        public required MotionRig Rig;
        public required Affine[] Inverses;
        public required V3[] Position;
        public required Quat[] Rotation;
        public required V3[] Scale;

        public static Fig Of(JsonObject d)
        {
            var rig = ChannelVectorAdapters.Rig((JsonArray)d["bones"]!, out var bind);
            var trs = bind.Select(RigMath.Decompose).ToArray();
            return new Fig { Rig = rig, Inverses = rig.World.Select(w => w.Inverted()).ToArray(), Position = trs.Select(t => t.Item1).ToArray(),
                             Rotation = trs.Select(t => t.Item2).ToArray(), Scale = trs.Select(t => t.Item3).ToArray() };
        }

        /// <summary>A frame's pose: quaternions and positions it names; the rest keep their last value. The owned
        /// locals are the solver's (<paramref name="owned"/>).</summary>
        public void Apply(JsonNode? f, IReadOnlyCollection<int>? owned)
        {
            foreach (var e in (JsonArray?)f?["pose"] ?? new JsonArray()) Rotation[(int)N(e![0])] = new Quat(N(e[1]), N(e[2]), N(e[3]), N(e[4]));
            foreach (var e in (JsonArray?)f?["move"] ?? new JsonArray()) Position[(int)N(e![0])] = new V3(N(e[1]), N(e[2]), N(e[3]));
            for (int i = 0; i < Rig.Count; i++)
                if (owned is null || !owned.Contains(i)) Rig.Local[i] = RigMath.Compose(Position[i], Rotation[i], Scale[i]);
            Rig.UpdateWorld();
        }
    }

    public static JsonNode? Run(JsonNode? node)
    {
        var d = (JsonObject)node!;
        var ent = (JsonObject)d["entering"]!;
        var rec = (JsonObject)d["receiving"]!;
        var a = Fig.Of(ent);
        var b = Fig.Of(rec);
        float[] F(string k) => ((JsonArray)ent[k]!).Select(x => (float)N(x)).ToArray();
        var skin = new MotionSkin(Enumerable.Range(0, a.Rig.Count).ToArray(), a.Inverses, F("positions"),
                                  ((JsonArray)ent["indices"]!).Select(x => (int)N(x)).ToArray(), F("weights"));
        var centroids = SecondaryMotion.MeasureCentroids(new[] { skin });
        var motion = new SecondaryMotion(a.Rig, skin.JointNodes, centroids, _ => null,
                                         MotionPayload.Parse(SecondaryVectorAdapters.Element(ent["motion"]!)),
                                         SecondaryMotion.MeasureReach(new[] { skin }, centroids));
        if (ent["collision"] is { } col)
            motion.SetCollision(CollisionPayload.Parse(SecondaryVectorAdapters.Element(col)), Enumerable.Range(0, a.Rig.Count).Select(i => (i, a.Inverses[i])));
        var channels = ChannelVectorAdapters.BindOn(b.Rig, b.Inverses, new[] { (JsonNode)rec },
                                                    CollisionPayload.Parse(SecondaryVectorAdapters.Element(rec["collision"]!)));
        // the partner's capsules, when the case hands them over (partnerContact.ts snapshotPartner)
        CollisionBinding? capsules = null;
        if (d["capsules"] is not { } withCapsules || withCapsules.GetValue<bool>())
        {
            var joints = new Dictionary<string, BodyJoint>();
            for (int i = 0; i < b.Rig.Count; i++) joints.TryAdd(BoneNames.Norm(b.Rig.Names[i]), new BodyJoint(i, b.Inverses[i]));
            capsules = CollisionBinding.Bind(CollisionPayload.Parse(SecondaryVectorAdapters.Element(rec["collision"]!))!, joints, Affine.Identity);
        }
        var limits = ChainBend.LimitsOf(SecondaryVectorAdapters.Element(d["limits"]!));
        RootAngle? rootAngle = d["rootAngle"] is { } ra ? ChainBend.RootAngleOf(SecondaryVectorAdapters.Element(ra)) : null;
        PartnerInteraction? Inter(JsonNode? n) => n is null ? null : new PartnerInteraction(n["id"]!.GetValue<string>(), n["kind"]!.GetValue<string>());
        var readerInteraction = Inter(d["interaction"]!["entering"]);
        var snapshot = new PartnerSnapshot { Name = "B", Interaction = Inter(d["interaction"]!["receiving"]) };
        var partners = new List<PartnerSnapshot> { snapshot };
        bool withPartners = d["partners"] is null || d["partners"]!.GetValue<bool>();
        string target = d["target"]!.GetValue<string>();
        var record = ((JsonArray)d["record"]!).Select(x => (int)N(x)).ToHashSet();
        var nodesA = PairContact.Nodes.Of(a.Rig);
        var nodesB = PairContact.Nodes.Of(b.Rig);
        var targets = new List<TargetFrame>();
        var scratch = new TargetBones();
        var frames = new JsonArray();
        int k = 0;
        foreach (var f in (JsonArray)d["frames"]!)
        {
            k++;
            // phase A: both figures posed
            a.Apply(f!["entering"], motion.Owned);
            b.Apply(f["receiving"], null);
            // the snapshot, once, before any solve
            channels?.Update(n => b.Rig.World[n], Affine.Identity, Affine.Identity);
            snapshot.Channels.Clear();
            if (channels is not null) snapshot.Channels.AddRange(channels.Channels);
            snapshot.Capsules.Clear();
            if (capsules is not null)
            {
                capsules.Update(n => b.Rig.World[n], Affine.Identity, Affine.Identity);
                foreach (var c in capsules.Capsules) snapshot.Capsules.Add(new PartnerCapsule(c.Capsule.Id, c.Capsule.Region, c.Now));
            }
            snapshot.Seal();
            // phase B: the reader's secondary motion, then its root angle
            motion.Update(N(f["dt"]), false, false, withPartners ? partners : null, withPartners ? readerInteraction?.Id : null);
            bool rootTurned = PairContact.ApplyRootAngle(motion, a.Rig, nodesA, rootAngle);
            // afterSecondary: the chain bend
            channels?.Update(n => b.Rig.World[n], Affine.Identity, Affine.Identity);
            PairContact.TargetsNow(b.Rig, nodesB, scratch, targets);
            var bend = PairContact.BendToTarget(motion, channels?.Channels ?? Array.Empty<ChannelNow>(), targets, target, limits);
            if (!record.Contains(k)) continue;
            var chain = motion.OpChains().Count > 0 ? motion.OpChains()[0] : null;
            frames.Add(new JsonObject
            {
                ["frame"] = k,
                ["points"] = new JsonArray(chain is null ? Array.Empty<JsonNode?>()
                    : Enumerable.Range(0, chain.Segments + 1).Select(i => (JsonNode?)ChannelVectorAdapters.Arr(chain.Point(i))).ToArray()),
                ["raised"] = chain?.Raised ?? 0,
                ["matrices"] = new JsonArray(a.Rig.World.Select(m => (JsonNode?)new JsonArray(m.Elements().Select(x => (JsonNode?)x).ToArray())).ToArray()),
                ["occupants"] = new JsonArray(motion.ChannelOccupants().Select(o => (JsonNode?)new JsonObject
                {
                    ["partner"] = o.Partner, ["channel"] = o.Channel, ["w"] = o.W, ["k"] = o.K, ["channelR"] = o.ChannelR, ["approach"] = o.Approach,
                    ["segments"] = new JsonArray(o.Segments.Select(s => (JsonNode?)new JsonObject
                        { ["a"] = ChannelVectorAdapters.Arr(s.A), ["b"] = ChannelVectorAdapters.Arr(s.B), ["r"] = s.R }).ToArray()),
                }).ToArray()),
                ["rootTurned"] = rootTurned,
                ["bend"] = ChannelVectorAdapters.BendJson(bend, false),
            });
        }
        return new JsonObject { ["frames"] = frames };
    }
}

/// <summary>shared/test-vectors/channel_frame.json: the two-phase pair frame end to end (1e-8 per number).</summary>
public class ChannelFrameVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("channel_frame"));
    public static TheoryData<string> Cases => VectorFile.Labels("channel_frame");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, ChannelVectorAdapters.Dispatch);

    [Fact]
    public void AllCasesAreConsumed() => Assert.Equal(10, File.Value.Cases.Count);
}

/// <summary>The contact data of a pair/group half's listing row (<see cref="ClipContact"/>): the wire form of
/// animation_clips.py <c>clip_contact_target</c> / <c>clip_bend_limits</c> / <c>clip_root_angle</c>.</summary>
public class ClipContactTests
{
    private static List<ClipSourceEntry> Entries(string clips)
        => ClipLibraryRules.ParseEntries(JsonDocument.Parse("{\"clips\":[" + clips + "]}").RootElement);

    [Fact]
    public void AHalfCarriesItsRelationsLimitsAndRootAngle()
    {
        var e = Entries("""
            {"kind":"hug","role":"a","set":"","url":"/c/hug__a.fbx",
             "contact_target":{"relations":[{"part":"a","at":"b","target":"channel"},{"part":"b","at":"a","target":"hand_left"},
                                            {"part":"a","at":"b","target":"elbow"},{"part":"","at":"b","target":"mouth"}],"source":"clip"},
             "bend_limits":{"limits":{"raised":{"total_deg":10},"resting":{"total_deg":90}},"source":"package"},
             "root_angle":{"pitch_deg":-8,"yaw_deg":5}},
            {"kind":"hug","role":"b","set":"","url":"/c/hug__b.fbx"},
            {"kind":"wave","set":"","url":"/c/wave.fbx","bend_limits":{"limits":{"raised":{"total_deg":1}}}}
            """);
        var a = e[0].Contact!;
        // an unknown target and a relation without its part place are dropped
        Assert.Equal(new[] { new ContactRelation("a", "b", "channel"), new ContactRelation("b", "a", "hand_left") }, a.Relations);
        Assert.Equal(new BendLimits(10, 90), a.Limits);
        Assert.Equal(new RootAngle(-8, 5), a.Root);
        // a half whose row carries no block: no relations (auto-detection), the shipped limits 15 / 120, no angle
        var b = e[1].Contact!;
        Assert.Empty(b.Relations);
        Assert.Equal(ChainBend.DefaultLimits, b.Limits);
        Assert.Equal(new RootAngle(0, 0), b.Root);
        // a solo clip has no contact data
        Assert.Null(e[2].Contact);
        // the same row parsed twice is the same entry
        Assert.Equal(a, Entries("""{"kind":"hug","role":"a","set":"","url":"/c/hug__a.fbx","contact_target":{"relations":[{"part":"a","at":"b","target":"channel"},{"part":"b","at":"a","target":"hand_left"}]},"bend_limits":{"limits":{"raised":{"total_deg":10},"resting":{"total_deg":90}}},"root_angle":{"pitch_deg":-8,"yaw_deg":5}}""")[0].Contact);
    }

    [Fact]
    public void TheRootAngleTurnsThePartPlaces()
    {
        var root = new RootAngle(-8, 5);
        var declared = new ClipContact(new[] { new ContactRelation("b", "a", "channel"), new ContactRelation("c", "a", "none") }, ChainBend.DefaultLimits, root);
        Assert.Equal(root, declared.RootFor("b"));
        Assert.Null(declared.RootFor("a"));
        Assert.Null(declared.RootFor("c"));   // a relation without a target names no part place
        // without a relation that has a target: every place (only a figure with an attached part turns)
        var open = new ClipContact(new[] { new ContactRelation("c", "a", "none") }, ChainBend.DefaultLimits, root);
        Assert.Equal(root, open.RootFor("a"));
        Assert.Equal(root, new ClipContact(Array.Empty<ContactRelation>(), ChainBend.DefaultLimits, root).RootFor("e"));
    }
}
