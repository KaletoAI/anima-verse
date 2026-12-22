using System;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;

namespace AnimaNative.Gltf;

/// <summary>
/// Paket 5 stage 4: backdrop buildings carry the SAME textures in every file (byte-equal images, untinted), so forty
/// houses would decode and hold them forty times. <see cref="Strip"/> names every glTF material by its content (its JSON
/// with the images' hashes in place of the texture indices) and takes the textures off the materials already known —
/// before the import, so nothing is decoded twice; the caller puts the known material back on the imported mesh.
/// </summary>
public static class GlbShare
{
    private static readonly string[] Slots = { "normalTexture", "occlusionTexture", "emissiveTexture" };
    private static readonly string[] PbrSlots = { "baseColorTexture", "metallicRoughnessTexture" };

    /// <summary>The GLB without the textures of the known materials, and the content key of every material in glTF
    /// order. The input comes back unchanged when it has no material to strip.</summary>
    public static (byte[] Glb, string[] Keys) Strip(byte[] glb, Func<string, bool> known)
    {
        var (json, bin) = Split(glb);
        var root = JsonNode.Parse(json)!.AsObject();
        if (root["materials"] is not JsonArray materials) return (glb, Array.Empty<string>());
        var coloured = new HashSet<int>();
        foreach (var mesh in root["meshes"] as JsonArray ?? new JsonArray())
            foreach (var p in mesh!["primitives"]!.AsArray())
                if (p!["material"] is { } m && p["attributes"]?["COLOR_0"] is not null) coloured.Add((int)m);
        var hashes = new Dictionary<int, string>();
        var keys = new string[materials.Count];
        var used = new SortedDictionary<int, List<JsonObject>>();
        bool stripped = false;
        for (int i = 0; i < materials.Count; i++)
        {
            var material = materials[i]!.AsObject();
            var named = (JsonObject)material.DeepClone();
            foreach (var slot in TextureSlots(named)) slot["index"] = Hash(root, bin, (int)slot["index"]!, hashes);
            keys[i] = named.ToJsonString() + (coloured.Contains(i) ? "|c" : "");
            if (known(keys[i]))
            {
                foreach (var name in Slots) stripped |= material.Remove(name);
                if (material["pbrMetallicRoughness"] is JsonObject pbr)
                    foreach (var name in PbrSlots) stripped |= pbr.Remove(name);
            }
            foreach (var slot in TextureSlots(material))
            {
                int texture = (int)slot["index"]!;
                if (!used.TryGetValue(texture, out var list)) used[texture] = list = new();
                list.Add(slot);
            }
        }
        if (!stripped) return (glb, keys);
        // The importer decodes every image listed, used or not: list only those still used.
        var images = new JsonArray();
        var textures = new JsonArray();
        foreach (var (texture, slots) in used)
        {
            var entry = (JsonObject)root["textures"]![texture]!.DeepClone();
            images.Add(root["images"]![(int)entry["source"]!]!.DeepClone());
            entry["source"] = images.Count - 1;
            foreach (var slot in slots) slot["index"] = textures.Count;
            textures.Add(entry);
        }
        root.Remove("images");
        root.Remove("textures");
        if (images.Count > 0) { root["images"] = images; root["textures"] = textures; }
        return (Join(Encoding.UTF8.GetBytes(root.ToJsonString()), bin), keys);
    }

    private static IEnumerable<JsonObject> TextureSlots(JsonObject material)
    {
        foreach (var name in Slots)
            if (material[name] is JsonObject slot) yield return slot;
        if (material["pbrMetallicRoughness"] is JsonObject pbr)
            foreach (var name in PbrSlots)
                if (pbr[name] is JsonObject slot) yield return slot;
    }

    private static string Hash(JsonObject root, ReadOnlyMemory<byte> bin, int texture, Dictionary<int, string> done)
    {
        if (done.TryGetValue(texture, out var hash)) return hash;
        var image = root["images"]![(int)root["textures"]![texture]!["source"]!]!;
        if (image["bufferView"] is not { } at) return done[texture] = "uri:" + image["uri"];
        var view = root["bufferViews"]![(int)at]!;
        int offset = view["byteOffset"] is { } o ? (int)o : 0;
        return done[texture] = Convert.ToHexString(SHA256.HashData(bin.Span.Slice(offset, (int)view["byteLength"]!)));
    }

    private static (byte[] Json, ReadOnlyMemory<byte> Bin) Split(byte[] glb)
    {
        if (glb.Length < 20 || BitConverter.ToUInt32(glb, 0) != 0x46546C67) throw new InvalidOperationException("not a GLB");
        int json = BitConverter.ToInt32(glb, 12);
        int bin = 20 + json;
        return (glb.AsSpan(20, json).ToArray(),
                bin + 8 <= glb.Length ? glb.AsMemory(bin + 8, BitConverter.ToInt32(glb, bin)) : ReadOnlyMemory<byte>.Empty);
    }

    private static byte[] Join(byte[] json, ReadOnlyMemory<byte> bin)
    {
        int padded = (json.Length + 3) & ~3;
        var glb = new byte[20 + padded + 8 + bin.Length];
        BitConverter.TryWriteBytes(glb.AsSpan(0), 0x46546C67u);
        BitConverter.TryWriteBytes(glb.AsSpan(4), 2u);
        BitConverter.TryWriteBytes(glb.AsSpan(8), (uint)glb.Length);
        BitConverter.TryWriteBytes(glb.AsSpan(12), (uint)padded);
        BitConverter.TryWriteBytes(glb.AsSpan(16), 0x4E4F534Au);
        json.CopyTo(glb, 20);
        glb.AsSpan(20 + json.Length, padded - json.Length).Fill((byte)' ');
        BitConverter.TryWriteBytes(glb.AsSpan(20 + padded), (uint)bin.Length);
        BitConverter.TryWriteBytes(glb.AsSpan(24 + padded), 0x004E4942u);
        bin.Span.CopyTo(glb.AsSpan(28 + padded));
        return glb;
    }
}
