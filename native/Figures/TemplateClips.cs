using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Overview;
using Godot;

namespace AnimaNative.Figures;

/// <summary>How a template's library clips are fitted (Task 35b, ruling P3-R15).</summary>
public enum ClipFitMode
{
    /// <summary>
    /// The live client: at build only the movement poses (plus what the figure that asked for the template needs); every
    /// other clip when a figure on the template first needs it (play / crossfade / bridge / pair). The key math, the
    /// bridge relock and the clip's ground measurement run on worker threads; the engine work (writing the Animation,
    /// sampling it, adding it to the library) runs on the main thread in turns of at most
    /// <see cref="FigureTemplates.ClipBudgetMs"/> per frame. Until the clip is in, the figure keeps what it plays.
    /// </summary>
    Lazy,
    /// <summary>
    /// The checks: the same plan and the same build, but a clip a figure needs is fitted AT ONCE on the main thread inside
    /// the call that asks for it — the frame it starts in, and so every number a check measures, is the eager fit's.
    /// </summary>
    OnDemandSync,
    /// <summary>Every library clip at build, on the main thread — the reference the lazy fit is compared with.</summary>
    Eager,
}

/// <summary>One clip fit as it happened (the offline log and the report): wall time, main-thread time and its longest turn, worker time.</summary>
public sealed record ClipFitTime(string Url, string Kind, bool OnDemand, double WallMs, double MainMs, double MainMaxMs, double WorkerMs);

/// <summary>
/// The library clips of ONE model template, fitted lazily (Task 35b, ruling P3-R15). The template's PLAN is made at
/// build without writing a single key (<see cref="PlanAsync"/>, on a worker): per candidate clip of the set chain,
/// whether it binds on this rig (<see cref="ClipLibrary.Compute"/> with <c>countOnly</c> — the very loop of the fit, so
/// track and key counts are the eager fit's), and from that the action table (one action per clip name lower-cased + the synonym aliases, own takes
/// first). What the figures read about the library — its kinds, the bound tracks and keys, the missing kinds — is the
/// plan's and therefore unchanged; what is HELD is only what has been fitted.
///
/// A clip is fitted exactly as the eager fit did it, one clip at a time (the relock and the ground measurement were
/// already per clip): retarget, share an identical clip of an earlier template (<see cref="FigureTemplates"/>'s digest
/// table), re-lock / pin / lift / turn a root-motion clip and write the rewritten tracks back, measure its ground offset
/// on this rig's skinning, then add the Animation to the template's library under each of its action names — the
/// figures of the template see it from their next play on. The lazy path computes on worker threads what the eager path
/// computes inline, with the same code on the same inputs: the keys, the extras and the offsets are the same bit for bit
/// (<c>--check clips</c>). The ground measurement's rest-pose minimum (<see cref="ClipGround.BindMinY"/>) is measured once
/// per rig on a fresh rest pose instead of once per call, and later clips are measured on just the vertices the
/// measurement samples (<see cref="ClipGround.SampledSkins"/>) — the same numbers.
/// </summary>
public sealed class TemplateClips
{
    private readonly FigureTemplates _owner;
    private readonly string? _cacheKey;
    private FigureCache? Cache => _owner.Clips.Cache;
    public Dictionary<Animation, string> Digests { get; } = new();
    public sealed record PlannedCount(bool Binds, int Tracks, long Keys);
    public sealed record ActionBinding(string Action, int Candidate);
    public sealed record PlanData(PlannedCount[] Counts, double BindMinY, int FitVersion,
        ActionBinding[]? Bindings = null, Dictionary<string, string>? Sets = null,
        int Clips = 0, int Tracks = 0, long Keys = 0);
    private static string SourceDependency(ClipSlot source) => AnimaNative.Cache.DerivedKeys.Of(
        source.Kind, source.Set, source.Url, source.CacheIdentity, source.Loop, source.RootMotion, source.KeepFacing, source.HeightOffsets);
    // MeasuresGait is part of the key: whether a clip carries a gait speed depends on the pose table and the plan's
    // action names, neither of which the source dependency covers (a cached non-gait fit must not serve a gait clip).
    private string? FitKey(ClipSlot source) => _cacheKey is not null && source.CacheIdentity is not null
        ? "derived:fit:" + AnimaNative.Cache.DerivedKeys.Of(_cacheKey, SourceDependency(source), _standRef, _rigKnown, _scale, MeasuresGait(source)) : null;
    private readonly Action<string> _log;
    private readonly RetargetRig _rig;
    private readonly IReadOnlyDictionary<string, RestFix>? _fixes;
    private readonly double _standRef;
    private readonly bool _rigKnown;
    /// <summary>The bridges' relock scale (<c>normalized ? 1 : height / raw</c>); not &gt; 0 = neither relock nor ground offsets (the eager fit's rule).</summary>
    private readonly double _scale;
    private readonly string _skelPath;
    private readonly ProbeRig _probe;
    /// <summary>
    /// The rig's skinned surfaces: whole until the plan, then — in the lazy mode — only the vertices the ground measurement
    /// samples (<see cref="ClipGround.SampledSkins"/>, ~1 000) and the rest pose's lowest point over all of them. The synchronous modes keep the whole
    /// surfaces and measure exactly as the eager fit did (the reference <c>--check clips</c> compares with).
    /// </summary>
    private List<ProbeSkin>? _skins;
    private List<ProbeSkin> _sampled = new();
    private double _bindMinY;
    private readonly bool _hasSkins;
    private bool _dead;

