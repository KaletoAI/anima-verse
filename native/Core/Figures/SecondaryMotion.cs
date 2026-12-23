using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Overview;

namespace AnimaNative.Figures;

/// <summary>
/// The bone graph the secondary motion works on (the bone-matrix abstraction of three's <c>Object3D</c> tree):
/// node i has a name, a parent (−1 = it hangs directly in the <see cref="Base"/> frame) and a LOCAL matrix the host
/// writes every frame from its animated pose; <see cref="UpdateWorld"/> composes the world matrices like three's
/// <c>updateMatrixWorld</c>. On Godot a node is a <c>Skeleton3D</c> bone, <see cref="Base"/> the skeleton's global
/// transform; in the vectors it is three's bone list under an identity root group.
/// </summary>
public sealed class MotionRig
{
    public IReadOnlyList<string> Names { get; }
    public IReadOnlyList<int> Parents { get; }
    /// <summary>The world matrix of the frame the parentless nodes hang in (three: the root's ancestors and itself).</summary>
    public Affine Base { get; set; } = Affine.Identity;
    public Affine[] Local { get; }
    public Affine[] World { get; }
    /// <summary>Children of each node in index order; index <see cref="Count"/> = the parentless nodes.</summary>
    public IReadOnlyList<IReadOnlyList<int>> Children { get; }
    public IReadOnlyList<int> PreOrder { get; }
    public int Count => Names.Count;

    public MotionRig(IReadOnlyList<string> names, IReadOnlyList<int> parents)
    {
        if (names.Count != parents.Count) throw new ArgumentException("names and parents differ in length");
        Names = names;
        Parents = parents;
        Local = Enumerable.Repeat(Affine.Identity, names.Count).ToArray();
        World = Enumerable.Repeat(Affine.Identity, names.Count).ToArray();
        var children = Enumerable.Range(0, names.Count + 1).Select(_ => new List<int>()).ToList();
        for (int i = 0; i < names.Count; i++)
        {
            int p = parents[i];
            children[p < 0 || p >= names.Count ? names.Count : p].Add(i);
        }
        Children = children;
        var order = new List<int>();
        void Visit(int i)
        {
            order.Add(i);
            foreach (int c in children[i]) Visit(c);
        }
        foreach (int r in children[names.Count]) Visit(r);
        PreOrder = order;
    }

    public int Parent(int node) => node < 0 ? -1 : Parents[node] is var p && p >= 0 && p < Count ? p : -1;
    public Affine WorldOf(int node) => node < 0 ? Base : World[node];

    /// <summary>three <c>updateMatrixWorld(true)</c>: world = parent world · local, parents first.</summary>
    public void UpdateWorld()
    {
        foreach (int i in PreOrder) World[i] = WorldOf(Parent(i)).Times(Local[i]);
    }

    /// <summary>Depth below the base frame (three counts the root's ancestors too: a constant shift, only order matters).</summary>
    public int Depth(int node)
    {
        int d = 0;
        for (int p = Parent(node); p >= 0; p = Parent(p)) d++;
        return d;
    }
}

/// <summary>
/// One skinned primitive's skin data for the centroid measure: per skin joint its rig node and the matrix taking a raw
/// vertex into that bone's bind frame (three <c>boneInverse · bindMatrix</c>, Godot's <c>Skin</c> bind pose), and the
/// vertex positions, joint indices and weights (4 per vertex, or 8 for Godot's 8-weight surfaces: the stride is
/// the joint count over the vertex count).
/// </summary>
public sealed record MotionSkin(int[] JointNodes, Affine[] ToBone, float[] Positions, int[] Joints, float[] Weights);

/// <summary>
/// THE SECONDARY MOTION — packages/scene-render/src/secondaryMotion.ts, line by line, on a <see cref="MotionRig"/>.
/// Vectors: shared/test-vectors/secondary_{particle,angle,params,chain}.json (hand derivations in
/// native/tests/Derivations/secondary_motion.md); anchor blend: scripts/smoke_extension_rig_anchor_blend.mjs.
///
/// Built once while the rig is in its BIND pose (<see cref="MotionRig.World"/> = bind world matrices). Then each frame:
/// the host writes the animated local matrices of every node it animates, calls <see cref="Update"/>, and reads back
/// <see cref="MotionRig.Local"/> / <see cref="MotionRig.World"/> of the nodes in <see cref="Owned"/> (driven and
/// rigid-tail links — the solver keeps their local matrices across frames, as three keeps <c>matrixAutoUpdate = false</c>
/// bones) and of their descendants. Units: metres, real seconds, world gravity (0, −9.81, 0).
///
/// RIGID SHAFT (<c>MotionGroup.rigid</c> = r ∈ [0, 1], blended over 1.5 s like the other state fields; the browser's
/// module docstring of the same name): a chain of ≥ 2 links moves only at its ROOT link. With own = 1 − r for a link
/// past the root and 1 for the root: an inner link's share of the static droop × own before the normalisation; the
/// swing budget (motion limit and the contact limit) of an inner link × own, the root's + r × (1 − its share); an inner
/// link's gain, translate and lying spill × own and its length ratio s → 1 + (s − 1) × own; the root keeps
/// lerp(its own tip, the SHAFT TIP, r) outside its own capsules (the shaft tip = the chain's last tip in the root's bone
/// frame as rendered at the end of the last update, the bind one before the first), with the bind-rule factors taken
/// at that point. r = 0 is the free chain bit for bit. Not ported (no native counterpart yet): the partner contact,
/// the channels / radial guidance and the depth scale the browser's rule also covers.
/// </summary>
public sealed class SecondaryMotion
{
    /// <summary>Maximum transverse compensation: strong flattening must not inflate the mesh.</summary>
    public const double SpreadCap = 1.6;
    private static readonly V3 Gravity = new(0, -9.81, 0);
    private static readonly V3 BindUp = new(0, 1, 0);

    // ---- the pure functions of the vectors -------------------------------------------------------------------------

    /// <summary>
    /// <c>stepSecondaryParticle</c>: exact propagation around a linearly moving static-equilibrium target
    /// (x = p − T', w = v − v_T' gives x'' + 2ζω x' + ω² x = 0), every damping regime.
    /// </summary>
    public static (V3 P, V3 V) StepParticle(V3 p, V3 v, V3 target, V3 targetVelocity, MotionGroup g, double h)
    {
        double zeta = g.Zeta ?? double.NaN;
        double omega = 2 * Math.PI * (g.FreqHz ?? double.NaN);
        var x = p - target;
        var w = v - targetVelocity;
        double alpha = zeta * omega;
        double xx, xw, wx, ww;
        if (omega * omega < 1e-12)
        {
            xx = ww = 1; xw = h; wx = 0;
        }
        else if (zeta > 1)
        {
            double z = zeta + Math.Sqrt(zeta * zeta - 1);
            double slow = -omega / z, fast = -omega * z;
            double eSlow = Math.Exp(slow * h), eFast = Math.Exp(fast * h);
            double den = slow - fast;
            xx = (slow * eFast - fast * eSlow) / den;
            xw = (eSlow - eFast) / den;
            wx = omega * omega * (eFast - eSlow) / den;
            ww = (slow * eSlow - fast * eFast) / den;
        }
        else
        {
            double damped = omega * Math.Sqrt(1 - zeta * zeta);
            double decay = Math.Exp(-alpha * h);
            double c = Math.Cos(damped * h);
            double sh = damped == 0 ? h : Math.Sin(damped * h) / damped;
            xx = decay * (c + alpha * sh);
            xw = decay * sh;
            wx = -omega * omega * xw;
            ww = decay * (c - alpha * sh);
        }
        var rp = target + targetVelocity * h + x * xx + w * xw;
        var rv = targetVelocity + x * wx + w * ww;
        return (rp, rv);
    }

    /// <summary><c>softMotionAngle</c>: linear below half the limit, then C1 tanh saturation; 0 for a limit ≤ 0.</summary>
    public static double SoftMotionAngle(double angle, double limit)
    {
        if (limit <= 0) return 0;
        double knee = limit / 2;
        return angle <= knee ? angle : knee + knee * Math.Tanh((angle - knee) / knee);
    }

    /// <summary><c>blendMotionParams</c>: the blended fields eased by smoothstep over 1.5 s, the rest from <paramref name="to"/>.</summary>
    public static MotionGroup BlendParams(MotionGroup from, MotionGroup to, double elapsed)
    {
        double t = Math.Max(0, Math.Min(1, elapsed / 1.5));
        double weight = t * t * (3 - 2 * t);
        var result = to;
        foreach (var field in MotionGroup.BlendedFields)
        {
            double fallback = field is "head_sag" or "length" or "girth" ? 1 : field == "flatten_floor" ? to.Squash.Min : field == "spread" ? 0.5 : 0;
            double a = from.Get(field) ?? fallback, b = to.Get(field) ?? fallback;
            result = result.With(field, a + (b - a) * weight);
        }
        return result;
    }

    private static double Clamp(double x, double lo, double hi) => Math.Max(lo, Math.Min(hi, x));
    private static double Smooth(double f) => f * f * (3 - 2 * f);

    private static double StraighteningFraction(double rest, double threshold)
    {
        double f = threshold > 0 ? Clamp(Math.Abs(rest) * 180 / Math.PI / threshold, 0, 1) : 0;
        return f * f * (3 - 2 * f);
    }

    private static double RestAngle(MotionGroup g) => Clamp(g.RestDeg, -g.RestMaxDeg, g.RestMaxDeg) * Math.PI / 180;

    // ---- state ----------------------------------------------------------------------------------------------------

    private sealed class Bind
    {
        public required int Node;
        public required Affine Local;
        public V3 Centroid;
        public double Mass;
        public V3 ScaleAxis;
        public V3 CentroidWorld;
        public required V3 GravityRest;
        public double GravityProjection;
        public V3 BodyFront;
        public required V3 Head;
        public required V3 ParentHead;
        public required Quat WorldRotation;
        public Affine PureWorld = Affine.Identity;
        public V3 Lateral, SingleLateral, PairedLateral;
        public Quat CenteringRotation = Quat.Identity;
        public required int Depth;
        public Quat Rotation = Quat.Identity;
        public Quat StraightenRotation = Quat.Identity;
        public required Quat LocalRotation;
        public required Affine BindWorldInverse;
        public List<(Bind Bind, double Share)>? AnchorBlend;
        /// <summary>Bone-frame point of the bind vertex skinned > 50 % to the bone that reaches farthest along the
        /// centroid lever (the contact tip of a chain's last link); zero when no vertex qualifies.</summary>
        public V3 Reach;
        /// <summary>Hair: today's skin row at this bone (<c>MotionGroup.anchor_blend</c>), normalised (HAIR CHAINS).</summary>
        public List<(Bind Bind, double Share)>? TodayBlend;
        /// <summary>Hair: the row's share of the bone the chain hangs from (<c>anchor_from</c>).</summary>
        public double SwingShare;
        /// <summary>Hair scratch of one frame (<see cref="HairToday.Frame"/> = the update it belongs to).</summary>
        public HairToday? Today;
    }

    /// <summary>A hair bone's frame scratch: its rigid rest, its final world, its bind world.</summary>
    private sealed class HairToday
    {
        public int Frame;
        public Affine Rest, World;
        public required Affine BindWorld;
    }

    private sealed class Sag
    {
        public Affine Frame;
        public Quat Rotation, Q;
        public V3 Head, Centre, Force, Torque;
        public double Weight;
    }

    private sealed class Particle
    {
        public required Bind Bind;
        public required List<Bind> Roots;
        /// <summary>The link's tip in its bone frame: the next chain joint, else its most protruding own vertex.</summary>
        public V3 TipLocal;
        /// <summary>The capsules this tip is kept outside of, with the bind-rule radius factor; empty = no contact.</summary>
        public List<(BoundCapsule Bound, double Factor)> Contacts = new();
        public List<Particle>? Chain;
        public double MotionShare;
        public Sag? Sag;
        public required MotionGroup Params, ParamsFrom, ParamsTo;
        public double ParamsBlend;
        public double StaticFrequency, StaticFrequencyFrom, StaticFrequencyTo;
        public double StaticWeight, StaticWeightFrom, StaticWeightTo;
        public V3? P;
        public V3 V;
        public V3? Target;
        public double Rest, RestFrom, RestTo, Blend;
        public double Straighten, StraightenFrom, StraightenRestFrom, StraightenBlend, StraightenThreshold;
        public Quat? AnchorRotation;
        /// <summary>RIGID SHAFT, root of a chain of ≥ 2 links only: the chain's last tip in the root's bone frame — at
        /// bind (null = no shaft) and as rendered at the end of the last update.</summary>
        public V3? ShaftBind, ShaftTip;
        /// <summary>RIGID SHAFT, own capsules: the root's own tip and the shaft tip in the capsules' bind frame (null = no
        /// contacts or no shaft), the contacts' bind-rule factors for the own tip, the rigid fraction they carry now.</summary>
        public (V3 Own, V3 Shaft)? ShaftBindTips;
        public double[] OwnFactors = Array.Empty<double>();
        public double FactorRigid;
        /// <summary>CHANNELS: the top-most bone of the group above this link (<c>rootBinds</c>), the particle that
        /// drives it (<c>chainRoot</c>; the link itself when that bone is not driven) and, on a root, its links in
        /// solver order (<c>chainLinks</c>).</summary>
        public Bind? ChainRootBind;
        public Particle ChainRoot = null!;
        public List<Particle> ChainLinks = new();
        /// <summary>The bind radius of the link's own extension capsule (<c>linkR</c>; <see cref="LinkRegions"/>, start
        /// joint = the link; 0 = none) and its surface radius (<c>linkSurfaceR</c>, at least <c>LinkR</c>).</summary>
        public double LinkR, LinkSurfaceR;
        /// <summary>Root only: the chain's engagements with partner channels; null = none.</summary>
        public List<ChannelState>? Channels;
        /// <summary>Root only: the body joint the chain hangs from (<c>hangJoint</c>); <c>HangKnown</c> false = not looked up.</summary>
        public BodyJoint? HangJoint;
        public bool HangKnown;
        /// <summary>PARTNER CAPSULES: the applied partner contact angle of the last update (degrees, the release rule's
        /// state), the partner keys that pushed this link's tip then (they test with the exit radius), the held
        /// turn's axis (the anchor frame; a hair bone: its pre-contact world frame).</summary>
        public double PartnerDeg;
        public List<string> PartnerPushed = new();
        public V3? PartnerAxis;
        /// <summary>Root only: the update its broad phase ran in, and what it kept (keys and capsules, pool order).</summary>
        public int PartnerFrame;
        public readonly List<string> PartnerNearKeys = new();
        public readonly List<CapsuleNow> PartnerNearNows = new();
    }

