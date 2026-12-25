using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Gltf;
using AnimaNative.Overview;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// The templates of the figures: every model once per URL, set chain and height — downloaded, imported, measured and its
/// clips planned (<see cref="BuildTemplate"/>) — with the clips the templates share, the main-thread budget of their
/// lazy fit and the statistics over them. <see cref="FigureManager"/> decides which figure wears which template and which
/// models are still current; it never builds or frees one itself.
/// </summary>
public sealed class FigureTemplates
{
    private readonly Node _owner;
    private readonly IWorldSource _source;
    private readonly Action<string> _log;
    private readonly Dictionary<string, Task<ModelTemplate>> _templates = new();
    /// <summary>The fallback pool's templates: never retired, not counted as a character's.</summary>
    private readonly List<ModelTemplate> _pool = new();

    public ClipLibrary Clips { get; }
    /// <summary>Strict (the checks): a failure is thrown, not logged.</summary>
    public bool Strict { get; }
    /// <summary>One frame later (<see cref="FigureManager.NextFrame"/>).</summary>
    internal Func<Task> NextFrame { get; }

    /// <param name="owner">the manager: its frames are the ones a lazy fit waits for, and with it the fits end.</param>
    public FigureTemplates(Node owner, IWorldSource source, ClipLibrary clips, Action<string> log, bool strict, Func<Task> nextFrame)
        => (_owner, _source, Clips, _log, Strict, NextFrame) = (owner, source, clips, log, strict, nextFrame);

    /// <summary>
    /// How the library clips are fitted (Task 35b, ruling P3-R15): <see cref="ClipFitMode.Lazy"/> in the client, the checks
    /// <see cref="ClipFitMode.OnDemandSync"/> (the same lazy plan, a needed clip fitted inside the call that asks for it).
    /// Set before the first template is built.
    /// </summary>
    public ClipFitMode ClipFit { get; set; } = ClipFitMode.Lazy;

    internal AnimaNative.Sync.BootMeasurements? Measurements => (_source as AnimaApi)?.Measurements;

    // ---- the templates -----------------------------------------------------------------------------------------------

    /// <summary>
    /// A template is one model URL fitted along one set chain at one height (the browser fits per character, the URL is
    /// per character; the height is the scale the bridges are re-locked at).
    /// </summary>
    private static string TemplateKey(string url, IReadOnlyList<string> sets, double heightM)
        => url + "|" + string.Join(",", sets) + "|" + heightM.ToString("R", System.Globalization.CultureInfo.InvariantCulture);

    /// <summary>The template, built when nobody asked for it yet (or when its last build failed).</summary>
    internal Task<ModelTemplate> GetAsync(string url, ModelInfo info, IReadOnlyList<string> sets, double heightM)
    {
        var key = TemplateKey(url, sets, heightM);
        if (!_templates.TryGetValue(key, out var task) || task.IsFaulted)
            _templates[key] = task = BuildTemplate(url, info, sets, heightM);
        return task;
    }

    /// <summary>The template when it is built already, else null.</summary>
    internal ModelTemplate? Built(string url, IReadOnlyList<string> sets, double heightM)
        => _templates.TryGetValue(TemplateKey(url, sets, heightM), out var t) && t.IsCompletedSuccessfully ? t.Result : null;

    /// <summary>A model of the fallback pool: over the neutral set, at its own height.</summary>
    internal async Task<ModelTemplate> BuildPoolAsync(string url, ModelInfo info, double heightM)
    {
        var template = await BuildTemplate(url, info, Array.Empty<string>(), heightM);
        _pool.Add(template);
        return template;
    }

    /// <summary>Every built template, the pool's included, once the builds running now have ended.</summary>
    internal async Task<IReadOnlyList<ModelTemplate>> SettledAsync()
    {
        var templates = _templates.Values.ToArray();
        foreach (var task in templates) { try { await task; } catch { } }
        return templates.Where(t => t.IsCompletedSuccessfully).Select(t => t.Result).Concat(_pool).Distinct().ToArray();
    }

    private IEnumerable<ModelTemplate> BuiltTemplates => _templates.Values.Where(t => t.IsCompletedSuccessfully).Select(t => t.Result);

    /// <summary>
    /// <c>loadFile(url, forceFbx)</c>: the FBX loader when the answer says <c>format: fbx</c> or the URL names a
    /// <c>.fbx</c> file, glTF otherwise.
    /// </summary>
    public static bool IsFbx(string format, string url)
        => format == "fbx" || System.Text.RegularExpressions.Regex.IsMatch(url, @"\.fbx(\?|$)", System.Text.RegularExpressions.RegexOptions.IgnoreCase);