    public string Url { get; }
    public AnimationLibrary Library { get; }
    /// <summary>Per fitted Animation its bridge travel / turn / lift and ground offset (the figures read this dictionary).</summary>
    public Dictionary<Animation, ClipExtras> Extras { get; } = new();
    /// <summary>Every fitted library clip of this template and its key count (shared ones included).</summary>
    public Dictionary<Animation, long> AnimKeys { get; } = new();
    /// <summary>Keys of the fitted clips this template created itself (not taken over from an earlier template).</summary>
    public long OwnKeys { get; private set; }
    /// <summary>Fitted clips taken over from an earlier template because their content is identical.</summary>
    public int SharedClips { get; private set; }

    /// <summary>The plan: action → the source clip that plays it, the actions in order, and per source clip its actions.</summary>
    private readonly Dictionary<string, ClipSlot> _clipOf = new(StringComparer.Ordinal);
    private readonly Dictionary<ClipSlot, List<string>> _actionsOf = new(ReferenceEqualityComparer.Instance);
    public IReadOnlyList<string> Actions { get; private set; } = Array.Empty<string>();
    /// <summary>Planned: candidate clips that bind on this rig, their tracks and keys (the eager fit's bound totals), set per kind.</summary>
    public int PlannedClips { get; private set; }
    public int PlannedTracks { get; private set; }
    public long PlannedKeys { get; private set; }
    public IReadOnlyDictionary<string, string> ClipSets { get; private set; } = new Dictionary<string, string>();
    /// <summary>Planned library clips a figure can play (the ones behind an action) — what an eager fit would have measured.</summary>
    public int FittableClips => _actionsOf.Count;

    private readonly Dictionary<ClipSlot, Task<Animation?>> _fits = new(ReferenceEqualityComparer.Instance);
    /// <summary>Clips fitted so far (on this template) and the ones whose fit failed.</summary>
    public int FittedClips { get; private set; }
    public int FailedClips { get; private set; }
    /// <summary>A fit is still running (the manager never retires a template while one is).</summary>
    public bool Busy => _fits.Values.Any(t => !t.IsCompleted);
    /// <summary>The build's own fit ended: what is fitted from now on is "on demand" in the log.</summary>
    public bool Built { get; set; }

    /// <summary>The template's rig read from the engine (main thread); <see cref="PlanAsync"/> makes the plan.</summary>
    /// <param name="skins">the rig's skinned surfaces (<see cref="BridgeFit.SkinsOf"/>), as the root stands now.</param>
    /// <param name="library">the template's library, holding the own takes already.</param>
    public TemplateClips(FigureTemplates owner, Action<string> log, string url, Node3D root, Skeleton3D skel, List<ProbeSkin> skins,
                         IReadOnlyDictionary<string, RestFix>? fixes, double standRef, bool rigKnown, double scale,
                         AnimationLibrary library, string? cacheKey = null)
    {
        _owner = owner;
        _cacheKey = cacheKey;
        _log = log;
        Url = url;
        _fixes = fixes;
        _standRef = standRef;
        _rigKnown = rigKnown;
        _scale = scale;
        Library = library;
        _rig = RetargetRig.Of(root, skel);
        _skelPath = root.GetPathTo(skel).ToString();
        _probe = BridgeFit.RigOf(root, skel);
        _skins = skins;
        _hasSkins = _skins.Count > 0;
    }

