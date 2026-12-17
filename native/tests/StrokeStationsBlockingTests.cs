using System.Linq;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

public class StrokeStationsBlockingTests
{
    /// <summary>
    /// Hand-derived along stations on line (0, 0)-(30, 0) (length 30 m), spacing = 6, offset = 0, no jitter:
    /// - Default start = spacing / 2 = 3 -&gt; stations at s = 3, 9, 15, 21, 27 (next 33 &gt; 30) -&gt; 5 points at (s, 0)
    ///   with candidate ordinals 0..4.
    /// - FNV-1a 32-bit of seed "abc" is 440920331; 440920331 mod 3 = 2, so for VariantCount = 3, ordinals 0..4 map to
    ///   variants [(2 + 0) % 3, (2 + 1) % 3, (2 + 2) % 3, (2 + 3) % 3, (2 + 4) % 3] = [2, 0, 1, 2, 0].
    /// - Occluder ring (12, -2)-(18, 2) covers s = 15:
    ///   * PlantAll = false -&gt; 4 stations (s = 3, 9, 21, 27; s = 15 is rejected, variant 1 skipped -&gt; [2, 0, 2, 0]).
    ///   * PlantAll = true  -&gt; all 5 stations (s = 3, 9, 15, 21, 27) with gapless ordinals 0..4 -&gt; variants [2, 0, 1, 2, 0].
    /// - Footprint ring (7, -2)-(11, 2) covers s = 9:
    ///   * PlantAll = false -&gt; 4 stations (s = 3, 15, 21, 27; s = 9 is rejected).
    ///   * PlantAll = true  -&gt; all 5 stations with gapless ordinals 0..4, identical random yaw stream, and every
    ///     station still recorded into <see cref="OccupancyGrid"/> so foreign scatter keeps clearance around s = 9.
    /// </summary>
    [Fact]
    public void PlantAllBypassesOccludersAndFootprintsPreservingOrdinalsDrawsAndOccupancy()
    {
        var line = new[] { new P2(0, 0), new P2(30, 0) };
        var occluderAt15 = new[] { new[] { new P2(12, -2), new P2(18, -2), new P2(18, 2), new P2(12, 2) } };
        var footprintAt9 = new[] { new[] { new P2(7, -2), new P2(11, -2), new P2(11, 2), new P2(7, 2) } };

        var baseline = StrokeMath.Stations(new ScatterRows.Options
        {
            Line = line, SpacingM = 6, OffsetM = 0, Seed = "abc", VariantCount = 3, YawMode = "random",
        });
        Assert.Equal(new[] { 3.0, 9.0, 15.0, 21.0, 27.0 }, baseline.Select(p => p.X));
        Assert.Equal(new int?[] { 2, 0, 1, 2, 0 }, baseline.Select(p => p.Variant));

        var occluded = StrokeMath.Stations(new ScatterRows.Options
        {
            Line = line, SpacingM = 6, OffsetM = 0, Seed = "abc", VariantCount = 3,
            Occluders = occluderAt15,
        });
        Assert.Equal(new[] { 3.0, 9.0, 21.0, 27.0 }, occluded.Select(p => p.X));
        Assert.Equal(new int?[] { 2, 0, 2, 0 }, occluded.Select(p => p.Variant));

        var occludedPlantAll = StrokeMath.Stations(new ScatterRows.Options
        {
            Line = line, SpacingM = 6, OffsetM = 0, Seed = "abc", VariantCount = 3, YawMode = "random",
            Occluders = occluderAt15, PlantAll = true,
        });
        Assert.Equal(new[] { 3.0, 9.0, 15.0, 21.0, 27.0 }, occludedPlantAll.Select(p => p.X));
        Assert.Equal(new int?[] { 2, 0, 1, 2, 0 }, occludedPlantAll.Select(p => p.Variant));
        Assert.Equal(baseline.Select(p => p.Yaw), occludedPlantAll.Select(p => p.Yaw));

        var footprinted = StrokeMath.Stations(new ScatterRows.Options
        {
            Line = line, SpacingM = 6, OffsetM = 0, Seed = "abc", VariantCount = 3,
            Footprints = footprintAt9,
        });
        Assert.Equal(new[] { 3.0, 15.0, 21.0, 27.0 }, footprinted.Select(p => p.X));

        var grid = new OccupancyGrid();
        var footprintedPlantAll = StrokeMath.Stations(new ScatterRows.Options
        {
            Line = line, SpacingM = 6, OffsetM = 0, Seed = "abc", VariantCount = 3, YawMode = "random",
            Footprints = footprintAt9, Occupied = grid, OccupyR = 1.5, OccupyTag = "wall", PlantAll = true,
        });
        Assert.Equal(new[] { 3.0, 9.0, 15.0, 21.0, 27.0 }, footprintedPlantAll.Select(p => p.X));
        Assert.Equal(new int?[] { 2, 0, 1, 2, 0 }, footprintedPlantAll.Select(p => p.Variant));
        Assert.Equal(baseline.Select(p => p.Yaw), footprintedPlantAll.Select(p => p.Yaw));
        Assert.True(grid.Blocks(9, 0, 0.5, "foreign"));

        // Jitter + random yaw draw parity: PlantAll under occluder + footprint matches the unobstructed stream draw-for-draw.
        var jitterBase = StrokeMath.Stations(new ScatterRows.Options
        {
            Line = line, SpacingM = 6, OffsetM = 0, JitterM = 1, Seed = "abc", VariantCount = 3, YawMode = "random",
        });
        var jitterPlantAll = StrokeMath.Stations(new ScatterRows.Options
        {
            Line = line, SpacingM = 6, OffsetM = 0, JitterM = 1, Seed = "abc", VariantCount = 3, YawMode = "random",
            Occluders = occluderAt15, Footprints = footprintAt9, PlantAll = true,
        });
        Assert.Equal(jitterBase, jitterPlantAll);
    }
}
