using System;
using System.IO;
using System.Linq;
using System.Text;
using AnimaNative.Cache;
using AnimaNative.Figures;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>The clip pack (app/core/clip_pack.py writes it, scripts/smoke_clip_pack.py checks that side) and the content
/// version of an address. By hand: sha256("abc") = ba7816bf8f01cfea…, so "abc" is what <c>?v=ba7816bf8f01cfea</c> names.
/// Pack of "abc" (offset 0, length 3) and "xy" (offset 3, length 2): 8 + 4 + index + 5 bytes.</summary>
public sealed class ClipPackTests
{
    private const string A = "/assets/animation-clips/a%20b.fbx?v=ba7816bf8f01cfea", B = "/assets/animation-clips/female/b.fbx?v=0";

    private static byte[] Pack(string index, string body, string magic = "ANIMAPK1", int? indexLength = null)
    {
        var json = Encoding.UTF8.GetBytes(index);
        return Encoding.ASCII.GetBytes(magic).Concat(BitConverter.GetBytes((uint)(indexLength ?? json.Length))).Concat(json)
            .Concat(Encoding.ASCII.GetBytes(body)).ToArray();
    }
    private static string Row(string url, long offset, long length) => $"{{\"url\":\"{url}\",\"offset\":{offset},\"length\":{length}}}";

    [Fact]
    public void EveryClipIsFoundUnderItsListedAddress()
    {
        var pack = ClipPack.Read(Pack($"{{\"clips\":[{Row(A, 0, 3)},{Row(B, 3, 2)}]}}", "abcxy"));
        Assert.Equal(2, pack.Count);
        Assert.Equal("abc", Encoding.ASCII.GetString(pack.Clip(A)!));
        Assert.Equal("xy", Encoding.ASCII.GetString(pack.Clip(B)!));
        Assert.Null(pack.Clip(A.Replace("ba78", "0000")));
    }

    [Fact]
    public void ABrokenPackIsRefusedAsAWhole()
    {
        Assert.Throws<InvalidDataException>(() => ClipPack.Read(Array.Empty<byte>()));
        Assert.Throws<InvalidDataException>(() => ClipPack.Read(Pack("{\"clips\":[]}", "", magic: "ANIMAPK2")));
        Assert.Throws<InvalidDataException>(() => ClipPack.Read(Pack("{\"clips\":[]}", "", indexLength: 14)));        // 13 bytes are there
        Assert.Throws<InvalidDataException>(() => ClipPack.Read(Pack($"{{\"clips\":[{Row(A, 1, 3)}]}}", "abc")));      // ends one byte late
        Assert.Throws<InvalidDataException>(() => ClipPack.Read(Pack($"{{\"clips\":[{Row(A, -1, 3)}]}}", "abc")));
        Assert.Throws<InvalidDataException>(() => ClipPack.Read(Pack("{\"clips\":[{\"url\":\"x\"}]}", "abc")));
        Assert.Throws<InvalidDataException>(() => ClipPack.Read(Pack("{\"clips\":", "")));
    }

    [Theory]
    [InlineData(8, 8, true)]
    [InlineData(5, 8, true)]
    [InlineData(4, 8, false)]
    [InlineData(1, 339, false)]
    [InlineData(1, 1, true)]
    [InlineData(0, 0, false)]
    public void ThePackIsForMoreThanHalfTheLibrary(int missing, int listed, bool worth) => Assert.Equal(worth, ClipPack.Worth(missing, listed));

    [Theory]
    [InlineData(A, "ba7816bf8f01cfea")]
    [InlineData("/x?tier=low&v=ba7816bf8f01cfea", "ba7816bf8f01cfea")]
    [InlineData("/x?v=bridgeidle", null)]
    [InlineData("/x?v=BA7816BF8F01CFEA", null)]
    [InlineData("/x?v=ba7816bf8f01cfe", null)]
    [InlineData("/x?rev=ba7816bf8f01cfea", null)]
    [InlineData("/x", null)]
    public void OnlyAContentVersionNamesTheBytes(string url, string? version) => Assert.Equal(version, ContentVersion.Of(url));

    [Fact]
    public void OtherBytesDoNotMatchTheVersion()
    {
        Assert.True(ContentVersion.Matches("ba7816bf8f01cfea", "abc"u8));
        Assert.False(ContentVersion.Matches("ba7816bf8f01cfea", "abd"u8));
    }
}