    /// <summary>
    /// <c>buildModel</c>: download, import (FBX through Godot's FBXDocument; a GLB Meshopt-decoded off-thread), an FBX's
    /// separate texture (<see cref="DressInTexture"/>), metalness 0, Z-up fix, raw height; the file's own
    /// takes (every rig but <c>none</c>) with the server's loop flags; on a mixamo rig the library along
    /// <paramref name="sets"/> fitted (<c>fitLibraryAsync</c>) — an embedded take wins its kind, the library fills the
    /// rest. Since Task 35b only PLANNED here (<see cref="TemplateClips"/>: which clips bind, under which actions) and
    /// the movement poses fitted; every other clip is fitted — retargeted, its bridge re-locked, pinned, lifted and turned
    /// (<see cref="FootLockMeasure"/>, baked into the bound Animation), its ground offset measured (<see cref="ClipGround"/>)
    /// — when a figure on the template first needs it. <paramref name="heightM"/> is the figure's height: the scale the
    /// bridges are re-locked at is <c>normalized ? 1 : height / raw</c> (the figure's <c>baseScale</c>).
    /// </summary>
    private async Task<ModelTemplate> BuildTemplate(string url, ModelInfo info, IReadOnlyList<string> sets, double heightM)
    {
        var bytes = await _source.GetBytesAsync(url);
        // The main-thread parts of the build, timed for the log (Task 35b): the import, the bind box, the rest correction, the plan.
        var importWatch = System.Diagnostics.Stopwatch.StartNew();
        Node3D root;
        IReadOnlyList<StrandGlbPrimitive> strands = Array.Empty<StrandGlbPrimitive>();
        IReadOnlyList<StrandGlbPrimitive> collide = Array.Empty<StrandGlbPrimitive>();
        ArrayMesh? bodyUnder = null;
        if (IsFbx(info.Format, url))
        {
            using ((_source as AnimaApi)?.Measurements.Time("character GLB", "parse"))
                root = ClipLibrary.ImportFbxScene(bytes, keepMeshData: true) as Node3D ?? throw new InvalidOperationException($"FBX {url}: the scene root is not a Node3D");
            if (info.TextureUrl is { } textureUrl) DressInTexture(root, await LoadTexture(textureUrl));
            else BrowserLook(root);
        }
        else
        {
            // Decoded and PARSED off the main thread (Task 35b: the parse — buffers, meshes, images — was most of a model's
            // 35–40 ms main-thread import); only the scene (nodes) is generated here.
            bool pushOn = GarmentPushModifier.Enabled;
            var (doc, state, meshData, strandPrims, collidePrims) = await Task.Run(() =>
            {
                using var parse = (_source as AnimaApi)?.Measurements.Time("character GLB", "parse");
                var plain = GlbLoader.Prepare(bytes);
                // The strand attributes Godot's import drops, read from the same plain bytes (a broken one: no strands).
                IReadOnlyList<StrandGlbPrimitive> found;
                try { found = StrandGlb.Read(plain); }
                catch (Exception e)
                {
                    _log($"model {url}: strand attributes unreadable ({e.Message}) — no per-strand hair");
                    found = Array.Empty<StrandGlbPrimitive>();
                }
                // The garment push weight (--garment-push only; the switch off reads nothing more).
                IReadOnlyList<StrandGlbPrimitive> weights = Array.Empty<StrandGlbPrimitive>();
                if (pushOn)
                {
                    try { weights = StrandGlb.Read(plain, GarmentPushModifier.WeightAttribute); }
                    catch (Exception e) { _log($"model {url}: {GarmentPushModifier.WeightAttribute} unreadable ({e.Message}) — weight 1"); }
                }
                var (d, s, _) = GlbLoader.Parse(plain, url);
                return (d, s, MeshData.ReadAll(s), found, weights);
            });
            strands = strandPrims;
            collide = collidePrims;
            importWatch.Restart();
            using ((_source as AnimaApi)?.Measurements.Time("character GLB", "generate"))
            using (Ui.HitchLog.Time("figure generate"))
                root = GlbLoader.Generate(doc, state, url);
            MeshData.KeepAll(state, meshData);
            bodyUnder = GlbLoader.BodyUnder(state);
        }
        double importMs = importWatch.Elapsed.TotalMilliseconds;
        await NextFrame();   // the build's main-thread parts each in a frame of their own (Task 35b)
        importWatch.Restart();
        root.Name = "Model";
        int metals = Dielectric(root);
        // three's Box3.setFromObject: a skinned mesh counts in its SKINNED rest pose (BridgeFit.BindBox), not by its
        // mesh-space AABB — a rig whose bind poses carry the armature's scale or turn (Xbot, Test3_mia) is 100× off
        // and lying down by the plain AABB. The skins are gathered here (their arrays are MeshData's), the
        // skinning runs on a worker.
        var gathered = BridgeFit.GatherBindBox(root);
        double boxMs = importWatch.Elapsed.TotalMilliseconds;
        var box = await Task.Run(() =>
            {
                using var fitting = Measurements?.Time("character GLB", "fitting");
                return BridgeFit.ComputeBindBox(gathered);
            });
        if (box.Size.Z > box.Size.Y * 1.5f)   // stand a Z-up export upright (buildModel)
        {
            importWatch.Restart();
            root.Rotation = new Vector3(-Mathf.Pi / 2f, 0, 0);
            gathered = BridgeFit.GatherBindBox(root);
            boxMs += importWatch.Elapsed.TotalMilliseconds;
            box = await Task.Run(() =>
            {
                using var fitting = Measurements?.Time("character GLB", "fitting");
                return BridgeFit.ComputeBindBox(gathered);
            });
        }
        importWatch.Restart();
        var size = box.Size;
        double raw = Math.Max(size.Y, 0.01);
        var skel = ClipLibrary.Find<Skeleton3D>(root);
        // The skinned surfaces of the rig as it stands now, once for the secondary motion and the clip fit.
        var skins = skel is not null ? BridgeFit.SkinsOf(root, skel) : new List<ProbeSkin>();
        // The Figure constructor's anchoring box (`!box.isEmpty()`: a model without a mesh is not anchored).
        (V3 Min, V3 Max)? bind = FigureManager.Walk(root).OfType<MeshInstance3D>().Any(m => m.Mesh is not null)
            ? (new V3(box.Position.X, box.Position.Y, box.Position.Z), new V3(box.End.X, box.End.Y, box.End.Z)) : null;
        // The file's own takes (`clips: rig === 'none' ? [] : gltf.animations`): taken out of the import's player, kept
        // per kind with the server's loop flag of the exact take name — for server models and the pool alike.
        var own = TakeOwnClips(root, info.ClipLoops, IsFbx(info.Format, url));
        if (info.Rig == "none") own.Clear();
        boxMs += importWatch.Elapsed.TotalMilliseconds;
        Measurements?.Add("character GLB", "fitting", boxMs);
        await SecondaryMotionModifier.PrepareAsync(skins);
        if (info.Rig != "mixamo" || skel is null || skel.GetBoneCount() == 0)
        {
            // Generic rigs keep their own takes (animals: idle, walk, run, sit …); a rig left without any action walks
            // procedurally (the Figure's leg chains).
            if (own.Count == 0)
            {
                _log($"model {url}: {info.Format}/{info.Rig}, no takes, raw height {raw:0.###} m — procedural gait");
                return new ModelTemplate { Root = root, RawHeight = raw, Url = url, Corrected = -1, BindBox = bind, Strands = strands, Collide = collide, BodyUnder = bodyUnder };
            }
            var ownLib = new AnimationLibrary();
            var actionKinds = new List<string>();
            var byKind = own.ToDictionary(o => o.Kind, o => o.Anim);
            // The Figure constructor's action table: every take by its lower-cased name, then the synonym aliases.
            foreach (var (kind, clip) in ClipLibraryRules.BindActions(own.Select(o => o.Kind).ToList()))
                if (ownLib.AddAnimation(kind, byKind[clip]) == Error.Ok) actionKinds.Add(kind);
            _log($"model {url}: {info.Format}/{info.Rig}, raw height {raw:0.###} m, {own.Count} takes → {actionKinds.Count} actions "
                 + $"[{string.Join(", ", actionKinds.Select(k => ownLib.GetAnimation(k).LoopMode == Animation.LoopModeEnum.None ? k + " (once)" : k))}]");
            return new ModelTemplate { Root = root, RawHeight = raw, Url = url, Corrected = -1, Library = ownLib, Kinds = actionKinds, BindBox = bind, Strands = strands, Collide = collide, BodyUnder = bodyUnder };
        }

        // A figure waits for the clips it plays, not for the library (TemplateClips.SettleAsync follows when that is through).
        bool early = ClipFit == ClipFitMode.Lazy && await Clips.PlansEarlyAsync();
        if (!early) await Clips.WaitClipsAsync();
        await NextFrame();
        var sw = System.Diagnostics.Stopwatch.StartNew();
        var candidates = Clips.SlotsFor(sets);
        var (standRef, standSource) = Clips.StandingReference(candidates.Select(c => c.Source).OfType<ClipSource>().ToList());
        // The browser's rest-pose correction against the reference rig (restCorrections, once per model): the rig is read
        // here, the soles are measured on a worker.
        Dictionary<string, RestFix>? fixes = null;
        double restMs = 0;
        if (Clips.DonorRest is { } donor)
        {
            var rig = RestAdapter.Gather(root, skel);
            restMs = sw.Elapsed.TotalMilliseconds;
            fixes = await Task.Run(() =>
            {
                using var fitting = Measurements?.Time("character GLB", "fitting");
                return RestAdapter.Compute(donor, rig);
            });
        }
        Measurements?.Add("character GLB", "fitting", restMs);
        bool rigKnown = standSource == "rig";
        var lib = new AnimationLibrary();
        var kinds = new List<string>();
        // A file's own take wins its kind (embedded first in the action order: [...model.clips, ...fit.extra]).
        foreach (var (kind, anim) in own)
            if (lib.AddAnimation(kind, anim) == Error.Ok) kinds.Add(kind);
        var ownKinds = own.Select(o => o.Kind).ToHashSet();
        double scale = info.Normalized ? 1 : heightM / raw;
        await NextFrame();
        // The PLAN (Task 35b): which library clips bind on this rig and under which actions — no key is written yet.
        string? modelIdentity = Clips.Cache is { } cache ? await cache.IdentityAsync(url, bytes) : null;
        string? cacheKey = modelIdentity is not null && Clips.RigIdentity is { } rigIdentity
            ? AnimaNative.Cache.DerivedKeys.Of(
                AnimaNative.Cache.DerivedKeys.Template(url, sets, heightM, rigIdentity, modelIdentity),
                Clips.Cache!.Engine, info.Format, info.Rig, info.Normalized, info.ClipLoops) : null;
        var planWatch = System.Diagnostics.Stopwatch.StartNew();
        var lazy = new TemplateClips(this, _log, url, root, skel, skins, fixes, standRef ?? 0, rigKnown, scale, lib, cacheKey);
        double planMs = planWatch.Elapsed.TotalMilliseconds;
        Measurements?.Add("character GLB", "fitting", planMs);
        await lazy.PlanAsync(candidates, ownKinds, early: early);
        kinds.AddRange(lazy.Actions);
        // The fit at build: the movement poses (the figure that asked adds its own clips before it is shown, PrepareAsync);
        // everything in the eager reference mode.
        var movement = MovementActions(kinds);
        if (ClipFit == ClipFitMode.Eager) await lazy.EnsureAllAsync();
        else await lazy.EnsureAsync(movement);
        if (lazy.Early && movement.Any(a => !lib.HasAnimation(a)))
        {
            // A movement clip did not come or does not bind here: what stands in for it only the whole library can tell.
            await Clips.WaitClipsAsync();
            candidates = Clips.SlotsFor(sets);
            await lazy.SettleAsync(candidates, ownKinds);
            kinds = own.Select(o => o.Kind).Concat(lazy.Actions).ToList();
            movement = MovementActions(kinds);
            await lazy.EnsureAsync(movement);
        }
        var missing = FigureClips.MissingClipKinds(candidates.Select(c => c.Kind), kinds);
        lazy.Built = true;
        if (Clips.Cache is { } figureCache) _log(figureCache.Describe());
        double fitMs = sw.Elapsed.TotalMilliseconds;
        if (missing.Count > 0)
            _log($"model {url}: {missing.Count} of {candidates.Count} library clip kinds NOT bound — {string.Join(", ", missing)}");
        _log($"model {url}: {skel.GetBoneCount()} bones, raw height {raw:0.###} m, {metals} materials metallic→0, "
             + $"{lazy.PlannedClips} clips → {kinds.Count} actions (sets [{string.Join(",", sets)}]), {(lazy.Provisional ? "counted when the library is through" : $"{lazy.PlannedTracks} tracks, {lazy.PlannedKeys} keys planned")}; "
             + $"fitted at build {lazy.FittedClips} of {lazy.FittableClips} clips ({ClipFit}; movement [{string.Join(",", movement)}]), {lazy.SharedClips} shared with an earlier template, "
             + $"own clip memory ≈{lazy.OwnKeys * KeyBytes / 1048576.0:0.00} MiB, fit {fitMs:0} ms (main thread: import {importMs:0} ms, "
             + $"bind box + takes {boxMs:0} ms, rest + soles {restMs:0} ms, rig + skins {planMs:0} ms), "
             + (fixes is not null ? $"{fixes.Count} bones rest-corrected" : "no rig: verbatim copy") + $", stand ref {standSource}");
        var template = new ModelTemplate
        {
            Root = root, RawHeight = raw, Url = url, BindBox = bind, Library = lib, Kinds = kinds,
            Unbound = missing.Count, Corrected = fixes?.Count ?? -1,
            FitMs = fitMs, Sets = sets.ToArray(), LibraryFits = lazy.PlannedClips > 0, Lazy = lazy, Strands = strands, Collide = collide, BodyUnder = bodyUnder,
        };
        if (lazy.Early) _ = SettleWhenLoadedAsync(template);
        return template;
    }

