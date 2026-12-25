using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Check;
using AnimaNative.Figures;
using AnimaNative.Hud;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using AnimaNative.Sync;
using AnimaNative.Ui;
using AnimaNative.World;
using Godot;

namespace AnimaNative;

/// <summary>
/// Entry scene. Online: login screen → world build → the overview camera framing the world;
/// with <c>--bench</c> the camera drive starts once the world and the first
/// figures have loaded (Task S2). With <c>-- --check</c> / <c>-- --check-bench</c>:
/// the offline self-tests, then quit with their exit code. When gdCEF is linked
/// (and no <c>--no-hud</c>), the React HUD runs over the world (Task S4,
/// <see cref="HudOverlay"/>); this class is its SCENE side: game state, figure
/// selection, the scene's game actions.
///
/// One class in five files: this one holds the state, the start, the window, the stage and the frame
/// hook; <c>App/MainSession.cs</c> the login and the session (launcher, lost session, back to the title),
/// <c>App/MainWorld.cs</c> the world build with its boot stages (and the bench and offline runs),
/// <c>App/MainSync.cs</c> the polling (worldmap poll, push stream, location re-sync, show all) and
/// <c>App/MainHud.cs</c> the HUD wiring (game actions, selection, picking, info panel, open view).
/// </summary>
public partial class Main : Node3D
{
    private CliOptions? _options;
    private AnimaApi? _api;
    /// <summary>What the world is built from: the logged-in API, or the payload dump of <c>--offline</c>.</summary>
    private IWorldSource? _source;
    private WorldBuilder? _builder;
    /// <summary>
    /// The last world-status line (load stage, figures, labels, scatter, sync). The spike's on-screen label is gone —
    /// the player sees the HUD; every part of the line already has its own log lines, and it changes every second.
    /// </summary>
    private string? _statusLine;
    private OverviewCamera? _camera;
    private ShadowCasterGate? _shadowGate;
    private FigureManager? _figures;
    private ScatterLayer? _scatter;
    /// <summary>The terrain streaming of the world (Task 24): anchor, loaders, signatures, the streaming probe.</summary>
    private TerrainStreamer? _streamer;
    private string _groundSummary = "ground[plain]";
    private string _waterSummary = "water[none]";
    private bool _waterDrawn;
    private readonly CancellationTokenSource _stop = new();
    private HudOverlay? _hud;
    private string? _selected;
    // ---- sync (Task 10): the browser's polling cadence, the push stream, the boot stages ----
    private const string WorldmapKey = "c3d-worldmap";
    /// <summary>The clock and timers of the sync layer, pumped every frame (<see cref="_Process"/>).</summary>
    private readonly TimerQueue _timers = new(() => Time.GetTicksMsec());
    private double _nextTickMs = double.PositiveInfinity;
    private SyncStream? _hub;
    private PollScheduler? _poll;
    private IDisposable? _pollSub;
    private BootTracker? _bootState;
    /// <summary>Task 62: bind per-boot measurements without changing MainWorld's stage/report sequence.</summary>
    private BootTracker? _boot
    {
        get => _bootState;
        set
        {
            _bootState = value;
            if (value is not null && _api is { } api)
            {
                api.Measurements.Reset();
                value.Measurements = api.Measurements;
                value.CacheSummary = api.CacheSummary;
            }
        }
    }
    private readonly ConnectionState _conn = new();
    private LocationsCache? _locCache;
    private LocationsSync? _locSync;
    private object? _locTimer;
    /// <summary>The role of the logged-in user (<c>POST /auth/login</c> → <c>user.role</c>); "" offline.</summary>
    private string _role = "";
    private bool IsAdmin => _role == "admin";
    /// <summary>The admin's "show all locations" view (<c>/play/worldmap?all=1</c>), live like main.ts <c>applyShowAll</c>.</summary>
    private bool _showAll;
    /// <summary>main.ts <c>viewRev</c>: a poll fetched under an older view is dropped.</summary>
    private int _viewRev;
    private bool _viewSwitchBusy, _revealBusy;
    private ScatterPrefs _scatterPrefs = ScatterPrefs.Defaults;
    /// <summary>The login screen while it is the loading screen (null once it faded, and offline).</summary>
    private LoginScreen? _loading;
    private CanvasLayer? _loadingLayer;
    /// <summary>A line for the NEXT login screen (survives the scene reload): why the session ended.</summary>
    private static string? _loginNotice;
    // ---- overview picking (Task 9) ----
    private LocationPicking? _picking;
    private EventPins? _pins;
    // ---- labels and the performance readout (Task 11) ----
    private NameTags? _tags;
    private LocationLabels? _placeLabels;
    private LabelOverlay? _labelOverlay;
    private SectionViewWindow? _sectionView;
    private bool _sectionViewEnabled;
    /// <summary>Where the player dragged the section view window (top-left, viewport px); null = the automatic corner.</summary>
    private Vector2? _sectionViewAt;
    /// <summary>Whether the server lists <c>section_view</c> in <c>client_features</c> (a package capability).</summary>
    private bool _sectionViewOffered;
    /// <summary>The section view's drawings (<c>GET /play/section-art</c>), asked once per offer; empty = the neutral drawing.</summary>
    private SectionArt _sectionArt = SectionArt.Empty;
    private bool _sectionArtAsked;
    private readonly PerfProbe _perf = new();
    private Node3D? _world;
    private readonly OpenView _openView = new();
    /// <summary>The avatar's room (its worldmap row), for the door marks' lock look; and what the locks were last synced at.</summary>
    private string _avatarRoom = "";
    private string _lockRoom = "";
    private int _lockVersion = -1;
    /// <summary>The info panel as last published (main.ts keeps the click's snapshot; only view.open is patched).</summary>
    private JsonObject? _info;
    /// <summary>Normal play: not a bench drive, not an offline dump (those keep the built world static).</summary>
    private bool _interactive;
    private Vector2? _hoverAt;
    private bool _hoverPending;
    private (int Serial, Dictionary<string, LocationInfo> Rows)? _placeRows;
    /// <summary>Where this scene stands with its session (<see cref="SessionFlow"/>); Leaving = it is going away.</summary>
    private SessionState _session;
    private bool Leaving => _session.Phase == SessionPhase.Leaving;
    /// <summary>The window is set up once per PROCESS: back to the title reloads this scene and must not undo F11.</summary>
    private static bool _windowApplied;
    private static bool _cacheStartupPrepared;
    private static bool _diskCacheEnabled = true;
    private static bool _vsyncLogged;

