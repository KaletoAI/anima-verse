using System;
using System.Linq;
using System.Text.Json;
using AnimaNative.Sky;
using Xunit;
using ShareSet = System.Collections.Generic.IReadOnlyList<(string Id, double Share, AnimaNative.Sky.AtmosphereZone? Zone)>;

namespace AnimaNative.Tests;

/// <summary>The shown shares over time (<see cref="ZoneBlend"/>): the 2 s blend after a jump, a doorway and an edited list.</summary>
public class ZoneBlendTests
{
    // Two squares of 100 m with a hard edge: a at x 0…100, b at x 1000…1100. So every raw share here is 0 or 1.
    private const string A = """{"id": "a", "polygon": [[0,0],[100,0],[100,100],[0,100]], "blend_m": 0, "atmosphere": {"preset": "first"}}""";
    private const string AEdited = """{"id": "a", "polygon": [[0,0],[100,0],[100,100],[0,100]], "blend_m": 0, "atmosphere": {"preset": "edited"}}""";
    private const string B = """{"id": "b", "polygon": [[1000,0],[1100,0],[1100,100],[1000,100]], "blend_m": 0, "atmosphere": {}}""";

    private static AtmosphereZones Zones(params string[] zones)
        => AtmosphereZones.Of(JsonDocument.Parse("{\"atmosphere_zones\": [" + string.Join(",", zones) + "]}").RootElement)!;

    private static double Share(ShareSet set, string id) => set.Where(s => s.Id == id).Sum(s => s.Share);

    [Fact]
    public void TheFirstCallAndAWalkFollowThePoint()
    {
        var zones = Zones(A);
        var blend = new ZoneBlend();
        var first = blend.Update(zones, 95, 50, false, null, 0.016);
        Assert.Equal(("a", 1.0), (Assert.Single(first).Id, first[0].Share));
        Assert.Same(zones.Zones[0], first[0].Zone);
        // Standing still hands out the same object: nothing to compute.
        Assert.Same(first, blend.Update(zones, 95, 50, false, null, 0.016));
        // 29 m in one frame is still a walk: the world at once.
        var world = blend.Update(zones, 124, 50, false, null, 0.016);
        Assert.Equal(("", 1.0, null), Assert.Single(world));
        Assert.False(blend.Blending);
    }

    [Fact]
    public void AJumpOf31MetresTakesTwoSeconds()
    {
        var zones = Zones(A);
        var blend = new ZoneBlend();
        blend.Update(zones, 90, 50, false, null, 0.016);
        // The frame of the jump shows the old place, whatever that frame lasted (a teleport often comes with a hitch).
        Assert.Equal(1.0, Share(blend.Update(zones, 121, 50, false, null, 0.9), "a"));
        Assert.True(blend.Blending);
        var half = blend.Update(zones, 121, 50, false, null, 1);
        Assert.Equal(0.5, Share(half, "a"), 12);
        Assert.Equal(0.5, Share(half, ""), 12);
        Assert.Equal(0.25, Share(blend.Update(zones, 121, 50, false, null, 0.5), "a"), 12);
        Assert.Equal(("", 1.0, null), Assert.Single(blend.Update(zones, 121, 50, false, null, 0.5)));
        Assert.False(blend.Blending);
    }

    [Fact]
    public void TheTargetIsReadLiveWhileABlendRuns()
    {
        var zones = Zones(A);
        var blend = new ZoneBlend();
        blend.Update(zones, 90, 50, false, null, 0);
        blend.Update(zones, 121, 50, false, null, 0);
        blend.Update(zones, 121, 50, false, null, 1);
        // 22 m back into the zone: from (a 1) and to (a 1) → a alone, although the blend is half way.
        Assert.Equal(("a", 1.0), (Assert.Single(blend.Update(zones, 99, 50, false, null, 0)).Id, blend.Shown[0].Share));
    }

