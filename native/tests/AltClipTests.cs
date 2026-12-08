using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using AnimaNative.Figures;
using AnimaNative.Orders;
using Xunit;

namespace AnimaNative.Tests;

public class AltClipLibraryTests
{
    [Fact]
    public void ListingAppendsAlternativesWithTheirOwnSetFlagsAndCalibration()
    {
        using var listing = JsonDocument.Parse("""
            {"clips":[{"kind":"pair","role":"b","url":"/base"}],"alt_clips":[
              {"kind":"pair","role":"b","alt":"wave","set":"custom","url":"/alt","loop":false,
               "root_motion":{"mode":"keep"},"height_offsets_cm":{"ground":3,"seat":4},"orientation":{"shift_cm":[5,6]}},
              {"kind":"group","role":"e","alt":"arm-down","url":"/group","root_motion":{"mode":"strip"}},
              {"kind":"solo~wave","alt":"ignored","url":"/solo"},null,{"kind":"bad","url":""}
            ]}
            """);
        var entries = ClipLibraryRules.ParseEntries(listing.RootElement);
        Assert.Equal(new[] { "pair__b", "pair__b~wave", "group__e~arm-down", "solo~wave" }, entries.Select(e => e.Kind));
        var alt = entries[1];
        Assert.Equal("/alt", alt.Url);
        Assert.Equal("custom", alt.Set);
        Assert.False(alt.Loops);
        Assert.True(alt.RootMotion);
        Assert.True(alt.KeepFacing);
        Assert.Equal(new ClipHeightOffsets(3, 4, 0) { Shift = new ClipShift(5, 6) }, alt.HeightOffsets);
        Assert.True(entries[2].Loops);
        Assert.False(entries[2].RootMotion);
        Assert.False(entries[2].KeepFacing);
    }

    [Theory]
    [InlineData("{}")]
    [InlineData("{\"clips\":null,\"alt_clips\":42}")]
    public void MissingOrMalformedListsAreEmpty(string json)
    {
        using var listing = JsonDocument.Parse(json);
        Assert.Empty(ClipLibraryRules.ParseEntries(listing.RootElement));
    }
}

public class PairAltSelectionTests
{
    /// <summary>A group half "e" of <paramref name="kind"/> with the actor's alt, accepted active at clip 3.</summary>
    private static PairPlay Half(string kind, string role, string alt, string? place)
    {
        string json = System.Text.Json.JsonSerializer.Serialize(new
        {
            order_id = "ord-p", revision = 1, seq = 1, kind = "pair", issued_motion_s = 0, eta_motion_s = 0, deadline_motion_s = 10,
            status = "active", awaits = "", gait = "walk", speed_m_s = 1.4,
            actors = new[] { new { name = "E", clip_role = role, alt, start = new { x = 0, y = 0, z = 0 } } },
            scene = new { scene_id = "s-p", clip_key = kind, tempo = 1, clip_s = 0, clip_at_motion_s = 0 },
            pair = new { id = "p", kind, anchor = new { x = 10, z = 22, yaw = Math.PI / 2, place_id = place }, loop = true, clip_duration_s = 2 },
        });
        using var doc = System.Text.Json.JsonDocument.Parse(json);
        var o = OrderParse.From(doc.RootElement)!;
        return PairPlay.From(o, o.Actors[0], SceneClock.Accept(o.Scene!, 0, 3, false, true));
    }

    [Theory]
    [InlineData(true, true, "group__e~wave")]
    [InlineData(false, true, "group__e")]
    [InlineData(false, false, null)]
    public void AlternativeUsesOwnBaseOnlyWhenUnavailable(bool haveAlt, bool haveBase, string? expected)
    {
        var play = Half("group", "e", "wave", "seat");
        bool Usable(string name) => name == "group__e~wave" ? haveAlt : name == "group__e" && haveBase;
        Assert.Equal("group__e", play.Base);
        Assert.Equal(expected, play.ResolveClip(Usable));
        // Clip 3 in a 2 s cycle: phase 1.
        Assert.Equal(1, play.Phase(0), 9);
        Assert.Equal(new PairAnchor(10, 22, Math.PI / 2, "seat"), play.Anchor);
        Assert.Equal("group__e~wave", play.Clip); // fallback does not change the order's request
    }

    [Fact]
    public void TheAlternativeHalfKeepsTheBaseAndTheClock()
    {
        var plain = Half("pair", "b", "", null);
        var alt = Half("pair", "b", "wave", null);
        Assert.Equal("pair__b~wave", alt.Clip);
        Assert.Equal("pair__b", alt.Base);
        Assert.Equal(plain.ClipTAt(0.5), alt.ClipTAt(0.5), 12);
        Assert.Equal(3.5, alt.ClipTAt(0.5), 12);
    }
}
