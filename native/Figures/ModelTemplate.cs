using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Gltf;
using Godot;

namespace AnimaNative.Figures;

/// <summary>What the server says about a character's model (<c>GET …/model3d</c>, read by <see cref="FigureManager"/>).</summary>
internal sealed record ModelInfo(string Url, string? LowUrl, string Format, string Rig, bool Normalized, string? ModelRev)
{
    /// <summary><c>model.texture_url</c>: the separate base-colour texture of an FBX model (null = none).</summary>
    public string? TextureUrl { get; init; }
    /// <summary><c>model.clips</c>: the loop flag per EXACT embedded take name (missing = loop).</summary>
    public IReadOnlyDictionary<string, bool> ClipLoops { get; init; } = new Dictionary<string, bool>();
    /// <summary>The answer's top-level <c>motion</c> (<c>extension_rig.motion_payload</c>); null = none.</summary>
    public MotionPayload? Motion { get; init; }
    /// <summary><c>model.hair_strands</c> (api.ts: both <c>url</c> and <c>sha256</c>, else null): the strand record of
    /// the full tier's hair.</summary>
    public (string Url, string Sha256)? HairStrands { get; init; }
    /// <summary><c>model.collision</c> (api.ts: <c>collision: m.collision ?? null</c>); null = none.</summary>
    public CollisionPayload? Collision { get; init; }
}

/// <summary>One model as every body of it shares it: the imported scene outside the tree, its clip library and what was
/// measured on it. Built and freed by <see cref="FigureTemplates"/>.</summary>
internal sealed class ModelTemplate
{
    public required Node3D Root { get; init; }
    public required double RawHeight { get; init; }
    public required string Url { get; init; }
    /// <summary>The bind box (three's <c>Box3.setFromObject</c>, skinned rest pose, the Z-up fix included); null = no mesh.</summary>
    public (V3 Min, V3 Max)? BindBox { get; init; }
    public AnimationLibrary? Library { get; init; }
    /// <summary>The action kinds of the library (planned: own takes, then the library actions), in action order (the figure's fallback is the first).</summary>
    public IReadOnlyList<string> Kinds { get; set; } = Array.Empty<string>();
    /// <summary>Library kind → the set its file came from (the set chain's decision).</summary>
    public IReadOnlyDictionary<string, string> ClipSets => Lazy?.ClipSets ?? (IReadOnlyDictionary<string, string>)EmptySets;
    /// <summary>Tracks and keys of every library clip that binds on this rig (the plan — what an eager fit holds).</summary>
    public int BoundTracks => Lazy?.PlannedTracks ?? 0;
    public int Unbound { get; set; }
    /// <summary>Bones with a rest correction; −1 = no rig (verbatim copy).</summary>
    public int Corrected { get; init; }
    public long Keys => Lazy?.PlannedKeys ?? 0;
    /// <summary>The library clips, fitted lazily (Task 35b); null for a template without the library (own takes only).</summary>
    public TemplateClips? Lazy { get; init; }
    /// <summary>Keys of the FITTED clips this template created itself (the ones it shares are another template's).</summary>
    public long OwnKeys => Lazy?.OwnKeys ?? 0;
    /// <summary>Fitted clips taken over from an earlier template because their content is identical (<see cref="FigureTemplates.ShareIdentical"/>).</summary>
    public int SharedClips => Lazy?.SharedClips ?? 0;
    /// <summary>The estimated memory of this template's OWN fitted clip keys (<see cref="OwnKeys"/> × <see cref="FigureTemplates.KeyBytes"/>).</summary>
    public long ClipBytes => OwnKeys * FigureTemplates.KeyBytes;
    /// <summary>Every FITTED library clip of this template and its key count (shared ones included).</summary>
    public IReadOnlyDictionary<Animation, long> AnimKeys => Lazy?.AnimKeys ?? (IReadOnlyDictionary<Animation, long>)EmptyKeys;
    /// <summary>The set chain the library was fitted along (for <see cref="FigureTemplates.ProbeClipMemory"/>).</summary>
    public IReadOnlyList<string> Sets { get; init; } = Array.Empty<string>();
    /// <summary>The hidden body under the clothing (<see cref="GlbLoader.BodyUnder"/>); null without one.</summary>
    public ArrayMesh? BodyUnder { get; set; }
    /// <summary>The primitives of the GLB that carry strand attributes (<see cref="StrandGlb.Read"/>; empty for FBX).</summary>
    public IReadOnlyList<StrandGlbPrimitive> Strands { get; set; } = Array.Empty<StrandGlbPrimitive>();
    /// <summary>The primitives of the GLB that carry the garment push weight <c>_COLLIDE</c> (read only with <c>--garment-push</c>).</summary>
    public IReadOnlyList<StrandGlbPrimitive> Collide { get; set; } = Array.Empty<StrandGlbPrimitive>();
    /// <summary>Wall time of the build's own fit (plan + the clips fitted at build).</summary>
    public double FitMs { get; init; }
    /// <summary><c>fit.fits</c>: at least one library clip adapted to this rig (the random pool takes only those).</summary>
    public bool LibraryFits => Lazy?.PlannedClips > 0;
    /// <summary>Per fitted Animation: its bridge travel / turn / lift and ground offset (empty without a fit).</summary>
    public IReadOnlyDictionary<Animation, ClipExtras> Extras => Lazy?.Extras ?? (IReadOnlyDictionary<Animation, ClipExtras>)EmptyExtras;

    private static readonly Dictionary<string, string> EmptySets = new();
    private static readonly Dictionary<Animation, long> EmptyKeys = new();
    private static readonly Dictionary<Animation, ClipExtras> EmptyExtras = new();
}