    /// <summary>The bench anchor of the current world (S2 drives its path relative to it).</summary>
    public AnchorInfo? Anchor { get; private set; }

    public override void _Ready()
    {
        GetTree().AutoAcceptQuit = false;
        GD.Print($"Anima Native {BuildInfo.Version}");
        Ui.HitchLog.Init(GetViewport());
        Ui.HitchLog.Attach(this, Log);
        _ = RunAsync();
    }

    private async Task RunAsync()
    {
        try
        {
            _options = CliOptions.FromGodot();
            if (_options.ShowVersion)
            {
                GD.Print(BuildInfo.Version);
                GetTree().Quit();
                return;
            }
            // --garment-push: the GPU garment push (off by default; README "Garment push").
            AnimaNative.Figures.GarmentPushModifier.Enabled = _options.GarmentPush;
            if (_options.GarmentPush) Log("garment push: ON (--garment-push) — garment and card-hair vertices pushed out of the body capsules on the GPU");
            if (!_options.Check && !_cacheStartupPrepared)
            {
                _diskCacheEnabled = AnimaNative.Cache.DiskCache.PrepareRoot(CacheRoot, _options.ClearCache);
                if (!_diskCacheEnabled) Log("cache: clear failed; keeping the pending flag and running without disk caching until restart");
                _cacheStartupPrepared = true;
            }
        }
        catch (Exception e)
        {
            GD.PrintErr($"[native] {e.Message}");
            GetTree().Quit(2);
            return;
        }
        if (_options.Check)
        {
            int code = await CheckRunner.RunAsync(this, _options.CheckOnly, _options.CacheDir);
            GetTree().Quit(code);
            return;
        }
        if (!_vsyncLogged)
        {
            ConfigureVsync(_options.Bench, Log);
            _vsyncLogged = true;
        }
        ApplyWindowSize();
        BuildStage();
        if (_options.CheckBench)
        {
            int code = await BenchCheck.RunAsync(this, _camera!, _options);
            GetTree().Quit(code);
            return;
        }
        if (_options.Offline is { } dump)
        {
            // --offline: the REAL world from a payload dump, headless-capable, no login, no HUD (Task S3c).
            _source = new FixtureSource(System.IO.Path.GetFullPath(dump)) { OffThread = true };
            Log($"offline source: {((FixtureSource)_source).Dir}");
            await LoadWorldAsync();
            return;
        }
        if (!_options.NoHud) AttachHud();
        var launch = Launcher();
        ApplyStoredFullscreen(launch.Fullscreen);
        _windowApplied = true;
        StartSession(launch);
    }