    /// <summary>One chain's engagement with one partner channel (secondaryMotion.ts <c>ChannelState</c>), kept on the
    /// chain's root link.</summary>
    private sealed class ChannelState
    {
        public required string Partner;
        public required string ChannelId;
        /// <summary>The channel as last seen (world, that update's frame, grown for the part).</summary>
        public required ChannelNow Ch;
        /// <summary>The update in which the gate last passed.</summary>
        public int Gate;
        public bool Engaged;
        public double W;
        public double Approach;
        public bool InZone, InGrown;
        public double LeverDeg = double.PositiveInfinity;
        public double K = 1;
        /// <summary>The partner keys of the channel's suppress list (<c>"&lt;partner&gt;:&lt;capsule id&gt;"</c>), made from the
        /// list they were last made from.</summary>
        public string[] SuppressKeys = Array.Empty<string>();
        public IReadOnlyList<string>? SuppressFrom;
    }

    /// <summary>One row of <see cref="ChannelOccupants"/> (secondaryMotion.ts <c>channelOccupants()</c>, Ruling A102):
    /// the partner and its channel, the guidance weight, the chain's segments with their SURFACE radius, the channel
    /// radius as grown for the part, the depth scale and the mouth approach (0 for any other channel).</summary>
    public sealed class ChannelOccupant
    {
        public string Partner = "";
        public string Channel = "";
        /// <summary>The op of the occupying chain (what the section view draws it as).</summary>
        public string Op = "";
        public double W, ChannelR, K, Approach;
        public readonly List<(V3 A, V3 B, double R)> Segments = new();
        /// <summary>Per segment its core radius r_c (the link capsule's fit, what the mesh measures across the part; the section view
        /// draws it), where <see cref="Segments"/> carries the surface radius the channel opens to.</summary>
        public readonly List<double> CoreR = new();
    }

    /// <summary>One row of <see cref="OpChains"/> (secondaryMotion.ts <c>opChains()</c>): a chain with an op as rendered
    /// now — per link its joint and tip, the link radius r_c, and the raised state (the straightening fraction).</summary>
    public sealed class OpChain : IOpChain
    {
        private readonly SecondaryMotion _owner;
        private readonly int _index;
        internal OpChain(SecondaryMotion owner, int index) { _owner = owner; _index = index; }
        private Particle _root => _owner._opRoots[_index];
        public string Op => _root.ParamsTo.Op ?? "";
        public double Raised => _root.Straighten;
        public int Segments => _root.ChainLinks.Count;
        /// <summary>Joint i of the chain; i = <see cref="Segments"/> is the last link's tip.</summary>
        public V3 Point(int i)
        {
            var links = _root.ChainLinks;
            return i < links.Count ? _owner._rig.World[links[i].Bind.Node].Position()
                                   : _owner._rig.World[links[^1].Bind.Node].Apply(links[^1].TipLocal);
        }
        /// <summary>Link i's tip.</summary>
        public V3 Tip(int i) => _owner._rig.World[_root.ChainLinks[i].Bind.Node].Apply(_root.ChainLinks[i].TipLocal);
        /// <summary>Link i's radius r_c in world metres (0 without an extension capsule).</summary>
        public double Radius(int i) => Math.Max(0, _owner.LinkRadius(_root.ChainLinks[i], _root));
        /// <summary>The rig node of link i.</summary>
        public int Node(int i) => _root.ChainLinks[i].Bind.Node;
        /// <summary>The chain's guidance budget in radians: what a channel's radial guidance may turn it in all (the links'
        /// shares of max(max_deg, sag_max_deg), which sum to one — <see cref="GuideLink"/>).</summary>
        public double GuideRad => Math.Max(_root.Params.MaxDeg, _root.Params.SagMaxDeg ?? 0) * Math.PI / 180;
    }

    private readonly MotionRig _rig;
    private readonly Dictionary<int, Bind> _binds = new();
    private readonly List<Bind> _bindOrder = new();
    private readonly Dictionary<string, Bind> _byName = new();
    private readonly V3[] _bindHeads;
    private List<Particle> _particles = new();
    private List<Bind> _rigids = new();
    private readonly Dictionary<int, Particle> _driven = new();
    /// <summary>Hair bones with today's skin row (HAIR CHAINS), parents first.</summary>
    private List<Bind> _hair = new();
    private int _hairFrame;
    private CollisionPayload? _collisionPayload;
    private Dictionary<string, BodyJoint> _bodyJoints = new();
    private Dictionary<int, Affine> _boneInverses = new();
    private CollisionBinding? _collision;
    /// <summary>This update reads the capsules (a binding and not far).</summary>
    private bool _colliding;
    private bool _far;
    private bool _disposed;
    /// <summary>CHANNELS: this update runs the partner path; the update counter of that path (<c>partnerUpdate</c>);
    /// the chain engagements alive after the last update (<c>channelLive</c>).</summary>
    private bool _pairing;
    private int _partnerUpdate;
    private int _channelLive;
    /// <summary>PARTNER CAPSULES: the frame's partner pool per consumer; the links whose held turn is still releasing
    /// after the last update; whether the last update ran the partner path; this update's dt for the hair pass.</summary>
    private readonly PartnerList _poolHair = new(), _poolExtension = new();
    private int _releasing;
    private bool _pairedLast;
    private double _dt;
    /// <summary>One link's capsules for the pair search (<c>gatherPair</c>): own (bind rule) and partner (full radius,
    /// + the exit radius for a capsule that pushed last frame), the partner keys alongside.</summary>
    private readonly List<CollideCapsule> _pairOwn = new(), _pairPartner = new();
    private readonly List<string> _pairKeys = new();
    private readonly List<string> _pairPushed = new();
    private readonly List<int> _nearIndex = new();
    private readonly List<double> _nearDist = new();
    /// <summary>The partner keys a link skips this update (CHANNELS), with the factor their radius keeps (1 − w).</summary>
    private readonly Dictionary<string, double> _suppressNow = new(StringComparer.Ordinal);
    private readonly List<OpChain> _opChains = new();
    private readonly List<Particle> _opRoots = new();
    private readonly List<ChannelOccupant> _occupants = new();
    private readonly List<ChannelOccupant> _occupantPool = new();
    private readonly List<double> _depthS = new();
    /// <summary>secondaryMotion.ts <c>LINK_REGIONS</c>: the regions of a link's own extension capsule.</summary>
    public static readonly string[] LinkRegions = { "chest", "attached_part", "appendage" };

    /// <summary>Nodes whose local matrix the solver owns (driven particles and rigid-tail links).</summary>
    public IReadOnlyCollection<int> Owned => _owned;
    private readonly HashSet<int> _owned = new();
    private readonly Dictionary<int, Affine> _ownedLocal = new();
    public int ParticleCount => _particles.Count;
    public int RigidCount => _rigids.Count;
    /// <summary>The hair bones that ride today's skin (HAIR CHAINS).</summary>
    public int HairCount => _hair.Count;
    /// <summary>The bound capsules (null = no collision payload, no hair contact, or another payload version).</summary>
    public CollisionBinding? CollisionBinding => _collision;
    /// <summary>The driven nodes in solver order (for the check and the log).</summary>
    public IEnumerable<int> DrivenNodes => _particles.Select(p => p.Bind.Node);

    /// <summary>
    /// The per-bind centroid measure (the vertex pass of <c>createSecondaryMotion</c>): ALL positive skin weights,
    /// aggregated over every skin, each vertex taken into the bone's bind frame. Hosts cache it per template (three's
    /// <c>centroidCache</c>). Node → (centroid in the bone's bind frame, summed weight).
    /// </summary>
    public static Dictionary<int, (V3 Centroid, double Mass)> MeasureCentroids(IEnumerable<MotionSkin> skins)
    {
        var sums = new Dictionary<int, (V3 Sum, double Weight)>();
        foreach (var s in skins)
        {
            int n = s.Positions.Length / 3;
            if (n == 0) continue;
            int stride = s.Joints.Length / n;
            for (int i = 0; i < n; i++)
            {
                var raw = new V3(s.Positions[i * 3], s.Positions[i * 3 + 1], s.Positions[i * 3 + 2]);
                for (int j = 0; j < stride; j++)
                {
                    double weight = s.Weights[i * stride + j];
                    int index = s.Joints[i * stride + j];
                    if (weight <= 0 || index < 0 || index >= s.JointNodes.Length) continue;
                    int node = s.JointNodes[index];
                    var vertex = s.ToBone[index].Apply(raw);
                    var acc = sums.TryGetValue(node, out var a) ? a : (V3.Zero, 0);
                    sums[node] = (acc.Item1 + vertex * weight, acc.Item2 + weight);
                }
            }
        }
        return sums.Where(e => e.Value.Weight > 0).ToDictionary(e => e.Key, e => (e.Value.Sum * (1 / e.Value.Weight), e.Value.Weight));
    }

    /// <summary>
    /// The second vertex pass of <c>createSecondaryMotion</c> (once the centroids are known): per bone with mass, the
    /// bind vertex skinned > 0.5 to it (<c>REACH_WEIGHT</c>) that reaches farthest along its centroid lever, in the
    /// bone's bind frame — the contact tip of a chain's last link. Ties keep the first vertex in skin order.
    /// </summary>
    public static Dictionary<int, V3> MeasureReach(IEnumerable<MotionSkin> skins, IReadOnlyDictionary<int, (V3 Centroid, double Mass)> centroids)
    {
        var best = new Dictionary<int, double>();
        var reach = new Dictionary<int, V3>();
        foreach (var s in skins)
        {
            int n = s.Positions.Length / 3;
            if (n == 0) continue;
            int stride = s.Joints.Length / n;
            for (int i = 0; i < n; i++)
            {
                var raw = new V3(s.Positions[i * 3], s.Positions[i * 3 + 1], s.Positions[i * 3 + 2]);
                for (int j = 0; j < stride; j++)
                {
                    if (s.Weights[i * stride + j] <= ReachWeight) continue;
                    int index = s.Joints[i * stride + j];
                    if (index < 0 || index >= s.JointNodes.Length) continue;
                    int node = s.JointNodes[index];
                    if (!centroids.TryGetValue(node, out var c) || c.Mass <= 0) continue;
                    var vertex = s.ToBone[index].Apply(raw);
                    double along = vertex.Dot(c.Centroid);
                    if (along > (best.TryGetValue(node, out var b) ? b : double.NegativeInfinity))
                    {
                        best[node] = along;
                        reach[node] = vertex;
                    }
                }
            }
        }
        return reach;
    }

    /// <summary><c>REACH_WEIGHT</c>: a vertex counts for a bone's reach above this weight.</summary>
    public const double ReachWeight = 0.5;

    /// <summary>
    /// <c>createSecondaryMotion</c> with the rig in bind pose (<see cref="MotionRig.UpdateWorld"/> called on the bind
    /// locals). <paramref name="skinJoints"/>: the nodes of every skin's joints, in skin order (the bind set);
    /// <paramref name="centroids"/>: <see cref="MeasureCentroids"/> (node → centroid, mass); <paramref name="anchorBlend"/>:
    /// a node's glTF extras <c>anchor_blend</c> (bone name → share) or null.
    /// </summary>
    public SecondaryMotion(MotionRig rig, IEnumerable<int> skinJoints, IReadOnlyDictionary<int, (V3 Centroid, double Mass)> centroids,
                           Func<int, IReadOnlyDictionary<string, double>?> anchorBlend, MotionPayload? payload,
                           IReadOnlyDictionary<int, V3>? reach = null)
    {
        _rig = rig;
        foreach (int node in skinJoints)
        {
            if (_binds.ContainsKey(node)) continue;
            var world = rig.World[node];
            var q = RigMath.RotationOf(world).Inverse();
            var (pos, localQ, _) = RigMath.Decompose(rig.Local[node]);
            var b = new Bind
            {
                Node = node, Local = rig.Local[node], GravityRest = q.Rotate(Gravity), Head = world.Position(),
                ParentHead = rig.WorldOf(rig.Parent(node)).Position(), WorldRotation = q.Inverse(), Depth = rig.Depth(node),
                LocalRotation = localQ, BindWorldInverse = world.Inverted(),
            };
            if (centroids.TryGetValue(node, out var c))
            {
                b.Centroid = c.Centroid;
                b.Mass = c.Mass;
            }
            if (reach is not null && reach.TryGetValue(node, out var r)) b.Reach = r;
            _binds[node] = b;
            _bindOrder.Add(b);
        }
        foreach (var b in _bindOrder)
        {
            b.CentroidWorld = rig.World[b.Node].Apply(b.Centroid);
            // Capture the actual bind lever, including non-uniform model scale.
            b.GravityProjection = Gravity.Dot((b.CentroidWorld - b.Head).Normalized()) / 9.81;
        }
        _bindHeads = Enumerable.Range(0, rig.Count).Select(i => rig.World[i].Position()).ToArray();
        foreach (var b in _bindOrder) _byName[BoneNames.Norm(rig.Names[b.Node])] = b;
        // The rigger spread the tissue a built bone takes over across several bones; the build measures the shares and
        // stores them on the joint (glTF extras anchor_blend). Unknown names and non-positive shares are ignored.
        foreach (var b in _bindOrder)
        {
            if (anchorBlend(b.Node) is not { } raw) continue;
            var entries = raw.Select(e => (Bind: _byName.TryGetValue(BoneNames.Norm(e.Key), out var x) ? x : null, Share: e.Value))
                             .Where(e => e.Bind is not null && e.Bind != b && double.IsFinite(e.Share) && e.Share > 0)
                             .Select(e => (e.Bind!, e.Share)).ToList();
            double total = entries.Sum(e => e.Share);
            if (total > 0) b.AnchorBlend = entries.Select(e => (e.Item1, e.Share / total)).ToList();
        }
        Configure(payload);
    }

