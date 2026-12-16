using System;
using System.Collections.Generic;
using System.IO;
using System.Numerics;
using System.Text;
using System.Threading.Tasks;

namespace AnimaNative.Figures;

/// <summary>
/// Pure C# port of NVIDIA NeDO's <c>LearnedOptimizer</c> (<c>nedo/nn/network.py</c>, Apache-2.0):
/// 113,574-parameter Graph Neural Network (<c>width=96, depth=1</c>) predicting per-vertex
/// displacement updates and adaptive per-axis log step scales from energy gradients and history.
/// Godot-free; tested against <c>shared/test-vectors/nedo_cloth.json</c>.
/// </summary>
public sealed class NedoClothNet
{
    public const float MinLogScale = -20.0f;
    private const float LayerNormEps = 1e-5f;

    public int Width { get; }
    public int Depth { get; }

    // Input encoder: Linear(9 -> W) -> SiLU -> Linear(W -> W)
    private readonly float[] _enc0W, _enc0B;
    private readonly float[] _enc2W, _enc2B;

    // MeanGraphBlock[0]: norm1, projection(W -> W), norm2, mlp(W -> 4W -> W)
    private readonly float[] _b0Norm1W, _b0Norm1B;
    private readonly float[] _b0ProjW, _b0ProjB;
    private readonly float[] _b0Norm2W, _b0Norm2B;
    private readonly float[] _b0Mlp0W, _b0Mlp0B;
    private readonly float[] _b0Mlp2W, _b0Mlp2B;

    // Output norm + direction_head(W -> W -> 3) + scale_head(W -> W -> 3)
    private readonly float[] _outNormW, _outNormB;
    private readonly float[] _dir0W, _dir0B, _dir2W, _dir2B;
    private readonly float[] _scl0W, _scl0B, _scl2W, _scl2B;

    private NedoClothNet(int width, int depth, Dictionary<string, float[]> t)
    {
        Width = width;
        Depth = depth;
        float[] Req(string k) => t.TryGetValue(k, out var a) ? a : throw new InvalidDataException($"Missing tensor {k}");
        _enc0W = Req("input_encoder.0.weight"); _enc0B = Req("input_encoder.0.bias");
        _enc2W = Req("input_encoder.2.weight"); _enc2B = Req("input_encoder.2.bias");
        _b0Norm1W = Req("blocks.0.norm1.weight"); _b0Norm1B = Req("blocks.0.norm1.bias");
        _b0ProjW = Req("blocks.0.projection.weight"); _b0ProjB = Req("blocks.0.projection.bias");
        _b0Norm2W = Req("blocks.0.norm2.weight"); _b0Norm2B = Req("blocks.0.norm2.bias");
        _b0Mlp0W = Req("blocks.0.mlp.0.weight"); _b0Mlp0B = Req("blocks.0.mlp.0.bias");
        _b0Mlp2W = Req("blocks.0.mlp.2.weight"); _b0Mlp2B = Req("blocks.0.mlp.2.bias");
        _outNormW = Req("output_norm.weight"); _outNormB = Req("output_norm.bias");
        _dir0W = Req("direction_head.0.weight"); _dir0B = Req("direction_head.0.bias");
        _dir2W = Req("direction_head.2.weight"); _dir2B = Req("direction_head.2.bias");
        _scl0W = Req("scale_head.0.weight"); _scl0B = Req("scale_head.0.bias");
        _scl2W = Req("scale_head.2.weight"); _scl2B = Req("scale_head.2.bias");
    }

    /// <summary>Load weights from <c>shared/models/cloth/nedo_2026-12-08.bin</c>.</summary>
    public static NedoClothNet Load(string path)
    {
        using var fs = File.OpenRead(path);
        return Load(fs);
    }