    /// <summary>Task 91: normal play tolerates a late frame; bench keeps its own V-sync policy.</summary>
    internal static void ConfigureVsync(bool bench, Action<string> log)
    {
        if (!bench && DisplayServer.GetName() != "headless")
            DisplayServer.WindowSetVsyncMode(DisplayServer.VSyncMode.Adaptive);
        log($"vsync: requested={(bench ? "bench-owned" : "Adaptive")} active={DisplayServer.WindowGetVsyncMode()} display={DisplayServer.GetName()}");
    }

    /// <summary>
    /// The remembered window mode, at the first start of the process only — not for a
    /// bench (it measures in its fixed window) nor next to an explicit <c>--size</c>.
    /// </summary>
    private void ApplyStoredFullscreen(bool fullscreen)
    {
        if (_windowApplied || !fullscreen || _options!.Bench || _options.Size is not null) return;
        if (DisplayServer.GetName() == "headless") return;
        DisplayServer.WindowSetMode(DisplayServer.WindowMode.Fullscreen);
        Log("window: full screen (remembered; F11 toggles)");
    }

    /// <summary>
    /// F11: full screen ⇄ window, remembered in the launcher file. <c>Fullscreen</c>, not
    /// <c>ExclusiveFullscreen</c>: the same on Wayland, keeps the compositor on X11 (screen
    /// recorders keep working) and takes the window to the monitor size like the other.
    /// Handled in <c>_Input</c>, before the login fields and the HUD (which lets F11 through).
    /// F9 (plan E2 Task 7) toggles the navigation overlay of the open location (<see cref="WorldBuilder.NavOverlayVisible"/>),
    /// the same way: before the login and the HUD, which lets F9 through.
    /// </summary>
    public override void _Input(InputEvent e)
    {
        if (HandlePhotoInput(e)) return;
        if (e is InputEventKey { Pressed: true, Echo: false, Keycode: Key.F9 })
        {
            GetViewport().SetInputAsHandled();
            if (_builder is null) return;
            _builder.NavOverlayVisible = !_builder.NavOverlayVisible;
            Log($"nav overlay {(_builder.NavOverlayVisible ? "on" : "off")} (F9)");
            return;
        }
        if (HandleSectionViewKey(e, _hud?.Ui.Typing == true, GetViewport()?.GuiGetFocusOwner()))
        {
            GetViewport()?.SetInputAsHandled();
            return;
        }
        if (e is not InputEventKey { Pressed: true, Echo: false, Keycode: Key.F11 }) return;
        GetViewport().SetInputAsHandled();
        if (DisplayServer.GetName() == "headless") return;
        var mode = DisplayServer.WindowGetMode();
        bool full = mode is not (DisplayServer.WindowMode.Fullscreen or DisplayServer.WindowMode.ExclusiveFullscreen);
        DisplayServer.WindowSetMode(full ? DisplayServer.WindowMode.Fullscreen : DisplayServer.WindowMode.Windowed);
        LauncherStore.Update(s => s with { Fullscreen = full });
        Log($"window: {(full ? "full screen" : "windowed")} (F11, remembered)");
    }

    internal bool HandleSectionViewKey(InputEvent e, bool hudTyping = false, Control? focusedControl = null)
    {
        if (e is not InputEventKey
            {
                Pressed: true,
                Echo: false,
                Keycode: Key.X,
                CtrlPressed: false,
                AltPressed: false,
                MetaPressed: false,
            })
        {
            return false;
        }

        if (!_sectionViewOffered || hudTyping || focusedControl is LineEdit or TextEdit)
            return false;
        if (_sectionView is null || _figures?.SectionViewTarget() is null)
            return false;

        _sectionViewEnabled = !_sectionViewEnabled;
        _sectionView.SetEnabled(_sectionViewEnabled);
        Log($"section view {(_sectionViewEnabled ? "on" : "off")} (X)");
        return true;
    }

    /// <summary>
    /// The worldmap's <c>client_features</c> (first map and every poll): the section view exists only while the
    /// server lists <see cref="ClientFeatures.SectionView"/>.
    /// </summary>
    internal void ApplyClientFeatures(JsonElement map)
        => SetSectionViewOffered(ClientFeatures.Has(map, ClientFeatures.SectionView));