    /// <summary>A template's plan changed or was counted: the template and the actions whose clip changed.</summary>
    internal event Action<ModelTemplate, IReadOnlyList<string>>? Replanned;

    private async Task SettleWhenLoadedAsync(ModelTemplate t)
    {
        try
        {
            await Clips.WaitClipsAsync();
            if (Clips.Complete) await ReplanAsync(t, settle: true);
        }
        catch (Exception e) { _log($"model {t.Url}: the clip plan could not be settled: {e.Message}"); }
    }

    /// <summary>The template's clips planned over the library of now: after a library change, or (<paramref name="settle"/>)
    /// the check of a plan made while the library was loading.</summary>
    internal async Task ReplanAsync(ModelTemplate t, bool settle = false)
    {
        if (t.Lazy is not { } lazy) return;
        await lazy.PlanGate.WaitAsync();
        try
        {
            if (settle && !lazy.Early) return;
            var own = t.Kinds.Except(lazy.Actions).ToArray();
            var candidates = Clips.SlotsFor(t.Sets);
            var invalidated = settle ? await lazy.SettleAsync(candidates, own) : await lazy.ReloadAsync(candidates, own);
            t.Kinds = own.Concat(lazy.Actions).ToArray();
            t.Unbound = FigureClips.MissingClipKinds(candidates.Select(c => c.Kind), t.Kinds).Count;
            Replanned?.Invoke(t, invalidated);
        }
        finally { lazy.PlanGate.Release(); }
    }

