using System;
using System.IO;
using System.Linq;
using AnimaNative.Cache;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// What leaves the disk cache besides the least recently used: the versions a newer one replaced. A family is one
/// address without its <c>v</c>. Bodies are 4 bytes, so the sums below are 4 × the entries that must be there.
///   - storing <c>v=b</c> as immutable drops <c>v=a</c> of the same address; another tier, another prop and an address without
///     a version stay (4 entries → 16 bytes);
///   - a character's address keeps its last three (its outfits share the address): of four the first goes;
///   - an old address answered <c>no-cache</c> proves no newer version: nothing goes;
///   - the start tidies an index that still holds old versions (the client of before): of three, the newest stays;
///   - the total follows every one of these ways, and a limit set at runtime evicts at once: 3 entries, limit 8 → 2.
/// </summary>
public sealed class CacheReplaceTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "anima-replace-cache-" + Guid.NewGuid().ToString("N"));
    private DateTimeOffset _now = DateTimeOffset.Parse("2026-12-26T12:00:00Z");
    private const string A = "aaaaaaaaaaaaaaaa", B = "bbbbbbbbbbbbbbbb", C = "cccccccccccccccc", D = "dddddddddddddddd";
    public void Dispose() { if (Directory.Exists(_root)) Directory.Delete(_root, true); }
    private DiskCache Cache(long limit = DiskCache.DefaultLimitBytes) => new(_root, new Uri("https://fixture.test"), limit, now: () => _now);

    private void Put(DiskCache cache, string key, bool immutable = true, byte fill = 0)
    {
        _now = _now.AddSeconds(1);
        cache.Store(key, new byte[] { fill, 2, 3, 4 }, null, new(true, immutable, _now, immutable ? "public, immutable" : "no-cache"));
    }
    private static void Total(DiskCache cache, int entries)
    {
        Assert.Equal(entries, cache.Count);
        Assert.Equal(4L * entries, cache.Bytes);
        Assert.Equal(new DiskCache.Stats(4L * entries, cache.LimitBytes, entries), cache.Readout);
        Assert.Equal(entries, Directory.GetFiles(cache.DirectoryPath, "*.bin").Length);
    }

    [Theory]
    [InlineData("/assets/props/p/model?variant=2&tier=low&v=")]
    [InlineData("/assets/animation-pack?v=")]
    [InlineData("/assets/animation-clips/walk.fbx?v=")]
    public void AReplacedVersionLeaves(string address)
    {
        using var cache = Cache();
        Put(cache, address + A);
        Put(cache, "/assets/props/p/model?variant=2&tier=mid&v=" + A);
        Put(cache, "/assets/props/q/model?variant=2&tier=low&v=" + A);
        Put(cache, "/assets/props/p/model");
        Put(cache, address + B);
        Assert.False(cache.Contains(address + A));
        Assert.True(cache.Contains(address + B));
        Total(cache, 4);
        Assert.Equal((1, 4L), (cache.Removed.Replaced, cache.Removed.ReplacedBytes));
        Put(cache, address + B, fill: 9);
        Total(cache, 4);
    }

    [Fact]
    public void ACharacterKeepsItsLastThreeOutfits()
    {
        using var cache = Cache();
        const string address = "/characters/A/model3d/file?tier=low&v=";
        foreach (var v in new[] { A, B, C }) Put(cache, address + v);
        Total(cache, 3);
        Put(cache, address + D);
        Assert.False(cache.Contains(address + A));
        Total(cache, 3);
    }

    [Fact]
    public void AnOldAddressReplacesNothing()
    {
        using var cache = Cache();
        Put(cache, "/assets/animation-pack?v=" + B);
        Put(cache, "/assets/animation-pack?v=" + A, immutable: false);
        Assert.True(cache.Contains("/assets/animation-pack?v=" + B));
        Total(cache, 2);
    }

    [Fact]
    public void TheStartDropsWhatWasReplacedBefore()
    {
        const string address = "/assets/doors/d/model?v=";
        using (var cache = Cache())
        {
            // No answer says that one is newer, as in the index an older client left behind.
            foreach (var v in new[] { A, C, B }) Put(cache, address + v, immutable: false);
            Put(cache, "/assets/doors/d/model");
        }
        string index = Directory.GetFiles(_root, "index.json", SearchOption.AllDirectories).Single();
        File.WriteAllText(index, File.ReadAllText(index).Replace("\"immutable\":false", "\"immutable\":true"));
        using var again = Cache();
        Assert.True(again.Contains(address + B) && again.Contains("/assets/doors/d/model"));
        Total(again, 2);
    }

    [Fact]
    public void ANewLimitEvictsAtOnceAndTheTotalFollowsEveryWay()
    {
        using var cache = Cache(12);
        foreach (var key in new[] { "a", "b", "c" }) Put(cache, key);
        Total(cache, 3);
        cache.Refresh("b", null, new(false, false, _now, "no-store"));
        Total(cache, 2);
        Put(cache, "d");
        cache.SetLimit(8);
        Assert.Equal(8, cache.LimitBytes);
        Assert.False(cache.Contains("a"));
        Total(cache, 2);
        Assert.Equal((1, 4L), (cache.Removed.Evicted, cache.Removed.EvictedBytes));
        cache.SetLimit(100);
        Put(cache, "e");
        Total(cache, 3);
        File.WriteAllBytes(Directory.GetFiles(cache.DirectoryPath, "*.bin").First(), new byte[] { 1 });
        Assert.Equal(2, new[] { "c", "d", "e" }.Count(k => cache.Read(k) is not null));
        Total(cache, 2);
    }

    [Fact]
    public async System.Threading.Tasks.Task TheSizeChosenLastStays()
    {
        // 8 → 4 → 8 → … asked for faster than a change is carried out: 50 rounds, each ends on its last wish.
        using var cache = Cache();
        for (int round = 0; round < 50; round++)
        {
            _ = cache.SetLimitAsync(4);
            _ = cache.SetLimitAsync(12);
            _ = cache.SetLimitAsync(4);
            await cache.SetLimitAsync(8 + round);
            Assert.Equal(8 + round, cache.LimitBytes);
        }
    }
}