    /// <summary>
    /// Offered: the window is built and bound once figures exist, with the session's on/off choice. Not offered: no
    /// window (an existing one is unbound, removed and freed), and neither the HUD, the free camera nor
    /// <see cref="HandleSectionViewKey"/> claim X. The session's choice itself is kept.
    /// </summary>
    internal void SetSectionViewOffered(bool offered)
    {
        _sectionViewOffered = offered;
        if (_hud is not null && IsInstanceValid(_hud)) _hud.SectionViewKey = offered;
        if (_photo is not null && IsInstanceValid(_photo)) _photo.SectionViewKey = offered;
        if (offered)
        {
            if (!_sectionArtAsked) _ = LoadSectionArtAsync();
            if (_sectionView is not null || _figures is null) return;
            _sectionView = new SectionViewWindow
            {
                Panels = () => _hud is { } hud && IsInstanceValid(hud) ? hud.PanelsInWindow() : System.Array.Empty<HudRect>(),
                Art = _sectionArt,
            };
            _sectionView.ManualPosition = _sectionViewAt;
            _sectionView.Moved += at => _sectionViewAt = at;
            AddChild(_sectionView);
            _sectionView.Bind(_figures);
            _sectionView.SetEnabled(_sectionViewEnabled);
            return;
        }
        _sectionArtAsked = false;
        if (_sectionView is not { } window) return;
        _sectionView = null;
        window.Bind(null);
        window.GetParent()?.RemoveChild(window);
        window.QueueFree();
        Log("section view withdrawn (client_features)");
    }

    /// <summary>
    /// The package's section drawings, once per offer: parsed into <see cref="_sectionArt"/> and handed to the window.
    /// Nothing served (an older server, no package with drawings) or a failure keeps the neutral drawing.
    /// </summary>
    private async System.Threading.Tasks.Task LoadSectionArtAsync()
    {
        if (_source is null) return;
        _sectionArtAsked = true;
        try
        {
            using var doc = await _source.GetSectionArtAsync();
            _sectionArt = doc is null ? SectionArt.Empty : SectionArt.Parse(doc.RootElement);
            if (_sectionView is { } window && IsInstanceValid(window)) window.Art = _sectionArt;
            Log($"section art: {_sectionArt.Channels.Count} channel and {_sectionArt.Parts.Count} part drawings");
        }
        catch (System.Exception e)
        {
            Log($"section art not loaded ({e.Message}); the neutral drawing is used");
        }
    }

    /// <summary><c>--size=WxH</c> (a bench run defaults to 1920x1080), centred on the current screen.</summary>
    private void ApplyWindowSize()
    {
        if (_windowApplied) return;
        var size = _options!.Size ?? (_options.Bench ? CliOptions.DefaultBenchSize : (Vector2I?)null);
        if (size is not { } s || DisplayServer.GetName() == "headless") return;
        DisplayServer.WindowSetMode(DisplayServer.WindowMode.Windowed);
        DisplayServer.WindowSetSize(s);
        var usable = DisplayServer.ScreenGetUsableRect(DisplayServer.WindowGetCurrentScreen());
        DisplayServer.WindowSetPosition(usable.Position + (usable.Size - s) / 2);
        Log($"window size requested {s.X}x{s.Y}, got {DisplayServer.WindowGetSize().X}x{DisplayServer.WindowGetSize().Y}");
    }

    /// <summary>
    /// The browser engine's stage (StageAmbience: sky background, hemisphere ambient, sun + fill, driven by the world
    /// clock and the room ambience), the 3D anti-aliasing (<see cref="CliOptions.StartMsaa"/>; the stored Graphics tab follows after the login), the overview camera and the
    /// distance fog under it (<see cref="DistanceFog"/>).
    /// </summary>
    private void BuildStage()
    {
        _stage = StageAmbience.Build(this, () => _builder?.Ground?.WaterMaterial);
        // Task 26c: the browser's 140 m shadow box — only casters inside it carry the sun's caster layer.
        _shadowGate = new ShadowCasterGate();
        _shadowGate.Attach(this);
        _stage.Gate = _shadowGate;
        GetViewport().Msaa3D = _options!.StartMsaa;
        _camera = new OverviewCamera { Name = "Camera" };
        AddChild(_camera);
        _camera.Current = true;
        _camera.JumpTo(Vector3.Zero, OverviewControl.InitialDist);
        // engine.ts `scene.fog`: the distance fog as one screen pass under the camera, its colour the stage's sky.
        // Task 26b/26c: the compute twin rides on the camera too and fogs the frame by default (--fog=pass: the screen pass).
        _stage.Fog = DistanceFog.Attach(_camera, compute: true);
        _stage.Fog.UseCompute = _options.FogCompute;
        // The click chain (engine.ts pointerup): figure → [seat/glyph/stair: E2/E7] → location → nothing.
        _camera.Clicked += at =>
        {
            if (_hud?.Active == true) PickAt(at);
        };
        // engine.ts pointermove without a gesture → onHover(pickLocation): the cursor, once per frame.
        _camera.Hovered += at =>
        {
            _hoverAt = at;
            _hoverPending = true;
        };
    }