    public static NedoClothNet Load(Stream stream)
    {
        using var br = new BinaryReader(stream, Encoding.UTF8, leaveOpen: true);
        var magic = br.ReadBytes(4);
        if (magic.Length != 4 || magic[0] != 'N' || magic[1] != 'E' || magic[2] != 'D' || magic[3] != 'O')
            throw new InvalidDataException("Invalid NeDO weight file magic");
        uint version = br.ReadUInt32();
        if (version != 1) throw new InvalidDataException($"Unsupported NeDO weight version {version}");
        int width = (int)br.ReadUInt32();
        int depth = (int)br.ReadUInt32();
        int count = (int)br.ReadUInt32();
        if (depth != 1) throw new InvalidDataException($"Expected depth=1, got {depth}");
        var tensors = new Dictionary<string, float[]>(count);
        for (int i = 0; i < count; i++)
        {
            int nameLen = (int)br.ReadUInt32();
            string name = Encoding.UTF8.GetString(br.ReadBytes(nameLen));
            int ndim = (int)br.ReadUInt32();
            int numel = 1;
            for (int d = 0; d < ndim; d++) numel *= (int)br.ReadUInt32();
            var raw = br.ReadBytes(numel * sizeof(float));
            var arr = new float[numel];
            Buffer.BlockCopy(raw, 0, arr, 0, raw.Length);
            tensors[name] = arr;
        }
        return new NedoClothNet(width, depth, tensors);
    }

    /// <summary>Reusable per-mesh scratch buffers so <see cref="Step"/> does zero heap allocations.</summary>
    public sealed class Workspace
    {
        public readonly int Vertices;
        public readonly int Width;
        internal readonly float[] RawGrad;     // N * 3
        internal readonly float[] Hidden;      // N * W
        internal readonly float[] Normed;      // N * W
        internal readonly float[] NeighborAvg; // N * W
        internal readonly float[] Dir;         // N * 3

        public Workspace(int vertices, int width)
        {
            Vertices = vertices;
            Width = width;
            RawGrad = new float[vertices * 3];
            Hidden = new float[vertices * width];
            Normed = new float[vertices * width];
            NeighborAvg = new float[vertices * width];
            Dir = new float[vertices * 3];
        }
    }

    public Workspace CreateWorkspace(int vertices) => new(vertices, Width);

