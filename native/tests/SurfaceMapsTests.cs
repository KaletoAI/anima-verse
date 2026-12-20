using System;
using System.Linq;
using AnimaNative.Ground;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Hand-derived tests for PBR surface maps on the ground (<see cref="GroundDetailMath.ReliefFromMaps"/> and
/// <see cref="GroundDetailMath.ApplyAo"/>).
/// </summary>
public class SurfaceMapsTests
{
    [Fact]
    public void ReliefFromMaps_FlatNormalAndUniformOrm()
    {
        // Hand derivation:
        //   Flat 8-bit OpenGL normal = (128, 128, 255), uniform ORM = (255, 180, 5, 255) → meanRough = 180.
        //   R = normal.R unchanged = 128.
        //   G = 255 − normal.G = 255 − 128 = 127 (inverting [0..255] maps 128 to 127, not 128).
        //   B = EncodeSigned((180 − 180) / 255 · 4) = EncodeSigned(0) = 128.
        //   A = 255.
        //   Expected per texel: (128, 127, 128, 255).
        const int n = 4;
        var normal = Enumerable.Repeat(new byte[] { 128, 128, 255, 255 }, n * n).SelectMany(p => p).ToArray();
        var orm = Enumerable.Repeat(new byte[] { 255, 180, 5, 255 }, n * n).SelectMany(p => p).ToArray();

        var relief = GroundDetailMath.ReliefFromMaps(normal, orm, n);
        Assert.Equal(n * n * 4, relief.Length);
        Assert.All(relief.Chunk(4), p => Assert.Equal(new byte[] { 128, 127, 128, 255 }, p));
    }

    [Fact]
    public void ReliefFromMaps_SignAgreesWithBakeReliefOnDownwardRowSlope()
    {
        // Sign agreement along +v (rows running DOWN the image = world +z):
        //   8×8 tileable grey field whose row byte values v(y) for y = 0..7 are [100, 108, 116, 124, 132, 140, 124, 108],
        //   increasing down the rows in the middle rows y = 1..5 (and wrapping smoothly back over y = 6, 7, 0).
        //
        //   1) BakeRelief at middle row y = 3 (neighbours y = 2 → 116, y = 4 → 132; constant across columns so gx = 0):
        //      Rec. 709 Luma(v, v, v) = (0.2126 + 0.7152 + 0.0722) · v / 255 = v / 255.
        //      Sobel gy = (1 + 2 + 1) · (132 − 116) / 255 / 8 = 4 · 16 / (255 · 8) = 8 / 255 > 0.
        //      ny = −gy · BakeGain = −6 · 8 / 255 = −48 / 255 = −0.18823529; len = √(1 + (48/255)²) = 1.0175617.
        //      ny / len = −0.1849866 → EncodeSigned = 128 + round(−0.1849866 · 127) = 128 − 23 = 105 < 128.
        //      (Same step Δv = +16 across y = 2..4 gives G = 105 < 128 across rows y = 2, 3, 4.)
        //
        //   2) OpenGL (Y+ up the image) normal map of a height field increasing down the rows:
        //      ∂h/∂y_down > 0 ⇔ ∂h/∂y_up < 0, so n_opengl ∝ (−∂h/∂x, −∂h/∂y_up, 1) has positive Y (green > 128).
        //      Take green = 200 at those middle rows (R = 128):
        //      ReliefFromMaps gives G = 255 − 200 = 55 < 128.
        //
        //   Both paths encode G < 128 and tilt the world normal toward −Z (away from the uphill +Z slope).
        const int n = 8;
        byte[] rowValues = { 100, 108, 116, 124, 132, 140, 124, 108 };
        var lumaField = new byte[n * n * 4];
        var glNormal = new byte[n * n * 4];
        var orm = new byte[n * n * 4];
        for (int y = 0; y < n; y++)
        for (int x = 0; x < n; x++)
        {
            int o = 4 * (y * n + x);
            byte v = rowValues[y];
            lumaField[o] = lumaField[o + 1] = lumaField[o + 2] = v;
            lumaField[o + 3] = 255;

            bool middleIncreasing = y is >= 2 and <= 4;
            glNormal[o] = 128;
            glNormal[o + 1] = middleIncreasing ? (byte)200 : (byte)128;
            glNormal[o + 2] = 255;
            glNormal[o + 3] = 255;

            orm[o] = 255;
            orm[o + 1] = 128;
            orm[o + 2] = 0;
            orm[o + 3] = 255;
        }

        var baked = GroundDetailMath.BakeRelief(lumaField, n);
        var mapped = GroundDetailMath.ReliefFromMaps(glNormal, orm, n);

        for (int y = 2; y <= 4; y++)
        for (int x = 0; x < n; x++)
        {
            int o = 4 * (y * n + x);
            Assert.Equal(128, baked[o]);
            Assert.Equal(105, baked[o + 1]);
            Assert.True(baked[o + 1] < 128);

            Assert.Equal(128, mapped[o]);
            Assert.Equal(55, mapped[o + 1]);
            Assert.True(mapped[o + 1] < 128);

            var nBaked = GroundDetailMath.ReliefNormal((0, 1, 0), baked[o], baked[o + 1]);
            var nMapped = GroundDetailMath.ReliefNormal((0, 1, 0), mapped[o], mapped[o + 1]);
            Assert.True(nBaked.Z < 0);
            Assert.True(nMapped.Z < 0);
        }
    }

    [Fact]
    public void ReliefFromMaps_RoughnessOffsetFromOrmGreen()
    {
        // Hand derivation on a 2×2 ORM slice (4 texels):
        //   Choose orm.G = [192, 144, 112, 64] → sum = 512, meanRough = 512 / 4 = 128 (exact).
        //   Vary orm.R and orm.B across texels to confirm only orm.G drives roughness.
        //
        //   • Texel 0 (G = 192, +64 above mean):
        //     (192 − 128) / 255 · 4 = 64 / 255 · 4 = 256 / 255 = 1.0039216 → clamped to +1 → EncodeSigned(1) = 255.
        //   • Texel 1 (G = 144, +16 above mean):
        //     (144 − 128) / 255 · 4 = 16 / 255 · 4 = 64 / 255 = 0.25098039
        //     → 127 · 0.25098039 = 31.87451 → round half away from zero = 32 → 128 + 32 = 160.
        //   • Texel 2 (G = 112, −16 below mean):
        //     −64 / 255 = −0.25098039 → 127 · (−0.25098039) = −31.87451 → round = −32 → 128 − 32 = 96.
        //   • Texel 3 (G = 64, −64 below mean):
        //     −256 / 255 = −1.0039216 → clamped to −1 → EncodeSigned(−1) = 1.
        const int n = 2;
        var normal = Enumerable.Repeat(new byte[] { 128, 128, 255, 255 }, 4).SelectMany(p => p).ToArray();
        var orm = new byte[]
        {
            255, 192, 0, 255,
            100, 144, 50, 255,
            40, 112, 200, 255,
            0, 64, 255, 255,
        };

        var relief = GroundDetailMath.ReliefFromMaps(normal, orm, n);
        Assert.Equal(255, relief[2]);
        Assert.Equal(160, relief[6]);
        Assert.Equal(96, relief[10]);
        Assert.Equal(1, relief[14]);
    }

    [Fact]
    public void ApplyAo_MultipliesRgbInPlaceAndKeepsAlpha()
    {
        // Hand derivation on a 2×2 slice (4 texels), rounding half away from zero:
        //   • Texel 0: RGB = (200, 100, 50), A = 240, orm.R = 128:
        //     200 · 128 / 255 = 25600 / 255 = 100.39216 → 100
        //     100 · 128 / 255 = 12800 / 255 =  50.19608 →  50
        //      50 · 128 / 255 =  6400 / 255 =  25.09804 →  25
        //     A untouched = 240.
        //   • Texel 1: RGB = (200, 100, 50), A = 123, orm.R = 255 (no occlusion) → (200, 100, 50, 123).
        //   • Texel 2: RGB = (200, 100, 50), A =  77, orm.R =   0 (full occlusion) → (0, 0, 0, 77).
        //   • Texel 3: RGB = (199, 101, 51), A = 255, orm.R = 128 (upward rounding):
        //     199 · 128 / 255 = 25472 / 255 = 99.89020 → 100
        //     101 · 128 / 255 = 12928 / 255 = 50.69804 →  51
        //      51 · 128 / 255 =  6528 / 255 = 25.60000 →  26
        const int n = 2;
        var rgba = new byte[]
        {
            200, 100, 50, 240,
            200, 100, 50, 123,
            200, 100, 50, 77,
            199, 101, 51, 255,
        };
        var orm = new byte[]
        {
            128, 10, 250, 255,
            255, 200, 0, 255,
            0, 180, 128, 255,
            128, 90, 30, 255,
        };

        GroundDetailMath.ApplyAo(rgba, orm, n);

        Assert.Equal(new byte[] { 100, 50, 25, 240 }, rgba[0..4]);
        Assert.Equal(new byte[] { 200, 100, 50, 123 }, rgba[4..8]);
        Assert.Equal(new byte[] { 0, 0, 0, 77 }, rgba[8..12]);
        Assert.Equal(new byte[] { 100, 51, 26, 255 }, rgba[12..16]);
    }
}