    /// <summary>Does any bone of the payload exist in the rig (the TS factory's <c>matching</c>)?</summary>
    public static bool Matches(MotionRig rig, MotionPayload? payload)
    {
        if (payload is null) return false;
        var keys = payload.MatchKeys();
        return keys.Count > 0 && rig.Names.Any(n => keys.Contains(BoneNames.Norm(n)));
    }

    /// <summary><c>configure(payload)</c>: (re)select the chains; a known particle keeps its state and eases to the new values.</summary>
    public void Configure(MotionPayload? next)
    {
        if (_disposed) return;
        var previous = _particles.ToDictionary(p => p.Bind.Node);
        var selected = new HashSet<int>();
        var extensionNames = next?.BoneKeys() ?? new HashSet<string>();
        var nextParticles = new List<Particle>();
        var nextRigids = new List<Bind>();
        var nextHair = new List<Bind>();
        foreach (var b in _hair) b.TodayBlend = null;
        foreach (var (_, ps) in next?.Groups ?? Array.Empty<(string, MotionGroup)>())
        {
            var maybe = ps.Bones.Select(n => _byName.TryGetValue(BoneNames.Norm(n), out var b) ? b : null).ToList();
            // Absent/partial groups and vertices without influence are ordinary skips.
            if (maybe.Any(b => b is null || b.Centroid.LengthSq() < 1e-12)) continue;
            var chain = maybe.Select(b => b!).ToList();
            var members = chain.Select(b => b.Node).ToHashSet();
            var roots = chain.Where(b => !members.Contains(_rig.Parent(b.Node))).ToList();
            Bind? ChildOf(Bind b) => chain.FirstOrDefault(c => _rig.Parent(c.Node) == b.Node);
            // A hair chain's bones take today's skin rows from the payload (HAIR CHAINS). A carried joint of the chain
            // (server-side rigid, outside `bones`) has a row too: it rides today's skin without a swing of its own.
            if (ps.Hair && ps.AnchorBlend is { } rows)
            {
                var from = BoneNames.Norm(ps.AnchorFrom ?? "");
                foreach (var (name, row) in rows)
                {
                    if (!_byName.TryGetValue(BoneNames.Norm(name), out var b) || nextHair.Contains(b)) continue;
                    b.TodayBlend = AnchorEntries(b, row);
                    if (b.TodayBlend is null) continue;
                    b.SwingShare = b.TodayBlend.Where(e => BoneNames.Norm(_rig.Names[e.Bind.Node]) == from).Sum(e => e.Share);
                    nextHair.Add(b);
                }
            }
            // A hair chain whose every joint is carried sends no bone, only its rows.
            if (chain.Count == 0) continue;
            foreach (var b in chain)
            {
                var child = ChildOf(b);
                if (child is not null) b.ScaleAxis = child.Local.Position();
                else if (ps.ScaleAxis == "bone") b.ScaleAxis = new V3(0, 1, 0);
                else b.ScaleAxis = b.Centroid;
                if (b.ScaleAxis.LengthSq() < 1e-12) b.ScaleAxis = b.Centroid;
                b.ScaleAxis = b.ScaleAxis.Normalized();
            }
            // Derive front once from immutable bind geometry, never a model axis.
            V3 meanRoot = V3.Zero, meanParent = V3.Zero, meanTarget = V3.Zero;
            foreach (var b in roots)
            {
                meanRoot += b.Head;
                meanParent += b.ParentHead;
            }
            meanRoot *= 1.0 / roots.Count;
            meanParent *= 1.0 / roots.Count;
            foreach (var b in chain) meanTarget += b.CentroidWorld;
            meanTarget *= 1.0 / chain.Count;
            static V3 Horizontal(V3 v) => v - BindUp * v.Dot(BindUp);
            var front = Horizontal(meanRoot - meanParent);
            if (front.LengthSq() < 1e-10) front = Horizontal(meanTarget - meanRoot);
            front = front.Normalized();
            if (roots.Count == 1)
            {
                // The root may sit off the midline: front from the widest symmetric pair of the parent's other children.
                int parent = _rig.Parent(roots[0].Node);
                var candidates = _rig.Children[parent < 0 ? _rig.Count : parent]
                    .Where(o => o != roots[0].Node && !extensionNames.Contains(BoneNames.Norm(_rig.Names[o]))).ToList();
                double maxDistance = 0, maxSeparation = 0;
                var widest = V3.Zero;
                for (int i = 0; i < candidates.Count; i++)
                {
                    var head = _bindHeads[candidates[i]];
                    maxDistance = Math.Max(maxDistance, Horizontal(head - roots[0].ParentHead).Length());
                    for (int j = 0; j < i; j++)
                    {
                        var separation = Horizontal(head - _bindHeads[candidates[j]]);
                        double length = separation.Length();
                        if (length > maxSeparation)
                        {
                            maxSeparation = length;
                            widest = separation;
                        }
                    }
                }
                if (maxSeparation > 1e-4 && maxSeparation >= .25 * maxDistance)
                {
                    var corrected = BindUp.Cross(widest.Normalized()).Normalized();
                    var centroidFront = Horizontal(meanTarget - roots[0].ParentHead);
                    var signDirection = centroidFront.Length() < 1e-6 ? front : centroidFront.Normalized();
                    double alignment = corrected.Dot(signDirection);
                    if (Math.Abs(alignment) >= 1e-6) front = alignment > 0 ? corrected : corrected * -1;
                }
            }
            foreach (var b in chain)
            {
                b.BodyFront = front;
                if (b.BodyFront.LengthSq() < 1e-10) b.BodyFront = new V3(0, 0, 1);
                b.BodyFront = b.WorldRotation.Inverse().Rotate(b.BodyFront);
                // Each link uses its chain root's horizontal bind-pose side direction.
                var chainRoot = b;
                for (int n = _rig.Parent(b.Node); n >= 0 && members.Contains(n); n = _rig.Parent(n)) chainRoot = _binds[n];
                b.PairedLateral = V3.Zero;
                if (roots.Count >= 2)
                    b.PairedLateral = b.WorldRotation.Inverse().Rotate(Horizontal(chainRoot.Head - meanRoot).Normalized());
                b.StraightenRotation = Quat.Identity;
                if (!roots.Contains(b))
                {
                    var parentBind = _binds[_rig.Parent(b.Node)];
                    var child = ChildOf(b);
                    var ownLever = child is not null ? child.Head - b.Head : b.CentroidWorld - b.Head;
                    var parentLever = b.Head - parentBind.Head;
                    if (ownLever.LengthSq() > 1e-12 && parentLever.LengthSq() > 1e-12)
                    {
                        var inverseBind = b.WorldRotation.Inverse();
                        b.StraightenRotation = MotionMath.FromUnitVectors(inverseBind.Rotate(ownLever.Normalized()),
                                                                         inverseBind.Rotate(parentLever.Normalized()));
                    }
                }
                b.Lateral = V3.Zero;
                if (!roots.Contains(b)) continue;
                {
                    var child = ChildOf(b);
                    var lever = (child is not null ? child.Head - b.Head : b.CentroidWorld - b.Head).Normalized();
                    var toward = front - lever * front.Dot(lever);
                    if (toward.LengthSq() < 1e-10) toward = BindUp - lever * BindUp.Dot(lever);
                    b.Lateral = b.WorldRotation.Inverse().Rotate(lever.Cross(toward).Normalized());
                    if (roots.Count == 1)
                    {
                        var inverseBind = b.WorldRotation.Inverse();
                        var axis = front.Cross(BindUp).Normalized();
                        // Match the existing positive raise direction in the sagittal plane.
                        if (axis.Dot(lever.Cross(toward)) < 0) axis *= -1;
                        var sagittal = lever - axis * lever.Dot(axis);
                        b.SingleLateral = inverseBind.Rotate(axis);
                        b.CenteringRotation = Quat.Identity;
                        if (sagittal.LengthSq() > 1e-12)
                            b.CenteringRotation = MotionMath.FromUnitVectors(inverseBind.Rotate(lever), inverseBind.Rotate(sagittal.Normalized()));
                    }
                }
            }
            // Links within rigid_tail of a chain end are carried, not simulated.
            int tail = (int)Math.Max(0, Math.Floor(ps.RigidTail ?? 0));
            int FromLeaf(Bind b) => ChildOf(b) is { } c ? 1 + FromLeaf(c) : 0;
            foreach (var bind in chain)
            {
                if (selected.Contains(bind.Node)) continue;
                if (tail > 0 && !roots.Contains(bind) && FromLeaf(bind) < tail)
                {
                    selected.Add(bind.Node);
                    nextRigids.Add(bind);
                    continue;
                }
                selected.Add(bind.Node);
                double to = RestAngle(ps);
                double straightenDeg = ps.StraightenDeg ?? 0;
                bool zeroFreq = Math.Pow(2 * Math.PI * (ps.FreqHz ?? double.NaN), 2) < 1e-12;
                var particle = previous.TryGetValue(bind.Node, out var old) ? old : new Particle
                {
                    Bind = bind, Roots = roots, MotionShare = 1, Params = ps, ParamsFrom = ps, ParamsTo = ps, ParamsBlend = 1.5,
                    P = null, V = V3.Zero, Target = null, AnchorRotation = null, Rest = to, RestFrom = to, RestTo = to, Blend = 1.5,
                    Straighten = StraighteningFraction(to, straightenDeg), StraightenFrom = StraighteningFraction(to, straightenDeg),
                    StraightenRestFrom = Math.Abs(to), StraightenBlend = 1.5, StraightenThreshold = straightenDeg,
                    StaticFrequency = ps.FreqHz ?? double.NaN, StaticFrequencyFrom = ps.FreqHz ?? double.NaN,
                    StaticFrequencyTo = ps.FreqHz ?? double.NaN,
                    StaticWeight = zeroFreq ? 0 : 1, StaticWeightFrom = zeroFreq ? 0 : 1, StaticWeightTo = zeroFreq ? 0 : 1,
                };
                if (particle.RestTo != to)
                {
                    particle.RestFrom = particle.Rest;
                    particle.RestTo = to;
                    particle.Blend = 0;
                }
                if (particle.StraightenThreshold != straightenDeg)
                {
                    particle.StraightenFrom = particle.Straighten;
                    particle.StraightenRestFrom = Math.Abs(particle.Rest);
                    particle.StraightenThreshold = straightenDeg;
                    particle.StraightenBlend = 0;
                }
                particle.Roots = roots;
                // CHANNELS: the chain's root = the top-most bone of the group above this link (rootBinds).
                var chainRootBind = bind;
                for (int n = _rig.Parent(bind.Node); n >= 0 && members.Contains(n); n = _rig.Parent(n)) chainRootBind = _binds[n];
                particle.ChainRootBind = chainRootBind;
                // Contact geometry (immutable bind data): the tip.
                var tipChild = ChildOf(bind);
                particle.TipLocal = tipChild is not null ? tipChild.Local.Position()
                    : bind.Reach.LengthSq() > 1e-12 ? bind.Reach : bind.Centroid * 2;
                if (MotionGroup.BlendedFields.Any(f => particle.ParamsTo.Get(f) != ps.Get(f)))
                {
                    particle.ParamsFrom = particle.Params;
                    // Preserve an interrupted static transition's frequency and weight.
                    particle.StaticFrequencyTo = zeroFreq ? particle.StaticFrequency : ps.FreqHz ?? double.NaN;
                    particle.StaticFrequencyFrom = particle.StaticWeight == 0 ? particle.StaticFrequencyTo : particle.StaticFrequency;
                    particle.StaticWeightFrom = particle.StaticWeight;
                    particle.StaticWeightTo = zeroFreq ? 0 : 1;
                    particle.ParamsBlend = 0;
                }
                particle.ParamsTo = ps;
                particle.Params = BlendParams(particle.ParamsFrom, particle.ParamsTo, particle.ParamsBlend);
                nextParticles.Add(particle);
            }
        }
        foreach (var rootParticle in nextParticles.Where(p => p.Roots.Contains(p.Bind)).ToList())
        {
            var chain = nextParticles.Where(p =>
            {
                if (!ReferenceEquals(p.Roots, rootParticle.Roots)) return false;
                for (int n = p.Bind.Node; n >= 0; n = _rig.Parent(n)) if (n == rootParticle.Bind.Node) return true;
                return false;
            }).OrderBy(p => p.Bind.Depth).ToList();
            // The same span convention as sag: joint-to-joint, twice the centroid lever for the final link.
            var spans = chain.Select((st, j) => j + 1 < chain.Count
                ? st.Bind.Head.DistanceTo(chain[j + 1].Bind.Head)
                : 2 * st.Bind.CentroidWorld.DistanceTo(st.Bind.Head)).ToList();
            double remaining = 0, sum = 0;
            for (int j = chain.Count - 1; j >= 0; j--)
            {
                remaining += spans[j];
                chain[j].MotionShare = remaining * remaining * spans[j];
                sum += chain[j].MotionShare;
            }
            foreach (var st in chain)
            {
                st.Chain = chain;
                st.MotionShare = chain.Count == 1 ? 1 : sum > 0 ? st.MotionShare / sum : 1.0 / chain.Count;
                if (chain.Count >= 2) st.Sag ??= new Sag();
            }
        }
        // RIGID SHAFT: a chain root's shaft tip at bind — the last link's tip carried through the bind locals up to the
        // root. The rendered one (ShaftTip) is kept across a reconfigure of the same chain.
        foreach (var st in nextParticles)
        {
            if (st.Chain is not { Count: >= 2 } shaft || shaft[0] != st)
            {
                st.ShaftBind = null;
                st.ShaftTip = null;
                continue;
            }
            var last = shaft[^1];
            var carry = Affine.Identity;
            for (int n = last.Bind.Node; n >= 0 && n != st.Bind.Node; n = _rig.Parent(n))
                if (_binds.TryGetValue(n, out var link)) carry = link.Local.Times(carry);
            st.ShaftBind = carry.Apply(last.TipLocal);
        }
        foreach (var b in nextHair) selected.Add(b.Node);
        foreach (var old in _particles.Select(p => p.Bind).Concat(_rigids).Concat(_hair))
            if (!selected.Contains(old.Node))
            {
                _owned.Remove(old.Node);
                _ownedLocal.Remove(old.Node);
            }
        _rigids = nextRigids.OrderBy(b => b.Depth).ToList();
        _hair = nextHair.OrderBy(b => b.Depth).ToList();
        var drivenNodes = nextParticles.Select(st => st.Bind.Node).ToHashSet();
        int DrivenDepth(Particle st)
        {
            int depth = 0;
            for (int n = _rig.Parent(st.Bind.Node); n >= 0; n = _rig.Parent(n)) if (drivenNodes.Contains(n)) depth++;
            return depth;
        }
        _particles = nextParticles.OrderBy(DrivenDepth).ToList();
        // CHANNELS: each link's root particle (itself when its root is not driven), the links root first.
        var particleOf = _particles.ToDictionary(st => st.Bind);
        foreach (var st in _particles) st.ChainLinks = new List<Particle>();
        foreach (var st in _particles)
        {
            st.ChainRoot = particleOf.TryGetValue(st.ChainRootBind ?? st.Bind, out var rootParticle) ? rootParticle : st;
            st.ChainRoot.ChainLinks.Add(st);
            st.HangKnown = false;
            st.HangJoint = null;
        }
        // A link that stopped being a chain root drops its engagements (a root keeps them across a state change).
        foreach (var st in _particles) if (st.ChainRoot != st) st.Channels = null;
        _opChains.Clear();
        _opRoots.Clear();
        foreach (var st in _particles)
            if (st.ChainRoot == st && !string.IsNullOrEmpty(st.ParamsTo.Op) && !st.ParamsTo.Hair && st.ChainLinks.Count > 0)
            {
                _opRoots.Add(st);
                _opChains.Add(new OpChain(this, _opRoots.Count - 1));
            }
        foreach (var b in _particles.Select(p => p.Bind).Concat(_rigids).Concat(_hair))
            if (_owned.Add(b.Node)) _ownedLocal[b.Node] = b.Local;   // matrixAutoUpdate = false: the bind local until driven
        PrepareCollision();
    }

