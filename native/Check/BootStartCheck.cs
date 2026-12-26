using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Figures;
using AnimaNative.Scatter;
using AnimaNative.Sync;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// The start of the client, over the s3c world with its answers held back one by one.
/// B1 the indoor models of a place are asked for together: of 11 pieces with 10 addresses, <see cref="ModelCache.DownloadWidth"/>
/// = 8 downloads run, the 8 the recipe names first; a freed one goes to the nearest piece left (the 10th stands at the camera,
/// the 9th 40 m off). Every piece then stands, in the recipe's order.
/// B2 the picture is released when the own place (the avatar's, loc-open) stands: BuildAsync comes back while the model of
/// loc-closed, or already its recipe, is still on its way, with loc-open near and ready; the rest follows, and the numbers are then those of a start
/// that waited for everything, and the mount has joined the recipe's request instead of sending a second one.
/// B3 without that wish BuildAsync waits for all of it (the bench, the offline run, the checks).
/// B4 the clip listing and the avatar's model are asked for while no scene has answered yet; the figure of the first map takes
/// that model over, so each character is asked for once.
/// B5 a character whose row names another model by then is asked for again.
/// B6 the client's own start (Main.LoadWorldAsync, no measuring run) with the model of loc-closed held to the end: up to
/// "visible" no figure stands, the figures do not run and there is no scatter; at "figures" both are there.
/// B7 two foreign areas lie over the avatar's point (all three at 0 m), stand before loc-open in the map and their recipes
/// never come: the two places of the mount queue go to loc-open first, so it stands all the same.
/// B8 a figure that stands far away asks for its low model only. Bram is the avatar at (63, 127); Ada at (-50, 30) is
/// √(113² + 97²) = 148.9 m off → low, at (93, 127) 30 m → full (the 25–35 m band keeps the full one); the avatar is full
/// wherever the camera is. Nobody is the avatar = the start looks at the world from above → low. A figure that comes later is
/// measured from the camera. Beside the camera the full model follows, and so does the strand hair of a model without a low file.
/// A full file that fails leaves the low body standing and is asked for again after the retry delay, not at once and not from
/// inside its queue job: four failures in a row would hold all three places of the model queue.
/// B9 the avatar's model is asked for by itself, those of all others in one request, and the figures ask nothing again — also
/// when they appear while the answer is still under way. Who is missing in the answer is asked for singly, and a server
/// without the route (null) or a failing one costs one single request each; only the failing one is logged.
/// A crowd of 40 is asked for in chunks of 16, 16 and 8, the nearest first, one request at a time; a figure waits for its own
/// chunk only. A server without the route is asked once.
/// B10 the ground and the rooms' floors share one surface listing and one download of an image both wear (grass: a layer of
/// the ground, here also the floor of loc-open).
/// </summary>
public static class BootStartCheck
{
    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        await Indoor(host, fixtures);
        foreach (bool recipe in new[] { false, true })
        {
            var late = await Release(host, fixtures, early: true, recipe);
            var whole = await Release(host, fixtures, early: false, recipe);
            Need($"B2 the numbers of both starts are the same: {late} / {whole}", late == whole);
        }
        await FiguresEarly(host, fixtures, changed: false);
        await FiguresEarly(host, fixtures, changed: true);
        await LiveMain(host, fixtures);
        await OwnFirst(host, fixtures);
        await FarFigures(host, fixtures);
        foreach (var mode in Enum.GetValues<Together>()) await AskedTogether(host, fixtures, mode);
        foreach (bool served in new[] { true, false }) await Crowd(host, fixtures, served);
        await SurfacesOnce(host, fixtures);
        return "boot start B1-B10 ok (indoor models side by side, own place first, figures with the world)";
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

    private const string FarModel = "/play/locations/loc-closed/model?tier=full";

