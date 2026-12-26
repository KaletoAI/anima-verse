using System;
using System.Collections.Concurrent;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using AnimaNative.Cache;
using AnimaNative.Sync;

namespace AnimaNative.Api;

/// <summary>Task 62 / E10-T1: binary cache below IWorldSource; Task 63 JSON uses the same store via AnimaApi.JsonCache.
/// Keys are path + query within the configured origin. Request headers, cookies and credentials never enter
/// the index or counters. A version query alone grants no freshness (inventory §2.3, R-2).</summary>
public sealed partial class AnimaApi
{
    private readonly DiskCache? _byteCache;
    /// <summary>Task 64: derived animations use this SAME versioned origin store and LRU budget.</summary>
    public DiskCache? CacheStore => _byteCache;
    /// <summary>How many files are downloaded side by side: models, figures and clips together. JSON is not counted.</summary>
    public const int DownloadWidth = 12;
    private readonly SemaphoreSlim _downloads = new(DownloadWidth);
    private readonly ConcurrentDictionary<string, SemaphoreSlim> _byteLocks = new(StringComparer.Ordinal);
    public BootMeasurements Measurements { get; } = new();
    private long _cacheHits, _revalidated, _fetched, _saved;
    public string CacheSummary() => $"cache: hits={Interlocked.Read(ref _cacheHits)} revalidated(304)={Interlocked.Read(ref _revalidated)} "
        + $"fetched={Interlocked.Read(ref _fetched)} bytes_saved={Interlocked.Read(ref _saved)} disk={_byteCache?.Bytes ?? 0}/{_byteCache?.LimitBytes ?? DiskCache.DefaultLimitBytes}"
        + (_byteCache?.Removed is { } r ? $" evicted={r.Evicted} ({r.EvictedBytes} bytes) replaced={r.Replaced} ({r.ReplacedBytes} bytes)" : "");

    private bool Cacheable(Uri uri)
    {
        if (_byteCache is null || uri.GetLeftPart(UriPartial.Authority) != BaseUri.GetLeftPart(UriPartial.Authority)
            || uri.UserInfo.Length != 0) return false;
        foreach (var part in uri.Query.TrimStart('?').Split('&'))
        {
            var name = Uri.UnescapeDataString(part.Split('=')[0]).ToLowerInvariant();
            if (name is "password" or "authorization" or "cookie" or "av_session" or "token" or "access_token") return false;
        }
        string p = uri.AbsolutePath;
        return p.StartsWith("/assets/animation-clips/", StringComparison.Ordinal) || p is "/assets/animation-rig" or "/assets/animation-pack"
            || p.StartsWith("/assets/props/", StringComparison.Ordinal) || p.StartsWith("/assets/doors/", StringComparison.Ordinal)
            || p.StartsWith("/assets/surface-textures/", StringComparison.Ordinal) || p.StartsWith("/assets/audio/", StringComparison.Ordinal)
            || p.StartsWith("/static/fallback-models/", StringComparison.Ordinal)
            || (p.StartsWith("/characters/", StringComparison.Ordinal) && (p.Contains("/model3d/file", StringComparison.Ordinal)
                || p.Contains("/model3d/texture", StringComparison.Ordinal) || p.Contains("/images/", StringComparison.Ordinal)
                || p.EndsWith("/model/hair-strands", StringComparison.Ordinal)))
            || ((p.StartsWith("/play/locations/", StringComparison.Ordinal) || p.StartsWith("/play/rooms/", StringComparison.Ordinal))
                && p.EndsWith("/model", StringComparison.Ordinal));
    }