    /// <summary><c>anchorEntries</c>: known bones other than <paramref name="b"/> with a finite share > 0, normalised;
    /// null when none is left (or the row is no object).</summary>
    private List<(Bind Bind, double Share)>? AnchorEntries(Bind b, IEnumerable<(string Joint, double Share)>? raw)
    {
        if (raw is null) return null;
        var entries = raw.Select(e => (Bind: _byName.TryGetValue(BoneNames.Norm(e.Joint), out var x) ? x : null, e.Share))
                         .Where(e => e.Bind is not null && e.Bind != b && double.IsFinite(e.Share) && e.Share > 0)
                         .Select(e => (e.Bind!, e.Share)).ToList();
        double total = entries.Sum(e => e.Share);
        return total > 0 ? entries.Select(e => (e.Item1, e.Share / total)).ToList() : null;
    }

    // ---- collision (HAIR CHAINS; the extension-tip contact of the browser is not ported) -------------------------

    /// <summary>
    /// <c>setCollision(payload)</c>: the body's capsules the HAIR chains' tips are kept outside of (null = off).
    /// <paramref name="bodyJoints"/>: every joint of every BODY skin (never a garment's) in skin order with its bone
    /// inverse — the first entry of a name / node wins (<c>bodyJoints</c>, the bind rule's <c>boneInverses</c>).
    /// The skinned geometry space is the bind space (three: <c>bindMatrix</c> = identity, the mesh on the root).
    /// </summary>
    public void SetCollision(CollisionPayload? payload, IEnumerable<(int Node, Affine BoneInverse)> bodyJoints)
    {
        if (_disposed) return;
        _collisionPayload = payload;
        _bodyJoints = new Dictionary<string, BodyJoint>();
        _boneInverses = new Dictionary<int, Affine>();
        foreach (var (node, inverse) in bodyJoints)
        {
            if (node < 0 || node >= _rig.Count) continue;
            _bodyJoints.TryAdd(BoneNames.Norm(_rig.Names[node]), new BodyJoint(node, inverse));
            _boneInverses.TryAdd(node, inverse);
        }
        _collision = null;
        foreach (var st in _particles) { st.HangKnown = false; st.HangJoint = null; }
        PrepareCollision();
    }

    /// <summary>
    /// <c>prepareCollision</c> for the hair chains: bind the capsules (lazily — only with a driven link) and give each
    /// hair link with a swing budget its contacts (<see cref="Collision.HairChainCapsules"/>) and the bind-rule factors
    /// of its tip (<see cref="Collision.TipBindFactors"/>, the tip taken into the bind frame by the inverse bone inverse).
    /// </summary>
    private void PrepareCollision()
    {
        // Each link's own extension capsule radius (CHANNELS r_c), from the payload — no binding needed.
        foreach (var st in _particles)
        {
            CollisionCapsule? own = null;
            if (_collisionPayload is { Version: Collision.Version } payload)
            {
                string name = BoneNames.Norm(_rig.Names[st.Bind.Node]);
                foreach (var c in payload.Capsules)
                    if (Array.IndexOf(LinkRegions, c.Region) >= 0 && BoneNames.Norm(c.A) == name) { own = c; break; }
            }
            st.LinkR = own is not null && own.R > 0 ? own.R : 0;
            st.LinkSurfaceR = st.LinkR > 0 ? Math.Max(st.LinkR, own?.RSurface ?? 0) : 0;
        }
        if (_collisionPayload is null || _particles.Count == 0)
        {
            _collision = null;
            foreach (var st in _particles) st.Contacts = new();
            return;
        }
        _collision ??= CollisionBinding.Bind(_collisionPayload, _bodyJoints, Affine.Identity);
        foreach (var st in _particles)
        {
            st.Contacts = new();
            double maxDeg = double.IsNaN(st.ParamsTo.MaxDeg) ? 0 : st.ParamsTo.MaxDeg;
            double budget = Math.Max(maxDeg, st.ParamsTo.SagMaxDeg ?? 0);
            if (_collision is null || !(budget > 0) || !st.ParamsTo.Hair) continue;
            var bound = Collision.HairChainCapsules(_collision.Capsules, e => e.Capsule.Region);
            var factors = Enumerable.Repeat(1.0, bound.Count).ToArray();
            bool hasInverse = _boneInverses.TryGetValue(st.Bind.Node, out var inverse);
            var toBind = hasInverse ? inverse.Inverted() : Affine.Identity;
            var bindTip = toBind.Apply(st.TipLocal);
            if (hasInverse) factors = Collision.TipBindFactors(bindTip, bound.Select(e => e.Bind).ToList());
            st.Contacts = bound.Select((e, i) => (e, factors[i])).ToList();
            st.OwnFactors = factors.ToArray();
            st.FactorRigid = 0;
            st.ShaftBindTips = null;
            if (hasInverse && st.ShaftBind is { } shaftBind && st.Contacts.Count > 0)
                st.ShaftBindTips = (bindTip, toBind.Apply(shaftBind));
        }
        if (!_particles.Any(st => st.Contacts.Count > 0)) _collision = null;
    }

    /// <summary>
    /// <c>contactTips()</c> (own capsules only): every link with contacts — its bone, its tip in world space as last
    /// rendered, its bone-frame tip, the ids of the capsules it is kept outside of.
    /// </summary>
    public IReadOnlyList<(string Bone, V3 Tip, V3 TipLocal, IReadOnlyList<string> Capsules)> ContactTips()
        => _particles.Where(st => st.Contacts.Count > 0)
                     .Select(st => (_rig.Names[st.Bind.Node], _rig.World[st.Bind.Node].Apply(st.TipLocal), st.TipLocal,
                                    (IReadOnlyList<string>)st.Contacts.Select(c => c.Bound.Capsule.Id).ToList()))
                     .ToList();

    /// <summary><c>reset()</c>: every particle starts over at its target, at rest.</summary>
    public void Reset()
    {
        foreach (var st in _particles)
        {
            st.P = null;
            st.Target = null;
            st.AnchorRotation = null;
            st.V = V3.Zero;
            st.Channels = null;
        }
        _channelLive = 0;
    }

    /// <summary><c>dispose()</c>: the solver lets go of every bone (the host's pose rules them again).</summary>
    public void Dispose()
    {
        _particles = new();
        _rigids = new();
        _hair = new();
        _collision = null;
        _owned.Clear();
        _ownedLocal.Clear();
        _disposed = true;
    }

    /// <summary>The quaternion of a node as three's <c>n.quaternion</c>: an owned bone keeps its bind rotation.</summary>
    private Quat NodeRotation(int n) => _owned.Contains(n) ? _binds[n].LocalRotation : RigMath.RotationOf(_rig.Local[n]);

    /// <summary><c>pureParent(node)</c>: local rotations multiplied from the leaf to the base, a driven bone's own frame substituted.</summary>
    private Quat PureParent(int node)
    {
        var q = Quat.Identity;
        for (int n = node; n >= 0; n = _rig.Parent(n))
        {
            if (_driven.TryGetValue(n, out var parent)) return parent.Bind.Rotation * q;
            q = NodeRotation(n) * q;
        }
        return RigMath.RotationOf(_rig.Base) * q;
    }

    /// <summary>
    /// <c>update(realDelta, {frozen, far})</c>: real seconds (clamped ≥ 0); <paramref name="far"/> toggling resets and
    /// zeroes the gain; a gap over 0.25 s resets; <paramref name="frozen"/> stops the dynamics (the particle rides along).
    /// The host has written the animated local matrices; the owned ones are the solver's.
    /// </summary>
    public void Update(double realDelta, bool frozen = false, bool far = false, IReadOnlyList<PartnerSnapshot>? partners = null,
                       string? interaction = null)
    {
        if (_disposed || (_particles.Count == 0 && _hair.Count == 0)) return;
        double dt = double.IsFinite(realDelta) ? Math.Max(0, realDelta) : 0;
        if (far != _far)
        {
            _far = far;
            Reset();
        }
        foreach (var (n, local) in _ownedLocal) _rig.Local[n] = local;
        _rig.UpdateWorld();
        // Capsules ride body joints no link drives: read them once, before the links (on Godot the skin's geometry
        // space is the skeleton's bind space: mesh world · bindMatrixInverse = identity).
        bool colliding = _colliding = _collision is not null && !_far;
        if (colliding) _collision!.Update(n => _rig.World[n], Affine.Identity, Affine.Identity);
        // CHANNELS: the partner path runs with partners, or while an engagement is still alive (its release ramps
        // down even when the partner is gone); the channel step only when a partner brings a channel or one is alive.
        // PARTNER CAPSULES: also while a held turn is still releasing.
        bool pairing = _pairing = !_far && ((partners?.Count ?? 0) > 0 || _releasing > 0 || _channelLive > 0);
        _dt = dt;
        bool channeling = false;
        if (pairing)
        {
            _partnerUpdate++;
            PartnerContact.Fill(_poolHair, true, partners);
            PartnerContact.Fill(_poolExtension, false, partners);
            if (_channelLive > 0) channeling = true;
            else for (int i = 0; i < (partners?.Count ?? 0) && !channeling; i++) channeling = partners![i].Channels.Count > 0;
        }
        else if (_pairedLast)
            foreach (var st in _particles) { st.PartnerPushed.Clear(); st.PartnerDeg = 0; }
        _pairedLast = pairing;
        _driven.Clear();
        // A carried hair joint is at its rigid rest for the solve (HAIR CHAINS).
        foreach (var b in _hair) _rig.Local[b.Node] = b.Local;
        foreach (var st in _particles)
        {
            st.ParamsBlend = Math.Min(1.5, st.ParamsBlend + dt);
            st.Params = BlendParams(st.ParamsFrom, st.ParamsTo, st.ParamsBlend);
            // Rest blending is real time, including far LOD. Freeze stops dynamics.
            st.Blend = Math.Min(1.5, st.Blend + dt);
            double fraction = st.Blend / 1.5;
            double limit = st.Params.RestMaxDeg * Math.PI / 180;
            st.Rest = Clamp(st.RestFrom + (st.RestTo - st.RestFrom) * Smooth(fraction), -limit, limit);
            st.StraightenBlend = Math.Min(1.5, st.StraightenBlend + dt);
            double straightWeight = Smooth(st.StraightenBlend / 1.5);
            double straightTarget = StraighteningFraction(st.Rest, st.StraightenThreshold);
            double carried = st.StraightenFrom * StraighteningFraction(st.Rest, st.StraightenRestFrom * 180 / Math.PI);
            st.Straighten = carried + (straightTarget - carried) * straightWeight;
        }
        if (channeling) StepChannels(partners, interaction, dt);
        foreach (var st in _particles) Drive(st, dt, frozen);
        // A rigid tail link takes its parent's frame without the parent's own extension scale, at the parent's fully
        // deformed position — the same rule as a driven child, minus every motion of its own.
        foreach (var b in _rigids)
        {
            int parent = _rig.Parent(b.Node);
            var parentWorld = _rig.WorldOf(parent);
            var anchorFull = parentWorld.Times(b.Local);
            var anchor = (_driven.TryGetValue(parent, out var owner) ? owner.Bind.PureWorld : parentWorld).Times(b.Local)
                .WithPosition(anchorFull.Position());
            _rig.World[b.Node] = anchor;
            b.PureWorld = anchor;
            _rig.Local[b.Node] = _ownedLocal[b.Node] = parentWorld.Inverted().Times(anchor);
        }
        if (!_far && _hair.Count > 0) HairPass(colliding);
        if (pairing)
        {
            _releasing = 0;
            foreach (var st in _particles) if (st.PartnerDeg > 0) _releasing++;
        }
        // Publish all non-driven descendants once after the chain is complete.
        _rig.UpdateWorld();
    }

