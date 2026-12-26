using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Api;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// The surface library's files as the ground (<see cref="AnimaNative.Ground.GroundSurfaces"/>) and the recipe primitives
/// (<see cref="SurfaceLibrary"/>) share them during the start: the listing is asked for and read once, an image that both
/// wear is downloaded and decoded once. The decoded image waits for the second of them only until <see cref="Release"/> (the
/// end of the start) and only up to <see cref="HeldMax"/> bytes in all; without that every call loads it.
/// </summary>
public sealed class SurfaceFiles(IWorldSource source, bool share = true, long heldMax = SurfaceFiles.HeldMax)
{
    /// <summary>64 decoded 1024² images.</summary>
    public const long HeldMax = 256L << 20;

    private readonly object _lock = new();
    private readonly Dictionary<string, Task<Image>> _held = new(StringComparer.Ordinal);
    private Task<IReadOnlyList<SurfaceEntry>>? _listing;
    private bool _share = share;
    private readonly Dictionary<string, long> _counted = new(StringComparer.Ordinal);

    /// <summary>The entries of <c>GET /assets/surface-textures</c> that have a kind (lower case); a failure throws, and the
    /// next call asks again.</summary>
    public Task<IReadOnlyList<SurfaceEntry>> ListingAsync()
        => _listing is null or { IsFaulted: true } or { IsCanceled: true } ? _listing = FetchListing() : _listing;

    private async Task<IReadOnlyList<SurfaceEntry>> FetchListing()
    {
        using var doc = await source.GetSurfaceTexturesAsync();
        var root = doc.RootElement;
        var list = root.ValueKind == JsonValueKind.Array ? root.EnumerateArray() : Json.Arr(root, "textures");
        return list.Where(t => t.ValueKind == JsonValueKind.Object && Json.Str(t, "kind").Length > 0).Select(Entry).ToList();
    }

    private static SurfaceEntry Entry(JsonElement t)
    {
        var url = Json.Str(t, "url");
        double size = Json.Num(t, "size_m");
        JsonElement? material = t.TryGetProperty("material", out var m) && m.ValueKind == JsonValueKind.Object ? m.Clone() : null;
        string normal = "", orm = "";
        if (t.TryGetProperty("maps", out var maps) && maps.ValueKind == JsonValueKind.Object)
            (normal, orm) = (Json.Str(maps, "normal"), Json.Str(maps, "orm"));
        bool blend = t.TryGetProperty("blend", out var b)
                     && b.ValueKind is not (JsonValueKind.Null or JsonValueKind.Undefined or JsonValueKind.False);
        return new SurfaceEntry(Json.Str(t, "kind").ToLowerInvariant(), url.Length > 0 ? url : null, size != 0 ? size : 3, material,
            normal.Length > 0 ? normal : null, orm.Length > 0 ? orm : null,
            Json.Str(t, "pbr").Equals("full", StringComparison.OrdinalIgnoreCase), blend);
    }

    /// <summary>
    /// The image at its source size, RGBA8 without mipmaps; the caller owns it. The first caller's load also serves the
    /// second one, who takes it out; a load that failed is tried again by the next caller.
    /// </summary>
    public async Task<Image> TakeAsync(string url)
    {
        Task<Image>? load;
        bool second, kept;
        lock (_lock)
        {
            second = _held.Remove(url, out load) && !load!.IsFaulted;
            _counted.Remove(url);
            kept = !second && _share;
            if (!second) load = Load(url);
            if (kept) _held[url] = load!;
        }
        var image = await load!;
        bool shared = second || kept;
        if (kept)
            lock (_lock)
            {
                // Still waiting for the second caller: it counts, or it is let go. Taken out meanwhile: that caller copies it too.
                if (_held.TryGetValue(url, out var held) && held == load)
                {
                    if (_counted.Values.Sum() + Size(image) <= heldMax) _counted[url] = Size(image);
                    else { _held.Remove(url); shared = false; }
                }
            }
        return shared ? await Task.Run(() => Copy(image)) : image;
    }

    /// <summary>The start is over: nothing waits any more, and nothing is kept from now on.</summary>
    public void Release()
    {
        lock (_lock)
        {
            _share = false;
            _held.Clear();
            _counted.Clear();
        }
    }

    private async Task<Image> Load(string url)
    {
        var bytes = await source.GetBytesAsync(url);
        return await Task.Run(() =>
        {
            using var parse = (source as AnimaApi)?.Measurements.Time("texture", "parse");
            return Decode(bytes);
        });
    }

    private static long Size(Image image) => 4L * image.GetWidth() * image.GetHeight();

    private static Image Copy(Image image)
    {
        var copy = new Image();
        copy.CopyFrom(image);
        return copy;
    }

    /// <summary>PNG/JPEG/WebP → RGBA8 at the source size.</summary>
    public static Image Decode(byte[] bytes)
    {
        var img = new Image();
        Error err;
        if (bytes.Length > 8 && bytes[0] == 0x89 && bytes[1] == (byte)'P') err = img.LoadPngFromBuffer(bytes);
        else if (bytes.Length > 3 && bytes[0] == 0xFF && bytes[1] == 0xD8) err = img.LoadJpgFromBuffer(bytes);
        else if (bytes.Length > 12 && bytes[0] == (byte)'R' && bytes[8] == (byte)'W') err = img.LoadWebpFromBuffer(bytes);
        else throw new FormatException("not a PNG, JPEG or WebP image");
        if (err != Error.Ok || img.IsEmpty()) throw new FormatException($"image decode failed ({err})");
        if (img.IsCompressed()) img.Decompress();
        img.Convert(Image.Format.Rgba8);
        return img;
    }
}
