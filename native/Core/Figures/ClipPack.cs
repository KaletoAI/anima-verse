using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using Json = AnimaNative.World.Json;

namespace AnimaNative.Figures;

/// <summary>All library clips in one download (<c>GET /assets/animation-pack</c>, layout in app/core/clip_pack.py):
/// 8 bytes magic, the index length (uint32, little endian), the index <c>{clips: [{url, offset, length}]}</c> with the
/// listing's own addresses, then the files; <c>offset</c> counts from the end of the index.</summary>
public sealed class ClipPack
{
    private static readonly byte[] Magic = "ANIMAPK1"u8.ToArray();
    private readonly byte[] _data;
    private readonly Dictionary<string, (int At, int Length)> _clips = new(StringComparer.Ordinal);

    private ClipPack(byte[] data) => _data = data;

    public int Count => _clips.Count;

    /// <exception cref="InvalidDataException">not a pack, or one whose index points outside the file</exception>
    public static ClipPack Read(byte[] data)
    {
        int head = Magic.Length + 4;
        if (data.Length < head || !data.AsSpan(0, Magic.Length).SequenceEqual(Magic)) throw new InvalidDataException("not a clip pack");
        uint index = BinaryPrimitives.ReadUInt32LittleEndian(data.AsSpan(Magic.Length));
        if (index > data.Length - head) throw new InvalidDataException("the clip pack ends inside its index");
        long body = head + index;
        var pack = new ClipPack(data);
        try
        {
            using var doc = JsonDocument.Parse(data.AsMemory(head, (int)index));
            foreach (var c in Json.Arr(doc.RootElement, "clips"))
            {
                long offset = c.GetProperty("offset").GetInt64(), length = c.GetProperty("length").GetInt64();
                if (offset < 0 || length < 0 || offset > data.Length - body || length > data.Length - body - offset)
                    throw new InvalidDataException("a clip lies outside the pack");
                pack._clips[c.GetProperty("url").GetString() ?? ""] = ((int)(body + offset), (int)length);
            }
        }
        catch (Exception e) when (e is JsonException or InvalidOperationException or KeyNotFoundException or FormatException)
        {
            throw new InvalidDataException("the clip pack's index is not readable", e);
        }
        return pack;
    }

    /// <summary>The bytes of the clip listed under <paramref name="url"/>, null when the pack does not hold it.</summary>
    public byte[]? Clip(string url)
        => _clips.TryGetValue(url, out var at) ? _data.AsSpan(at.At, at.Length).ToArray() : null;

    /// <summary>The pack is worth its download when more than half of the library is missing; fewer clips are fetched one
    /// by one, so a changed clip never brings the whole library again.</summary>
    public static bool Worth(int missing, int listed) => missing * 2 > listed;
}
