using System;
using System.Collections.Generic;
using Godot;

namespace AnimaNative.World;

/// <summary>One lamp glow: where it is, how large, and what the last frame showed of it.</summary>
public sealed class Halo
{
    public Vector3 Position { get; internal set; }
    /// <summary>The edge of its square, 2 · glow_m.</summary>
    public float SizeM { get; internal init; }
    public bool Visible { get; internal set; }
    /// <summary>The lamp's colour (sRGB) and the glow's opacity.</summary>
    public Color Colour { get; internal set; }
}

/// <summary>
/// The lamp glows as MultiMeshes: additive billboards with their own colour, one draw per <see cref="CellM"/> cube of the
/// world instead of one per glow (review 2026-12-25). A cube, not one batch for the whole world: transparent things are sorted by the
/// middle of their box, and a glow must stay in its place before or behind the glass and the water around it; a cube
/// out of view is not drawn either.
/// </summary>
internal sealed class HaloBatches
{
    public const float CellM = 16f;
    /// <summary>Floats per instance: a 3 × 4 transform and a colour.</summary>
    public const int Stride = 16;

    internal sealed class Batch
    {
        public required MultiMeshInstance3D Node { get; init; }
        public readonly List<Halo> Shown = new();
        public float[] Buffer = Array.Empty<float>();
        public bool Alive;
        /// <summary>Glows it draws now.</summary>
        public int Count;
    }

    private readonly Node3D _parent;
    private readonly Dictionary<Vector3I, Batch> _batches = new();
    private static StandardMaterial3D? _material;
    private static QuadMesh? _quad;

    public HaloBatches(Node3D parent) => _parent = parent;

    public IReadOnlyDictionary<Vector3I, Batch> Batches => _batches;

    public static Vector3I CellOf(Vector3 at) => (Vector3I)(at / CellM).Floor();

    /// <summary>One frame: draw the visible glows of <paramref name="halos"/>; a cube without a glow any more goes.</summary>
    public void Draw(IEnumerable<Halo> halos)
    {
        foreach (var b in _batches.Values) { b.Shown.Clear(); b.Alive = false; }
        foreach (var halo in halos)
        {
            var cell = CellOf(halo.Position);
            bool shown = halo.Visible && halo.Colour.A > 0;
            if (!_batches.TryGetValue(cell, out var batch))
            {
                if (!shown) continue;
                _batches[cell] = batch = new Batch { Node = NewNode(cell) };
                _parent.AddChild(batch.Node);
            }
            batch.Alive = true;
            if (shown) batch.Shown.Add(halo);
        }
        foreach (var (cell, batch) in _batches)
        {
            if (batch.Alive) { Upload(batch); continue; }
            batch.Node.QueueFree();
            _batches.Remove(cell);
        }
    }

    private static void Upload(Batch batch)
    {
        var shown = batch.Shown;
        var mm = batch.Node.Multimesh;
        bool changed = batch.Count != shown.Count;
        if (batch.Buffer.Length < shown.Count * Stride)
        {
            int capacity = 4;
            while (capacity < shown.Count) capacity *= 2;
            mm.InstanceCount = capacity;
            batch.Buffer = new float[capacity * Stride];
            changed = true;
        }
        void Set(int at, float value)
        {
            if (batch.Buffer[at] == value) return;
            batch.Buffer[at] = value;
            changed = true;
        }
        Aabb? box = null;
        for (int i = 0; i < shown.Count; i++)
        {
            var h = shown[i];
            int o = i * Stride;
            Set(o, h.SizeM); Set(o + 3, h.Position.X);
            Set(o + 5, h.SizeM); Set(o + 7, h.Position.Y);
            Set(o + 10, h.SizeM); Set(o + 11, h.Position.Z);
            // An instance colour is used as it is: linear, what a material's colour becomes on its way to the shader.
            var c = h.Colour.SrgbToLinear();
            Set(o + 12, c.R); Set(o + 13, c.G); Set(o + 14, c.B); Set(o + 15, c.A);
            // The square turns to the camera: its corners reach half its diagonal in every direction.
            float r = h.SizeM * 0.7072f;
            var own = new Aabb(h.Position - new Vector3(r, r, r), new Vector3(2 * r, 2 * r, 2 * r));
            box = box is { } sum ? sum.Merge(own) : own;
        }
        if (!changed) return;
        batch.Count = shown.Count;
        if (shown.Count > 0)
        {
            mm.Buffer = batch.Buffer;
            batch.Node.CustomAabb = box!.Value;
        }
        mm.VisibleInstanceCount = shown.Count;
        batch.Node.Visible = shown.Count > 0;
    }

    private static MultiMeshInstance3D NewNode(Vector3I cell) => new()
    {
        Name = $"Halos_{cell.X}_{cell.Y}_{cell.Z}",
        Multimesh = new MultiMesh
        {
            TransformFormat = MultiMesh.TransformFormatEnum.Transform3D, UseColors = true, VisibleInstanceCount = 0,
            Mesh = _quad ??= new QuadMesh { Size = Vector2.One },
        },
        MaterialOverride = _material ??= Look(),
        CastShadow = GeometryInstance3D.ShadowCastingSetting.Off,
    };

    /// <summary>The halo look: the shared radial map, additive, unshaded, a billboard, no depth write (SpriteMaterial).</summary>
    private static StandardMaterial3D Look() => new()
    {
        ShadingMode = BaseMaterial3D.ShadingModeEnum.Unshaded,
        BillboardMode = BaseMaterial3D.BillboardModeEnum.Enabled,
        // The size is the instance's scale, which a billboard drops unless told to keep it.
        BillboardKeepScale = true,
        VertexColorUseAsAlbedo = true,
        Transparency = BaseMaterial3D.TransparencyEnum.Alpha,
        BlendMode = BaseMaterial3D.BlendModeEnum.Add,
        DepthDrawMode = BaseMaterial3D.DepthDrawModeEnum.Disabled,
        AlbedoTexture = PropLightPool.HaloTexture(),
        CullMode = BaseMaterial3D.CullModeEnum.Disabled,
    };
}