    /// <summary>
    /// Hair: today's skin under the swing (HAIR CHAINS), parents first. Per hair bone: its rigid rest (parent · bind
    /// local — the parent's own rigid rest when that is a hair bone of this frame), its swing L = rest⁻¹ · rendered
    /// (identity for a carried joint) scaled to the row's head share (rotation slerped toward identity, translation
    /// scaled), and world = Σ share · (joint now · joint bind⁻¹) · bone bind · L; then the tip contact on that final
    /// frame (<see cref="KeepHairTipOutside"/>).
    /// </summary>
    private void HairPass(bool colliding)
    {
        _hairFrame++;
        foreach (var b in _hair)
        {
            _driven.TryGetValue(b.Node, out var st);
            int parent = _rig.Parent(b.Node);
            var hairParent = parent >= 0 && _binds.TryGetValue(parent, out var owner) && owner.Today is { } t && t.Frame == _hairFrame ? t : null;
            // three: parent.updateWorldMatrix(false, false) — its world from its own parent's world and its local.
            if (hairParent is null && parent >= 0) _rig.World[parent] = _rig.WorldOf(_rig.Parent(parent)).Times(_rig.Local[parent]);
            var parentWorld = _rig.WorldOf(parent);
            var today = b.Today ??= new HairToday { BindWorld = b.BindWorldInverse.Inverted() };
            today.Frame = _hairFrame;
            today.Rest = (hairParent?.Rest ?? parentWorld).Times(b.Local);
            var deviation = st is not null ? today.Rest.Inverted().Times(_rig.World[b.Node]) : Affine.Identity;
            // Only the share of the hair that rides the chain's hanging bone swings.
            var (pos, q, scale) = RigMath.Decompose(deviation);
            q = q.Slerp(Quat.Identity, 1 - b.SwingShare);
            deviation = RigMath.Compose(pos * b.SwingShare, q, scale);
            double xx = 0, xy = 0, xz = 0, yx = 0, yy = 0, yz = 0, zx = 0, zy = 0, zz = 0, ox = 0, oy = 0, oz = 0;
            foreach (var (x, share) in b.TodayBlend!)
            {
                var d = _rig.World[x.Node].Times(x.BindWorldInverse);
                xx += share * d.Xx; xy += share * d.Xy; xz += share * d.Xz;
                yx += share * d.Yx; yy += share * d.Yy; yz += share * d.Yz;
                zx += share * d.Zx; zy += share * d.Zy; zz += share * d.Zz;
                ox += share * d.Ox; oy += share * d.Oy; oz += share * d.Oz;
            }
            var world = new Affine(xx, xy, xz, yx, yy, yz, zx, zy, zz, ox, oy, oz).Times(today.BindWorld).Times(deviation);
            if (st is not null && _pairing)
                world = KeepHairTipOutsidePair(st, world, Math.Max(st.Params.MaxDeg, st.Params.SagMaxDeg ?? 0) * st.MotionShare * Math.PI / 180,
                                               _dt, colliding);
            else if (st is not null && colliding && st.Contacts.Count > 0)
            {
                double maxDeg = Math.Max(st.Params.MaxDeg, st.Params.SagMaxDeg ?? 0);
                world = KeepHairTipOutside(st, world, maxDeg * st.MotionShare * Math.PI / 180);
            }
            today.World = world;
            _rig.Local[b.Node] = _ownedLocal[b.Node] = (hairParent?.World ?? parentWorld).Inverted().Times(world);
            _rig.World[b.Node] = world;
        }
    }

    /// <summary>
    /// <c>keepTipOutside</c>: the link's frame T · R(dynamic · rest) · S (anchor frame) evaluated at the tip; the
    /// ordinary push (no squeeze) says how deep it is and which way out; the link turns about its joint (T's origin)
    /// in the plane of its lever and that way out by <see cref="Collision.ContactAngle"/> — returned as the new
    /// dynamic rotation (the turn premultiplied). The oscillator state is not touched.
    /// </summary>
    private static Quat KeepTipOutside(Particle st, V3 tip, Quat dynamic, Quat rest, Affine anchor, V3 shift, Affine scale, double limit)
    {
        if (!(limit > 0)) return dynamic;
        var capsules = st.Contacts.Select(c => new CollideCapsule(c.Bound.Now.A, c.Bound.Now.B, c.Bound.Now.R * c.Factor)).ToList();
        var contactLocal = MotionMath.TranslationOf(shift).Times(MotionMath.RotationOf(dynamic * rest)).Times(scale);
        var tipAnchor = contactLocal.Apply(tip);
        var tipWorld = anchor.Apply(tipAnchor);
        var pushed = Collision.PushOutOfCapsules(tipWorld, capsules);
        double depth0 = Math.Sqrt((pushed - tipWorld).LengthSq());
        if (depth0 < Collision.CollideSlack) return dynamic;
        var lever = tipAnchor - shift;
        var axis = lever.Cross(anchor.Inverted().Apply(pushed) - tipAnchor);
        if (axis.LengthSq() < 1e-20 || lever.LengthSq() < 1e-12) return dynamic;
        axis = axis.Normalized();
        var angle = Collision.ContactAngle(a =>
        {
            var t = anchor.Apply(lever.ApplyAxisAngle(axis, a) + shift);
            return Math.Sqrt((Collision.PushOutOfCapsules(t, capsules) - t).LengthSq());
        }, depth0, limit);
        return angle is { } turn ? Quat.FromAxisAngle(axis, turn) * dynamic : dynamic;
    }

    /// <summary>
    /// <c>keepHairTipOutside</c>: a hair bone's final world turned about its own head by the smallest angle in
    /// (0, limit] that puts its tip outside the contact capsules (radius × bind factor), with the hair's SQUEEZE push
    /// (<see cref="Collision.HairTipTurn"/>): world' = T(head) · R · T(−head) · world.
    /// </summary>
    private static Affine KeepHairTipOutside(Particle st, Affine world, double limit)
    {
        var capsules = st.Contacts.Select(c => new CollideCapsule(c.Bound.Now.A, c.Bound.Now.B, c.Bound.Now.R * c.Factor)).ToList();
        var head = world.Position();
        if (Collision.HairTipTurn(head, world.Apply(st.TipLocal), capsules, limit) is not { } turn) return world;
        return Affine.Translation(head.X, head.Y, head.Z).Times(Collision.RotationAxis(turn.Axis, turn.Angle))
                     .Times(Affine.Translation(-head.X, -head.Y, -head.Z)).Times(world);
    }

