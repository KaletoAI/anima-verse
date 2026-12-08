using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using AnimaNative.Figures;
using AnimaNative.Orders;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>§ A8c: the hand-derived numbers of smoke_finale_clip.mjs [1]–[7].
/// These catch server-time seeking, repeated-id replay, scaled/frozen clocks and an unclamped seek.</summary>
public sealed class FinaleClipTests
{
    /// <summary>A finale entry of a scene order (plan E5: the finale rides in <c>order.scene.finales</c>).</summary>
    private static OrderFinale Block(string id, double duration = 1.033)
        => new("B", id, "fixture-finale", "b", "", 1, duration, 1, 100);

    [Fact]
    public void NewIdStartsAtZero()
    {
        var (play, seen) = FinaleClip.Adopt(null, "", Block("f1"), true);
        Assert.Equal(new FinalePlay("f1", "fixture-finale", "b", 0, 1.033), play);
        Assert.Equal("f1", seen);
        Assert.Equal((play, seen), FinaleClip.Adopt(play, seen, Block("f1") with { StartedS = 50 }, true));
    }

    [Fact]
    public void AFinaleAlreadyOverWhenSeenIsMarkedSeenNeverPlayed()
    {
        // Started at motion 100, 1.033 s long: seen at age 1.0 it plays from frame zero; at age 1.033 (or later) it is over.
        Assert.Equal(new FinalePlay("f1", "fixture-finale", "b", 0, 1.033), FinaleClip.Adopt(null, "", Block("f1"), true, 1.0).Play);
        Assert.Equal((null, "f1"), FinaleClip.Adopt(null, "", Block("f1"), true, 1.033));
        Assert.Equal((null, "f1"), FinaleClip.Adopt(null, "", Block("f1"), true, 4));
    }

    [Fact]
    public void FinalePlaysAtItsTempo()
    {
        // The server: clip 1.033 s, 2 cycles, tempo 0.5 → duration_s 1.033 · 2 / 0.5 = 4.132 real s. The play clock counts
        // CLIP seconds (dt · 0.5); the whole finale is 4.132 · 0.5 = 2.066 clip s.
        var (play, _) = FinaleClip.Adopt(null, "", Block("t1", 4.132) with { Tempo = 0.5 }, true);
        Assert.Equal(0.5, play!.Tempo);
        var step = FinaleClip.Step(play, 1, false);
        Assert.Equal(.5, step.T, 9);
        step = FinaleClip.Step(step.Play, 1, true);
        Assert.Equal(.5, step.T, 9);
        foreach (var t in new[] { 1.0, 1.5, 2.0 })
        {
            step = FinaleClip.Step(step.Play, 1, false);
            Assert.Equal(t, step.T, 9);
        }
        // 4 + 0.2 real s ≥ 4.132: over.
        Assert.Equal((null, null, null, 0d), FinaleClip.Step(step.Play, .2, false));
        // Out of range or missing: tempo 1.
        Assert.Equal(1, FinaleClip.Adopt(null, "", Block("t2") with { Tempo = 5 }, true).Play!.Tempo);
        Assert.Equal(1, FinaleClip.Adopt(null, "", Block("t3"), true).Play!.Tempo);
    }

    [Fact]
    public void FramesFreezeAndFinishThenSameIdNeverRestarts()
    {
        var (play, seen) = FinaleClip.Adopt(null, "", Block("f1"), true);
        var step = FinaleClip.Step(play, .5, false);
        Assert.Equal("fixture-finale__b", step.Clip);
        Assert.Equal(.5, step.T, 9);
        step = FinaleClip.Step(step.Play, .5, true);
        Assert.Equal(.5, step.T, 9);
        step = FinaleClip.Step(step.Play, .5, false);
        Assert.Equal(1, step.T, 9);
        step = FinaleClip.Step(step.Play, .04, false);
        Assert.Equal((null, null, null, 0d), step);
        Assert.Equal((null, "f1"), FinaleClip.Adopt(step.Play, seen, Block("f1"), true));
        (play, seen) = FinaleClip.Adopt(null, seen, Block("f2"), true);
        Assert.Equal(0, play!.T);
        Assert.Equal("f2", seen);
    }

    [Fact]
    public void SoloUsesPlainKindAndInvalidRoleNormalizesToSolo()
    {
        var solo = FinaleClip.Adopt(null, "", new OrderFinale("S", "s1", "fixture-solo", null, "", 1, 1.333, 1, 100), true);
        Assert.Equal("fixture-solo", FinaleClip.Step(solo.Play, .1, false).Clip);
        var invalid = FinaleClip.Adopt(null, "", Block("s2") with { Role = "f" }, true);
        Assert.Null(invalid.Play!.Role);
        Assert.Equal("fixture-finale", FinaleClip.Step(invalid.Play, .1, false).Clip);
    }

    [Theory]
    [InlineData("c")]
    [InlineData("e")]
    public void GroupMemberPlaysItsOwnHalf(string role)
    {
        // smoke_finale_clip.mjs [8] (G3): roles c..e are clip roles, not solo.
        var group = FinaleClip.Adopt(null, "", Block("g" + role) with { Role = role }, true);
        Assert.Equal("fixture-finale__" + role, FinaleClip.Step(group.Play, .1, false).Clip);
    }

    [Fact]
    public void ActionEndingDropsPlaybackAndMarksLateIdSeen()
    {
        var (play, seen) = FinaleClip.Adopt(null, "", Block("f2"), true);
        Assert.Null(FinaleClip.Adopt(play, seen, null, false).Play);
        Assert.Equal((null, "f3"), FinaleClip.Adopt(null, "", Block("f3"), false));
        Assert.Null(FinaleClip.Adopt(null, "f3", Block("f3"), true).Play);
        // A disappearing payload alone does not stop a locally running finale.
        Assert.Equal(play, FinaleClip.Adopt(play, seen, null, true).Play);
    }

