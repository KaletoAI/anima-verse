using System;
using System.Security.Cryptography;

namespace AnimaNative.Cache;

/// <summary>The content version in an asset address: the server's <c>content_version</c> (http_files.py), the first 16
/// hex digits of the file's SHA-256 in <c>?v=</c>. An address that carries one names its bytes, so what was made of them
/// before can be found without reading them; whether bytes that came for it ARE those is checked with
/// <see cref="Matches"/> (an old address answers with the file of today).</summary>
public static class ContentVersion
{
    private const int Digits = 16;

    /// <summary>The content version of <paramref name="url"/>; null when its <c>v</c> is missing or something else.</summary>
    public static string? Of(string url)
    {
        int q = url.IndexOf('?');
        if (q < 0) return null;
        foreach (var part in url[(q + 1)..].Split('&'))
            if (part.StartsWith("v=", StringComparison.Ordinal))
            {
                var v = part[2..];
                if (v.Length != Digits) return null;
                foreach (char c in v)
                    if (c is not (>= '0' and <= '9' or >= 'a' and <= 'f')) return null;
                return v;
            }
        return null;
    }

    public static bool Matches(string version, ReadOnlySpan<byte> body)
        => Convert.ToHexString(SHA256.HashData(body)).AsSpan(0, Digits).Equals(version, StringComparison.OrdinalIgnoreCase);
}
