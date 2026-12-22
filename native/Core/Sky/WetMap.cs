using System;
using System.Collections.Generic;

namespace AnimaNative.Sky;

/// <summary>
/// The map the ground reads its rain and wetness from (contract § A17d): a grid over the reach of the zones whose weather is
/// not the world's, one texel per metre and at most <see cref="MaxTexels"/> a side. Each texel keeps the shares of its centre,
/// worked out once per zone list (<see cref="Of"/>, safe on a worker thread); <see cref="Fill"/> only weighs the sources'
/// values of the moment with them. Outside the map the world's values hold.
/// </summary>
public sealed class WetMap
{
    public const int MaxTexels = 512;

    public double OriginX { get; }
    public double OriginZ { get; }
    public double TexelM { get; }
    public int Cols { get; }
    public int Rows { get; }
    public double WidthM => Cols * TexelM;
    public double DepthM => Rows * TexelM;

    /// <summary>The sources: 0 = the world (null), then the payload's zones in their order.</summary>
    private readonly AtmosphereZone?[] _sources;
    /// <summary>Texel i has the entries _start[i] … _start[i + 1] of _source / _share.</summary>
    private readonly int[] _start;
    private readonly ushort[] _source;
    private readonly float[] _share;
    private readonly byte[] _bytes;
    /// <summary>The bytes of the last <see cref="Fill"/>.</summary>
    public ReadOnlySpan<byte> Bytes => _bytes;
    private readonly (double Rain, double Wetness)[] _filled;
    private bool _everFilled;

    private WetMap(AtmosphereZones zones, double minX, double minZ, double maxX, double maxZ)
    {
        double width = maxX - minX, depth = maxZ - minZ;
        (OriginX, OriginZ) = (minX, minZ);
        TexelM = Math.Max(1, Math.Max(width, depth) / MaxTexels);
        // A rounding must not add a texel to an even size.
        int Count(double m) => Math.Clamp((int)Math.Ceiling(m / TexelM - 1e-6), 1, MaxTexels);
        (Cols, Rows) = (Count(width), Count(depth));
        _sources = new AtmosphereZone?[zones.Zones.Count + 1];
        for (int i = 0; i < zones.Zones.Count; i++) _sources[i + 1] = zones.Zones[i];
        _filled = new (double, double)[_sources.Length];
        _bytes = new byte[Cols * Rows * 2];
        _start = new int[Cols * Rows + 1];
        var source = new List<ushort>(Cols * Rows);
        var share = new List<float>(Cols * Rows);
        for (int j = 0, texel = 0; j < Rows; j++)
            for (int i = 0; i < Cols; i++)
            {
                var s = zones.SharesAt(OriginX + (i + 0.5) * TexelM, OriginZ + (j + 0.5) * TexelM);
                if (s.World > 0)
                {
                    source.Add(0);
                    share.Add((float)s.World);
                }
                for (int k = 0; k < s.Zones.Count; k++)
                {
                    source.Add((ushort)(s.Zones[k].Zone + 1));
                    share.Add((float)s.Zones[k].Share);
                }
                _start[++texel] = source.Count;
            }
        (_source, _share) = (source.ToArray(), share.ToArray());
    }

    /// <summary>The map over the zones <paramref name="which"/> (<see cref="ZoneWeather.Apart"/>), null for none.</summary>
    public static WetMap? Of(AtmosphereZones zones, IReadOnlyList<int> which)
    {
        if (which.Count == 0) return null;
        double minX = double.PositiveInfinity, minZ = double.PositiveInfinity, maxX = double.NegativeInfinity, maxZ = double.NegativeInfinity;
        for (int i = 0; i < which.Count; i++)
        {
            var r = zones.Reach(which[i]);
            (minX, minZ) = (Math.Min(minX, r.MinX), Math.Min(minZ, r.MinZ));
            (maxX, maxZ) = (Math.Max(maxX, r.MaxX), Math.Max(maxZ, r.MaxZ));
        }
        return new WetMap(zones, minX, minZ, maxX, maxZ);
    }

    /// <summary>Two bytes a texel, row by row: wetness, rain (0 with <paramref name="rain"/> false). The same array every time.</summary>
    public byte[] Fill(ZoneWeather weather, double t, bool rain = true)
    {
        var (rains, wets) = (new float[_sources.Length], new float[_sources.Length]);
        for (int i = 0; i < _sources.Length; i++)
        {
            _filled[i] = weather.Of(_sources[i], t);
            rains[i] = rain ? (float)_filled[i].Rain * 255 : 0;
            wets[i] = (float)_filled[i].Wetness * 255;
        }
        _everFilled = true;
        for (int texel = 0, k = 0; texel < _start.Length - 1; texel++)
        {
            float r = 0.5f, w = 0.5f;
            int end = _start[texel + 1];
            if (end - k == 1)
            {
                // One source is the whole share: most of a map.
                r += rains[_source[k]];
                w += wets[_source[k++]];
            }
            else
                for (; k < end; k++)
                {
                    r += _share[k] * rains[_source[k]];
                    w += _share[k] * wets[_source[k]];
                }
            _bytes[2 * texel] = (byte)w;
            _bytes[2 * texel + 1] = (byte)r;
        }
        return _bytes;
    }

    /// <summary>The largest change of a source's rain or wetness since the last <see cref="Fill"/>, ∞ before the first.</summary>
    public double Moved(ZoneWeather weather, double t)
    {
        if (!_everFilled) return double.PositiveInfinity;
        double most = 0;
        for (int i = 0; i < _sources.Length; i++)
        {
            var v = weather.Of(_sources[i], t);
            most = Math.Max(most, Math.Max(Math.Abs(v.Rain - _filled[i].Rain), Math.Abs(v.Wetness - _filled[i].Wetness)));
        }
        return most;
    }
}
