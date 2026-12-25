using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Figures;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// The start of the client, over the s3c world with its answers held back one by one.
/// B1 the indoor models of a place are asked for together: of 11 pieces with 10 addresses, <see cref="ModelCache.DownloadWidth"/>
/// = 8 downloads run, the 8 the recipe names first; a freed one goes to the nearest piece left (the 10th stands at the camera,
/// the 9th 40 m off). Every piece then stands, in the recipe's order.
/// B2 the picture is released when the own place (the avatar's, loc-open) stands: BuildAsync comes back while the model of
/// loc-closed is still on its way, with loc-open near and ready; the rest follows, and the numbers are then those of a start
/// that waited for everything.
/// B3 without that wish BuildAsync waits for all of it (the bench, the offline run, the checks).
/// B4 the clip listing and the avatar's model are asked for while no scene has answered yet; the figure of the first map takes
/// that model over, so each character is asked for once.
/// B5 a character whose row names another model by then is asked for again.
/// </summary>
public static class BootStartCheck
{
    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        await Indoor(host, fixtures);
        var late = await Release(host, fixtures, early: true);
        var whole = await Release(host, fixtures, early: false);
        Need($"B2 the numbers of both starts are the same: {late} / {whole}", late == whole);
        await FiguresEarly(host, fixtures, changed: false);
        await FiguresEarly(host, fixtures, changed: true);
        return "boot start B1-B5 ok (indoor models side by side, own place first, figures with the world)";
    }

    private const int Pieces = 11;
    private static string Url(int i) => $"/start/piece-{i}.glb";

    private static async Task Indoor(Node3D host, string fixtures)
    {
        var source = new HeldSource(new FixtureSource(Path.Combine(fixtures, "s3c"), fixtures));
        source.Hold = url => url.StartsWith("/start/", StringComparison.Ordinal);
        var world = new Node3D(); host.AddChild(world);
        var builder = new WorldBuilder(source, _ => { }, strict: true);
        try
        {
            await builder.BuildAsync(world, "Glass");
            builder.SetOpen("loc-open", false);
            builder.TickView(0, new Vector3(0, 0, 0));
            using var doc = JsonDocument.Parse(new JsonObject { ["locations"] = new JsonArray(new JsonObject
            {
                ["id"] = "furnished", ["name"] = "furnished", ["pos_x"] = 0, ["pos_z"] = 0, ["plan_width_m"] = 8,
                ["boundary"] = new JsonArray(new JsonArray(-4, -4), new JsonArray(4, -4), new JsonArray(4, 4), new JsonArray(-4, 4)),
            }) }.ToJsonString());
            builder.SetStreamView(doc.RootElement, new[] { (0.0, 0.0) });
            var reveal = builder.RevealAsync(doc.RootElement, () => true);
            await Wait(host, () => source.Held.Count > 0);
            await Frames(host, 20);
            Need($"B1 {ModelCache.DownloadWidth} downloads run: {string.Join(" ", source.Held)}",
                source.Held.SequenceEqual(Enumerable.Range(0, ModelCache.DownloadWidth).Select(Url)));
            source.Free(Url(3));
            await Wait(host, () => source.Asked.Contains(Url(9)));
            Need("B1 the nearest is next", !source.Asked.Contains(Url(8)));
            source.FreeAll();
            await Wait(host, () => reveal.IsCompleted);
            await reveal;
            var stand = builder.Slots["furnished"].Placements;
            Need("B1 every piece stands, in the recipe's order", stand.Select(p => p.Spec.Id).SequenceEqual(Enumerable.Range(0, Pieces).Select(i => "p" + i))
                && stand.All(p => p.Node is not null && !p.Placeholder));
            Need("B1 each address is asked for once", source.Asked.Count(u => u.StartsWith("/start/", StringComparison.Ordinal)) == Pieces - 1);
        }
        finally { await Close(source, builder, world); }
    }

    private static async Task<string> Release(Node3D host, string fixtures, bool early)
    {
        const string far = "/play/locations/loc-closed/model?tier=full";
        var source = new HeldSource(new FixtureSource(Path.Combine(fixtures, "s3c"), fixtures)) { Hold = url => url == far };
        var world = new Node3D(); host.AddChild(world);
        var stages = new List<string>();
        var builder = new WorldBuilder(source, _ => { }, strict: true);
        try
        {
            var build = builder.BuildAsync(world, null, new WorldBuilder.BuildHooks { Stage = stages.Add, OwnPlaceFirst = early });
            await Wait(host, () => source.Held.Count > 0);
            await Frames(host, 60);
            if (early)
            {
                Need("B2 the world is handed over", build.IsCompletedSuccessfully && string.Join(",", stages) == "world,scenes,tiles");
                Need("B2 with the own place standing", builder.Slots["loc-open"] is { Ready: true, Ring: Ring.Near });
                Need("B2 and the other one on its way", !builder.Filled.IsCompleted && !builder.Slots.ContainsKey("loc-closed"));
                Need("B2 the opened place is known", build.Result.OpenLocation == "loc-open");
                Need("B2 the scenery's layers are there", builder.WorldProps is not null && builder.Viaducts is not null && builder.Flights is not null);
            }
            else Need("B3 the build waits for every place", !build.IsCompleted && !stages.Contains("tiles"));
            source.FreeAll();
            await Wait(host, () => build.IsCompleted && builder.Filled.IsCompleted);
            await builder.Filled;
            Need("B2 the rest stands", builder.Slots["loc-closed"].Ready && builder.Residency.Ring("loc-far") == Ring.Far);
            return build.Result.Summary();
        }
        finally { await Close(source, builder, world); }
    }

    private static async Task FiguresEarly(Node3D host, string fixtures, bool changed)
    {
        var fixture = new FixtureSource(fixtures);
        var source = new HeldSource(fixture) { HoldScenes = true };
        var world = new Node3D(); host.AddChild(world);
        var builder = new WorldBuilder(source, _ => { }, strict: true);
        FigureManager? figures = null;
        try
        {
            var build = builder.BuildAsync(world, null, new WorldBuilder.BuildHooks
            {
                MapReady = map =>
                {
                    figures = new FigureManager(source, builder.Height!, _ => { }, strict: false) { AutoTick = false };
                    world.AddChild(figures);
                    _ = figures.InitAsync();
                    figures.PreloadModels(map);
                },
            });
            await Wait(host, () => fixture.ModelRequests.Count > 0 && source.ClipListings > 0);
            using var first = await fixture.GetWorldMapAsync();
            string avatar = World.Json.Str(first.RootElement, "avatar");
            Need("B4 no scene has answered", source.ScenesAnswered == 0 && !build.IsCompleted);
            Need($"B4 the avatar first: {string.Join(", ", fixture.ModelRequests)}", avatar.Length == 0 || fixture.ModelRequests[0] == avatar);
            source.FreeAll();
            await Wait(host, () => build.IsCompleted);
            await build;
            var map = JsonNode.Parse(first.RootElement.GetRawText())!;
            if (changed) foreach (var row in (JsonArray)map["characters"]!) row!["model_sig"] = "another";
            using var polled = JsonDocument.Parse(map.ToJsonString());
            figures!.ApplyPolled(polled.RootElement.Clone());
            await Wait(host, () => figures.FirstPollDone.IsCompleted);
            foreach (var name in figures.Figures.Keys)
            {
                int asked = fixture.ModelRequests.Count(n => n == name);
                Need($"{(changed ? "B5" : "B4")} {name} asked for {asked} times", asked == (changed ? 2 : 1));
            }
            Need("B4 a figure stands on the model", figures.Figures.Values.Any(f => f.Api == Figure.ModelAnswer.Ready));
        }
        finally { await Close(source, builder, world); }
    }

    private static async Task Close(HeldSource source, WorldBuilder builder, Node3D world)
    {
        source.FreeAll();
        builder.StopResidency();
        await builder.WhenResidencyIdle();
        builder.Models?.FreeAll();
        world.Free();
    }

    private static async Task Frames(Node host, int n)
    {
        for (int i = 0; i < n; i++) await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
    }

    private static async Task Wait(Node host, Func<bool> ready)
    {
        ulong start = Time.GetTicksMsec();
        while (!ready())
        {
            if (Time.GetTicksMsec() - start > 20000) throw new InvalidOperationException("boot start: gate timed out");
            await Frames(host, 1);
        }
    }

    /// <summary>The fixture whose files (and scenes) wait until the check lets them go.</summary>
    private sealed class HeldSource(FixtureSource fixture) : IWorldSource
    {
        private readonly Dictionary<string, TaskCompletionSource> _held = new();
        private readonly TaskCompletionSource _scenes = new();
        public Func<string, bool> Hold = _ => false;
        public bool HoldScenes;
        public int ScenesAnswered, ClipListings;
        public List<string> Asked { get; } = new();
        /// <summary>The downloads under way, in the order they were asked for.</summary>
        public List<string> Held { get; } = new();
        public void Free(string url) { if (_held.Remove(url, out var held)) { Held.Remove(url); held.SetResult(); } }
        public void FreeAll() { Hold = _ => false; _scenes.TrySetResult(); foreach (var url in Held.ToArray()) Free(url); }

        public async Task<byte[]> GetBytesAsync(string url)
        {
            Asked.Add(url);
            if (Hold(url))
            {
                var held = _held[url] = new TaskCompletionSource();
                Held.Add(url);
                await held.Task;
            }
            return await fixture.GetBytesAsync(url.StartsWith("/start/", StringComparison.Ordinal) ? "/assets/doors/s3c0001/model?tier=full" : url);
        }

        public async Task<JsonDocument?> GetLocationSceneAsync(string id)
        {
            if (id == "furnished")
            {
                // Two pieces share the first address; the 10th address stands at the camera, the 9th 40 m away.
                var models = new JsonArray();
                for (int i = 0; i < Pieces; i++)
                {
                    int file = i == Pieces - 1 ? 0 : i;
                    models.Add(new JsonObject { ["id"] = "p" + i, ["role"] = "prop", ["room_id"] = "inside", ["level"] = 0,
                        ["variants"] = new JsonObject { ["full"] = Url(file) }, ["anchor"] = new JsonArray(file == 8 ? 40 : file == 9 ? 0 : 5, 0),
                        ["bottom_y"] = 0, ["max_m"] = 1, ["measure"] = "xyz" });
                }
                return JsonDocument.Parse(new JsonObject { ["signature"] = "furnished", ["k"] = 1,
                    ["levels"] = new JsonArray(new JsonObject { ["level"] = 0, ["floor_y"] = 0 }),
                    ["rooms"] = new JsonArray(new JsonObject { ["room_id"] = "inside", ["level"] = 0 }), ["models"] = models }.ToJsonString());
            }
            if (HoldScenes) await _scenes.Task;
            ScenesAnswered++;
            return await fixture.GetLocationSceneAsync(id);
        }

        public Task<JsonDocument> GetAnimationClipsAsync() { ClipListings++; return fixture.GetAnimationClipsAsync(); }
        public Task<JsonDocument?> GetCharacterModelAsync(string name) => fixture.GetCharacterModelAsync(name);
        public Task<JsonDocument> GetWorldMapAsync() => fixture.GetWorldMapAsync();
        public Task<JsonDocument> GetHeightfieldAsync() => fixture.GetHeightfieldAsync();
        public Task<JsonDocument> GetHeightTilesAsync(IReadOnlyList<(int Tx, int Tz)> keys) => fixture.GetHeightTilesAsync(keys);
        public Task<JsonDocument> GetLocations3dAsync() => fixture.GetLocations3dAsync();
        public Task<JsonDocument> GetTerrainAsync() => fixture.GetTerrainAsync();
        public Task<JsonDocument> GetTerrainLayersAsync(IReadOnlyList<string> keys) => fixture.GetTerrainLayersAsync(keys);
        public Task<JsonDocument> GetSurfaceTexturesAsync() => fixture.GetSurfaceTexturesAsync();
    }

    private static void Need(string label, bool ok) { if (!ok) throw new InvalidOperationException(label); }
}