    // ---- the actions -------------------------------------------------------------------------------------------------

    /// <summary>
    /// <c>Figure.play</c>'s resolution of a raw kind on a template's actions: lower-cased (empty = the standing pose),
    /// <see cref="FigureClips.ResolveClipKind"/>, else the first action ("" = none).
    /// </summary>
    internal string ResolveAction(string raw, IReadOnlyList<string> kinds)
    {
        var kind = (raw.Length > 0 ? raw : FigureClips.PoseKind(FigureClips.Standing, Clips.Poses)).ToLowerInvariant();
        var chosen = FigureClips.ResolveClipKind(kind, kinds, Clips.Poses);
        return chosen.Length > 0 ? chosen : kinds.FirstOrDefault() ?? "";
    }

    /// <summary>
    /// The movement poses on a template — what every figure plays standing, walking, running, swimming, treading water,
    /// crawling and resting from a crawl — fitted at build so that no figure waits for them (ruling P3-R15).
    /// </summary>
    private List<string> MovementActions(IReadOnlyList<string> kinds)
    {
        var poses = Clips.Poses;
        var actions = new List<string> { ResolveAction("", kinds) };   // "" = the standing pose
        foreach (var m in new[] { FigureClips.WalkRun, FigureClips.Walk, FigureClips.Swim, FigureClips.Crawl })
            foreach (var raw in new[] { FigureClips.MoveClip(m, false, poses), FigureClips.MoveClip(m, true, poses), FigureClips.IdleClip(m, poses) })
                if (raw.Length > 0) actions.Add(ResolveAction(raw, kinds));
        return actions.Where(a => a.Length > 0).Distinct().ToList();
    }