    /// <param name="recipe">Held back is the recipe of loc-closed, else its model.</param>
    private static async Task<string> Release(Node3D host, string fixtures, bool early, bool recipe)
    {
        var source = new HeldSource(new FixtureSource(Path.Combine(fixtures, "s3c"), fixtures))
            { Hold = url => !recipe && url == FarModel, HoldScene = id => recipe && id == "loc-closed" };
        var world = new Node3D(); host.AddChild(world);
        var stages = new List<string>();
        var builder = new WorldBuilder(source, _ => { }, strict: true);
        try
        {
            var build = builder.BuildAsync(world, null, new WorldBuilder.BuildHooks { Stage = stages.Add, OwnPlaceFirst = early });
            await Wait(host, () => recipe ? source.ScenesAsked.Contains("loc-closed") : source.Held.Count > 0);
            if (early) await Wait(host, () => build.IsCompleted);
            else await Frames(host, 60);
            if (early)
            {
                Need("B2 the world is handed over", build.IsCompletedSuccessfully && string.Join(",", stages) == "world,scenes,tiles");
                Need("B2 with the own place standing", builder.Slots["loc-open"] is { Ready: true, Ring: Ring.Near });
                Need("B2 and the other one on its way", !builder.Filled.IsCompleted && !builder.Slots.ContainsKey("loc-closed"));
                Need("B2 the opened place is known", build.Result.OpenLocation == "loc-open");
                Need("B2 the scenery's layers are there", builder.WorldProps is not null && builder.Viaducts is not null && builder.Flights is not null);
            }
            else Need("B3 the build waits for every place", !build.IsCompleted && !stages.Contains(recipe ? "scenes" : "tiles"));
            source.FreeAll();
            await Wait(host, () => build.IsCompleted && builder.Filled.IsCompleted);
            await builder.Filled;
            Need("B2 the rest stands", builder.Slots["loc-closed"].Ready && builder.Residency.Ring("loc-far") == Ring.Far);
            Need($"B2 each recipe is asked for once: {string.Join(" ", source.ScenesAsked)}", source.ScenesAsked.Distinct().Count() == source.ScenesAsked.Count);
            return build.Result.Summary();
        }
        finally { await Close(source, builder, world); }
    }

    private static async Task OwnFirst(Node3D host, string fixtures)
    {
        var fixture = new FixtureSource(Path.Combine(fixtures, "s3c"), fixtures);
        using var plain = await fixture.GetWorldMapAsync();
        var map = JsonNode.Parse(plain.RootElement.GetRawText())!;
        for (int i = 0; i < 2; i++)
            ((JsonArray)map["locations"]!).Insert(0, new JsonObject
            {
                ["id"] = "over-" + i, ["name"] = "over-" + i, ["pos_x"] = 64, ["pos_z"] = 120, ["plan_width_m"] = 40,
                ["boundary"] = new JsonArray(new JsonArray(-20, -20), new JsonArray(20, -20), new JsonArray(20, 20), new JsonArray(-20, 20)),
            });
        var source = new HeldSource(fixture) { HoldScene = id => id.StartsWith("over-", StringComparison.Ordinal), Map = map.ToJsonString() };
        var world = new Node3D(); host.AddChild(world);
        var builder = new WorldBuilder(source, _ => { }, strict: true);
        try
        {
            var build = builder.BuildAsync(world, null, new WorldBuilder.BuildHooks { OwnPlaceFirst = true });
            await Wait(host, () => source.ScenesAsked.Count(id => id.StartsWith("over-", StringComparison.Ordinal)) == 2);
            await Wait(host, () => build.IsCompleted);
            Need("B7 the own place stands before two slow foreign ones", build.IsCompletedSuccessfully
                && builder.Slots["loc-open"] is { Ready: true, Ring: Ring.Near } && !builder.Slots.ContainsKey("over-0") && !builder.Slots.ContainsKey("over-1"));
            source.FreeAll();
            await Wait(host, () => builder.Filled.IsCompleted);
            Need("B7 the others follow", builder.Slots.ContainsKey("over-0") && builder.Slots.ContainsKey("over-1"));
        }
        finally { await Close(source, builder, world); }
    }