    /// <param name="candidates">the set chain's clips (<see cref="ClipLibrary.ClipsFor"/>), in order.</param>
    /// <param name="ownKinds">the file's own takes (lower-cased): they win their kind, the library fills the rest.</param>
    /// <param name="early">the library is still loading: a stored plan is taken as ever; without one every listed clip is
    /// taken to bind (<see cref="Provisional"/>) and <see cref="SettleAsync"/> counts once the clips are there.</param>
    public async Task PlanAsync(IReadOnlyList<ClipSlot> candidates, IReadOnlyCollection<string> ownKinds, bool reloading = false, bool early = false)
    {
        Early = early;
        Provisional = false;
        _planned = candidates;
        // Which candidates bind (the fit's own loop, counting only — on a worker), in candidate order.
        var (probe, skins) = (_probe, _skins!);
        string? planKey = _planKey = PlanKey(candidates, ownKinds);
        var saved = planKey is not null ? await Cache!.ReadJson<PlanData>(planKey) : null;
        PlannedCount[] counts;
        if (saved is not null && saved.FitVersion == AnimaNative.Cache.DerivedKeys.FitCodeVersion && saved.Counts is { } cachedCounts && cachedCounts.Length == candidates.Count
            && cachedCounts.All(c => c is not null && c.Tracks >= 0 && c.Keys >= 0) && double.IsFinite(saved.BindMinY)
            && saved.Bindings is { } bindings && saved.Sets is not null && saved.Clips >= 0 && saved.Tracks >= 0 && saved.Keys >= 0
            && bindings.All(b => b is not null && b.Candidate >= 0 && b.Candidate < candidates.Count && ValidActionName(b.Action))
            && bindings.Select(b => b.Action).Distinct(StringComparer.Ordinal).Count() == bindings.Length)
        {
            counts = cachedCounts;
            _bindMinY = saved.BindMinY;
            if (!reloading) _sampled = await Task.Run(() => ClipGround.SampledSkins(skins));
            if (_owner.ClipFit == ClipFitMode.Lazy) _skins = null;
            PlannedClips = saved.Clips; PlannedTracks = saved.Tracks; PlannedKeys = saved.Keys;
            ClipSets = saved.Sets;
            foreach (var binding in bindings)
            {
                var source = candidates[binding.Candidate];
                _clipOf[binding.Action] = source;
                if (!_actionsOf.TryGetValue(source, out var list)) _actionsOf[source] = list = new List<string>();
                list.Add(binding.Action);
            }
            Actions = bindings.Select(b => b.Action).ToArray();
            Cache!.PlanHits++;
            return;
        }
        else
        {
            if (!reloading)
                _bindMinY = await Task.Run(() =>
                {
                    using var fitting = _owner.Measurements?.Time("character GLB", "fitting");
                    return ClipGround.BindMinY(probe, skins);
                });
            Provisional = early;
            counts = early ? candidates.Select(_ => new PlannedCount(true, 0, 0)).ToArray() : await CountAsync(candidates);
            if (!reloading) _sampled = await Task.Run(() => ClipGround.SampledSkins(skins));
        }
        if (_owner.ClipFit == ClipFitMode.Lazy) _skins = null;
        var bound = new List<ClipSlot>();
        var sets = new Dictionary<string, string>();
        int tracks = 0;
        long keys = 0;
        for (int i = 0; i < candidates.Count; i++)
        {
            if (!counts[i].Binds) continue;
            bound.Add(candidates[i]);
            sets[candidates[i].Kind] = candidates[i].Set;
            tracks += counts[i].Tracks;
            keys += counts[i].Keys;
        }
        PlannedClips = bound.Count;
        PlannedTracks = tracks;
        PlannedKeys = keys;
        ClipSets = sets;
        // One action per clip name lower-cased (the LAST bound clip of that name plays it) + the synonym aliases
        // (Figure constructor); an own take wins its kind; a name Godot's library refuses stays unbound.
        var byLower = new Dictionary<string, ClipSlot>(StringComparer.Ordinal);
        foreach (var c in bound) byLower[c.Kind.ToLowerInvariant()] = c;
        var actions = new List<string>();
        var taken = new HashSet<string>(ownKinds, StringComparer.Ordinal);
        foreach (var (action, clipName) in ClipLibraryRules.BindActions(bound.Where(b => !ownKinds.Contains(b.Kind.ToLowerInvariant()))
                                                                             .Select(b => b.Kind).ToList()))
        {
            if (taken.Contains(action)) continue;
            if (!ValidActionName(action))
            {
                _log($"model {Url}: action '{action}' refused by Godot's animation-name rule");
                continue;
            }
            taken.Add(action);
            var src = byLower[clipName.ToLowerInvariant()];
            _clipOf[action] = src;
            if (!_actionsOf.TryGetValue(src, out var list)) _actionsOf[src] = list = new List<string>();
            list.Add(action);
            actions.Add(action);
        }
        Actions = actions;
        if (!Provisional) await StorePlanAsync(planKey, candidates, counts);
    }