    /// <summary>
    /// The answer and its body. A pack or a model may take minutes on a slow line, so the whole of it has no limit: what ends
    /// it is <see cref="_downloadStall"/> without a byte. The parts are taken off the caller's thread.
    /// </summary>
    private async Task<(HttpResponseMessage Response, byte[] Body)> Download(HttpRequestMessage request, Uri uri, CancellationTokenSource stall)
    {
        request.Headers.Accept.Add(new("application/json"));
        HttpResponseMessage? response = null;
        try
        {
            response = await _streams.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, stall.Token).ConfigureAwait(false);
            stall.CancelAfter(_downloadStall);
            long announced = response.Content.Headers.ContentLength ?? 0;
            using var stream = await response.Content.ReadAsStreamAsync(stall.Token).ConfigureAwait(false);
            using var body = new MemoryStream(announced is > 0 and < int.MaxValue ? (int)announced : 0);
            var part = System.Buffers.ArrayPool<byte>.Shared.Rent(1 << 17);
            try
            {
                while (await stream.ReadAsync(part.AsMemory(), stall.Token).ConfigureAwait(false) is var read and > 0)
                {
                    body.Write(part, 0, read);
                    stall.CancelAfter(_downloadStall);
                }
            }
            finally { System.Buffers.ArrayPool<byte>.Shared.Return(part); }
            var bytes = body.Length == body.Capacity ? body.GetBuffer() : body.ToArray();
            // A refusal is read again as text (EnsureOk).
            if (!response.IsSuccessStatusCode) response.Content = new ByteArrayContent(bytes);
            return (response, bytes);
        }
        catch (OperationCanceledException e) when (stall.IsCancellationRequested)
        {
            response?.Dispose();
            throw new TimeoutException($"{uri.AbsolutePath}: no byte for {_downloadStall.TotalSeconds:0} s", e);
        }
        catch { response?.Dispose(); throw; }
    }

    private async Task<byte[]?> FetchBytes(string url, bool allowMissing = false)
    {
        var uri = Relative(url);
        string key = uri.PathAndQuery;
        bool cacheable = Cacheable(uri);
        // Per-key serialisation coalesces a fresh hit without serialising unrelated model/clip downloads.
        var gate = cacheable ? _byteLocks.GetOrAdd(key, _ => new SemaphoreSlim(1, 1)) : null;
        if (gate is not null) await gate.WaitAsync();
        try
        {
            var found = cacheable ? await Task.Run(() => _byteCache!.Read(key)) : null;
            if (found is { } hit && (hit.Entry.Immutable || hit.Entry.FreshUntil > _byteCache!.Now))
            {
                Interlocked.Increment(ref _cacheHits); Interlocked.Add(ref _saved, hit.Body.Length);
                return hit.Body;
            }
            using var req = new HttpRequestMessage(HttpMethod.Get, uri);
            if (found?.Entry.Etag is { } etag) req.Headers.TryAddWithoutValidation("If-None-Match", etag);
            HttpResponseMessage res;
            byte[] body;
            double started;
            await _downloads.WaitAsync();
            try
            {
                started = MonotonicMs;
                using var stall = new CancellationTokenSource(_downloadStall);
                (res, body) = await Download(req, uri, stall);
            }
            finally { _downloads.Release(); }
            using var answer = res;
            if (res.StatusCode == HttpStatusCode.NotModified && found is { } cached)
            {
                Measurements.Add(BootMeasurements.Category(uri.AbsolutePath), "download", MonotonicMs - started, 1);
                var policy = HttpCachePolicy.From(res, _byteCache!.Now, cached.Entry.CacheControl);
                await Task.Run(() => _byteCache.Refresh(key, res.Headers.ETag?.ToString() ?? cached.Entry.Etag, policy));
                Interlocked.Increment(ref _revalidated); Interlocked.Add(ref _saved, cached.Body.Length);
                return cached.Body;
            }
            if (allowMissing && res.StatusCode == HttpStatusCode.NotFound) return null;
            await EnsureOk(res, uri.AbsolutePath);
            Measurements.Add(BootMeasurements.Category(uri.AbsolutePath), "download", MonotonicMs - started, 1, body.Length);
            Interlocked.Increment(ref _fetched);
            if (cacheable) await Task.Run(() => _byteCache!.Store(key, body, res.Headers.ETag?.ToString(), HttpCachePolicy.From(res, _byteCache.Now)));
            return body;
        }
        finally { gate?.Release(); }
    }
}