    [Fact]
    public void ASecondJumpStartsFromWhatIsShown()
    {
        var zones = Zones(A, B);
        var blend = new ZoneBlend();
        blend.Update(zones, 50, 50, false, null, 0);
        blend.Update(zones, 500, 50, false, null, 0);
        blend.Update(zones, 500, 50, false, null, 1);           // a ½, world ½
        blend.Update(zones, 1050, 50, false, null, 0);          // jump into b
        var s = blend.Update(zones, 1050, 50, false, null, 1);  // half way: ½·(a ½, world ½) + ½·b
        Assert.Equal((0.25, 0.5, 0.25), (Share(s, "a"), Share(s, "b"), Share(s, "")));
        Assert.Equal(("b", 1.0), (Assert.Single(blend.Update(zones, 1050, 50, false, null, 1)).Id, blend.Shown[0].Share));
    }

    [Fact]
    public void ADoorwayBlendsBothWays()
    {
        var zones = Zones(A);
        var blend = new ZoneBlend();
        blend.Update(zones, 105, 50, false, null, 0);
        // The house's centre lies 10 m west, inside the zone: no jump by distance, but the reference point changed.
        blend.Update(zones, 95, 50, true, "house", 0);
        Assert.Equal(0.5, Share(blend.Update(zones, 95, 50, true, "house", 1), "a"), 12);
        Assert.Equal(1.0, Share(blend.Update(zones, 95, 50, true, "house", 1), "a"));
        Assert.Equal(1.0, Share(blend.Update(zones, 95, 50, true, "annex", 0), "a"));
        Assert.True(blend.Blending); // another house is another reference point too
        blend.Update(zones, 105, 50, false, null, 0);
        Assert.Equal(0.5, Share(blend.Update(zones, 105, 50, false, null, 1), "a"), 12);
    }

    [Fact]
    public void AnEditedListCarriesTheSharesById()
    {
        var before = Zones(A, B);
        var blend = new ZoneBlend();
        blend.Update(before, 1050, 50, false, null, 0);
        // b is deleted under the focus: it fades out with the look it had.
        var after = Zones(AEdited);
        blend.Update(after, 1050, 50, false, null, 0);
        var half = blend.Update(after, 1050, 50, false, null, 1);
        Assert.Equal((0.5, 0.5), (Share(half, "b"), Share(half, "")));
        Assert.Same(before.Zones[1], half.Single(s => s.Id == "b").Zone);
        Assert.Equal(("", 1.0, null), Assert.Single(blend.Update(after, 1050, 50, false, null, 1)));

        // A zone that stays keeps its share under its new values, also while it fades out.
        blend = new ZoneBlend();
        blend.Update(before, 90, 50, false, null, 0);
        Assert.Same(after.Zones[0], Assert.Single(blend.Update(after, 90, 50, false, null, 0)).Zone);
        blend.Update(after, 121, 50, false, null, 0);
        Assert.Same(after.Zones[0], blend.Update(after, 121, 50, false, null, 1).Single(s => s.Id == "a").Zone);
    }

    [Fact]
    public void TheLastZoneFadesOutToo()
    {
        var zones = Zones(A);
        var blend = new ZoneBlend();
        blend.Update(zones, 50, 50, false, null, 0);
        blend.Update(null, 50, 50, false, null, 0);
        Assert.Equal(0.5, Share(blend.Update(null, 50, 50, false, null, 1), "a"), 12);
        Assert.Equal(("", 1.0, null), Assert.Single(blend.Update(null, 50, 50, false, null, 1)));
    }

    [Fact]
    public void SnapSkipsTheBlend()
    {
        var zones = Zones(A);
        var blend = new ZoneBlend();
        blend.Update(zones, 50, 50, false, null, 0);
        blend.Snap();
        Assert.Equal(("", 1.0, null), Assert.Single(blend.Update(zones, 500, 50, false, null, 0)));
        // A running blend ends as well.
        blend.Update(zones, 50, 50, false, null, 0);
        blend.Snap();
        Assert.Equal(1.0, Share(blend.Update(zones, 50, 50, false, null, 0), "a"));
        Assert.False(blend.Blending);
    }
}
