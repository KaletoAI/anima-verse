using System.Text.Json.Nodes;
using AnimaNative.Embody;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>Task 48: browser key precedence, including menu/lift Esc and nearest offer dispatch.</summary>
public class SceneKeysTests
{
    [Fact]
    public void EscapeClosesMenuBeforeLeavingModeAndOverlayOwnsIt()
    {
        var state = new JsonObject { ["mode"] = "embodied", ["elevatorOpen"] = true };
        Assert.Equal("elevator", SceneKeys.Escape(false, false, true, state));
        state["elevatorOpen"] = false;
        Assert.Equal("menu", SceneKeys.Escape(false, false, true, state));
        Assert.Equal("mode", SceneKeys.Escape(false, false, false, state));
        Assert.Equal("ignore", SceneKeys.Escape(false, true, true, state));
    }

    [Fact]
    public void FPerformsThePublishedOfferBeforeSelectedAvatarFallback()
    {
        var state = new JsonObject { ["mode"] = "overview", ["selected"] = new JsonObject { ["isAvatar"] = true } };
        SceneKeyCommand? Press() { state["offer"] = Offers.Resolve(f => state[f], null); return SceneKeys.Interact(state); }
        Assert.Equal("enterEmbodied", Press()?.Name);
        state["talkTarget"] = new JsonObject { ["dist"] = 2.4 };
        state["stairs"] = new JsonObject { ["dist"] = 1.0 };
        Assert.Equal("rideStairs", Press()?.Name);
        state["talkTarget"]!["dist"] = .5;
        Assert.Equal("openChat", Press()?.Name);
        state["talkTarget"] = null; state["stairs"] = null; state["mode"] = "embodied";
        Assert.Null(Press());
        state["elevator"] = new JsonObject { ["dist"] = 1, ["levels"] = new JsonArray(0, 2), ["current"] = 0 };
        var ride = Press()!;
        Assert.Equal("rideElevator", ride.Name);
        Assert.Equal(2, ride.Argument!.GetValue<int>());
    }

    /// <summary>
    /// By hand: a person at 2.0 m and an item at 0.6 m — the item is nearer, so the published offer is the item with ITS
    /// name; without the item it is the person with theirs. At 2.0 m both, the tie falls to the person (item is last).
    /// </summary>
    [Fact]
    public void ThePublishedOfferNamesWhatTheKeyDoes()
    {
        var state = new JsonObject { ["talkTarget"] = new JsonObject { ["name"] = "Ann", ["dist"] = 2.0 } };
        string? Offer((string, double)? item) => Offers.Resolve(f => state[f], item)?.ToJsonString();
        Assert.Equal("""{"kind":"item","name":"Cup"}""", Offer(("Cup", .6)));
        Assert.Equal("""{"kind":"talk","name":"Ann"}""", Offer(null));
        Assert.Equal("""{"kind":"talk","name":"Ann"}""", Offer(("Cup", 2.0)));
        state["talkTarget"] = null;
        Assert.Null(Offer(null));
        state["stairs"] = new JsonObject { ["dir"] = "up", ["dist"] = 1.0 };
        Assert.Equal("""{"kind":"stairs","name":""}""", Offer(null));
    }
}