    /// <summary>The clips a plan was made over, and the key it is stored under (null = not stored).</summary>
    private IReadOnlyList<ClipSlot> _planned = Array.Empty<ClipSlot>();
    private string? _planKey;
    /// <summary>Planned while the library was still loading: <see cref="SettleAsync"/> is due when it is through.</summary>
    public bool Early { get; private set; }
    /// <summary>An early plan without counted clips: the totals are 0 and every listed clip counts as bound.</summary>
    public bool Provisional { get; private set; }
    /// <summary>One change of the plan at a time (<see cref="FigureTemplates.ReplanAsync"/>).</summary>
    internal System.Threading.SemaphoreSlim PlanGate { get; } = new(1, 1);

    private string? PlanKey(IReadOnlyList<ClipSlot> candidates, IReadOnlyCollection<string> ownKinds)
        => _cacheKey is not null && candidates.All(c => c.CacheIdentity is not null)
            ? "derived:plan:" + AnimaNative.Cache.DerivedKeys.Of(_cacheKey, candidates.Select(SourceDependency).ToArray(),
                _owner.Clips.PolicyDigest, ownKinds.ToArray(), _standRef, _rigKnown, _scale) : null;

    /// <summary>Per clip whether it binds on this rig, its tracks and keys (a worker; the clips are loaded).</summary>
    private async Task<PlannedCount[]> CountAsync(IReadOnlyList<ClipSlot> candidates)
    {
        var watch = Stopwatch.StartNew();
        var (rig, fixes, standRef, rigKnown) = (_rig, _fixes, _standRef, _rigKnown);
        var sources = candidates.Select(c => c.Source ?? throw new InvalidOperationException($"clip {c.Url} is not loaded")).ToArray();
        var counts = await Task.Run(() =>
        {
            using var fitting = _owner.Measurements?.Time("character GLB", "fitting");
            return sources.Select(c =>
            {
                var count = ClipLibrary.Compute(c, rig, fixes, standRef, rigKnown, countOnly: true);
                return new PlannedCount(count.Binds, count.TrackCount, count.Keys);
            }).ToArray();
        });
        if (Cache is not null) { Cache.Plans++; Cache.FitMs += watch.Elapsed.TotalMilliseconds; }
        return counts;
    }

    private async Task StorePlanAsync(string? key, IReadOnlyList<ClipSlot> candidates, PlannedCount[] counts)
    {
        if (key is null) return;
        var sources = candidates.ToArray();
        var bindings = Actions.Select(a => new ActionBinding(a, Array.IndexOf(sources, _clipOf[a]))).ToArray();
        await Cache!.WriteJson(key, new PlanData(counts, _bindMinY, AnimaNative.Cache.DerivedKeys.FitCodeVersion,
            bindings, new Dictionary<string, string>(ClipSets), PlannedClips, PlannedTracks, PlannedKeys));
    }

    /// <summary>
    /// The library is through: an <see cref="Early"/> plan is checked against the clips that really came. All there and
    /// all bound (the normal case) changes no action, only the totals; a clip that failed or does not bind on this rig
    /// takes the plan anew (<see cref="ReloadAsync"/>). Returns the actions whose clip changed.
    /// </summary>
    public async Task<IReadOnlyList<string>> SettleAsync(IReadOnlyList<ClipSlot> candidates, IReadOnlyCollection<string> ownKinds)
    {
        if (!Early || _dead) return Array.Empty<string>();
        Early = false;
        if (candidates.SequenceEqual(_planned))
        {
            string? key = PlanKey(candidates, ownKinds);
            if (!Provisional && key == _planKey) return Array.Empty<string>();
            if (Provisional)
            {
                var counts = await CountAsync(candidates);
                if (_dead) return Array.Empty<string>();
                if (counts.All(c => c.Binds))
                {
                    Provisional = false;
                    PlannedTracks = counts.Sum(c => c.Tracks);
                    PlannedKeys = counts.Sum(c => c.Keys);
                    _planKey = key;
                    await StorePlanAsync(key, candidates, counts);
                    return Array.Empty<string>();
                }
            }
        }
        return await ReloadAsync(candidates, ownKinds);
    }