    // ---- the file's own takes ----------------------------------------------------------------------------------------

    /// <summary>
    /// A model file's own non-empty takes, lower-cased, taken out of the import's AnimationPlayer (which is freed: the
    /// figure's one player carries them). The loop flag is the server's for the EXACT take name
    /// (<c>applyEmbeddedClipLoops</c>); a take nobody flagged loops.
    ///
    /// <b>FBX takes are completed</b> (<paramref name="fbx"/>): Godot's FBX import drops every curve that equals the
    /// node's imported default (measured on fixtures/animals: walk keeps 4 of the 30 baked bone curves, a take whose
    /// curves are all constant arrives EMPTY) and keeps that default as the bone's pose. three's FBXLoader keeps every
    /// baked curve, so a take there poses EVERY bone — and switching from walk to sit puts the front hips back, where
    /// Godot's mixer would leave the last walk value standing (16° measured). So each FBX take gets a one-key constant
    /// track of the imported default for every bone position / rotation / scale it lacks (as <see cref="ClipLibrary"/>
    /// does for the library clips), and an FBX take is kept even when the import left it without a track.
    /// </summary>
    private static List<(string Kind, Animation Anim)> TakeOwnClips(Node root, IReadOnlyDictionary<string, bool>? loops = null,
                                                                   bool fbx = false)
    {
        var list = new List<(string, Animation)>();
        foreach (var player in FigureManager.Walk(root).OfType<AnimationPlayer>().ToList())
        {
            var origin = player.GetNodeOrNull(player.RootNode);
            var skel = ClipLibrary.Find<Skeleton3D>(root);
            string? skelPath = fbx && origin is not null && skel is not null ? origin.GetPathTo(skel).ToString() : null;
            foreach (var libName in player.GetAnimationLibraryList())
            {
                var lib = player.GetAnimationLibrary(libName);
                foreach (var name in lib.GetAnimationList())
                {
                    var anim = lib.GetAnimation(name);
                    if (anim.GetTrackCount() == 0 && skelPath is null) continue;
                    var kind = name.ToString().ToLowerInvariant();
                    if (list.Any(e => e.Item1 == kind)) continue;
                    var copy = (Animation)anim.Duplicate();
                    if (skelPath is not null) CompleteFbxTake(copy, skel!, skelPath);
                    bool loop = loops is null || !loops.TryGetValue(name.ToString(), out var l) || l;
                    copy.LoopMode = loop ? Animation.LoopModeEnum.Linear : Animation.LoopModeEnum.None;
                    list.Add((kind, copy));
                }
            }
            player.GetParent()?.RemoveChild(player);
            player.Free();
        }
        return list;
    }

    /// <summary>
    /// The constant tracks Godot dropped from an FBX take: for every bone of <paramref name="skel"/> and each of
    /// position / rotation / scale the take does not key, one key at 0 s holding the bone's imported pose. Returns how
    /// many tracks were added.
    /// </summary>
    public static int CompleteFbxTake(Animation anim, Skeleton3D skel, string skelPath)
    {
        var have = new HashSet<(string, Animation.TrackType)>();
        for (int t = 0; t < anim.GetTrackCount(); t++) have.Add((anim.TrackGetPath(t).ToString(), anim.TrackGetType(t)));
        int added = 0;
        for (int b = 0; b < skel.GetBoneCount(); b++)
        {
            var path = $"{skelPath}:{skel.GetBoneName(b)}";
            if (!have.Contains((path, Animation.TrackType.Position3D)))
            {
                int t = anim.AddTrack(Animation.TrackType.Position3D);
                anim.TrackSetPath(t, path);
                anim.PositionTrackInsertKey(t, 0, skel.GetBonePosePosition(b));
                added++;
            }
            if (!have.Contains((path, Animation.TrackType.Rotation3D)))
            {
                int t = anim.AddTrack(Animation.TrackType.Rotation3D);
                anim.TrackSetPath(t, path);
                anim.RotationTrackInsertKey(t, 0, skel.GetBonePoseRotation(b));
                added++;
            }
            if (!have.Contains((path, Animation.TrackType.Scale3D)))
            {
                int t = anim.AddTrack(Animation.TrackType.Scale3D);
                anim.TrackSetPath(t, path);
                anim.ScaleTrackInsertKey(t, 0, skel.GetBonePoseScale(b));
                added++;
            }
        }
        return added;
    }

    // ---- the materials -----------------------------------------------------------------------------------------------

