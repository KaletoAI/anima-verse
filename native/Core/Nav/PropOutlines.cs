using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;
using System.Threading.Tasks;
using AnimaNative.Overview;
using AnimaNative.Scene;

namespace AnimaNative.Nav;

/// <summary>
/// The triangles of one mesh in its own units, read once per model (on the worker that parses its GLB) and never changed.
/// </summary>
public sealed class MeshFaces
{
    /// <summary>x, y, z per vertex.</summary>
    public float[] Xyz { get; }
    /// <summary>Three vertex numbers per triangle.</summary>
    public int[] Indices { get; }
    public int Triangles => Indices.Length / 3;
    /// <summary>The eight corners of the mesh's box: they decide whether two placements show the same thing.</summary>
    internal Vec3[] Corners { get; }

    public MeshFaces(float[] xyz, int[] indices)
    {
        Xyz = xyz;
        Indices = indices;
        float x0 = float.PositiveInfinity, y0 = x0, z0 = x0, x1 = float.NegativeInfinity, y1 = x1, z1 = x1;
        for (int i = 0; i + 2 < xyz.Length; i += 3)
        {
            x0 = Math.Min(x0, xyz[i]); x1 = Math.Max(x1, xyz[i]);
            y0 = Math.Min(y0, xyz[i + 1]); y1 = Math.Max(y1, xyz[i + 1]);
            z0 = Math.Min(z0, xyz[i + 2]); z1 = Math.Max(z1, xyz[i + 2]);
        }
        Corners = new Vec3[8];
        for (int i = 0; i < 8; i++) Corners[i] = new Vec3((i & 1) == 0 ? x0 : x1, (i & 2) == 0 ? y0 : y1, (i & 4) == 0 ? z0 : z1);
    }
}

/// <summary>One mesh of a placed model and its way into the model's own frame (metres, y up, x along the placement's yaw).</summary>
public readonly record struct FacePart(MeshFaces Faces, Mat3 Linear, Vec3 Offset)
{
    public Vec3 Map(Vec3 v)
    {
        var r = Linear.Apply(v);
        return new Vec3(r.X + Offset.X, r.Y + Offset.Y, r.Z + Offset.Z);
    }
}

/// <summary>
/// The navigation outlines of the furniture, computed once per model: a <see cref="PropFootprint"/> in the model's own frame
/// (its yaw, its place and its storey taken out) for the walking band as the model sees it. Twenty equal chairs are one
/// computation, whatever their yaw; the caller moves the result with <see cref="PropFootprint.Placed"/>. A placement that
/// differs in scale, orientation or height over the floor by more than <see cref="ToleranceM"/> is its own outline.
/// A large model is rastered on a worker (<see cref="Outline.Ready"/> tells when it is done); a small one (a stand-in box)
/// at once. Not thread-safe itself: one thread asks. Hand derivations: tests/PropOutlinesTests.cs.
/// </summary>
public sealed class PropOutlines
{
    /// <summary>Two placements whose mesh boxes and bands agree to this (m) share an outline; far below the raster cell.</summary>
    public const double ToleranceM = 1e-3;
    /// <summary>Up to this many triangles the raster costs less than the way to a worker and back.</summary>
    public const int InlineTriangles = 256;
    /// <summary>Outlines remembered per model; the oldest goes (a placement keeps the one it holds).</summary>
    public const int MaxPerModel = 64;

    /// <summary>One model's outline in its own frame, perhaps still being computed.</summary>
    public sealed class Outline
    {
        internal Outline(Task<PropFootprint.Result?> done) => Done = done;
        /// <summary>Ends when the outline is there; faulted when the computation failed.</summary>
        public Task<PropFootprint.Result?> Done { get; }
        public bool Ready => Done.IsCompleted;
        /// <summary>Null: nothing of the model reaches into the band — or not ready, or failed.</summary>
        public PropFootprint.Result? Value => Done.IsCompletedSuccessfully ? Done.Result : null;
    }

    private sealed record Entry(MeshFaces[] Faces, Vec3[] Corners, double Low, double High, Outline Outline);

    /// <summary>By the model's first mesh, so the outlines go when the model's triangles go.</summary>
    private readonly ConditionalWeakTable<MeshFaces, List<Entry>> _byModel = new();
    private readonly Func<Func<PropFootprint.Result?>, Task<PropFootprint.Result?>> _worker;

    /// <summary>How many outlines were computed (or started).</summary>
    public int Computations { get; private set; }

    /// <param name="worker">Where a large model is rastered; default the thread pool.</param>
    public PropOutlines(Func<Func<PropFootprint.Result?>, Task<PropFootprint.Result?>>? worker = null)
        => _worker = worker ?? Task.Run;

    /// <summary>
    /// The outline of the model made of <paramref name="parts"/> (at least one) for the band <paramref name="low"/> …
    /// <paramref name="high"/>, both in the model's frame.
    /// </summary>
    public Outline Of(IReadOnlyList<FacePart> parts, double low, double high)
    {
        var own = new List<FacePart>(parts.Count);
        var corners = new List<Vec3>(8 * parts.Count);
        foreach (var part in parts)
        {
            var box = part.Faces.Corners.Select(part.Map).ToArray();
            bool twice = false;   // a hidden copy of a mesh at the same place adds nothing
            for (int i = 0; i < own.Count && !twice; i++)
                twice = ReferenceEquals(own[i].Faces, part.Faces) && Same(corners, 8 * i, box);
            if (twice) continue;
            own.Add(part);
            corners.AddRange(box);
        }

        var known = _byModel.GetOrCreateValue(own[0].Faces);
        foreach (var e in known)
            if (Math.Abs(e.Low - low) <= ToleranceM && Math.Abs(e.High - high) <= ToleranceM && e.Faces.Length == own.Count
                && !own.Where((p, i) => !ReferenceEquals(p.Faces, e.Faces[i])).Any() && Same(corners, 0, e.Corners))
                return e.Outline;

        Computations++;
        PropFootprint.Result? Work() => PropFootprint.InOwnFrame(own, low, high);
        var outline = new Outline(own.Sum(p => p.Faces.Triangles) <= InlineTriangles ? Task.FromResult(Work()) : _worker(Work));
        if (known.Count >= MaxPerModel) known.RemoveAt(0);
        known.Add(new Entry(own.Select(p => p.Faces).ToArray(), corners.ToArray(), low, high, outline));
        return outline;
    }

    private static bool Same(IReadOnlyList<Vec3> all, int from, Vec3[] want)
    {
        if (all.Count - from < want.Length) return false;
        for (int i = 0; i < want.Length; i++)
        {
            Vec3 a = all[from + i], b = want[i];
            if (!(Math.Abs(a.X - b.X) <= ToleranceM && Math.Abs(a.Y - b.Y) <= ToleranceM && Math.Abs(a.Z - b.Z) <= ToleranceM)) return false;
        }
        return true;
    }
}