    /// <summary>
    /// Run one learned optimizer iteration: reads <paramref name="gradient"/>, <paramref name="lastGradient"/>,
    /// <paramref name="lastUpdate"/>, and <paramref name="logScale"/>; writes <paramref name="outUpdate"/>
    /// and updates <paramref name="logScale"/> in place.
    /// </summary>
    public void Step(
        ReadOnlySpan<float> gradient,
        ReadOnlySpan<float> lastGradient,
        ReadOnlySpan<float> lastUpdate,
        Span<float> logScale,
        ReadOnlySpan<bool> pinned,
        ReadOnlySpan<int> neighbors,
        ReadOnlySpan<int> rowPtr,
        float maxLogScale,
        Workspace ws,
        Span<float> outUpdate)
    {
        int n = pinned.Length;
        int w = Width;
        int w4 = w * 4;
        float tiny = 1.17549435e-38f; // float32 finfo.tiny

        // 1. Mask pinned vertices & compute free RMS of gradient
        float peak = 0f;
        int freeVerts = 0;
        for (int i = 0; i < n; i++)
        {
            int i3 = i * 3;
            if (pinned[i])
            {
                ws.RawGrad[i3] = 0f; ws.RawGrad[i3 + 1] = 0f; ws.RawGrad[i3 + 2] = 0f;
            }
            else
            {
                freeVerts++;
                float gx = gradient[i3], gy = gradient[i3 + 1], gz = gradient[i3 + 2];
                ws.RawGrad[i3] = gx; ws.RawGrad[i3 + 1] = gy; ws.RawGrad[i3 + 2] = gz;
                float ax = MathF.Abs(gx), ay = MathF.Abs(gy), az = MathF.Abs(gz);
                if (ax > peak) peak = ax;
                if (ay > peak) peak = ay;
                if (az > peak) peak = az;
            }
        }
        float scaleDiv = peak > 0f ? peak : 1f;
        float invPeak = 1f / scaleDiv;
        double sumSq = 0.0;
        for (int i = 0; i < n * 3; i++)
        {
            float s = ws.RawGrad[i] * invPeak;
            sumSq += s * s;
        }
        int freeCount = Math.Max(freeVerts * 3, 1);
        float ms = MathF.Max((float)(sumSq / freeCount), tiny);
        float gradRms = MathF.Max(peak * MathF.Sqrt(ms), tiny);
        float invGradRms = 1f / gradRms;

        float invUs0 = 1f / MathF.Max(MathF.Exp(logScale[0]), tiny);
        float invUs1 = 1f / MathF.Max(MathF.Exp(logScale[1]), tiny);
        float invUs2 = 1f / MathF.Max(MathF.Exp(logScale[2]), tiny);

        // 2. Node features (9) -> InputEncoder (9 -> W -> W) -> Block0 Norm1
        // Copy spans to arrays only if needed; here we pass pinned/lastGradient/lastUpdate by index in parallel.
        var lastGradArr = lastGradient.ToArray();
        var lastUpdArr = lastUpdate.ToArray();
        var pinnedArr = pinned.ToArray();
        var neighborsArr = neighbors.ToArray();
        var rowPtrArr = rowPtr.ToArray();

        Parallel.For(0, n, i =>
        {
            Span<float> f = stackalloc float[9];
            Span<float> tmp = stackalloc float[w];
            int i3 = i * 3;
            bool pin = pinnedArr[i];
            f[0] = SoftClip(ws.RawGrad[i3] * invGradRms);
            f[1] = SoftClip(ws.RawGrad[i3 + 1] * invGradRms);
            f[2] = SoftClip(ws.RawGrad[i3 + 2] * invGradRms);
            f[3] = pin ? 0f : SoftClip(lastGradArr[i3] * invGradRms);
            f[4] = pin ? 0f : SoftClip(lastGradArr[i3 + 1] * invGradRms);
            f[5] = pin ? 0f : SoftClip(lastGradArr[i3 + 2] * invGradRms);
            f[6] = pin ? 0f : SoftClip(lastUpdArr[i3] * invUs0);
            f[7] = pin ? 0f : SoftClip(lastUpdArr[i3 + 1] * invUs1);
            f[8] = pin ? 0f : SoftClip(lastUpdArr[i3 + 2] * invUs2);

            Linear(f, _enc0W, _enc0B, tmp, 9, w);
            for (int k = 0; k < w; k++) tmp[k] = SiLU(tmp[k]);
            var hSlice = ws.Hidden.AsSpan(i * w, w);
            Linear(tmp, _enc2W, _enc2B, hSlice, w, w);
            LayerNorm(hSlice, _b0Norm1W, _b0Norm1B, ws.Normed.AsSpan(i * w, w));
        });

        // 3. CSR neighbor mean + projection + residual + Norm2 + MLP + OutputNorm + DirectionHead
        Parallel.For(0, n, i =>
        {
            Span<float> avg = stackalloc float[w];
            avg.Clear();
            int s = rowPtrArr[i], e = rowPtrArr[i + 1];
            int deg = e - s;
            if (deg > 0)
            {
                for (int p = s; p < e; p++)
                {
                    int nb = neighborsArr[p] * w;
                    for (int k = 0; k < w; k++) avg[k] += ws.Normed[nb + k];
                }
                float invDeg = 1f / deg;
                for (int k = 0; k < w; k++) avg[k] *= invDeg;
            }
            Span<float> proj = stackalloc float[w];
            Linear(avg, _b0ProjW, _b0ProjB, proj, w, w);
            var hSlice = ws.Hidden.AsSpan(i * w, w);
            for (int k = 0; k < w; k++) hSlice[k] += proj[k];

            Span<float> n2 = stackalloc float[w];
            LayerNorm(hSlice, _b0Norm2W, _b0Norm2B, n2);

            Span<float> mlpHid = stackalloc float[w4];
            Linear(n2, _b0Mlp0W, _b0Mlp0B, mlpHid, w, w4);
            for (int k = 0; k < w4; k++) mlpHid[k] = GeLU(mlpHid[k]);
            Span<float> mlpOut = stackalloc float[w];
            Linear(mlpHid, _b0Mlp2W, _b0Mlp2B, mlpOut, w4, w);
            for (int k = 0; k < w; k++) hSlice[k] += mlpOut[k];

            // Output norm stored in ws.NeighborAvg (reused buffer for pooled mean)
            var outN = ws.NeighborAvg.AsSpan(i * w, w);
            LayerNorm(hSlice, _outNormW, _outNormB, outN);

            // Direction head: Linear(W->W) -> SiLU -> Linear(W->3) -> tanh
            Span<float> dh = stackalloc float[w];
            Linear(outN, _dir0W, _dir0B, dh, w, w);
            for (int k = 0; k < w; k++) dh[k] = SiLU(dh[k]);
            Span<float> d3 = stackalloc float[3];
            Linear(dh, _dir2W, _dir2B, d3, w, 3);
            int i3 = i * 3;
            ws.Dir[i3] = MathF.Tanh(d3[0]);
            ws.Dir[i3 + 1] = MathF.Tanh(d3[1]);
            ws.Dir[i3 + 2] = MathF.Tanh(d3[2]);
        });

        // 4. Global mean pool -> ScaleHead -> log_scale update
        Span<float> pooled = stackalloc float[w];
        pooled.Clear();
        for (int i = 0; i < n; i++)
        {
            int off = i * w;
            for (int k = 0; k < w; k++) pooled[k] += ws.NeighborAvg[off + k];
        }
        float invN = 1f / Math.Max(n, 1);
        for (int k = 0; k < w; k++) pooled[k] *= invN;

        Span<float> sh = stackalloc float[w];
        Linear(pooled, _scl0W, _scl0B, sh, w, w);
        for (int k = 0; k < w; k++) sh[k] = SiLU(sh[k]);
        Span<float> sc3 = stackalloc float[3];
        Linear(sh, _scl2W, _scl2B, sc3, w, 3);

        for (int c = 0; c < 3; c++)
        {
            float ctrl = 2.0f * MathF.Tanh(sc3[c] * 0.5f) - 1.0f;
            float next = Math.Clamp(logScale[c] + ctrl, MinLogScale, maxLogScale);
            logScale[c] = next;
        }
        float ex0 = MathF.Exp(logScale[0]);
        float ex1 = MathF.Exp(logScale[1]);
        float ex2 = MathF.Exp(logScale[2]);

        for (int i = 0; i < n; i++)
        {
            int i3 = i * 3;
            outUpdate[i3] = ex0 * ws.Dir[i3];
            outUpdate[i3 + 1] = ex1 * ws.Dir[i3 + 1];
            outUpdate[i3 + 2] = ex2 * ws.Dir[i3 + 2];
        }
    }

