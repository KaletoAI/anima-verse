using System;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading.Tasks;

namespace AnimaNative.Figures;

/// <summary>What <see cref="StrandRecordCache.Get"/> knows of one record.</summary>
public enum StrandRecordState
{
    /// <summary>Loading, or waiting for the retry time after a passing failure (the browser's <c>undefined</c>).</summary>
    Pending,
    /// <summary>Definitively none: 404, or another record version (the browser's <c>null</c>).</summary>
    None,
    /// <summary>The record (parsed).</summary>
    Ready,
}

/// <summary>
/// figures.ts <c>FigureLibrary.strandRecord</c>: strand records by sha256 (<c>model.hair_strands {url, sha256}</c>),
/// shared by every figure of one model. The URL always serves the CURRENT record (app/routes/characters.py), so bytes
/// whose SHA-256 is not that sha belong to another model and are never kept under it; they, a network error and any
/// other non-2xx stay <see cref="StrandRecordState.Pending"/> and are asked
/// again after <see cref="RetryMs"/>; a 404 is <see cref="StrandRecordState.None"/> for the session; a 200 with the
/// matching bytes is the record when its version is <see cref="StrandSim.RecordVersion"/>, else None
/// (the browser scene's deleted smoke_strand_record.mjs [a]–[d]). Godot-free; thread-safe (the fetch may finish on any thread).
/// </summary>
public sealed class StrandRecordCache
{
    /// <summary><c>STRAND_RETRY_MS</c>.</summary>
    public const double RetryMs = 30_000;

    private readonly Func<string, Task<byte[]?>> _fetch;
    private readonly Func<double> _nowMs;
    private readonly Action<string>? _log;
    private readonly object _lock = new();
    private readonly Dictionary<string, (StrandRecordState State, HairStrandRecord? Record)> _records = new(StringComparer.Ordinal);
    private readonly Dictionary<string, double> _retryAt = new(StringComparer.Ordinal);

    /// <summary>Downloads started (the smoke's <c>downloads</c>).</summary>
    public int Downloads { get; private set; }

    /// <param name="fetch">GET of a server-relative URL: the body, null for a 404; every other failure throws.</param>
    public StrandRecordCache(Func<string, Task<byte[]?>> fetch, Func<double> nowMs, Action<string>? log = null)
    {
        _fetch = fetch;
        _nowMs = nowMs;
        _log = log;
    }

    /// <summary>The smoke's <c>strandRetryAt.set(sha, 0)</c>: the retry time of a sha (tests).</summary>
    public void SetRetryAt(string sha, double ms) { lock (_lock) _retryAt[sha] = ms; }

    /// <summary>The record <paramref name="url"/> / <paramref name="sha256"/> names; the first call (and the first after
    /// the retry time) starts the download.</summary>
    public (StrandRecordState State, HairStrandRecord? Record) Get(string url, string sha256)
    {
        lock (_lock)
        {
            if (_records.TryGetValue(sha256, out var hit)) return hit;
            if (_nowMs() < (_retryAt.TryGetValue(sha256, out var at) ? at : 0)) return (StrandRecordState.Pending, null);
            _records[sha256] = (StrandRecordState.Pending, null);
            Downloads++;
        }
        _ = Load(url, sha256);
        return (StrandRecordState.Pending, null);
    }

    private async Task Load(string url, string sha256)
    {
        try
        {
            if (await _fetch(url) is not { } body) { Settle(sha256, StrandRecordState.None, null); return; }
            // A real record is a megabyte of numbers: not on the caller's thread.
            var (sha, record) = body.Length > OffThreadBytes ? await Task.Run(() => Read(body)) : Read(body);
            if (sha != sha256) { Later(url, sha256, $"the bytes are {sha}"); return; }
            Settle(sha256, record is not null ? StrandRecordState.Ready : StrandRecordState.None, record);
        }
        catch (Exception e)
        {
            Later(url, sha256, e.Message);
        }
    }

    private const int OffThreadBytes = 1 << 16;

    /// <summary>The hash of the bytes and the record in them (null = none this client can use).</summary>
    private static (string Sha, HairStrandRecord? Record) Read(byte[] body)
    {
        string sha = Convert.ToHexString(SHA256.HashData(body)).ToLowerInvariant();
        try
        {
            using var doc = JsonDocument.Parse(body);
            var record = HairStrandRecord.Parse(doc.RootElement);
            return (sha, record.Version == StrandSim.RecordVersion ? record : null);
        }
        catch (Exception e) when (e is StrandMismatch or JsonException) { return (sha, null); }
    }

    private void Settle(string sha, StrandRecordState state, HairStrandRecord? record)
    {
        lock (_lock) _records[sha] = (state, record);
    }

    private void Later(string url, string sha, string why)
    {
        _log?.Invoke($"[figures] strand record not loadable now, retrying later: {url} {why}");
        lock (_lock)
        {
            _records.Remove(sha);
            _retryAt[sha] = _nowMs() + RetryMs;
        }
    }
}