    public override void _ExitTree()
    {
        _sectionView?.Bind(null);
        _photo?.Cancel();
        _renderResolution?.Dispose();
        StopSoundtrack();
        DetachEmbody();
        StopSync();
        _stop.Cancel();
        _shadowGate?.Detach();
        World.VeilUniforms.Reset();
        World.HemiUniforms.Reset();
        Scatter.VegetationShadows.Reset();
        _builder?.Models?.FreeAll();
        if (_hud is not null && IsInstanceValid(_hud))
        {
            // The overlay outlives this scene.
            _hud.Handlers.Clear();
            _hud.PageLoaded = null;
            _hud.Speak = null;
            _hud.ScenePhotoInput = null;
            _hud.SectionViewKey = false;
        }
        _api?.Dispose();
    }

    public override void _Process(double delta)
    {
        using var hitch = Ui.HitchLog.Time("Main._Process");
        if (_shuttingDown) return;
        if (!Ui.HitchLog.Armed && _figures?.FirstPollDone.IsCompleted == true) Ui.HitchLog.Armed = true;
        // The sync layer's clock: due timers (trailing polls, stream deadlines and retries, the 120-s location
        // re-sync), then the poll core's 1-s tick.
        _timers.Pump();
        if (_poll is not null && Time.GetTicksMsec() >= _nextTickMs)
        {
            _nextTickMs += PollSchedule.TickMs;
            if (_nextTickMs < Time.GetTicksMsec()) _nextTickMs = Time.GetTicksMsec() + PollSchedule.TickMs;
            _poll.Tick();
            TickTravelWindows();
        }
        if (_hoverPending)
        {
            _hoverPending = false;
            Hover(_hoverAt);
        }
        // npcs.tick: a bubble whose reading time is up goes.
        _tags?.Expire();
        PublishClientCache();
        LogCacheRemovals();
        TickTitleBackdrop(delta);
        // The performance readout: measured and sent only while the HUD shows it (HudUiState.perfOn).
        if (_hud is { } hudNow && _perf.Frame(hudNow.Active && hudNow.Ui.PerfOn, delta, _world) is { } perf) hudNow.SendPerf(perf);
        // main.ts' frame hook: the crossfade of every openable location and the neighbour occlusion — in every run
        // with a world (the measuring runs too: the avatar's location fades in at their start, as in the browser).
        if (_builder is not null && _camera is not null && _world is not null)
        {
            TickEmbody();
            TickMinimap(delta);
            SyncLocks();
            _builder.TickView(delta, _camera.GlobalPosition);
            TickLights(delta);
            TickSoundtrackFrame();
            TickVeil(delta);
        }
        // The overview auto-close of main.ts' frame hook (no auto-reopen). The measuring runs keep their world.
        if (!InPhoto && _interactive && ControlBootReady && !_pendingTakeControl && !_pendingArrivalTakeControl
            && !Embodied && _openView.OpenId is { } open && _camera is not null)
        {
            var slot = _builder?.Slots.GetValueOrDefault(open);
            var target = _camera.Target;
            if (!ResidencyRebuildHoldsOpen(open) && (slot is null || !IsInstanceValid(slot.Group)
                || OpenView.ShouldClose(_camera.Distance, target.X, target.Z, slot.Group.Position.X, slot.Group.Position.Z, slot.Width)))
            {
                Log($"open view {open} closes (camera {_camera.Distance:0.#} m)");
                CloseOpenLocation();
            }
        }
    }

    private static string? Arg(JsonArray args, int i)
        => args.Count > i && args[i] is JsonValue v && v.TryGetValue<string>(out var s) ? s : null;

    private static string? Str(JsonObject o, string key)
        => o[key] is JsonValue v && v.TryGetValue<string>(out var s) ? s : null;

    private static string? Str(JsonElement o, string key)
        => o.ValueKind == JsonValueKind.Object && o.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.String
            ? v.GetString() : null;

    private void SetStatus(string text) => _statusLine = text;

    private static void Log(string line) => GD.Print("[native] " + line);
}
