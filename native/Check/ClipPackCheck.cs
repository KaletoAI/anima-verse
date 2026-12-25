using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Cache;
using AnimaNative.Figures;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// How the clip library comes in, over a transport that writes down every request (part of <c>--check=cache</c>). The
/// bridges world as the server lists it: eight clips under their content version, and one pack with all of them.
///   K1 cold: one request for the pack, none for a clip; the plans equal the ones made over a complete library.
///   K2 again: no request at all, no import, plan or fit. From disk: rig + 8 imports, 2 plans, and
///      13 fits: the 12 of FigureCacheCheck, whose chair bridge only Mia has, plus that bridge on Bea's rig (here it is listed for all).
///   K3 one clip changed: one request, for that clip; one import.
///   K4 pack and the three clips nobody plays at the start (get-up-chair, get-up-bed, start-walk) held back: both figures
///      are there and play; released, the plans are the ones of K1 and no clip was asked for twice.
///   K5 the pack is garbage: eight single requests, the same library.
///   K6 an unplayed clip answers 404: its action is gone once the library is through, everything else stands. A lost
///      movement clip (walk) is settled before the body is shown.
///   K7 an address whose bytes are others (the server went on): loaded, and filed under its bytes, not the address.
///   K8 the pairs world, Ben's handshake half held back: he joins, holds his point, and plays it when it came.
/// </summary>
internal static class ClipPackCheck
{
    private const double Dt = 1.0 / 60;
    private const int MaxFrames = 600;
    private static readonly string[] Unplayed = { "get-up-chair", "get-up-bed", "commanding" };

    /// <summary>The server of the check: the fixture's clips under content versions, the pack, a log, gates and faults.</summary>
    private sealed class Server : HttpMessageHandler
    {
        public const string PackUrl = "/assets/animation-pack?v=";
        private readonly FixtureSource _files;
        private readonly Dictionary<string, byte[]> _clips = new();
        private readonly List<string> _log = new();
        public JsonObject Listing { get; }
        public Func<string, Task>? Gate;
        public Func<string, bool> Missing = _ => false;
        public byte[] Pack;

        public Server(FixtureSource files, JsonObject listing, string? change = null, byte[]? changed = null, string? stale = null)
        {
            _files = files;
            Listing = listing;
            var rows = new JsonArray();
            using var body = new MemoryStream();
            foreach (var group in new[] { "clips", "alt_clips" })
                foreach (var clip in listing[group]?.AsArray() ?? new JsonArray())
                {
                    string url = (string)clip!["url"]!;
                    var bytes = files.GetBytesAsync(url).Result;
                    if (change is not null && url.Contains(change)) bytes = changed!;
                    url = url.Split('?')[0] + "?v=" + Version(bytes);
                    // The address of the file that was there before, its bytes the ones of today.
                    if (stale is not null && url.Contains(stale)) url = url.Split('?')[0] + "?v=0123456789abcdef";
                    clip["url"] = url;
                    _clips[url] = bytes;
                    rows.Add(new JsonObject { ["url"] = url, ["offset"] = body.Length, ["length"] = bytes.Length });
                    body.Write(bytes);
                }
            var index = Encoding.UTF8.GetBytes(new JsonObject { ["clips"] = rows }.ToJsonString());
            Pack = "ANIMAPK1"u8.ToArray().Concat(BitConverter.GetBytes((uint)index.Length)).Concat(index).Concat(body.ToArray()).ToArray();
            listing["pack"] = new JsonObject { ["url"] = PackUrl + Version(index), ["size"] = Pack.Length };
        }