    /// <summary>
    /// Characters are DIELECTRICS (figures.ts <c>buildModel</c>, AV3D-14): metalness 0 on every material of the model —
    /// Godot multiplies the metallic texture by <c>metallic</c>, so 0 zeroes an embedded MR map like three's
    /// <c>metalness = 0</c>; roughness is not touched. Returns how many materials had a non-zero metallic.
    /// </summary>
    private static int Dielectric(Node root)
    {
        int changed = 0;
        var seen = new HashSet<ulong>();
        void Fix(Material? m)
        {
            if (m is not BaseMaterial3D bm || !seen.Add(bm.GetInstanceId())) return;
            if (bm.Metallic != 0) changed++;
            bm.Metallic = 0;
        }
        foreach (var mi in FigureManager.Walk(root).OfType<MeshInstance3D>())
        {
            Fix(mi.MaterialOverride);
            for (int s = 0; s < mi.GetSurfaceOverrideMaterialCount(); s++) Fix(mi.GetSurfaceOverrideMaterial(s));
            if (mi.Mesh is { } mesh)
                for (int s = 0; s < mesh.GetSurfaceCount(); s++) Fix(mesh.SurfaceGetMaterial(s));
        }
        return changed;
    }

    /// <summary>
    /// A model's separate texture (<c>textureLoader.loadAsync(info.textureUrl)</c>): decoded, its rows flipped once
    /// (see <see cref="DressInTexture"/>), mipmapped like three's. A download or decode failure throws — the model load
    /// fails and retries like any transient error.
    /// </summary>
    private async Task<ImageTexture> LoadTexture(string url)
    {
        var bytes = await _source.GetBytesAsync(url);
        using var parse = (_source as AnimaApi)?.Measurements.Time("texture", "parse");
        var img = Portrait.Decode(bytes) ?? throw new InvalidOperationException($"texture {url}: not a PNG/JPEG/WebP");
        return FbxTexture(img);
    }

    /// <summary>
    /// The texture image as an FBX body samples it. Godot's FBX import turns the file's UV v into 1 − v (measured on
    /// fixtures/animals: (0.375, 0.1875) arrives as (0.375, 0.8125)); three's FBXLoader keeps v, and the browser draws the
    /// texture with <c>flipY = false</c>, so v = 0 is the image's TOP row. Flipping the rows once makes Godot's
    /// v' = 1 − v land on the texel three samples: y' = (1 − v)·H in the flipped image is y = v·H in the original.
    /// </summary>
    public static ImageTexture FbxTexture(Image img)
    {
        if (img.IsCompressed()) img.Decompress();
        img.FlipY();
        img.GenerateMipmaps();
        return ImageTexture.CreateFromImage(img);
    }

    /// <summary>
    /// figures.ts <c>buildModel</c> with a <c>texture_url</c>: every mesh gets <c>MeshStandardMaterial({map, roughness:
    /// 0.85, metalness: 0})</c> — here a StandardMaterial3D per mesh with the shared texture as albedo (sRGB, like three's
    /// <c>SRGBColorSpace</c>), clamped at the edges (three's default wrap), plus the browser look every figure mesh has
    /// (Lambert diffuse, no received shadows; <see cref="GlbLoader.BrowserLook"/>). Returns the meshes dressed.
    /// </summary>
    public static int DressInTexture(Node root, Texture2D texture)
    {
        int n = 0;
        foreach (var mi in FigureManager.Walk(root).OfType<MeshInstance3D>())
        {
            if (mi.Mesh is null) continue;
            var mat = new StandardMaterial3D
            {
                AlbedoTexture = texture, Roughness = 0.85f, Metallic = 0, TextureRepeat = false,
                DiffuseMode = BaseMaterial3D.DiffuseModeEnum.Lambert, DisableReceiveShadows = true,
            };
            mi.MaterialOverride = null;
            for (int s = 0; s < mi.Mesh.GetSurfaceCount(); s++) mi.SetSurfaceOverrideMaterial(s, mat);
            n++;
        }
        return n;
    }

    /// <summary>An FBX without a texture keeps its own materials in the browser look (Lambert, no received shadows).</summary>
    private static void BrowserLook(Node root)
    {
        foreach (var mi in FigureManager.Walk(root).OfType<MeshInstance3D>())
            for (int s = 0; s < (mi.Mesh?.GetSurfaceCount() ?? 0); s++)
                if (mi.GetActiveMaterial(s) is BaseMaterial3D b)
                {
                    b.DiffuseMode = BaseMaterial3D.DiffuseModeEnum.Lambert;
                    b.DisableReceiveShadows = true;
                }
    }

    // ---- the end of a template ---------------------------------------------------------------------------------------