    /// <summary>Rebuild bindings while retaining fits whose exact source object is unchanged.
    /// Old animations remain owned until template disposal, including ones still used by a player.</summary>
    public async Task<IReadOnlyList<string>> ReloadAsync(IReadOnlyList<ClipSlot> candidates, IReadOnlyCollection<string> ownKinds)
    {
        while (Busy && !_dead) await _owner.NextFrame();
        if (_dead) return Array.Empty<string>();
        var previous = new Dictionary<string, ClipSlot>(_clipOf, StringComparer.Ordinal);
        _clipOf.Clear();
        _actionsOf.Clear();
        _skins ??= _sampled;
        await PlanAsync(candidates, ownKinds, reloading: true);
        var invalidated = previous.Keys.Where(action => !_clipOf.TryGetValue(action, out var next)
            || !ReferenceEquals(previous[action], next)).ToArray();
        foreach (var action in invalidated)
            if (Library.HasAnimation(action)) Library.RemoveAnimation(action);
        // An unchanged source can acquire a new synonym after another kind disappears.
        foreach (var source in _actionsOf.Keys)
            if (_fits.TryGetValue(source, out var fit) && fit.IsCompletedSuccessfully && fit.Result is { } anim)
                AddActions(source, anim);
        return invalidated;
    }

    /// <summary>Godot's <c>AnimationLibrary::is_valid_animation_name</c>: not empty, none of <c>/ : , [</c>.</summary>
    public static bool ValidActionName(string name)
        => name.Length > 0 && name.IndexOfAny(new[] { '/', ':', ',', '[' }) < 0;

    /// <summary>The source clip behind a library action (null for an own take or an unknown name).</summary>
    public ClipSlot? ClipOf(string action) => _clipOf.TryGetValue(action, out var c) ? c : null;

    /// <summary>
    /// A figure asks for <paramref name="action"/> (<see cref="Figure.FitClip"/>): true when it is in the library now.
    /// Lazy: the fit is started (once) and false returned — the figure asks again next frame. Otherwise the clip is fitted
    /// here and now.
    /// </summary>
    public bool Request(string action)
    {
        if (Library.HasAnimation(action)) return true;
        if (_dead || !_clipOf.TryGetValue(action, out var src)) return false;
        var fit = Fit(src);
        return fit.IsCompletedSuccessfully && fit.Result is not null && Library.HasAnimation(action);
    }

    /// <summary>Fit the clips behind <paramref name="actions"/> (unknown names and own takes are skipped); completes when they are in.</summary>
    public Task EnsureAsync(IEnumerable<string> actions)
        => Task.WhenAll(actions.Where(a => !Library.HasAnimation(a) && _clipOf.ContainsKey(a)).Select(a => _clipOf[a])
                               .Distinct(ReferenceEqualityComparer.Instance).Cast<ClipSlot>().Select(Fit).ToList());

    /// <summary>Every clip of the plan (the eager fit, and the checks that compare against it).</summary>
    public Task EnsureAllAsync() => EnsureAsync(Actions);

    /// <summary>The template is freed: running fits stop at their next main-thread turn, nothing is added any more.</summary>
    public void Kill() => _dead = true;

    /// <summary>Not in the call that asks: the live mode, or a clip that is still being loaded.</summary>
    private bool FitsInTurns(ClipSlot src) => _owner.ClipFit == ClipFitMode.Lazy || src.Source is null;

    private Task<Animation?> Fit(ClipSlot src)
    {
        if (_fits.TryGetValue(src, out var running)) return running;
        // The manager's mode NOW (the offline walk probe drives its frames synchronously and switches to OnDemandSync).
        var task = FitKey(src) is { } key ? FitCachedAsync(src, key)
            : FitsInTurns(src) ? FitAsync(src) : Task.FromResult(FitInline(src));
        _fits[src] = task;
        return task;
    }