        private static string Version(byte[] bytes) => Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant()[..16];
        public string[] Clips { get { lock (_log) return _log.Where(u => u.StartsWith("/assets/animation-clips/")).ToArray(); } }
        public int Packs { get { lock (_log) return _log.Count(u => u.StartsWith(PackUrl)); } }
        public string Asked => $"{Packs} pack, {Clips.Length} clips: {string.Join(" ", Clips)}";

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct)
        {
            string url = request.RequestUri!.PathAndQuery;
            lock (_log) _log.Add(url);
            if (Gate?.Invoke(url) is { } gate) await gate;
            if (Missing(url)) return new HttpResponseMessage(HttpStatusCode.NotFound) { Content = new ByteArrayContent(Array.Empty<byte>()) };
            var body = url.StartsWith(PackUrl) ? Pack : _clips.TryGetValue(url, out var clip) ? clip : await _files.GetBytesAsync(url);
            var response = new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(body) };
            response.Headers.TryAddWithoutValidation("ETag", "\"" + Version(body) + "\"");
            response.Headers.TryAddWithoutValidation("Cache-Control", "public, max-age=31536000, immutable");
            return response;
        }
    }

    private sealed class Source(FixtureSource other, JsonObject listing, Func<string, Task<byte[]>> download) : IWorldSource
    {
        public Task<byte[]> GetBytesAsync(string url) => download(url);
        public Task<JsonDocument> GetAnimationClipsAsync() => Task.FromResult(JsonDocument.Parse(listing.ToJsonString()));
        public Task<JsonDocument> GetWorldMapAsync() => other.GetWorldMapAsync();
        public Task<JsonDocument> GetHeightfieldAsync() => other.GetHeightfieldAsync();
        public Task<JsonDocument> GetHeightTilesAsync(IReadOnlyList<(int Tx, int Tz)> keys) => other.GetHeightTilesAsync(keys);
        public Task<JsonDocument> GetHeightTileStatsAsync(IReadOnlyList<(int Tx, int Tz)> keys) => other.GetHeightTileStatsAsync(keys);
        public Task<JsonDocument> GetLocations3dAsync() => other.GetLocations3dAsync();
        public Task<JsonDocument?> GetLocationSceneAsync(string id) => other.GetLocationSceneAsync(id);
        public Task<JsonDocument> GetTerrainAsync() => other.GetTerrainAsync();
        public Task<JsonDocument> GetTerrainLayersAsync(IReadOnlyList<string> keys) => other.GetTerrainLayersAsync(keys);
        public Task<JsonDocument> GetSurfaceTexturesAsync() => other.GetSurfaceTexturesAsync();
        public Task<JsonDocument?> GetCharacterModelAsync(string name) => other.GetCharacterModelAsync(name);
    }

    /// <summary>One start of the client over the disk cache in <paramref name="Root"/>.</summary>
    private sealed record Boot(FigureManager Manager, FigureCache Cache, AnimaApi Api, DiskCache Disk) : IDisposable
    {
        public void Dispose() { Manager.Free(); Api.Dispose(); Disk.Dispose(); }
        public string Plans => string.Join(" | ", Manager.Figures.Keys.OrderBy(n => n, StringComparer.Ordinal).Where(n => Manager.ClipsOf(n) is not null)
            .Select(n => { var c = Manager.ClipsOf(n)!; return $"{n}: {string.Join(",", c.Actions)} {c.PlannedClips}/{c.PlannedTracks}/{c.PlannedKeys}"; }));
    }

    public static async Task RunAsync(Node3D host, string fixtures, string root, Action<bool, string> expect)
    {
        await BridgesAsync(host, fixtures, root, expect);
        await PairAsync(host, fixtures, Path.Combine(root, "pair"), expect);
    }

    private static JsonObject ListingOf(string dir) => JsonNode.Parse(File.ReadAllText(Path.Combine(dir, "animation_clips.json")))!.AsObject();

    private static async Task<Boot> Start(Node3D world, WorldBuilder builder, FixtureSource files, Server server, string root)
    {
        var origin = new Uri("https://pack.fixture.test");
        var disk = new DiskCache(root, origin);
        var api = new AnimaApi(origin.ToString(), server, disk);
        var cache = new FigureCache(disk);
        var mgr = new FigureManager(new Source(files, server.Listing, api.GetBytesAsync), builder.Height!, _ => { }, strict: true, cache)
        {
            AutoTick = false, ClipFit = ClipFitMode.Lazy, Slots = () => builder.Slots, GroundMoveAt = builder.FigureGroundMove,
            GroundYAt = builder.FigureGroundY, SeatYAt = builder.PairSeatY, RoomStandAt = builder.PairRoomStandY,
        };
        world.AddChild(mgr);
        await mgr.InitAsync();
        return new Boot(mgr, cache, api, disk);
    }

    private static async Task<bool> Until(Node host, Func<bool> done, int frames = MaxFrames)
    {
        for (int i = 0; i < frames && !done(); i++) await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
        return done();
    }

    private static async Task Everything(FigureManager mgr)
    {
        foreach (var name in mgr.Figures.Keys)
            if (mgr.ClipsOf(name) is { } clips) await clips.EnsureAllAsync();
    }

    private static async Task BridgesAsync(Node3D host, string fixtures, string root, Action<bool, string> expect)
    {
        string dir = Path.Combine(fixtures, "bridges");
        var files = new FixtureSource(dir, fixtures);
        var world = new Node3D();
        host.AddChild(world);
        var builder = new WorldBuilder(files, _ => { }, strict: true);
        try
        {
            await builder.BuildAsync(world, "Hall");
            using var map = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, "worldmap.json")));

            // The whole library first, then the figures.
            async Task<Boot> Whole(Server server, string at)
            {
                var boot = await Start(world, builder, files, server, at);
                await boot.Manager.Clips.WaitClipsAsync();
                await boot.Manager.Apply(map.RootElement);
                await Everything(boot.Manager);
                return boot;
            }

            string plans, main = Path.Combine(root, "main");
            var server = new Server(files, ListingOf(dir));
            using (var cold = await Whole(server, main))
            {
                plans = cold.Plans;
                expect(server.Packs == 1 && server.Clips.Length == 0, "K1 cold: the pack once and no single clip — " + server.Asked);
                expect(cold.Manager.Clips.ClipsLoaded == 8 && cold.Cache.Imports == 9 && cold.Cache.Plans == 2 && cold.Cache.Fits == 13,
                    $"K1 cold: rig + 8 imports, 2 plans, 13 fits — {cold.Cache.Imports}/{cold.Cache.Plans}/{cold.Cache.Fits}");
            }
            server = new Server(files, ListingOf(dir));
            using (var warm = await Whole(server, main))
            {
                expect(server.Packs == 0 && server.Clips.Length == 0, "K2 again: nothing is asked for — " + server.Asked);
                expect(warm.Cache.Imports == 0 && warm.Cache.Plans == 0 && warm.Cache.Fits == 0 && warm.Cache.ImportedHits == 9
                    && warm.Cache.PlanHits == 2 && warm.Cache.FitHits == 13 && warm.Plans == plans, "K2 again: imports, plans and fits from disk");
            }
            var bed = await files.GetBytesAsync((string)ListingOf(dir)["clips"]!.AsArray().First(c => (string)c!["kind"]! == "get-up-bed")!["url"]!);
            server = new Server(files, ListingOf(dir), "get-up-chair", bed);
            using (var changed = await Whole(server, main))
            {
                expect(server.Packs == 0 && server.Clips.Length == 1 && server.Clips[0].Contains("get-up-chair"), "K3 one clip changed: only that one — " + server.Asked);
                expect(changed.Cache.Imports == 1, $"K3 one import — {changed.Cache.Imports}");
            }

            // K4: the figures do not wait for what they do not play.
            var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            server = new Server(files, ListingOf(dir))
            {
                Gate = url => url.StartsWith(Server.PackUrl) || Unplayed.Any(url.Contains) ? gate.Task : Task.CompletedTask,
            };
            using (var early = await Start(world, builder, files, server, Path.Combine(root, "early")))
            {
                var library = early.Manager.Clips.WaitClipsAsync();
                var applied = early.Manager.Apply(map.RootElement);
                bool shown = await Until(host, () => applied.IsCompleted);
                expect(shown && !library.IsCompleted, "K4 the figures are built while the library is still loading — " + server.Asked);
                if (shown)
                {
                    early.Manager.Tick(0.1);
                    var (mia, bea) = (early.Manager.Figures["Mia Chair"], early.Manager.Figures["Bea Bed"]);
                    expect(mia.CurrentClip == "sitting-at-the-table" && bea.CurrentClip == "laying", $"K4 they play — {mia.CurrentClip} {bea.CurrentClip}");
                    expect(mia.ClipKinds.Contains("get-up-chair") && !mia.Player!.HasAnimation("get-up-chair"), "K4 the bridge is planned, not there yet");
                    expect(!early.Manager.ClipsOf("Mia Chair")!.Request("get-up-chair"), "K4 asking for it starts its load");
                    expect(await Until(host, () => server.Clips.Any(u => u.Contains("get-up-chair"))), "K4 a wanted clip does not wait for the pack");
                }
                gate.SetResult();
                await library;
                await applied;
                expect(await Until(host, () => early.Plans == plans), $"K4 through: the plans of the complete library — {early.Plans} vs {plans}");
                await Everything(early.Manager);
                expect(early.Manager.Figures["Mia Chair"].ClipKeys == early.Manager.ClipsOf("Mia Chair")!.PlannedKeys, "K4 the figure's numbers follow");
                expect(server.Packs == 1 && server.Clips.Distinct().Count() == server.Clips.Length, "K4 nothing is asked for twice — " + server.Asked);
            }
            server = new Server(files, ListingOf(dir));
            using (var next = await Start(world, builder, files, server, Path.Combine(root, "early")))
            {
                await next.Manager.Apply(map.RootElement);
                await next.Manager.Clips.WaitClipsAsync();
                expect(await Until(host, () => next.Plans == plans) && next.Cache.Plans == 0 && server.Packs + server.Clips.Length == 0,
                    $"K4 the next start takes the stored plans — {next.Cache.Plans} plans, {server.Asked}");
            }

            server = new Server(files, ListingOf(dir)) { Pack = new byte[] { 1, 2, 3 } };
            using (var broken = await Whole(server, Path.Combine(root, "broken")))
                expect(server.Packs == 1 && server.Clips.Length == 8 && broken.Plans == plans, "K5 a broken pack: the clips one by one — " + server.Asked);

            server = new Server(files, ListingOf(dir)) { Pack = new byte[] { 1, 2, 3 }, Missing = url => url.Contains("get-up-chair") };
            using (var lost = await Start(world, builder, files, server, Path.Combine(root, "lost")))
            {
                await lost.Manager.Apply(map.RootElement);
                await lost.Manager.Clips.WaitClipsAsync();
                bool Gone(string name) => !lost.Manager.Figures[name].ClipKinds.Contains("get-up-chair");
                expect(await Until(host, () => Gone("Mia Chair") && Gone("Bea Bed")) && lost.Manager.Clips.ClipsFailed == 1, "K6 the lost clip's action is gone");
                await Everything(lost.Manager);
                expect(lost.Manager.ClipsOf("Mia Chair")!.PlannedClips == 7 && lost.Manager.ClipsOf("Mia Chair")!.PlannedKeys > 0, "K6 the other seven stand");
            }

            // Mia has no walk of her own: what she plays instead only the whole library can tell, so her build waits for it.
            server = new Server(files, ListingOf(dir)) { Pack = new byte[] { 1, 2, 3 }, Missing = url => url.Contains("/walk.fbx") };
            using (var lame = await Start(world, builder, files, server, Path.Combine(root, "lame")))
            {
                await lame.Manager.Apply(map.RootElement);
                var mia = lame.Manager.Figures["Mia Chair"];
                expect(lame.Manager.Clips.ClipsFailed == 1 && lame.Manager.ClipsOf("Mia Chair")!.ClipOf("walk") is { Kind: not "walk" } && mia.Player!.HasAnimation("walk"),
                    "K6 a movement clip that is lost: a stand-in plays it from the first frame — " + lame.Manager.ClipsOf("Mia Chair")!.ClipOf("walk")?.Kind);
            }

            string old = Path.Combine(root, "stale");
            using (var stale = await Whole(new Server(files, ListingOf(dir), stale: "/walk.fbx"), old))
                expect(stale.Manager.Clips.Clip("walk") is { } walk && walk.CacheIdentity != DerivedKeys.Of(walk.Url, "content", "0123456789abcdef")
                    && stale.Plans == plans, "K7 other bytes than the address names are not filed under it");
        }
        finally { builder.Models?.FreeAll(); world.Free(); }
    }

    private static async Task PairAsync(Node3D host, string fixtures, string root, Action<bool, string> expect)
    {
        string dir = Path.Combine(fixtures, "pairs");
        var files = new FixtureSource(dir, fixtures);
        var world = new Node3D();
        host.AddChild(world);
        var builder = new WorldBuilder(files, _ => { }, strict: true);
        try
        {
            await builder.BuildAsync(world, "Inn");
            builder.Slots["loc-inn"].Fade.Snap(1);
            var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var server = new Server(files, ListingOf(dir))
            {
                Gate = url => url.StartsWith(Server.PackUrl) || url.Contains("greeting-handshake__b") ? gate.Task : Task.CompletedTask,
            };
            using var boot = await Start(world, builder, files, server, root);
            var mgr = boot.Manager;
            async Task<bool> Apply(string file)
            {
                using var map = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, file)));
                var applied = mgr.Apply(map.RootElement);
                return await Until(host, () => applied.IsCompleted);
            }
            expect(await Apply("worldmap.json"), "K8 the figures are there — " + server.Asked);
            var (ann, ben) = (mgr.Figures["Ann Hand"], mgr.Figures["Ben Hand"]);
            for (int i = 0; i < 30; i++) mgr.Tick(Dt);
            expect(ann.CurrentClip == "greeting-handshake__a", "K8 Ann plays her half — " + ann.CurrentClip);
            await Apply("worldmap_poll2.json");
            var own = ben.Position;
            bool held = true;
            for (int i = 0; i < 20; i++)
            {
                mgr.Tick(Dt);
                held &= ben.Position == own && ben.CurrentClip != "greeting-handshake__b";
                await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
            }
            expect(held && server.Clips.Any(u => u.Contains("greeting-handshake__b")), "K8 Ben holds his point while his half is on its way — " + server.Asked);
            gate.SetResult();
            expect(await Until(host, () => { mgr.Tick(Dt); return ben.CurrentClip == "greeting-handshake__b"; }), "K8 Ben plays his half when it came — " + ben.CurrentClip);
            expect(Math.Abs(ann.ClipTime - ben.ClipTime) < 1e-4, $"K8 in phase — {ann.ClipTime} {ben.ClipTime}");
            await mgr.Clips.WaitClipsAsync();
        }
        finally { builder.Models?.FreeAll(); world.Free(); }
    }
}