    private void Drive(Particle st, double dt, bool frozen)
    {
        var b = st.Bind;
        var prm = st.Params;
        // RIGID SHAFT: a link past its chain's root keeps (1 − r) of its own motion; the root takes the rest.
        double swingShare = ShareOf(st);
        double own = st.Chain is { Count: >= 2 } ownChain && ownChain[0] != st ? 1 - RigidOf(st) : 1;
        double motionLimit = prm.MaxDeg * swingShare * Math.PI / 180;
        var anchor = b.Local;
        var anchorFull = b.Local;
        // A driven ancestor contributes its frame WITHOUT its own extension scale, while the position follows the
        // fully deformed ancestor so a lengthened parent still carries its child outward.
        bool drivenAncestor = false;
        for (int n = _rig.Parent(b.Node); n >= 0; n = _rig.Parent(n))
        {
            if (_driven.TryGetValue(n, out var ancestor))
            {
                anchor = ancestor.Bind.PureWorld.Times(anchor);
                anchorFull = _rig.World[n].Times(anchorFull);
                drivenAncestor = true;
                break;
            }
            anchor = _rig.Local[n].Times(anchor);
            anchorFull = _rig.Local[n].Times(anchorFull);
        }
        if (!drivenAncestor)
        {
            anchor = _rig.Base.Times(anchor);
            anchorFull = _rig.Base.Times(anchorFull);
        }
        if (drivenAncestor) anchor = anchor.WithPosition(anchorFull.Position());
        var anchorQ = PureParent(_rig.Parent(b.Node)) * b.LocalRotation;
        bool blended = !drivenAncestor && b.AnchorBlend is not null;
        if (blended)
        {
            // The rest frame at the blend of the anchor bones' motions since bind: the head moved as linear skinning
            // moved the tissue, the rotation is the normalised share-weighted sum of their delta rotations.
            double qx = 0, qy = 0, qz = 0, qw = 0;
            var blendHead = V3.Zero;
            var firstQ = Quat.Identity;
            int i = 0;
            foreach (var (x, share) in b.AnchorBlend!)
            {
                var delta = _rig.World[x.Node].Times(x.BindWorldInverse);
                blendHead += delta.Apply(b.Head) * share;
                var deltaQ = RigMath.Decompose(delta).Rotation;
                if (i == 0) firstQ = deltaQ;
                else if (firstQ.Dot(deltaQ) < 0) deltaQ = new Quat(-deltaQ.X, -deltaQ.Y, -deltaQ.Z, -deltaQ.W);
                qx += share * deltaQ.X; qy += share * deltaQ.Y; qz += share * deltaQ.Z; qw += share * deltaQ.W;
                i++;
            }
            var blendQ = new Quat(qx, qy, qz, qw).ThreeNormalized();
            anchorQ = blendQ * b.WorldRotation;
            var blendScale = RigMath.Decompose(anchor).Scale;
            anchor = RigMath.Compose(blendHead, anchorQ, blendScale);
            anchorFull = anchor;
        }
        Quat restQ;
        if (st.Roots.Count == 1 && st.Roots[0] == b && b.SingleLateral.LengthSq() > 1e-12)
        {
            var centeringQ = Quat.Identity.Slerp(b.CenteringRotation, st.Straighten);
            restQ = Quat.FromAxisAngle(b.SingleLateral, st.Rest) * centeringQ;
        }
        else if (st.Roots.Contains(b) && b.Lateral.LengthSq() > 1e-12) restQ = Quat.FromAxisAngle(b.Lateral, st.Rest);
        else restQ = Quat.Identity.Slerp(b.StraightenRotation, st.Straighten);

        V3 head;
        if (st.Chain is { Count: >= 2 } sagChain && sagChain[0] == st) ChainSag(sagChain, st, anchor, anchorQ, restQ);

        var restVector = restQ.Rotate(b.Centroid);
        var target = anchor.Apply(restVector);
        head = anchor.Position();
        // Static gravity acts against the baked bind gravity, before dynamics.
        var u = (target - head).Normalized();
        var lateral = V3.Zero;
        if (st.Roots.Count >= 2)
        {
            lateral = anchorQ.Rotate(b.PairedLateral);
            lateral = (lateral - u * lateral.Dot(u)).Normalized();
        }
        var deltaG = (Gravity * (prm.GravityScale ?? 1) - anchorQ.Rotate(restQ.Rotate(b.GravityRest))) * (prm.Gravity ?? double.NaN);
        double bindProjection = b.GravityProjection;
        double projection = Gravity.Dot(u) / 9.81;
        double inward = Clamp(-projection - Math.Max(0, -bindProjection), 0, 1);
        double outward = Clamp(projection - Math.Max(0, bindProjection), 0, 1);
        double axial = deltaG.Dot(u);
        if (axial < 0) deltaG -= u * axial;
        // When crossing zero, blend the bounded static result rather than dividing by a frequency approaching zero.
        double staticBlend = Smooth(Clamp(st.ParamsBlend / 1.5, 0, 1));
        st.StaticFrequency = st.StaticFrequencyFrom + (st.StaticFrequencyTo - st.StaticFrequencyFrom) * staticBlend;
        st.StaticWeight = st.StaticWeightFrom + (st.StaticWeightTo - st.StaticWeightFrom) * staticBlend;
        double omegaSquared = Math.Pow(2 * Math.PI * st.StaticFrequency, 2);
        var equilibrium = deltaG * (omegaSquared >= 1e-12 ? 1 / omegaSquared : 0);
        var originalLever = target - head;
        double restLength = originalLever.Length();
        var staticVector = originalLever + equilibrium;
        // Static angle and length have their own limits, independent of swing.
        double sagLimit = (prm.SagMaxDeg ?? prm.MaxDeg) * Math.PI / 180;
        Quat dynamicQ;
        if (st.Chain is { Count: >= 2 }) dynamicQ = st.Sag!.Q;
        else
        {
            dynamicQ = MotionMath.FromUnitVectors(u, staticVector.Normalized());
            double sagAngle = dynamicQ.AngleTo(Quat.Identity);
            if (sagAngle > sagLimit) dynamicQ = dynamicQ.Slerp(Quat.Identity, 1 - sagLimit / sagAngle);
        }
        dynamicQ = dynamicQ.Slerp(Quat.Identity, 1 - st.StaticWeight);
        double staticLength = Math.Max(1e-12, restLength * (1 - (prm.Flatten ?? 0) * (1 - (prm.FlattenFloor ?? prm.Squash.Min)) * inward
                                                           + (prm.Stretch ?? 0) * (prm.Squash.Max - 1) * outward));
        // Scale only the bounded force displacement along bind body up.
        staticVector = dynamicQ.Rotate(u) * restLength - originalLever;
        var bodyVertical = anchorQ.Rotate(b.GravityRest * (-1 / 9.81)).Normalized();
        staticVector += bodyVertical * (((prm.HeadSag ?? 1) - 1) * staticVector.Dot(bodyVertical));
        staticVector += originalLever;
        // Direct paired outward target in radians, independent of force/frequency.
        double spillAngle = (prm.Spill ?? 0) * (prm.SpillMaxDeg ?? prm.SagMaxDeg ?? prm.MaxDeg) * Math.PI / 180 * inward * own;
        if (lateral.LengthSq() > 1e-12) staticVector = staticVector.ApplyAxisAngle(u.Cross(lateral).Normalized(), spillAngle);
        staticVector *= restLength > 1e-12 ? staticLength / restLength : 1;
        target = head + staticVector;
        bool extremeAnchor = dt > 0 && st.AnchorRotation is { } ar && ar.AngleTo(anchorQ) / dt > 2 * Math.PI;
        if (_far || st.P is null || st.Target is null || (!frozen && dt > 0.25))
        {
            st.P = target;
            st.V = V3.Zero;
        }
        else if (frozen) st.P = st.P.Value + (target - st.Target.Value);
        else if (dt > 0)
        {
            var from = st.Target.Value;
            var vTarget = (target - from) * (1 / dt);
            int steps = (int)Math.Ceiling(dt / (1.0 / 240));
            double h = dt / steps;
            var p = st.P.Value;
            var v = st.V;
            for (int i = 0; i < steps; i++)
            {
                var t = from.Lerp(target, (double)i / steps);
                var previousDeviation = p - t;
                var (rp, rv) = StepParticle(p, v, t, vTarget, prm, h);
                if (extremeAnchor)
                {
                    // Cap each deviation increment and its total displacement during extreme anchor turns; carry the
                    // bounded target velocity on a hit so stored momentum cannot inject another burst.
                    double budget = staticVector.Length() * Math.Sin(Math.Min(Math.PI / 2, motionLimit));
                    var nextDeviation = rp - t - vTarget * h;
                    var inc = (nextDeviation - previousDeviation).ClampLength(0, budget * Math.Min(1, h * 120));
                    nextDeviation = (previousDeviation + inc).ClampLength(0, budget);
                    var capped = t + vTarget * h + nextDeviation;
                    if (capped.DistanceToSquared(rp) > 1e-20) rv = vTarget;
                    rp = capped;
                }
                if (!double.IsFinite(rp.LengthSq()) || !double.IsFinite(rv.LengthSq()))
                {
                    rp = t + vTarget * h;
                    rv = V3.Zero;
                }
                p = rp;
                v = rv;
            }
            st.P = p;
            st.V = v;
        }
        st.AnchorRotation = anchorQ;
        st.Target = target;
        var baseV = target - head;
        // Filter only p − T' in the current rest lever frame. Vertical levers use the projected bind body front.
        u = baseV.Normalized();
        bodyVertical = anchorQ.Rotate(b.GravityRest * (-1 / 9.81));
        bodyVertical -= u * bodyVertical.Dot(u);
        if (bodyVertical.LengthSq() < 1e-10)
        {
            bodyVertical = anchorQ.Rotate(b.BodyFront);
            bodyVertical -= u * bodyVertical.Dot(u);
        }
        bodyVertical = bodyVertical.Normalized();
        var dynamicDelta = st.P!.Value - target;
        var gains = prm.AxisGain ?? (1, 1, 1);
        double longitudinal = dynamicDelta.Dot(u), vertical = dynamicDelta.Dot(bodyVertical);
        dynamicDelta = dynamicDelta * gains.X + bodyVertical * ((gains.Y - gains.X) * vertical) + u * ((gains.Z - gains.X) * longitudinal);
        var rendered = baseV + dynamicDelta;
        // Compression cannot flip the lever and manufacture axial swing.
        rendered += u * Math.Max(0, 1e-12 - baseV.Length() - gains.Z * longitudinal);
        // Saturate the swing angle around the static target, not around bind T.
        dynamicQ = MotionMath.FromUnitVectors(baseV.Normalized(), rendered.Normalized());
        double angle = dynamicQ.AngleTo(Quat.Identity);
        double limited = SoftMotionAngle(angle, motionLimit);
        if (angle > 0) dynamicQ = dynamicQ.Slerp(Quat.Identity, 1 - limited / angle);
        // Only longitudinal dynamics change length; transverse displacement supplies direction.
        double renderedLength = Math.Max(1e-12, baseV.Length() + gains.Z * longitudinal);
        rendered = dynamicQ.Rotate(baseV) * (renderedLength / baseV.Length());
        double gain = _far ? 0 : (prm.Gain ?? double.NaN) * own;
        rendered = (rendered - baseV) * gain + baseV;
        rendered = rendered.Normalized() * Math.Max(1e-12, baseV.Length() + gain * gains.Z * longitudinal);
        // Split bounded transverse static and dynamic offsets; axial length is unchanged.
        double translate = (prm.Translate ?? 0) * own;
        var leverDir = originalLever.Normalized();
        var headShift = baseV - originalLever;
        headShift -= leverDir * headShift.Dot(leverDir);
        headShift = headShift.ClampLength(0, restLength * Math.Max(0, Math.Sin(sagLimit)));
        var shiftPart = rendered - baseV;
        shiftPart -= leverDir * shiftPart.Dot(leverDir);
        shiftPart = shiftPart.ClampLength(0, baseV.Length() * Math.Max(0, Math.Sin(motionLimit)));
        headShift = (headShift + shiftPart) * translate;
        double totalLength = rendered.Length();
        rendered = (rendered - headShift).Normalized() * totalLength;
        var inverseAnchor = anchor.Inverted();
        var localRendered = inverseAnchor.Apply(rendered + head);
        dynamicQ = MotionMath.FromUnitVectors(restVector.Normalized(), localRendered.Normalized());
        // head_sag acts after force/length limits. Preserve that static target even when it is shorter than squash_min.
        double staticRatio = inverseAnchor.Apply(target).Length() / restVector.Length();
        double free = Clamp(localRendered.Length() / restVector.Length(), Math.Min(prm.Squash.Min, staticRatio), prm.Squash.Max);
        // RIGID SHAFT: an inner link's length ratio moves toward 1 (no squash/stretch of its own at r = 1).
        double s = own < 1 ? 1 + (free - 1) * own : free;
        double spread = prm.Spread ?? 0.5;
        double perpendicular = s < 1 ? Math.Min(SpreadCap, 1 + spread * (1 / Math.Sqrt(s) - 1)) : 1 / Math.Sqrt(s);
        var ax = b.ScaleAxis;
        double pairedWidth = Math.Min(SpreadCap, 1 + spread * (1 / s - 1));
        // Paired flattening presses along the BODY FRONT and widens along the body lateral axis; both in the frame the
        // scale acts in (bind bone frame rotated by dynamic·rest); (front, L, front×L) is orthonormal: no shear.
        var frameQ = (dynamicQ * restQ).Inverse();
        var frontLocal = frameQ.Rotate(b.BodyFront).Normalized();
        var localLateral = frameQ.Rotate(lateral.TransformDirection(inverseAnchor));
        localLateral -= frontLocal * localLateral.Dot(frontLocal);
        localLateral = localLateral.LengthSq() > 1e-12 ? localLateral.Normalized() : V3.Zero;
        bool pairedFlatten = s < 1 && st.Roots.Count >= 2 && localLateral.LengthSq() > 1e-12;
        var e = new double[3, 3];
        for (int row = 0; row < 3; row++)
            for (int col = 0; col < 3; col++)
                e[row, col] = pairedFlatten
                    ? (row == col ? 1 : 0) + (s - 1) * frontLocal.Component(row) * frontLocal.Component(col)
                      + (pairedWidth - 1) * localLateral.Component(row) * localLateral.Component(col)
                    : (row == col ? perpendicular : 0) + (s - perpendicular) * ax.Component(row) * ax.Component(col);
        // State extent after static/dynamic scaling, in the same immutable lever frame.
        double stateLength = prm.Length ?? 1, stateGirth = prm.Girth ?? 1;
        for (int row = 0; row < 3; row++)
            for (int col = 0; col < 3; col++)
                e[row, col] = stateGirth * e[row, col] + (stateLength - stateGirth) * s * ax.Component(row) * ax.Component(col);
        var scale = MotionMath.Linear(e);
        var shiftLocal = inverseAnchor.Apply(head + headShift);
        var translation = MotionMath.TranslationOf(shiftLocal);
        if (st.ShaftBindTips is not null) ShaftFactors(st);
        if (_pairing && b.TodayBlend is null)
        {
            // CHANNELS: the radial guidance of the link, then its tip contact against its own and the partners' capsules
            // (minus what the channel it is in suppresses).
            double limit = Math.Max(prm.MaxDeg, prm.SagMaxDeg ?? 0) * swingShare * Math.PI / 180;
            Dictionary<string, double>? suppress = null;
            if (st.ChainRoot.Channels is not null) dynamicQ = GuideLink(st, st.ChainRoot, dynamicQ, restQ, anchor, shiftLocal, scale, limit, out suppress);
            dynamicQ = KeepTipOutsidePair(st, dynamicQ, restQ, anchor, shiftLocal, scale, limit, dt, _colliding, suppress);
        }
        // The tip contact of a link without today's skin (a hair chain whose group sends no anchor_blend rows).
        else if (_colliding && st.Contacts.Count > 0 && b.TodayBlend is null)
            dynamicQ = KeepTipOutside(st, ContactTip(st), dynamicQ, restQ, anchor, shiftLocal, scale,
                                      Math.Max(prm.MaxDeg, prm.SagMaxDeg ?? 0) * swingShare * Math.PI / 180);
        var dq = dynamicQ * restQ;
        var rotation = MotionMath.RotationOf(dq);
        var parentWorld = _rig.WorldOf(_rig.Parent(b.Node));
        var local = (blended ? parentWorld.Inverted().Times(anchor) : b.Local).Times(translation).Times(rotation).Times(scale);
        b.Rotation = anchorQ * dq;
        _driven[b.Node] = st;
        b.PureWorld = anchor.Times(translation).Times(rotation);
        var world = b.PureWorld.Times(scale);
        _rig.World[b.Node] = world;
        // Keep the local matrix consistent with that world matrix: matrix = local · anchorFull⁻¹ · world.
        if (drivenAncestor) local = b.Local.Times(anchorFull.Inverted()).Times(world);
        _rig.Local[b.Node] = _ownedLocal[b.Node] = local;
        // RIGID SHAFT: the chain's last tip in its root's bone frame as rendered now, the point the root's contact
        // reads in the next update.
        if (st.Chain is { Count: >= 2 } shaftChain && shaftChain[0] is var shaftRoot && shaftRoot != st
            && shaftRoot.ShaftBind is not null && st == shaftChain[^1])
            shaftRoot.ShaftTip = _rig.World[shaftRoot.Bind.Node].Inverted().Apply(world.Apply(st.TipLocal));
        // The chain's last link is done: its depth scale and the zone for the next engagement step (CHANNELS).
        if (_pairing && st.ChainRoot.Channels is not null && st == st.ChainRoot.ChainLinks[^1]) FinishChain(st.ChainRoot);
    }

    // ---- CHANNELS (secondaryMotion.ts "declared channels"; the rule itself in Channels.cs) -------------------------

    /// <summary><c>linkRadius</c>: r_c of a link — its own extension capsule radius in world metres (the scale of the
    /// body joint its chain hangs from) × the state girth; 0 without such a capsule. <paramref name="surface"/>: its
    /// SURFACE radius instead (Ruling A159).</summary>
    private double LinkRadius(Particle st, Particle chain, bool surface = false)
    {
        if (!(st.LinkR > 0)) return 0;
        if (!chain.HangKnown)
        {
            int parent = _rig.Parent(chain.Bind.Node);
            chain.HangJoint = parent >= 0 && _bodyJoints.TryGetValue(BoneNames.Norm(_rig.Names[parent]), out var joint) ? joint : null;
            chain.HangKnown = true;
        }
        double world = chain.HangJoint is { } hang ? Collision.LinearScale(_rig.World[hang.Node].Times(hang.BoneInverse)) : 1;
        return (surface ? st.LinkSurfaceR : st.LinkR) * world * Math.Max(0, st.Params.Girth ?? 1);
    }

    /// <summary><c>chainRadius</c>: the largest r_c of a chain's links — what a channel it engages grows to fit (A161).</summary>
    private double ChainRadius(Particle chain)
    {
        double r = 0;
        foreach (var link in chain.ChainLinks) r = Math.Max(r, LinkRadius(link, chain));
        return r;
    }

    /// <summary>
    /// <c>stepChannels</c> — ENGAGEMENT, once per update before the solve: per chain root with an op and per partner
    /// channel whose gate passes, its state (made on first sight); then every state of the chain steps
    /// (<see cref="Figures.Channels.StepEngagement"/>) on the zone its tips had at the end of the last update. A state
    /// is dropped once it is released, at w = 0 and without a passing gate.
    /// </summary>
    private void StepChannels(IReadOnlyList<PartnerSnapshot>? partners, string? interaction, double dt)
    {
        int live = 0;
        foreach (var chain in _particles)
        {
            if (chain.ChainRoot != chain) continue;
            var op = chain.ParamsTo.Op;
            if (!string.IsNullOrEmpty(op) && !chain.ParamsTo.Hair && partners is not null)
                for (int p = 0; p < partners.Count; p++)
                {
                    var snap = partners[p];
                    for (int c = 0; c < snap.Channels.Count; c++)
                    {
                        var ch = snap.Channels[c];
                        if (!Figures.Channels.Gate(op, chain.Params.Length ?? 1, ch, interaction, snap.Interaction)) continue;
                        var list = chain.Channels ??= new List<ChannelState>();
                        ChannelState? state = null;
                        for (int i = 0; i < list.Count && state is null; i++)
                            if (list[i].Partner == snap.Name && list[i].ChannelId == ch.Id) state = list[i];
                        if (state is null) list.Add(state = new ChannelState { Partner = snap.Name, ChannelId = ch.Id, Ch = ch });
                        // Ruling A161: the channel grows with the part — R ≥ its largest link radius + the margin.
                        state.Ch = Figures.Channels.ForPart(ch, ChainRadius(chain));
                        state.Gate = _partnerUpdate;
                        if (!ReferenceEquals(state.SuppressFrom, ch.Suppress))
                        {
                            state.SuppressKeys = new string[ch.Suppress.Count];
                            for (int k = 0; k < ch.Suppress.Count; k++) state.SuppressKeys[k] = snap.Name + ":" + ch.Suppress[k];
                            state.SuppressFrom = ch.Suppress;
                        }
                    }
                }
            var states = chain.Channels;
            if (states is null) continue;
            for (int i = states.Count - 1; i >= 0; i--)
            {
                var state = states[i];
                bool gate = state.Gate == _partnerUpdate;
                var next = Figures.Channels.StepEngagement(new Engagement(state.Engaged, state.W), gate, state.InZone, state.InGrown,
                                                           state.LeverDeg, state.Ch, dt);
                state.Engaged = next.Engaged;
                state.W = next.W;
                if (!gate && !next.Engaged && !(next.W > 0)) states.RemoveAt(i);
            }
            if (states.Count == 0) chain.Channels = null;
            else live += states.Count;
        }
        _channelLive = live;
    }