    [Fact]
    public void JunkStartsNothingButNonemptyIdIsConsumed()
    {
        Assert.Equal((null, ""), FinaleClip.Adopt(null, "", Block(""), true));
        foreach (double duration in new[] { 0, -1, double.NaN, double.PositiveInfinity })
            Assert.Equal((null, "f4"), FinaleClip.Adopt(null, "", Block("f4", duration), true));
        Assert.Equal((null, "f5"), FinaleClip.Adopt(null, "", Block("f5") with { Kind = "" }, true));
    }

    [Fact]
    public void SeekStaysOneMillisecondBeforeEndAndNonpositiveDtStands()
    {
        var play = new FinalePlay("x", "k", "a", .9, 1);
        var step = FinaleClip.Step(play, .0995, false);
        Assert.Equal(.999, step.T, 9);
        Assert.Equal(.9995, step.Play!.T, 9);
        Assert.Equal("k__a", step.Clip);
        foreach (double dt in new[] { 0, -1, double.NaN })
            Assert.Equal(.9, FinaleClip.Step(play, dt, false).T, 9);
        Assert.Equal((null, null, null, 0d), FinaleClip.Step(null, .1, false));
    }

    [Theory]
    [InlineData("c", "wave", "fixture-finale__c~wave")]
    [InlineData("e", "arm-down", "fixture-finale__e~arm-down")]
    [InlineData("c", "", "fixture-finale__c")]
    [InlineData("c", "Wave!", "fixture-finale__c")]
    [InlineData("c", "-wave", "fixture-finale__c")]
    [InlineData("c", "wave\n", "fixture-finale__c")]
    [InlineData(null, "wave", "fixture-finale")]
    public void OrderFinaleAlternativeUsesRoleHalfAndStartsFromZero(string? role, string alt, string clip)
    {
        var scene = SceneWithFinale(new { id = "a1", kind = "fixture-finale", role, alt, tempo = 1, duration_s = 1.033, loop_count = 1,
                                          started_motion_s = 100 });
        var adopted = FinaleClip.Adopt(null, "", scene.Finales[0], true);
        var step = FinaleClip.Step(adopted.Play, .1, false);
        Assert.Equal(clip, step.Clip);
        Assert.Equal(.1, step.T, 9);
    }

    /// <summary>A pair order whose scene carries one finale for actor "Alt", parsed the production way.</summary>
    private static OrderScene SceneWithFinale(object finale)
    {
        string json = JsonSerializer.Serialize(new
        {
            order_id = "ord-f", revision = 2, seq = 2, kind = "pair", issued_motion_s = 0, eta_motion_s = 0, deadline_motion_s = 10,
            status = "active", awaits = "", gait = "walk", speed_m_s = 1.4,
            actors = new[] { new { name = "Alt", clip_role = "c", start = new { x = 0, y = 0, z = 0 } } },
            scene = new { scene_id = "s-f", clip_key = "k", tempo = 1, clip_s = 0, clip_at_motion_s = 0,
                          finales = new Dictionary<string, object> { ["Alt"] = finale } },
            pair = new { id = "p-f", kind = "k", anchor = new { x = 0, z = 0, yaw = 0 }, loop = true, clip_duration_s = 1 },
        });
        using var doc = JsonDocument.Parse(json);
        return OrderParse.From(doc.RootElement)!.Scene!;
    }

    [Theory]
    [InlineData(true, true, "fixture-finale__c~wave")]
    [InlineData(false, true, "fixture-finale__c")]
    [InlineData(false, false, null)]
    public void AlternativeFinaleOffersBaseFallbackWithoutChangingItsClock(bool haveAlt, bool haveBase, string? expected)
    {
        // Browser smoke [9]: role c / wave, elapsed .9, duration 1.033; first frame .1.
        var play = FinaleClip.Adopt(null, "", Block("a1") with { Role = "c", Alt = "wave" }, true).Play!;
        var step = FinaleClip.Step(play, .1, false);
        Assert.Equal("fixture-finale__c~wave", step.Clip);
        Assert.Equal("fixture-finale__c", step.Base);
        bool Usable(string name) => name == "fixture-finale__c~wave" ? haveAlt : name == "fixture-finale__c" && haveBase;
        Assert.Equal(expected, step.Play!.ResolveClip(Usable));
        Assert.Equal(.1, step.T, 9);
        var frozen = FinaleClip.Step(step.Play, .5, true);
        Assert.Equal(.1, frozen.T, 9);
        Assert.Equal(expected, frozen.Play!.ResolveClip(Usable));
    }

    [Fact]
    public void TheOrderSceneCarriesTheFinaleOfEachActor()
    {
        var scene = SceneWithFinale(new { id = "f1", kind = "fixture-finale", role = "b", alt = "", tempo = 0.5, duration_s = 4.132,
                                          loop_count = 2, started_motion_s = 12.5 });
        Assert.Equal(new OrderFinale("Alt", "f1", "fixture-finale", "b", "", 0.5, 4.132, 2, 12.5), scene.Finales[0]);
        // A row carries no finale any more: the worldmap's old block is not read.
        using var map = JsonDocument.Parse("""{"characters":[{"name":"pair","finale":{"id":"f1","kind":"fixture-finale","role":"b","elapsed_s":0.9,"duration_s":1.033}}]}""");
        Assert.DoesNotContain("Finale", string.Join(",", typeof(CharacterRow).GetProperties().Select(p => p.Name)));
        Assert.Single(CharacterRow.ParseList(map.RootElement));
    }
}