    /// <summary>Task 64: final rewritten animation + extras; never rerun key math, relock or ground on a hit.
    /// BoundClip.Digest remains the pre-relock digest, exactly as for a fresh fit; the resource has its own final
    /// engine-content digest. Missing/evicted/corrupt sidecars fall through to the existing fit path.</summary>
    private async Task<Animation?> FitCachedAsync(ClipSlot src, string key)
    {
        var watch = Stopwatch.StartNew();
        bool synchronous = _owner.ClipFit != ClipFitMode.Lazy;
        var saved = await Cache!.ReadAnimation<FigureCache.FitData>(key, synchronous);
        if (_dead) { saved?.Animation.Dispose(); return null; }
        if (saved is { } hit && hit.Data.BoundDigest is { Length: 64 } && hit.Data.Keys >= 0 && hit.Data.FitVersion == AnimaNative.Cache.DerivedKeys.FitCodeVersion)
        {
            var anim = hit.Animation;
            bool shared = false;
            if (!src.RootMotion)
                anim = _owner.ShareIdentical(new BoundClip(src.Kind, anim, anim.GetTrackCount(), hit.Data.Keys, null, hit.Data.BoundDigest), ref shared).Anim!;
            if (shared) SharedClips++;
            else OwnKeys += hit.Data.Keys;
            AnimKeys[anim] = hit.Data.Keys;
            Digests[anim] = hit.Data.BoundDigest;
            if (hit.Data.Extras is { } extras) Extras[anim] = extras;
            AddActions(src, anim);
            FittedClips++;
            Cache.FitHits++;
            _owner.Measurements?.Add("character GLB", "cached", watch.Elapsed.TotalMilliseconds);
            _log(Cache.Describe());
            return anim;
        }
        saved?.Animation.Dispose();
        var fitted = FitsInTurns(src) ? await FitAsync(src) : FitInline(src);
        key = FitKey(src) ?? key;   // the load may have found other bytes than the address names
        if (fitted is not null && Digests.TryGetValue(fitted, out var digest))
            await Cache.WriteAnimation(key, fitted, new FigureCache.FitData(digest, AnimKeys[fitted], Extras.GetValueOrDefault(fitted), AnimaNative.Cache.DerivedKeys.FitCodeVersion), synchronous);
        return fitted;
    }

    // ---- the inline fit: the eager fit's arithmetic on the calling (main) thread ----------------------------------

    private Animation? FitInline(ClipSlot src)
    {
        var sw = Stopwatch.StartNew();
        var keys = ClipLibrary.Compute(src.Source!, _rig, _fixes, _standRef, _rigKnown);
        var anim = Bind(keys);
        if (anim is null) return null;
        string extraLog = "";
        if (keys.RootPath is { } path && _scale > 0)
        {
            var clip = BridgeFit.RelockClipOf(src.Kind, anim, path);
            var lines = new List<string>();
            // Keep entries share the anchor frame with their held pose; leave the turn in the hips.
            var reports = FootLockMeasure.Relock(new[] { clip }, _probe, 1 / (100 * _scale), line => lines.Add(line), turn: !src.KeepFacing);
            extraLog += Relocked(src.Kind, anim, clip, reports, lines);
        }
        if (_hasSkins && _scale > 0)
        {
            var g = BridgeFit.GroundClipOf(src.Kind, anim);
            // The whole surfaces with bindMinY measured in the call, as the eager fit did; once they were let go (a lazy
            // template whose manager switched to fitting at once), the sampled ones — the same number.
            if (_skins is { } full) ClipGround.Measure(new[] { g }, _probe, full);
            else ClipGround.MeasureSampled(new[] { g }, _probe, _sampled, _bindMinY);
            extraLog += Grounded(src.Kind, anim, g.GroundOffset);
        }
        if (MeasuresGait(src))
            extraLog += Gaited(src.Kind, anim, BridgeFit.GaitSpeedOf(BridgeFit.SampledClipOf(src.Kind, anim), _probe, _scale));
        AddActions(src, anim);
        double ms = sw.Elapsed.TotalMilliseconds;
        Done(src, new ClipFitTime(Url, src.Kind, Built, ms, ms, ms, 0), extraLog);
        return anim;
    }

    // ---- the lazy fit: key math and measurements on workers, engine work in main-thread turns ---------------------