    /// <summary>
    /// <c>guideLink</c> — RADIAL GUIDANCE of one link, after its dynamics: per engagement of its chain with w &gt; 0,
    /// the turn of <see cref="Figures.Channels.RadialGuidanceAngle"/> × w, capped by <paramref name="limit"/>, about
    /// the link's joint (in the anchor frame, onto the dynamic rotation); then, where the guided tip lies inside C,
    /// that partner's suppress keys with the factor 1 − w (<paramref name="suppress"/>; null: none).
    /// </summary>
    private Quat GuideLink(Particle st, Particle chain, Quat dynamic, Quat rest, Affine anchor, V3 shift, Affine scale, double limit,
                           out Dictionary<string, double>? suppress)
    {
        _suppressNow.Clear();
        double rC = -1;
        var tipLocal = ContactTip(st);
        foreach (var state in chain.Channels!)
        {
            if (!(state.W > 0)) continue;
            if (rC < 0) rC = LinkRadius(st, chain);
            // linkTipWorld: the tip through T(shift) · R(dynamic · rest) · scale, then the anchor.
            var tipWorld = anchor.Apply((dynamic * rest).Rotate(scale.ApplyLinear(tipLocal)) + shift);
            if (limit > 0 && Figures.Channels.RadialGuidanceAngle(anchor.Apply(shift), tipWorld, state.Ch, rC) is { } guide)
            {
                double turn = Math.Min(guide.Angle * state.W, limit);
                if (turn > 0)
                {
                    // A world turn about the joint is, in the anchor frame (rotation × uniform scale), the same turn
                    // about the axis carried back.
                    dynamic = Quat.FromAxisAngle(guide.Axis.TransformDirection(anchor.Inverted()), turn) * dynamic;
                    tipWorld = anchor.Apply((dynamic * rest).Rotate(scale.ApplyLinear(tipLocal)) + shift);
                }
            }
            var (s, rho) = Figures.Channels.Coords(tipWorld, state.Ch);
            if (Figures.Channels.InZone(s, rho, state.Ch) != ChannelZone.Cylinder) continue;
            foreach (var key in state.SuppressKeys)
                _suppressNow[key] = Math.Min(_suppressNow.TryGetValue(key, out double keep) ? keep : 1, 1 - state.W);
        }
        suppress = _suppressNow.Count > 0 ? _suppressNow : null;
        return dynamic;
    }

    // ---- PARTNER CAPSULES (secondaryMotion.ts "partner contact"; the rules in PartnerContact.cs) --------------------

    /// <summary>
    /// <c>gatherPair</c>: one link's capsules for the pair search — its own (radius × bind factor) when
    /// <paramref name="own"/>, and its chain's partner capsules: the broad phase runs once per chain and update against
    /// the chain root's joint (<see cref="PartnerContact.ChainPartners"/>, lever + exit radius, at most
    /// <see cref="Collision.CollideMax"/>); a capsule the link's channel suppresses keeps radius × its factor (0 =
    /// skipped), one that pushed this link last update tests with r + <see cref="PartnerContact.HystM"/>.
    /// </summary>
    private void GatherPair(Particle st, bool own, V3 joint, Dictionary<string, double>? suppress)
    {
        _pairOwn.Clear(); _pairPartner.Clear(); _pairKeys.Clear();
        if (own) foreach (var (bound, factor) in st.Contacts) _pairOwn.Add(new CollideCapsule(bound.Now.A, bound.Now.B, bound.Now.R * factor));
        var root = st.ChainRoot;
        if (root.PartnerFrame != _partnerUpdate)
        {
            // Against the root joint: this link's when it is the root, else the root's bone as already written this
            // update (roots are solved before their links).
            if (root != st) joint = _rig.World[root.Bind.Node].Position();
            root.PartnerFrame = _partnerUpdate;
            root.PartnerNearKeys.Clear();
            root.PartnerNearNows.Clear();
            var pool = st.ParamsTo.Hair ? _poolHair : _poolExtension;
            if (pool.N > 0)
            {
                int n = PartnerContact.ChainPartners(pool, joint, ChainLever(root, true) + PartnerContact.HystM, Collision.CollideMax, _nearIndex, _nearDist);
                for (int k = 0; k < n; k++) { root.PartnerNearKeys.Add(pool.Keys[_nearIndex[k]]); root.PartnerNearNows.Add(pool.Nows[_nearIndex[k]]); }
            }
        }
        for (int k = 0; k < root.PartnerNearKeys.Count; k++)
        {
            string key = root.PartnerNearKeys[k];
            var now = root.PartnerNearNows[k];
            double keep = suppress is not null && suppress.TryGetValue(key, out double f) ? f : 1;
            if (!(keep > 0)) continue;
            _pairPartner.Add(new CollideCapsule(now.A, now.B, (keep == 1 ? now.R : now.R * keep) + (st.PartnerPushed.Contains(key) ? PartnerContact.HystM : 0)));
            _pairKeys.Add(key);
        }
    }

    /// <summary>The tip of the pair search after a turn about its axis: an extension link turns its lever in the
    /// anchor frame, a hair bone about its head in the world. One struct serves the whole search of a link.</summary>
    private struct PairSearch : IPairDepth
    {
        public SecondaryMotion Owner;
        public bool Hair;
        public V3 Lever, Shift, Head, Axis;
        public Affine Anchor;

        public V3 TipAt(double angle)
        {
            var turned = angle == 0 ? Lever : Lever.ApplyAxisAngle(Axis, angle);
            return Hair ? turned + Head : Anchor.Apply(turned + Shift);
        }

        public (double Own, double Partner) At(double angle) => Owner.PairDepth(TipAt(angle), Hair);
    }

    /// <summary><c>pairDepth</c>: [own, partner] — how far each push moves the tip (the own one with the SQUEEZE rule
    /// for hair).</summary>
    private (double Own, double Partner) PairDepth(V3 p, bool squeeze)
    {
        var o = _pairOwn.Count > 0 ? Collision.PushOutOfCapsules(p, _pairOwn, 1, null, squeeze) : p;
        var q = _pairPartner.Count > 0 ? Collision.PushOutOfCapsules(p, _pairPartner) : p;
        return (Math.Sqrt((o - p).LengthSq()), Math.Sqrt((q - p).LengthSq()));
    }

    /// <summary><c>pairWayOut</c>: the partner push first, then the own one on top (the own body has the last word).</summary>
    private V3 PairWayOut(V3 p, bool squeeze)
    {
        var q = _pairPartner.Count > 0 ? Collision.PushOutOfCapsules(p, _pairPartner) : p;
        return _pairOwn.Count > 0 ? Collision.PushOutOfCapsules(q, _pairOwn, 1, null, squeeze) : q;
    }

    /// <summary><c>pairPushing</c>: the partner keys whose capsule holds the tip at its test radius, into
    /// <see cref="_pairPushed"/>.</summary>
    private void PairPushing(V3 p)
    {
        _pairPushed.Clear();
        for (int i = 0; i < _pairPartner.Count; i++)
        {
            var c = _pairPartner[i];
            if (c.R - PartnerContact.SegmentDistance(p, c.A, c.B) >= Collision.CollideSlack) _pairPushed.Add(_pairKeys[i]);
        }
    }

    /// <summary>
    /// <c>pairTurn</c>: the pair search of one link, shared by both contact kinds. Returns the turn to apply (radians;
    /// 0 = none) about <c>search.Axis</c> and updates the link's hysteresis state: engaging is immediate, a held turn
    /// releases at <see cref="PartnerContact.ReleaseDegS"/> — unless it would put the tip deeper into an own capsule
    /// than the plain turn does (the own body wins). Without a usable turn axis (the way out at angle 0 runs along
    /// the lever) there is no turn.
    /// </summary>
    private double PairTurn(Particle st, double limit, double dt, ref PairSearch search, Affine world)
    {
        var tip0 = search.TipAt(0);
        var depth0 = PairDepth(tip0, search.Hair);
        PairPushing(tip0);
        double want = 0;
        bool axis = false;
        if (depth0.Own >= Collision.CollideSlack || depth0.Partner >= Collision.CollideSlack)
        {
            var way = PairWayOut(tip0, search.Hair);
            // The way out in the frame the lever lives in: the pushed point minus the tip.
            var toward = search.Hair ? way - tip0 : search.Anchor.Inverted().Apply(way) - (search.Lever + search.Shift);
            var a = search.Lever.Cross(toward);
            if (!(a.LengthSq() < 1e-20 || search.Lever.LengthSq() < 1e-12))
            {
                search.Axis = a.Normalized();
                axis = true;
                if (PartnerContact.ContactAnglePair(ref search, depth0, limit) is { } angle) want = angle;
            }
        }
        double applied = want;
        double held = Math.Min(limit, PartnerContact.ReleasedAngle(st.PartnerDeg, want * 180 / Math.PI, dt) * Math.PI / 180);
        if (held > want && (axis || st.PartnerAxis is not null))
        {
            if (!axis) search.Axis = search.Hair ? st.PartnerAxis!.Value.TransformDirection(world) : st.PartnerAxis!.Value;
            // The own body wins: a held turn may not put the tip deeper into an own capsule than the plain turn does.
            double ownWant = _pairOwn.Count > 0 ? search.At(want).Own : 0;
            double ownHeld = _pairOwn.Count > 0 ? search.At(held).Own : 0;
            if (ownHeld <= Math.Max(ownWant, Collision.CollideSlack)) { applied = held; axis = true; }
        }
        if (applied > 0 && axis) st.PartnerAxis = search.Hair ? search.Axis.TransformDirection(world.Inverted()) : search.Axis;
        st.PartnerDeg = _pairPushed.Count > 0 || applied > want ? applied * 180 / Math.PI : 0;
        st.PartnerPushed.Clear();
        st.PartnerPushed.AddRange(_pairPushed);
        return axis ? applied : 0;
    }

    /// <summary><c>keepTipOutsidePair</c>: <see cref="KeepTipOutside"/> with the partners — the same frame and turn,
    /// the pair search. Without a partner capsule near and without a held turn it IS the own contact.</summary>
    private Quat KeepTipOutsidePair(Particle st, Quat dynamic, Quat rest, Affine anchor, V3 shift, Affine scale, double limit, double dt,
                                    bool own, Dictionary<string, double>? suppress)
    {
        if (!(limit > 0)) { st.PartnerDeg = 0; st.PartnerPushed.Clear(); return dynamic; }
        GatherPair(st, own, anchor.Position(), suppress);
        if (_pairPartner.Count == 0 && st.PartnerDeg == 0)
        {
            st.PartnerPushed.Clear();
            return own && st.Contacts.Count > 0 ? KeepTipOutside(st, ContactTip(st), dynamic, rest, anchor, shift, scale, limit) : dynamic;
        }
        var contactLocal = MotionMath.TranslationOf(shift).Times(MotionMath.RotationOf(dynamic * rest)).Times(scale);
        var search = new PairSearch { Owner = this, Hair = false, Lever = contactLocal.Apply(ContactTip(st)) - shift, Shift = shift, Anchor = anchor };
        double angle = PairTurn(st, limit, dt, ref search, anchor);
        return angle > 0 ? Quat.FromAxisAngle(search.Axis, angle) * dynamic : dynamic;
    }

    /// <summary><c>keepHairTipOutsidePair</c>: <see cref="KeepHairTipOutside"/> with the partners — the turn about the
    /// bone's head in world space; the held axis is kept in the bone's pre-contact world frame.</summary>
    private Affine KeepHairTipOutsidePair(Particle st, Affine world, double limit, double dt, bool own)
    {
        if (!(limit > 0)) { st.PartnerDeg = 0; st.PartnerPushed.Clear(); return world; }
        var head = world.Position();
        GatherPair(st, own, head, null);
        if (_pairPartner.Count == 0 && st.PartnerDeg == 0)
        {
            st.PartnerPushed.Clear();
            return own && st.Contacts.Count > 0 ? KeepHairTipOutside(st, world, limit) : world;
        }
        var search = new PairSearch { Owner = this, Hair = true, Lever = world.Apply(st.TipLocal) - head, Head = head };
        double angle = PairTurn(st, limit, dt, ref search, world);
        if (!(angle > 0)) return world;
        return Affine.Translation(head.X, head.Y, head.Z).Times(Collision.RotationAxis(search.Axis, angle))
                     .Times(Affine.Translation(-head.X, -head.Y, -head.Z)).Times(world);
    }

    private static double LeverDeg(V3 lever, V3 u)
    {
        double len = Math.Sqrt(lever.X * lever.X + lever.Y * lever.Y + lever.Z * lever.Z);
        return len > 1e-12 ? Math.Acos(Math.Max(-1, Math.Min(1, lever.Dot(u) / len))) * 180 / Math.PI : double.PositiveInfinity;
    }

    /// <summary>
    /// <c>zoneOf</c> — THE ZONE of every engagement of the chain for the next update's step: any link tip in Φ ∪ C
    /// (with the smallest lever angle to u among those) and any in the grown zone, read from the chain's bones as
    /// they are NOW; for a mouth also THE APPROACH of the front link. Called after the solve and again after a bend,
    /// so the engagement always sees the part as rendered.
    /// </summary>
    private void ZoneOf(Particle chain)
    {
        var links = chain.ChainLinks;
        foreach (var state in chain.Channels!)
        {
            var ch = state.Ch;
            bool tipIn = false, tipGrown = false;
            double lever = double.PositiveInfinity;
            foreach (var link in links)
            {
                var world = _rig.World[link.Bind.Node];
                var head = world.Position();
                var tip = world.Apply(link.TipLocal);
                var (s, rho) = Figures.Channels.Coords(tip, ch);
                if (Figures.Channels.InZone(s, rho, ch, Figures.Channels.Grow) != ChannelZone.None) tipGrown = true;
                if (Figures.Channels.InZone(s, rho, ch) == ChannelZone.None) continue;
                tipIn = true;
                double deg = LeverDeg(tip - head, ch.U);
                if (!double.IsPositiveInfinity(deg)) lever = Math.Min(lever, deg);
            }
            state.InZone = tipIn;
            state.InGrown = tipGrown;
            state.LeverDeg = lever;
            state.Approach = 0;
            if (ch.Id == ContactTarget.MouthChannelId && links.Count > 0)
            {
                var front = links[^1];
                var world = _rig.World[front.Bind.Node];
                var tip = world.Apply(front.TipLocal);
                var (s, rho) = Figures.Channels.Coords(tip, ch);
                state.Approach = ContactTarget.MouthApproach(s, rho, LeverDeg(tip - world.Position(), ch.U), ch.R, ch.Funnel, ch.ConeDeg);
            }
        }
    }

