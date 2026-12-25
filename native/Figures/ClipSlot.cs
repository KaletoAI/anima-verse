using System.Threading.Tasks;

namespace AnimaNative.Figures;

/// <summary>
/// One listed clip file and its load. What the listing says about it — and, for an address with a content version, its
/// <see cref="CacheIdentity"/> — is known at once; <see cref="Source"/>, the imported keys, comes when the library gets
/// to it, sooner when somebody asks (<see cref="WantAsync"/>). A figure is planned over slots, so it waits only for the
/// clips it plays. Main thread.
/// </summary>
public sealed class ClipSlot
{
    private readonly TaskCompletionSource<ClipSource?> _loaded = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private readonly TaskCompletionSource _wanted = new(TaskCreationOptions.RunContinuationsAsynchronously);

    public ClipSlot(ClipSourceEntry entry)
    {
        Entry = entry;
        CacheIdentity = FigureCache.ContentIdentity(entry.Url);
    }

    /// <summary>The slot of a clip that is imported already.</summary>
    public ClipSlot(ClipSourceEntry entry, ClipSource source) : this(entry) => Settle(source);

    public ClipSourceEntry Entry { get; }
    public string Kind => Entry.Kind;
    public string Set => Entry.Set;
    public string Url => Entry.Url;
    public bool Loop => Entry.Loops;
    public bool RootMotion => Entry.RootMotion;
    public bool KeepFacing => Entry.KeepFacing;
    public ClipHeightOffsets HeightOffsets => Entry.HeightOffsets;

    /// <summary>What the clip's derived cache entries are filed under (<see cref="ClipSource.CacheIdentity"/>); null = not
    /// known before the bytes are there, or never.</summary>
    public string? CacheIdentity { get; private set; }
    public ClipSource? Source { get; private set; }
    /// <summary>The load is through, with or without a clip.</summary>
    public bool Settled { get; private set; }
    /// <summary>The file could not be loaded: it leaves its (kind, set) to the next one listed.</summary>
    public bool Failed => Settled && Source is null;
    /// <summary>Somebody waits for it: it goes before the rest of the library.</summary>
    public bool Wanted { get; private set; }
    internal Task WantedSignal => _wanted.Task;
    /// <summary>The pair root of <see cref="Source"/>, read once (<see cref="ClipLibrary.PairRootAt"/> while the library loads).</summary>
    internal PairRoot? Root { get; set; }

    /// <summary>The clip, loaded next; null when it cannot be.</summary>
    public Task<ClipSource?> WantAsync()
    {
        Wanted = true;
        _wanted.TrySetResult();
        return _loaded.Task;
    }

    internal void Settle(ClipSource? source)
    {
        if (Settled) return;
        Source = source;
        Settled = true;
        if (source is not null) CacheIdentity = source.CacheIdentity;
        _loaded.TrySetResult(source);
    }
}