    /// <summary>
    /// Free every template whose URL is not in <paramref name="live"/>: its mesh copy, its skeleton and every clip no
    /// remaining template shares. Nothing while a template is being built or a clip fitted. <paramref name="meshFreed"/>
    /// gets the instance id of every mesh that went. Returns how many templates were freed.
    /// </summary>
    internal int Retire(IReadOnlySet<string> live, Action<ulong> meshFreed)
    {
        if (_templates.Values.Any(t => !t.IsCompleted)) return 0;
        // Nor while a clip is being fitted (Task 35b): it may be about to share a clip of a template this pass would free.
        if (BuiltTemplates.Concat(_pool).Any(t => t.Lazy is { Busy: true })) return 0;
        var stale = _templates.Where(kv => !(kv.Value.IsCompletedSuccessfully && live.Contains(kv.Value.Result.Url)))
                              .Select(kv => kv.Key).ToList();
        if (stale.Count == 0) return 0;
        var freed = new List<ModelTemplate>();
        foreach (var key in stale)
        {
            var task = _templates[key];
            _templates.Remove(key);
            if (task.IsCompletedSuccessfully) freed.Add(task.Result);
        }
        // The clips another template still binds stay (they are shared, ShareIdentical); the rest go with the template.
        var liveTemplates = BuiltTemplates.Concat(_pool).ToList();
        var kept = new HashSet<Animation>(liveTemplates.Where(t => t.Library is not null).SelectMany(t => LibraryAnims(t.Library!)));
        var keptMeshes = new HashSet<ulong>(liveTemplates.Where(t => GodotObject.IsInstanceValid(t.Root))
                                                         .SelectMany(t => FigureManager.Walk(t.Root).OfType<MeshInstance3D>())
                                                         .Where(mi => mi.Mesh is not null)
                                                         .Select(mi => mi.Mesh!.GetInstanceId()));
        foreach (var t in freed)
        {
            var anims = t.Library is { } lib ? LibraryAnims(lib).Where(a => !kept.Contains(a)).Distinct().ToList() : new List<Animation>();
            foreach (var digest in _sharedClips.Where(kv => anims.Contains(kv.Value)).Select(kv => kv.Key).ToList())
                _sharedClips.Remove(digest);
            t.Lazy?.Kill();
            if (GodotObject.IsInstanceValid(t.Root))
            {
                foreach (var mi in FigureManager.Walk(t.Root).OfType<MeshInstance3D>())
                    if (mi.Mesh is { } mesh && !keptMeshes.Contains(mesh.GetInstanceId())) meshFreed(mesh.GetInstanceId());
                t.Root.Free();
            }
            t.Library?.Dispose();
            foreach (var a in anims) a.Dispose();
        }
        _log($"figures: {freed.Count} template(s) of replaced models freed ({string.Join(", ", freed.Select(t => t.Url))})");
        return freed.Count;
    }

    private static IEnumerable<Animation> LibraryAnims(AnimationLibrary lib)
        => lib.GetAnimationList().Select(n => lib.GetAnimation(n));

    /// <summary>The templates live outside the tree (their meshes/skeletons are only duplicated): free the characters' here.</summary>
    internal void FreeAll()
    {
        foreach (var t in BuiltTemplates)
        {
            t.Lazy?.Kill();
            if (GodotObject.IsInstanceValid(t.Root)) t.Root.Free();
            t.Library?.Dispose();
        }
        _templates.Clear();
    }

    // ---- the main-thread budget of the lazy clip fit (Task 35b) ------------------------------------------------------

    /// <summary>Main-thread milliseconds the lazy clip fits may take per frame together; a turn that would start beyond it waits a frame.</summary>
    public const double ClipBudgetMs = 4;
    private ulong _budgetFrame = ulong.MaxValue;
    private double _budgetUsedMs;

    /// <summary>
    /// Wait for a main-thread turn of the lazy clip fit: at once while this frame's budget (<see cref="ClipBudgetMs"/>) is
    /// not used up, else from the next frame on. False when the manager is gone (the fit stops).
    /// </summary>
    internal async Task<bool> MainTurn()
    {
        while (true)
        {
            if (!GodotObject.IsInstanceValid(_owner)) return false;
            if (!_owner.IsInsideTree()) return true;   // no frames to wait for (a manager outside the tree fits at once)
            ulong frame = Engine.GetProcessFrames();
            if (frame != _budgetFrame)
            {
                _budgetFrame = frame;
                _budgetUsedMs = 0;
            }
            if (_budgetUsedMs < ClipBudgetMs) return true;
            await NextFrame();
        }
    }

    /// <summary>A main-thread turn of the lazy clip fit took <paramref name="ms"/>.</summary>
    internal void ChargeMain(double ms, string what)
    {
        _budgetUsedMs += ms;
        if (ms <= LongestClipTurnMs) return;
        LongestClipTurnMs = ms;
        LongestClipTurn = what;
    }

    /// <summary>Which step the longest main-thread turn was (write, relock sampling / write-back, ground sampling, add to library).</summary>
    public string LongestClipTurn { get; private set; } = "";
    /// <summary>Every clip fit so far (build and on demand), and the longest main-thread turn of a lazy fit (ms).</summary>
    public List<ClipFitTime> ClipFits { get; } = new();
    public double LongestClipTurnMs { get; private set; }

    internal void RecordFit(ClipFitTime t)
    {
        ClipFits.Add(t);
        Measurements?.Add("character GLB", "fitting", t.MainMs + t.WorkerMs);
    }

    // ---- the shared clips --------------------------------------------------------------------------------------------

    /// <summary>
    /// Bound clips by <see cref="BoundClip.Digest"/>: the first template that produced a clip keeps it here, and every later
    /// template whose retarget comes out bit-identical (same rig rests, corrections, hips frame and standing reference — the
    /// same model at another height or set chain, the fallback pool's models) plays that same <see cref="Animation"/>
    /// instead of a copy. The two tiers of ONE model do not match: the server's low bake moves the rests by ~1e-6 and the
    /// fitted clips then differ by up to 2.5° on a bone (measured on the world copy) — a near-match would change what
    /// plays. Root-motion clips never enter: the bridge fit rewrites them per template (<see cref="BridgeFit.WriteBack"/>).
    /// </summary>
    private readonly Dictionary<string, Animation> _sharedClips = new(StringComparer.Ordinal);