    private bool Below(int node, int top)
    {
        for (int n = node; n >= 0; n = _rig.Parent(n)) if (n == top) return true;
        return false;
    }

    /// <summary>
    /// <c>finishChain</c> — after a chain's last link: per engagement with w &gt; 0 the DEPTH SCALE (s_tip the last
    /// link's tip, s_e the joint <see cref="Figures.Channels.DepthJoint(IReadOnlyList{double}, int)"/> picks, k blended
    /// 1 → k by w) shortens the levers of that link and the links below it along their tips, about its joint; the
    /// bones are re-published (world, pure world and local). Then <see cref="ZoneOf"/>.
    /// </summary>
    private void FinishChain(Particle chain)
    {
        var links = chain.ChainLinks;
        var last = links[^1];
        foreach (var state in chain.Channels!)
        {
            state.K = 1;
            if (!(state.W > 0)) continue;
            var ch = state.Ch;
            double SOf(V3 p) => (p.X - ch.O.X) * ch.U.X + (p.Y - ch.O.Y) * ch.U.Y + (p.Z - ch.O.Z) * ch.U.Z;
            _depthS.Clear();
            for (int j = 0; j < links.Count; j++) _depthS.Add(SOf(_rig.World[links[j].Bind.Node].Position()));
            int first = Figures.Channels.DepthJoint(_depthS, links.Count);
            if (first < 0) continue;
            int top = links[first].Bind.Node;
            var chainFirst = _rig.World[top].Position();
            double sTip = SOf(_rig.World[last.Bind.Node].Apply(last.TipLocal));
            double k = Figures.Channels.DepthScale(sTip, SOf(chainFirst), ch, LinkRadius(last, chain));
            double kEff = 1 + state.W * (k - 1);
            if (!(kEff < 1)) continue;
            state.K = kEff;
            for (int j = first; j < links.Count; j++)
            {
                var link = links[j];
                int node = link.Bind.Node;
                if (j > first && !Below(node, top)) continue;
                var world = _rig.World[node];
                var head = (world.Position() - chainFirst) * kEff + chainFirst;
                // k along the tip direction in the bone frame: I + (k − 1) a aᵀ.
                var a = link.TipLocal.Normalized();
                double g = kEff - 1;
                var depth = new Affine(1 + g * a.X * a.X, g * a.Y * a.X, g * a.Z * a.X, g * a.X * a.Y, 1 + g * a.Y * a.Y, g * a.Z * a.Y,
                                       g * a.X * a.Z, g * a.Y * a.Z, 1 + g * a.Z * a.Z, 0, 0, 0);
                world = world.Times(depth).WithPosition(head);
                _rig.World[node] = world;
                link.Bind.PureWorld = link.Bind.PureWorld.WithPosition(head);
                _rig.Local[node] = _ownedLocal[node] = _rig.WorldOf(_rig.Parent(node)).Inverted().Times(world);
            }
        }
        ZoneOf(chain);
    }

    /// <summary>
    /// <c>opChains()</c>: the chains with an op (hair excluded) as rendered now, in solver order — what a pair contact
    /// finds, samples and bends. The rows are views kept across frames (nothing is allocated per call).
    /// </summary>
    public IReadOnlyList<OpChain> OpChains() => _opChains;

    /// <summary>
    /// <c>channelOccupants()</c> (Ruling A102): per engagement with w &gt; 0 — or, for a mouth, with an approach &gt; 0
    /// while its gate passes — the partner, the channel and the chain's segments with their SURFACE radius. What the
    /// receiving figure's surface opening and mouth read (the next stage). The rows are reused by the next call.
    /// </summary>
    public IReadOnlyList<ChannelOccupant> ChannelOccupants()
    {
        _occupants.Clear();
        if (!(_channelLive > 0)) return _occupants;
        foreach (var chain in _particles)
        {
            if (chain.ChainRoot != chain || chain.Channels is null) continue;
            foreach (var state in chain.Channels)
            {
                // the approach counts only while the gate passes this update (a released state keeps only its w)
                double approach = state.Gate == _partnerUpdate ? state.Approach : 0;
                if (!(state.W > 0) && !(approach > 0)) continue;
                if (_occupantPool.Count <= _occupants.Count) _occupantPool.Add(new ChannelOccupant());
                var row = _occupantPool[_occupants.Count];
                row.Segments.Clear();
                row.CoreR.Clear();
                foreach (var link in chain.ChainLinks)
                {
                    double r = LinkRadius(link, chain, true);
                    if (!(r > 0)) continue;
                    var world = _rig.World[link.Bind.Node];
                    row.Segments.Add((world.Position(), world.Apply(link.TipLocal), r));
                    row.CoreR.Add(LinkRadius(link, chain));
                }
                if (row.Segments.Count == 0) continue;
                row.Partner = state.Partner; row.Channel = state.Ch.Id; row.Op = chain.ParamsTo.Op ?? ""; row.W = state.W; row.ChannelR = state.Ch.R; row.K = state.K;
                row.Approach = approach;
                _occupants.Add(row);
            }
        }
        return _occupants;
    }

    /// <summary>
    /// <c>bendChain(index, turns)</c> (Ruling A145): bend chain <paramref name="index"/> of <see cref="OpChains"/> as
    /// rendered — per joint (a link index) its WORLD turn about that joint, root-most first: newWorld = T(p) R T(−p) ·
    /// world, local = parentWorld⁻¹ · newWorld, the bones below follow. Then <see cref="ZoneOf"/>: the next update
    /// engages on the bent chain. The host writes the changed local matrices to its bones afterwards.
    /// </summary>
    public void BendChain(int index, ReadOnlySpan<BendTurn> turns)
    {
        if (index < 0 || index >= _opChains.Count) return;
        var chain = _opRoots[index];
        // The turns in ascending joint order, equal joints in the order given (the TypeScript's stable sort); a
        // joint the chain does not have is skipped.
        for (int joint = 0; joint < chain.ChainLinks.Count; joint++)
            for (int i = 0; i < turns.Length; i++)
            {
                if (turns[i].Joint != joint) continue;
                var q = turns[i].Q;
                if (!(Math.Abs(q.W) < 1 - 1e-12)) continue;
                int node = chain.ChainLinks[joint].Bind.Node;
                var p = _rig.World[node].Position();
                var turn = MotionMath.RotationOf(q).WithPosition(p - q.Rotate(p));
                _rig.Local[node] = _ownedLocal[node] = _rig.WorldOf(_rig.Parent(node)).Inverted().Times(turn.Times(_rig.World[node]));
                _rig.UpdateWorld();
            }
        if (chain.Channels is not null) ZoneOf(chain);
    }

    /// <summary><c>chainLever</c>: the sum of a chain's joint-to-tip levers, world metres at the current state length
    /// (the scale of the body bone the chain hangs from).</summary>
    private double ChainLever(Particle root, bool stretch = false)
    {
        var m = _rig.WorldOf(_rig.Parent(root.Bind.Node));
        double scale = Math.Sqrt(Math.Max(m.Xx * m.Xx + m.Xy * m.Xy + m.Xz * m.Xz,
                                 Math.Max(m.Yx * m.Yx + m.Yy * m.Yy + m.Yz * m.Yz, m.Zx * m.Zx + m.Zy * m.Zy + m.Zz * m.Zz)));
        double sum = 0;
        foreach (var st in root.ChainLinks)
            sum += st.TipLocal.Length() * Math.Max(0, st.Params.Length ?? 1) * (stretch ? Math.Max(1, st.Params.Squash.Max) : 1);
        return sum * scale;
    }

    /// <summary><c>reach()</c>: the longest chain lever of the figure (world metres) — what the frame plan's prefilter
    /// and the reach sphere grow by.</summary>
    public double Reach()
    {
        double longest = 0;
        foreach (var st in _particles) if (st.ChainRoot == st) longest = Math.Max(longest, ChainLever(st));
        return longest;
    }

    /// <summary>True when a chain with an op exists — the figure may read a partner's channels.</summary>
    public bool HasOpChains => _opChains.Count > 0;
    /// <summary>The chain engagements alive after the last update (<c>channelLive</c>).</summary>
    public int ChannelLive => _channelLive;
    /// <summary>The local matrix the solver holds for an owned node (after <see cref="Update"/> and any
    /// <see cref="BendChain"/>).</summary>
    public Affine OwnedLocal(int node) => _ownedLocal[node];

    // ---- RIGID SHAFT (class summary) -------------------------------------------------------------------------------

    /// <summary>The chain's rigid fraction r (its root's blended rigid, 0 … 1); 0 for a link outside a chain of ≥ 2 links.</summary>
    private static double RigidOf(Particle st)
        => st.Chain is { Count: >= 2 } chain ? Clamp(chain[0].Params.Rigid ?? 0, 0, 1) : 0;

    /// <summary>The link's share of the chain's swing budget: the root takes r of every inner link's share, which keeps (1 − r).</summary>
    private static double ShareOf(Particle st)
    {
        double r = RigidOf(st);
        if (!(r > 0)) return st.MotionShare;
        return st.Chain![0] == st ? st.MotionShare + r * (1 - st.MotionShare) : st.MotionShare * (1 - r);
    }

    /// <summary>The point a link's contact turn keeps outside: its own tip, for a chain root lerp(own tip, shaft tip, r)
    /// (the rendered shaft tip of the last update, else the bind one).</summary>
    private static V3 ContactTip(Particle st)
    {
        double r = st.ShaftBind is not null ? RigidOf(st) : 0;
        if (!(r > 0)) return st.TipLocal;
        return ((st.ShaftTip ?? st.ShaftBind!.Value) - st.TipLocal) * r + st.TipLocal;
    }

    /// <summary>The bind-rule factors of a chain root's own capsules for the point <see cref="ContactTip"/> uses
    /// (recomputed while r moves).</summary>
    private static void ShaftFactors(Particle st)
    {
        if (st.ShaftBindTips is not { } tips) return;
        double r = RigidOf(st);
        if (r == st.FactorRigid) return;
        st.FactorRigid = r;
        if (r > 0)
        {
            var (o, s) = tips;
            var point = new V3(o.X + (s.X - o.X) * r, o.Y + (s.Y - o.Y) * r, o.Z + (s.Z - o.Z) * r);
            var factors = Collision.TipBindFactors(point, st.Contacts.Select(c => c.Bound.Bind).ToList());
            for (int i = 0; i < st.Contacts.Count; i++) st.Contacts[i] = (st.Contacts[i].Bound, factors[i]);
        }
        else for (int i = 0; i < st.Contacts.Count; i++) st.Contacts[i] = (st.Contacts[i].Bound, st.OwnFactors[i]);
    }

    /// <summary>The multi-link sag: torques on the unsagged chain, the bounded total angle split by torque·span.</summary>
    private void ChainSag(List<Particle> chain, Particle st, Affine anchor, Quat anchorQ, Quat restQ)
    {
        double mass = 0;
        var centre = V3.Zero;
        var force = V3.Zero;
        foreach (var link in chain)
        {
            var data = link.Sag!;
            var bind = link.Bind;
            var parent = chain.FirstOrDefault(p => p.Bind.Node == _rig.Parent(bind.Node));
            if (parent is not null)
            {
                data.Frame = parent.Sag!.Frame.Times(bind.Local);
                data.Rotation = parent.Sag!.Rotation * bind.LocalRotation;
            }
            else
            {
                data.Frame = anchor;
                data.Rotation = anchorQ;
            }
            data.Q = link == st ? restQ : Quat.Identity.Slerp(bind.StraightenRotation, link.Straighten);
            data.Head = data.Frame.Position();
            data.Centre = data.Frame.Apply(data.Q.Rotate(bind.Centroid));
            var u = (data.Centre - data.Head).Normalized();
            data.Force = (Gravity * (link.Params.GravityScale ?? 1) - data.Rotation.Rotate(data.Q.Rotate(bind.GravityRest)))
                         * (link.Params.Gravity ?? double.NaN);
            double ax = data.Force.Dot(u);
            if (ax < 0) data.Force -= u * ax;
            centre += data.Centre * bind.Mass;
            force += data.Force * bind.Mass;
            mass += bind.Mass;
            data.Frame = data.Frame.Times(MotionMath.RotationOf(data.Q));
            data.Rotation = data.Rotation * data.Q;
        }
        var originalLever = centre * (1 / mass) - anchor.Position();
        double staticBlend = Smooth(Clamp(st.ParamsBlend / 1.5, 0, 1));
        double frequency = st.StaticFrequencyFrom + (st.StaticFrequencyTo - st.StaticFrequencyFrom) * staticBlend;
        double omegaSquared = Math.Pow(2 * Math.PI * frequency, 2);
        var equilibrium = force * (1 / mass) * (omegaSquared >= 1e-12 ? 1 / omegaSquared : 0);
        double total = Math.Min(originalLever.AngleTo(originalLever + equilibrium),
                                (st.Params.SagMaxDeg ?? st.Params.MaxDeg) * Math.PI / 180);
        double sum = 0;
        double rigid = RigidOf(st);
        // Torques on the unsagged configuration (small-angle approximation): total droop independent of link count,
        // the largest bend at the root.
        for (int j = 0; j < chain.Count; j++)
        {
            var data = chain[j].Sag!;
            var torque = V3.Zero;
            for (int i = j; i < chain.Count; i++)
            {
                var distal = chain[i];
                torque += (distal.Sag!.Centre - data.Head).Cross(distal.Sag!.Force) * distal.Bind.Mass;
            }
            data.Torque = torque;
            double span = j + 1 < chain.Count ? data.Head.DistanceTo(chain[j + 1].Sag!.Head) : 2 * data.Centre.DistanceTo(data.Head);
            data.Weight = torque.Length() * span;
            // RIGID SHAFT: an inner link's sag share × (1 − r); normalised below, so the root carries the rest.
            if (j > 0 && rigid > 0) data.Weight *= 1 - rigid;
            sum += data.Weight;
        }
        foreach (var link in chain)
        {
            var data = link.Sag!;
            data.Q = sum > 1e-12 ? Quat.FromAxisAngle(data.Torque.Normalized(), total * data.Weight / sum) : Quat.Identity;
        }
    }
}