    private async Task<Animation?> FitAsync(ClipSlot src)
    {
        var wall = Stopwatch.StartNew();
        double main = 0, mainMax = 0, worker = 0;
        void Charge(Stopwatch s, string what)
        {
            double ms = s.Elapsed.TotalMilliseconds;
            main += ms;
            mainMax = Math.Max(mainMax, ms);
            _owner.ChargeMain(ms, what);
        }
        try
        {
            var rig = _rig;
            if ((src.Source ?? await src.WantAsync()) is not { } source || _dead) return null;   // the library logs a failed load
            wall.Restart();
            var (keys, wk) = await Worker(() => ClipLibrary.Compute(source, rig, _fixes, _standRef, _rigKnown));
            worker += wk;
            if (!await _owner.MainTurn() || _dead) return null;
            var step = Stopwatch.StartNew();
            var anim = Bind(keys);
            Charge(step, "write");
            if (anim is null) return null;
            string extraLog = "";
            if (keys.RootPath is { } path && _scale > 0)
            {
                if (!await _owner.MainTurn() || _dead) return null;
                step.Restart();
                var clip = BridgeFit.RelockClipOf(src.Kind, anim, path);
                Charge(step, "relock sampling");
                var lines = new List<string>();
                var probe = _probe;
                double unitsPerCm = 1 / (100 * _scale);
                var (reports, rk) = await Worker(() => FootLockMeasure.Relock(new[] { clip }, probe, unitsPerCm, line => lines.Add(line), turn: !src.KeepFacing));
                worker += rk;
                if (!await _owner.MainTurn() || _dead) return null;
                step.Restart();
                extraLog += Relocked(src.Kind, anim, clip, reports, lines);
                Charge(step, "relock write-back");
            }
            if (_hasSkins && _scale > 0)
            {
                if (!await _owner.MainTurn() || _dead) return null;
                step.Restart();
                var g = BridgeFit.GroundClipOf(src.Kind, anim);
                Charge(step, "ground sampling");
                var (probe, sampled, bindMinY) = (_probe, _sampled, _bindMinY);
                var (_, gk) = await Worker(() =>
                {
                    ClipGround.MeasureSampled(new[] { g }, probe, sampled, bindMinY);
                    return 0;
                });
                worker += gk;
                extraLog += Grounded(src.Kind, anim, g.GroundOffset);
            }
            if (MeasuresGait(src))
            {
                // The gait measurement like the relock: the sampling on the main thread, the posing on a worker.
                if (!await _owner.MainTurn() || _dead) return null;
                step.Restart();
                var sampled = BridgeFit.SampledClipOf(src.Kind, anim);
                Charge(step, "gait sampling");
                var (probe, scale) = (_probe, _scale);
                var (gait, sk) = await Worker(() => BridgeFit.GaitSpeedOf(sampled, probe, scale));
                worker += sk;
                extraLog += Gaited(src.Kind, anim, gait);
            }
            if (!await _owner.MainTurn() || _dead) return null;
            step.Restart();
            AddActions(src, anim);
            Charge(step, "add to library");
            Done(src, new ClipFitTime(Url, src.Kind, Built, wall.Elapsed.TotalMilliseconds, main, mainMax, worker), extraLog);
            return anim;
        }
        catch (Exception e) when (!_owner.Strict)
        {
            FailedClips++;
            _log($"model {Url}: clip {src.Kind} could not be fitted: {e.Message}");
            return null;
        }
    }

    /// <summary>Run <paramref name="work"/> on a worker thread; the result and its own time (ms).</summary>
    private static async Task<(T, double)> Worker<T>(Func<T> work)
        => await Task.Run(() =>
        {
            var sw = Stopwatch.StartNew();
            var r = work();
            return (r, sw.Elapsed.TotalMilliseconds);
        });

    // ---- the steps both paths share (main thread) -------------------------------------------------------------------

    /// <summary>Write the Animation and share an identical one of an earlier template (<see cref="FigureTemplates.ShareIdentical"/>).</summary>
    private Animation? Bind(RetargetKeys keys)
    {
        var b = ClipLibrary.Write(keys, _rig);
        if (b.Anim is null) return null;
        bool shared = false;
        b = _owner.ShareIdentical(b, ref shared);
        if (shared) SharedClips++;
        else OwnKeys += b.Keys;
        AnimKeys[b.Anim!] = b.Keys;
        if (b.Digest is { } digest) Digests[b.Anim!] = digest;
        return b.Anim;
    }

    /// <summary>The relock's result baked into the Animation and its extras; the log fragment (the browser's line).</summary>
    private string Relocked(string kind, Animation anim, ProbeClip clip, List<RelockReport> reports, List<string> lines)
    {
        BridgeFit.WriteBack(clip, anim, _skelPath);
        Extras[anim] = new ClipExtras
        {
            Path = clip.Path, Turn = clip.Turn, Lift = clip.Lift,
            PivotFrame = clip.Turn is { } turn ? RigMath.Apply(_probe.Root, turn.Pivot) : null,
        };
        bool missingFeet = reports.Any(r => r.Reason == "no foot bones");
        var parts = lines.Select(l => l.StartsWith("foot lock per rig — ", StringComparison.Ordinal) ? l["foot lock per rig — ".Length..] : l);
        return lines.Count > 0 ? $"; {(missingFeet ? "WARN " : "")}foot lock per rig — {string.Join(", ", parts)}" : "";
    }