    private static async Task FiguresEarly(Node3D host, string fixtures, bool changed)
    {
        var fixture = new FixtureSource(fixtures);
        var source = new HeldSource(fixture) { HoldScene = _ => true };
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

    private const string Ada = "Ada Wren", Bram = "Bram Holt";
    private const string AdaFull = "/characters/Ada%20Wren/model3d/file?v=fixtureada000001", AdaLow = "/characters/Ada%20Wren/model3d/file?tier=low&v=fixtureadalow01";

    private static async Task FarFigures(Node3D host, string fixtures)
    {
        await One("far", Bram, (-50, 30), early: true, FigureTier.Low);
        await One("in the band", Bram, (93, 127), early: true, FigureTier.Full);
        await One("herself", Ada, (-50, 30), early: true, FigureTier.Full);
        await One("without an avatar", null, (-50, 30), early: true, FigureTier.Low);
        await One("later", Bram, (-50, 30), early: false, FigureTier.Low);
        await One("strand hair", Bram, (-50, 30), early: true, FigureTier.Low, HairStrandCheck.Glb());
        await FullFileFails(1);
        await FullFileFails(4);

        async Task FullFileFails(int times)
        {
            var files = new FixtureSource(fixtures);
            int asked = 0;
            var source = new FixtureSource(fixtures) { ByteDownload = url =>
                url == AdaFull && ++asked <= times ? Task.FromException<byte[]>(new IOException("down")) : files.GetBytesAsync(url) };
            using var plain = await source.GetWorldMapAsync();
            using var relief = await source.GetHeightfieldAsync();
            var figures = new FigureManager(source, new WorldHeight(HeightfieldOverview.Parse(relief.RootElement)), _ => { }, strict: false)
                { AutoTick = false, RetryDelayS = 0.5, CameraPosition = () => new Vector3(63, 1000, 127) };
            host.AddChild(figures);
            try
            {
                await figures.InitAsync();
                figures.ApplyPolled(plain.RootElement.Clone());
                await Wait(host, () => figures.FirstPollDone.IsCompleted);
                var ada = figures.Figures[Ada];
                var upgrade = figures.TickTiers(ada.Position);
                await Wait(host, () => upgrade.IsCompleted);
                Need($"B8 a failed full file: the low body stays, asked once: {asked} {ada.LoadedTier}", asked == 1 && ada.LoadedTier == FigureTier.Low && ada.WantedTier == FigureTier.Full);
                await figures.TickTiers(ada.Position);
                Need("B8 a failed full file: no new request before the delay is over", asked == 1);
                await Wait(host, () => ada.LoadedTier == FigureTier.Full);
                Need($"B8 a failed full file: one more request per delay: {asked}", asked == times + 1 && ada.LoadedUrl == AdaFull);
            }
            finally { figures.Free(); }
        }

        async Task One(string what, string? avatar, (double X, double Z) at, bool early, FigureTier first, byte[]? hair = null)
        {
            var source = hair is null ? new FixtureSource(fixtures) : new FixtureSource(fixtures)
                { ByteDownload = url => url == AdaFull ? Task.FromResult(hair) : Task.FromException<byte[]>(new IOException(url)) };
            if (hair is not null)
                source.ModelAnswers[Ada] = "{\"model\": {\"format\": \"glb\", \"rig\": \"mixamo\", \"url\": \"" + AdaFull
                    + "\", \"hair_strands\": {\"url\": \"/strands\", \"sha256\": \"aa\"}}, \"animation_sets\": []}";
            using var plain = await source.GetWorldMapAsync();
            var map = JsonNode.Parse(plain.RootElement.GetRawText())!;
            map["avatar"] = avatar;
            var rows = (JsonArray)map["characters"]!;
            rows.Single(r => (string?)r!["name"] == Ada)!["pos"] = new JsonObject { ["x"] = at.X, ["z"] = at.Z };
            using var polled = JsonDocument.Parse(map.ToJsonString());
            using var relief = await source.GetHeightfieldAsync();
            var figures = new FigureManager(source, new WorldHeight(HeightfieldOverview.Parse(relief.RootElement)), _ => { }, strict: false)
                { AutoTick = false, CameraPosition = () => new Vector3(63, 1000, 127) };
            host.AddChild(figures);
            try
            {
                await figures.InitAsync();
                if (early) figures.PreloadModels(polled.RootElement);
                await Frames(host, 3);
                figures.ApplyPolled(polled.RootElement.Clone());
                await Wait(host, () => figures.FirstPollDone.IsCompleted);
                var ada = figures.Figures[Ada];
                Need($"B8 {what}: stands on the {first} model: {ada.LoadedTier} {ada.LoadedUrl}", ada.Api == Figure.ModelAnswer.Ready && ada.LoadedTier == first && ada.WantedTier == first);
                if (hair is null)
                    Need($"B8 {what}: asks for one of the two files: {string.Join(" ", source.ByteRequests)}",
                        source.ByteRequests.Contains(AdaFull) == (first == FigureTier.Full) && source.ByteRequests.Contains(AdaLow) == (first == FigureTier.Low));
                if (avatar is not null) Need($"B8 {what}: the avatar is full", figures.Figures[avatar].LoadedTier == FigureTier.Full);
                await figures.TickTiers(ada.Position);
                Need($"B8 {what}: full beside the camera", ada.LoadedTier == FigureTier.Full && ada.LoadedUrl == AdaFull);
                if (hair is not null) Need("B8 strand hair: it has its source there", ada.StrandSource is not null);
            }
            finally { figures.Free(); }
        }
    }

    private enum Together { Answered, Late, OneMissing, NoRoute, Failing }

    private static async Task AskedTogether(Node3D host, string fixtures, Together mode)
    {
        var fixture = new FixtureSource(fixtures);
        var late = new TaskCompletionSource();
        var common = new List<string>();
        var source = new HeldSource(fixture) { Models = async names =>
        {
            common.Add(string.Join(",", names));
            if (mode == Together.Late) await late.Task;
            if (mode == Together.NoRoute) return null;
            if (mode == Together.Failing) throw new IOException("down");
            using var all = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(fixtures, "model3d.json")));
            var models = new JsonObject();
            foreach (var name in names)
                if (mode != Together.OneMissing || name != Ada) models[name] = JsonNode.Parse(all.RootElement.GetProperty(name) is { ValueKind: JsonValueKind.Object } m ? m.GetRawText() : "{\"model\": null}");
            return JsonDocument.Parse(new JsonObject { ["models"] = models }.ToJsonString());
        } };
        using var plain = await fixture.GetWorldMapAsync();
        var map = JsonNode.Parse(plain.RootElement.GetRawText())!;
        map["avatar"] = Bram;
        using var polled = JsonDocument.Parse(map.ToJsonString());
        using var relief = await fixture.GetHeightfieldAsync();
        var log = new List<string>();
        var figures = new FigureManager(source, new WorldHeight(HeightfieldOverview.Parse(relief.RootElement)), log.Add, strict: false) { AutoTick = false };
        host.AddChild(figures);
        try
        {
            await figures.InitAsync();
            figures.PreloadModels(polled.RootElement);
            await Frames(host, 3);
            figures.ApplyPolled(polled.RootElement.Clone());
            await Frames(host, 10);
            late.TrySetResult();
            await Wait(host, () => figures.FirstPollDone.IsCompleted);
            var single = fixture.ModelRequests.OrderBy(n => n, StringComparer.Ordinal).ToList();
            var wanted = mode switch { Together.Answered or Together.Late => new[] { Bram }, Together.OneMissing => new[] { Ada, Bram }, _ => new[] { Ada, Bram, "Cleo Marsh" } };
            Need($"B9 {mode}: one request for the others: {string.Join(" | ", common)}", common.Count == 1 && common[0] == Ada + ",Cleo Marsh");
            Need($"B9 {mode}: single requests: {string.Join(", ", single)}", single.SequenceEqual(wanted));
            Need($"B9 {mode}: both models stand", figures.Figures[Ada].Api == Figure.ModelAnswer.Ready && figures.Figures[Bram].Api == Figure.ModelAnswer.Ready
                && figures.Figures["Cleo Marsh"].Api == Figure.ModelAnswer.None);
            Need($"B9 {mode}: logged", log.Any(l => l.Contains("common model request")) == (mode == Together.Failing));
        }
        finally { figures.Free(); }
    }

    private static async Task Crowd(Node3D host, string fixtures, bool served)
    {
        const int crowd = 40;
        var fixture = new FixtureSource(fixtures);
        var asked = new List<string[]>();
        int running = 0, most = 0;
        var second = new TaskCompletionSource();
        var source = new HeldSource(fixture) { Models = async names =>
        {
            asked.Add(names.ToArray());
            most = Math.Max(most, ++running);
            try
            {
                if (!served) return null;
                if (asked.Count > 1) await second.Task;
                using var all = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(fixtures, "model3d.json")));
                var models = new JsonObject();
                foreach (var name in names) models[name] = JsonNode.Parse(name == "c0" ? all.RootElement.GetProperty(Ada).GetRawText() : "{\"model\": null}");
                return JsonDocument.Parse(new JsonObject { ["models"] = models }.ToJsonString());
            }
            finally { running--; }
        } };
        using var plain = await fixture.GetWorldMapAsync();
        var map = JsonNode.Parse(plain.RootElement.GetRawText())!;
        map["avatar"] = Bram;
        var rows = (JsonArray)map["characters"]!;
        foreach (var row in rows.Where(r => (string?)r!["name"] != Bram).ToList()) rows.Remove(row);
        // The farthest first in the map: c39 … c0, 10 m apart along x, Bram at (63, 127).
        for (int i = crowd - 1; i >= 0; i--)
            rows.Add(new JsonObject { ["name"] = "c" + i, ["pos"] = new JsonObject { ["x"] = 73 + 10 * i, ["z"] = 127 }, ["model_sig"] = "s" });
        using var polled = JsonDocument.Parse(map.ToJsonString());
        using var relief = await fixture.GetHeightfieldAsync();
        var figures = new FigureManager(source, new WorldHeight(HeightfieldOverview.Parse(relief.RootElement)), _ => { }, strict: false) { AutoTick = false };
        host.AddChild(figures);
        try
        {
            await figures.InitAsync();
            figures.PreloadModels(polled.RootElement);
            if (served)
            {
                await Wait(host, () => source.Asked.Contains(AdaFull));
                Need("B9 crowd: the nearest loads while the second request runs", !second.Task.IsCompleted);
                await Wait(host, () => asked.Count == 2);
                await Frames(host, 10);
                Need($"B9 crowd: one request at a time: {asked.Count}", asked.Count == 2);
                second.SetResult();
                await Wait(host, () => asked.Count == 3);
                await Frames(host, 10);
                Need($"B9 crowd: single requests: {string.Join(", ", fixture.ModelRequests)}", fixture.ModelRequests.SequenceEqual(new[] { Bram }));
                Need("B9 crowd: chunks by distance", most == 1 && asked.Select(a => a.Length).SequenceEqual(new[] { 16, 16, 8 })
                    && asked.SelectMany(a => a).SequenceEqual(Enumerable.Range(0, crowd).Select(i => "c" + i)));
            }
            else
            {
                await Wait(host, () => fixture.ModelRequests.Count == crowd + 1);
                Need($"B9 crowd: a server without the route is asked once: {asked.Count}", asked.Count == 1);
            }
        }
        finally { figures.Free(); }
    }

    private static async Task SurfacesOnce(Node3D host, string fixtures)
    {
        const string grass = "/assets/surface-textures/ground_grass.png";
        foreach (bool live in new[] { false, true })
        {
            var source = new HeldSource(new FixtureSource(Path.Combine(fixtures, "s3c"), fixtures)) { Floor = "grass" };
            var world = new Node3D(); host.AddChild(world);
            var builder = new WorldBuilder(source, _ => { }, strict: true);
            try
            {
                var build = builder.BuildAsync(world, null, new WorldBuilder.BuildHooks { OwnPlaceFirst = live });
                await Wait(host, () => build.IsCompleted && builder.Filled.IsCompleted);
                await build;
                Need("B10 the ground wears the grass", builder.Ground!.SliceSources.Contains("texture:grass"));
                Need("B10 the floor wears it too", builder.Surfaces!.SurfaceFor("grass", floor: true) is not null);
                Need($"B10 one listing: {source.SurfaceListings}", source.SurfaceListings == 1);
                Need($"B10 the image is asked for once: {source.Asked.Count(u => u == grass)}", source.Asked.Count(u => u == grass) == 1);
            }
            finally { await Close(source, builder, world); }
        }

        // The files by themselves: the first two calls share a load, each with an image of its own; the third loads again, and
        // so does every call after the release, on a full store (the image has 4 bytes per pixel) and after a failure.
        var asked = new List<string>();
        bool down = false;
        var plain = new FixtureSource(fixtures) { ByteDownload = url =>
        {
            asked.Add(url);
            return down ? Task.FromException<byte[]>(new IOException("down")) : Task.FromResult(File.ReadAllBytes(Path.Combine(fixtures, "ground_grass.png")));
        } };
        var files = new SurfaceFiles(plain);
        var both = await Task.WhenAll(files.TakeAsync(grass), files.TakeAsync(grass));
        Need("B10 one load for two", asked.Count == 1 && !ReferenceEquals(both[0], both[1]) && both[0].GetData().SequenceEqual(both[1].GetData()));
        both[0].Fill(Colors.Red);
        Need("B10 each has its own pixels", !both[0].GetData().SequenceEqual(both[1].GetData()));
        await files.TakeAsync(grass);
        Need("B10 the third loads again", asked.Count == 2);
        files.Release();
        await files.TakeAsync(grass); await files.TakeAsync(grass);
        Need("B10 nothing is kept after the release", asked.Count == 4);
        var small = new SurfaceFiles(plain, heldMax: 4L * both[1].GetWidth() * both[1].GetHeight() - 1);
        await small.TakeAsync(grass); await small.TakeAsync(grass);
        Need("B10 nothing is kept above the limit", asked.Count == 6);
        var again = new SurfaceFiles(plain);
        down = true;
        try { await again.TakeAsync(grass); Need("B10 a failure is thrown", false); } catch (IOException) { }
        down = false;
        await again.TakeAsync(grass);
        Need("B10 a failed load is tried again", asked.Count == 8);
        var listing = new HeldSource(new FixtureSource(fixtures)) { ListingFails = 1 };
        var shared = new SurfaceFiles(listing);
        try { await shared.ListingAsync(); Need("B10 a failed listing is thrown", false); } catch (IOException) { }
        Need("B10 a failed listing is asked for again", (await shared.ListingAsync()).Count > 0 && listing.SurfaceListings == 2);
        await shared.ListingAsync();
        Need("B10 a good one is kept", listing.SurfaceListings == 2);
    }

    private static async Task LiveMain(Node3D host, string fixtures)
    {
        const BindingFlags own = BindingFlags.Instance | BindingFlags.NonPublic;
        var source = new HeldSource(new FixtureSource(Path.Combine(fixtures, "s3c"), fixtures)) { Hold = url => url == FarModel };
        var main = new StartMain { Name = "StartMain" };
        T? Field<T>(string name) where T : class => (T?)typeof(Main).GetField(name, own)!.GetValue(main);
        object? Call(string name) => typeof(Main).GetMethod(name, own)!.Invoke(main, null);
        try
        {
            host.AddChild(main);
            typeof(Main).GetField("_options", own)!.SetValue(main, new CliOptions(null, null, null, false) { Scatter = true, NoHud = true });
            typeof(Main).GetField("_source", own)!.SetValue(main, source);
            Call("BuildStage");
            var load = (Task)Call("LoadWorldAsync")!;
            var boot = Field<BootTracker>("_bootState")!;
            var seen = new Dictionary<string, (bool Handed, int Figures, bool Running, bool Scatter)>();
            void Look()
            {
                if (boot.Order.Count == 0 || seen.ContainsKey(boot.Order[^1])) return;
                var figures = main.FindChildren("Figures", "", true, false).OfType<FigureManager>().SingleOrDefault();
                seen[boot.Order[^1]] = (Field<FigureManager>("_figures") is not null, figures?.Figures.Count ?? 0,
                    figures?.IsProcessing() ?? false, Field<ScatterLayer>("_scatter") is not null);
            }
            boot.Changed += Look;
            await Wait(host, () => load.IsCompleted);
            await load;
            string story = string.Join("; ", seen.Select(s => $"{s.Key} {s.Value}"));
            Need("B6 the start ends: " + story, string.Join(",", boot.Order) == "world,scenes,tiles,visible,figures,arrival" && boot.Note is null);
            Need("B6 no figure and no scatter up to the picture: " + story,
                new[] { "scenes", "tiles", "visible" }.All(s => seen[s] == (false, 0, false, false)));
            Need("B6 both follow: " + story, seen["figures"] is { Handed: true, Figures: > 0, Running: true, Scatter: true });
            var builder = Field<WorldBuilder>("_builder")!;
            Need("B6 before the ring is whole", !builder.Filled.IsCompleted && !builder.Slots.ContainsKey("loc-closed")
                && builder.Slots["loc-open"].Ready && builder.Models!.Mounts.Active);
            source.FreeAll();
            await Wait(host, () => builder.Filled.IsCompleted);
            Need("B6 the rest stands", builder.Slots["loc-closed"].Ready);
        }
        finally
        {
            source.FreeAll();
            main.Free();
            await Frames(host, 2);
        }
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
        public Func<string, bool> HoldScene = _ => false;
        public List<string> ScenesAsked { get; } = new();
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
            ScenesAsked.Add(id);
            if (HoldScene(id)) await _scenes.Task;
            ScenesAnswered++;
            if (Floor is not { } floor) return await fixture.GetLocationSceneAsync(id);
            using var scene = await fixture.GetLocationSceneAsync(id);
            return scene is null ? null : JsonDocument.Parse(scene.RootElement.GetRawText().Replace("\"planks\"", $"\"{floor}\""));
        }

        public Task<JsonDocument> GetAnimationClipsAsync() { ClipListings++; return fixture.GetAnimationClipsAsync(); }
        public Task<JsonDocument?> GetCharacterModelAsync(string name) => fixture.GetCharacterModelAsync(name);
        public Func<IReadOnlyList<string>, Task<JsonDocument?>> Models = _ => Task.FromResult<JsonDocument?>(null);
        public Task<JsonDocument?> GetFigureModelsAsync(IReadOnlyList<string> names) => Models(names);
        /// <summary>Another world map than the fixture's.</summary>
        public string? Map;
        public Task<JsonDocument> GetWorldMapAsync() => Map is { } map ? Task.FromResult(JsonDocument.Parse(map)) : fixture.GetWorldMapAsync();
        public Task<JsonDocument> GetHeightfieldAsync() => fixture.GetHeightfieldAsync();
        public Task<JsonDocument> GetHeightTilesAsync(IReadOnlyList<(int Tx, int Tz)> keys) => fixture.GetHeightTilesAsync(keys);
        public Task<JsonDocument> GetLocations3dAsync() => fixture.GetLocations3dAsync();
        public Task<JsonDocument> GetTerrainAsync() => fixture.GetTerrainAsync();
        public Task<JsonDocument> GetTerrainLayersAsync(IReadOnlyList<string> keys) => fixture.GetTerrainLayersAsync(keys);
        /// <summary>The surface kind of loc-open's floor instead of the fixture's.</summary>
        public string? Floor;
        public int SurfaceListings, ListingFails;
        public Task<JsonDocument> GetSurfaceTexturesAsync()
            => ++SurfaceListings <= ListingFails ? Task.FromException<JsonDocument>(new IOException("down")) : fixture.GetSurfaceTexturesAsync();
    }

    private static void Need(string label, bool ok) { if (!ok) throw new InvalidOperationException(label); }
}

/// <summary>The client's entry scene without its own start (the command line, the login): the check calls the world build.</summary>
internal sealed partial class StartMain : Main
{
    public override void _Ready() { }
}