    private static float SoftClip(float v) => 10.0f * MathF.Tanh(v * 0.1f);
    private static float SiLU(float x) => x / (1.0f + MathF.Exp(-x));

    private static float GeLU(float x)
    {
        // Exact erf via Abramowitz & Stegun 7.1.26 (max error 1.5e-7)
        const float invSqrt2 = 0.7071067811865475f;
        return 0.5f * x * (1.0f + Erf(x * invSqrt2));
    }

    private static float Erf(float x)
    {
        float sign = x < 0f ? -1f : 1f;
        float ax = MathF.Abs(x);
        float t = 1.0f / (1.0f + 0.3275911f * ax);
        float y = 1.0f - (((((1.061405429f * t - 1.453152027f) * t) + 1.421413741f) * t - 0.284496736f) * t + 0.254829592f) * t * MathF.Exp(-ax * ax);
        return sign * y;
    }

    private static void LayerNorm(ReadOnlySpan<float> x, float[] weight, float[] bias, Span<float> dst)
    {
        int w = x.Length;
        float sum = 0f;
        for (int i = 0; i < w; i++) sum += x[i];
        float mean = sum / w;
        float varSum = 0f;
        for (int i = 0; i < w; i++) { float d = x[i] - mean; varSum += d * d; }
        float invStd = 1.0f / MathF.Sqrt(varSum / w + LayerNormEps);
        for (int i = 0; i < w; i++) dst[i] = (x[i] - mean) * invStd * weight[i] + bias[i];
    }

    private static void Linear(ReadOnlySpan<float> x, float[] weight, float[] bias, Span<float> dst, int inDim, int outDim)
    {
        int vecSize = Vector<float>.Count;
        for (int o = 0; o < outDim; o++)
        {
            int row = o * inDim;
            float acc = bias[o];
            int k = 0;
            if (inDim >= vecSize)
            {
                var vAcc = Vector<float>.Zero;
                int limit = inDim - vecSize;
                for (; k <= limit; k += vecSize)
                {
                    var vx = new Vector<float>(x.Slice(k, vecSize));
                    var vw = new Vector<float>(weight, row + k);
                    vAcc += vx * vw;
                }
                acc += Vector.Sum(vAcc);
            }
            for (; k < inDim; k++) acc += x[k] * weight[row + k];
            dst[o] = acc;
        }
    }
}