    /// <summary>The movement clip kinds of the pose table (each movement word, walking and running), once per template.</summary>
    private HashSet<string>? _gaitKinds;

    /// <summary>
    /// A clip whose own walking speed is measured (plan E7 decision 1): a looping clip that plays a movement pose
    /// (<see cref="FigureClips.MoveClip"/> over the movement words, running or not) on a rig with a known scale.
    /// </summary>
    private bool MeasuresGait(ClipSlot src)
    {
        if (!src.Loop || !(_scale > 0)) return false;
        if (_gaitKinds is null)
        {
            var poses = _owner.Clips.Poses;
            _gaitKinds = new HashSet<string>(StringComparer.Ordinal);
            foreach (var m in new[] { FigureClips.WalkRun, FigureClips.Walk, FigureClips.Swim, FigureClips.Crawl })
                foreach (bool running in new[] { false, true })
                    _gaitKinds.Add(FigureClips.MoveClip(m, running, poses).ToLowerInvariant());
        }
        return _gaitKinds.Contains(src.Kind.ToLowerInvariant())
               || (_actionsOf.TryGetValue(src, out var actions) && actions.Any(a => _gaitKinds.Contains(a.ToLowerInvariant())));
    }

    /// <summary>The measured gait speed into the clip's extras; the log fragment.</summary>
    private string Gaited(string kind, Animation anim, double? speedMS)
    {
        if (!Extras.TryGetValue(anim, out var x)) Extras[anim] = x = new ClipExtras();
        x.GaitSpeedMS = speedMS;
        return speedMS is { } v ? $"; gait {kind} {v.ToString("0.000", CultureInfo.InvariantCulture)} m/s" : $"; gait {kind} unmeasured";
    }

    /// <summary>
    /// The check's probe (<c>--check clips</c>): the gait speed <paramref name="src"/> would measure on this rig, fitted on
    /// the spot and thrown away (never shared, never added) — also for a kind an own take of the model shadows.
    /// Main thread.
    /// </summary>
    public GaitMeasure? ProbeGait(ClipSource src)
    {
        var b = ClipLibrary.Write(ClipLibrary.Compute(src, _rig, _fixes, _standRef, _rigKnown), _rig);
        return b.Anim is { } anim ? BridgeFit.GaitMeasureOf(BridgeFit.SampledClipOf(src.Kind, anim), _probe, _scale) : null;
    }

    /// <summary>
    /// The check's raw view of <see cref="ProbeGait"/>: the four contact points' tracks in template units at the sample
    /// times and the metres per template unit, for a cross-check that reads them by another method. Main thread.
    /// </summary>
    public (Dictionary<string, V3[]> Tracks, double[] Times, double Scale)? ProbeGaitTracks(ClipSource src)
    {
        var b = ClipLibrary.Write(ClipLibrary.Compute(src, _rig, _fixes, _standRef, _rigKnown), _rig);
        if (b.Anim is not { } anim) return null;
        var sampled = BridgeFit.SampledClipOf(src.Kind, anim);
        var times = FootLockMeasure.SampleTimes(sampled);
        return GaitSpeed.ContactTracks(sampled, _probe, times) is { } tracks ? (tracks, times, _scale) : null;
    }

    private string Grounded(string kind, Animation anim, double offset)
    {
        if (!Extras.TryGetValue(anim, out var x)) Extras[anim] = x = new ClipExtras();
        x.GroundOffset = offset;
        return offset * _scale > 0.05 ? $"; authored off the floor +{offset * _scale:0.00} m (dropped while walking that ground)" : "";
    }

    /// <summary>The clip under each of its action names: the figures of this template can play it from now on.</summary>
    private void AddActions(ClipSlot src, Animation anim)
    {
        foreach (var action in _actionsOf.TryGetValue(src, out var list) ? list : new List<string>())
            if (!Library.HasAnimation(action)) Library.AddAnimation(action, anim);
    }

    private void Done(ClipSlot src, ClipFitTime time, string extraLog)
    {
        FittedClips++;
        if (Cache is not null) { Cache.Fits++; Cache.FitMs += time.MainMs + time.WorkerMs; }
        _owner.RecordFit(time);
        if (time.OnDemand || extraLog.Length > 0)
            _log($"model {Url}: clip {src.Kind} fitted{(time.OnDemand ? " on first use" : "")} in {time.WallMs:0.0} ms "
                 + $"(main {time.MainMs:0.0} ms, longest turn {time.MainMaxMs:0.0} ms; worker {time.WorkerMs:0.0} ms){extraLog}");
    }
}