    /// <summary>
    /// The clip-memory reduction of ruling P3-R11 (Task 35): a freshly retargeted clip whose digest an earlier template
    /// already holds is dropped and that template's <see cref="Animation"/> is bound instead — the same keys bit for bit,
    /// so nothing that plays changes. Returns the clip to bind; <paramref name="shared"/> says whether it was taken over.
    /// </summary>
    internal BoundClip ShareIdentical(BoundClip b, ref bool shared)
    {
        shared = false;
        if (b.RootPath is not null || b.Digest is not { } digest || b.Anim is null) return b;
        if (_sharedClips.TryGetValue(digest, out var held) && GodotObject.IsInstanceValid(held))
        {
            b.Anim.Dispose();
            shared = true;
            return b with { Anim = held };
        }
        _sharedClips[digest] = b.Anim;
        return b;
    }

    // ---- the statistics (the memory line, the bench, the checks) -----------------------------------------------------

    /// <summary>Built templates and the keys of their retargeted clips (both tiers of every character).</summary>
    public int TemplateCount => BuiltTemplates.Count();
    public long TemplateKeys => BuiltTemplates.Sum(t => t.Keys);
    /// <summary>Keys actually held by the templates and the fallback pool: every distinct bound Animation once (a clip shared by
    /// <see cref="ShareIdentical"/> counts once).</summary>
    public long UniqueClipKeys => BuiltTemplates.Concat(_pool).SelectMany(t => t.AnimKeys).DistinctBy(kv => kv.Key).Sum(kv => kv.Value);
    /// <summary>Planned library clips (behind an action) of all templates, the ones fitted so far and their keys (Task 35b).</summary>
    public int PlannedClipCount => LiveLazies().Sum(l => l.FittableClips);
    public int FittedClipCount => LiveLazies().Sum(l => l.FittedClips);
    public long FittedClipKeys => LiveLazies().Sum(l => l.AnimKeys.Values.Sum());
    private IEnumerable<TemplateClips> LiveLazies() => BuiltTemplates.Where(t => t.Lazy is not null).Select(t => t.Lazy!);
    /// <summary>Bound clips that templates took over from earlier ones instead of keeping a copy.</summary>
    public int SharedClipCount => BuiltTemplates.Sum(t => t.SharedClips);
    /// <summary>The estimated clip memory of all templates in MiB (<see cref="UniqueClipKeys"/> × <see cref="KeyBytes"/>).</summary>
    public double ClipMemMiB => UniqueClipKeys * KeyBytes / 1048576.0;
    /// <summary>Fit times (ms) of the templates that fitted the library, in build order.</summary>
    public List<double> FitTimes => BuiltTemplates.Where(t => t.Keys > 0).Select(t => t.FitMs).ToList();

    /// <summary>
    /// Bytes one retargeted key costs in Godot's static memory, MEASURED (Task 35, <see cref="ProbeClipMemory"/> on the
    /// world copy: one male template, 109 clips, 320 063 keys, 10.90 MiB freed = 35.7 B/key; 41.4 B/key before the
    /// one-call key writer, <see cref="KeyWriter"/>): the 32 B of a <c>TKey&lt;Quaternion&gt;</c> plus each track's own
    /// header. The release export has no static-memory monitor, so the bench's <c>clipMemMiB</c> is keys × this.
    /// </summary>
    public const long KeyBytes = 36;

    /// <summary>
    /// Task 35's memory probe (offline only, needs the debug engine's static-memory monitor): re-runs the retarget of the
    /// first fitted template synchronously and reads Godot's static memory around it — what the new Animations hold
    /// (allocated) and what disposing them gives back (freed). Null when no fitted template exists.
    /// </summary>
    public (long Allocated, long Freed, long Keys, int Clips)? ProbeClipMemory()
    {
        var t = BuiltTemplates.FirstOrDefault(x => x.Keys > 0);
        if (t is null || ClipLibrary.Find<Skeleton3D>(t.Root) is not { } skel) return null;
        var candidates = Clips.ClipsFor(t.Sets);
        var fixes = Clips.DonorRest is { } donor ? RestAdapter.Build(donor, t.Root, skel) : null;
        var (standRef, standSource) = Clips.StandingReference(candidates);
        GC.Collect();
        GC.WaitForPendingFinalizers();
        ulong before = OS.GetStaticMemoryUsage();
        var made = new List<Animation>();
        long keys = 0;
        foreach (var clip in candidates)
        {
            var b = ClipLibrary.Retarget(clip, t.Root, skel, fixes, standRef ?? 0, standSource == "rig");
            if (b.Anim is null) continue;
            made.Add(b.Anim);
            keys += b.Keys;
        }
        ulong after = OS.GetStaticMemoryUsage();
        foreach (var a in made) a.Dispose();
        ulong freed = OS.GetStaticMemoryUsage();
        return ((long)after - (long)before, (long)after - (long)freed, keys, made.Count);
    }
}
