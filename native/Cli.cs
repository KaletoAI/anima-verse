using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;
using Godot;
using AnimaNative.Overview;

namespace AnimaNative;

/// <summary>
/// Start parameters. They come from the command line only — after Godot's own
/// arguments and a literal <c>--</c> (<c>OS.GetCmdlineUserArgs()</c>). None is
/// required: the launcher remembers server and user name in
/// <c>user://launcher.json</c> (<see cref="Ui.LauncherStore"/>), and a flag given
/// here wins over the remembered value for this start. There is no .env; the
/// password is never accepted here (it is typed into the login screen and kept
/// in memory only for the one login request).
///
///   --server=URL                pre-fills the server field (http(s); "host:port" gets http://)
///   --user=NAME                 pre-fills the user field
///   --goto=ID|NAME              bench anchor: location id or name substring
///   --bench                     run the camera drive once the world has loaded
///   --bench-matrix[=A,B,…]      the drive once per variant in ONE process, each pass with one feature switched off at
///                               runtime and a baseline pass between every two variants (drift: each variant against
///                               its two neighbouring baselines) (Task 26b/26c, Bench/BenchSwitches.cs; README "Bench
///                               matrix"); =A,B,… runs only those variants (plus the baselines). Implies --bench for
///                               window, start and quit rules
///   --fog=compute|pass          the distance fog as ONE compute pass (default since Task 26c; needs a GPU, falls back to
///                               the screen pass by itself) or as the screen-texture pass (the fallback)
///   --size=WxH                  window size (bench default 1920x1080)
///   --vsync=on|off              keep V-sync during the bench (default off)
///   --quit-after-bench          exit after the result file is written
///   --no-scatter                hide the scatter AND the undergrowth (default on, like the browser; = &amp;scatter=0)
///   --plain-ground              the S1a one-colour terrain instead of the browser's ground surfaces (Task S3b)
///   --no-hud                    no React HUD over the world (default: the HUD via gdCEF when native/cef_artifacts is linked)
///   --no-water                  no water (the terrain's water variant off; = &amp;water=0)
///   --garment-push              the GPU garment push ON (default off): garment and card-hair vertices pushed out of the
///                               body's collision capsules in their vertex shader (garmentCollision.ts; README "Garment push")
///   --offline=DIR               build the world from a payload dump (native/tools/dump_payloads.py) instead of a
///                               server: no login, no HUD; prints the world/scatter/figure summary lines, then quits
///                               (with --bench: runs the drive, then quits)
///   --shot=DIR                  with --offline: after the world settled, write PNG frames of the terrain look switches
///                               (all-on, no-vegetation-shadows, no-ssao, no-sky, all-off — the bench-matrix switches)
///                               to DIR, then quit (needs a real renderer: a display, not --headless)
///   --shot-hour=H               the game hour for --shot (default: the dump's clock)
///   --shot-time=S               the second of the motion clock the --shot pictures are taken at (S ≥ 0): the moving
///                               scenery, the lamps' flicker and the shaders' clock stand there, so two runs agree
///   --shot-cam=DIST,YAW,PITCH[,X,Z[,Y]]  the camera for --shot: distance (m), yaw and pitch above the horizon (degrees,
///                               −60…85), optional target x/z and its height above the ground there (default 1.5 m)
///   --shot-name=PREFIX          file name prefix for --shot (default "shot")
///   --fly=M[,DEG]               after the boot, fly the camera target M metres in a straight line (heading DEG, 0 = +x,
///                               90 = +z; default 0) at 50 m/s and log the terrain streaming (tiles taken/evicted, the
///                               longest frame while streaming); with --offline it then quits (Task 24)
///   --verify                    § B5a: log the full verify table of every mounted location (default: only
///                               locations with a deviation, like the browser without ?verify=1)
///   --msaa=0|2|4|8              3D multisample anti-aliasing; overrides the menu's Graphics tab (Task 26d) for the whole
///                               run (bench reproducibility). Not given: the stored Graphics tab level (default 2x),
///                               a bench run 4x like before the setting existed
///   --check                     offline self-test from native/fixtures, then quit
///   --version                   print the baked build version, then quit before login/cache setup
///   --check verify | --check=verify   only the § B5a section of the self-test (fixture world + S3c world)
///   --check storeys | --check=storeys only the storey section (fixtures/storeys: the switch at runtime, Task 16)
///   --check placement | --check=placement only the room placement section (fixtures/placement: seats, surfaces, storeys,
///                               closed interiors, the fallback pool, Task 29)
///   --check fidelity | --check=fidelity only the model-fidelity section (fixtures/fidelity: cuts, tiers, re-datum, sweep, Task 17)
///   --check props | --check=props     only the props section (fixtures/props: slots, mirrors, lights, doors, ambience, Task 18)
///   --check light | --check=light     only the light section (game-hour stage, hemisphere, shadow fit, MSAA, Task 21)
///   --check fog | --check=fog         only the distance-fog section (the screen pass, factor, colour, Task 22)
///   --check zones | --check=zones     only the atmosphere zones (outside, inside, between, teleport, switches, § A17d)
///   --check backdrop | --check=backdrop only the backdrop section (payload, strips, heights, tint, Task 22)
///   --check terrain | --check=terrain   only the CDLOD terrain section (field, selection, instances, shader twin, Task 23)
///   --check stream | --check=stream     only the terrain streaming section (fake server: batches, LRU, masks, signatures, Task 24)
///   --check water | --check=water       only the water section (shore, falls, ghosts, prop water, Task 25)
///   --check scatter | --check=scatter   only the scatter section (S3 reference + the worker rebuild, Task 26)
///   --check veil | --check=veil         only the exploration veil section (cells, crossfade, height ramp, shader, Task 26)
///   --check matrix | --check=matrix     only the bench-matrix section (every runtime switch on the fixture world, Task 26b)
///   --check shadow | --check=shadow     only the shadow-caster section (browser caster classes, the 140 m box gate, cluster
///                               budget, scatter hemisphere term, compute-fog default; Task 26c)
///   --check figures | --check=figures only the figure section (whole clip library, set chain, activities, tiers, Task 28)
///   --check secondary | --check=secondary only the secondary-motion section (fixtures/secondary: extents, step trail,
///                               jump/frozen/far, anchor blend, normal correction; Task 33)
///   --check channels | --check=channels only the channel-guidance section (a pair interaction's two-phase frame through
///                               the Godot glue against shared/test-vectors/channel_frame.json, guided < unguided, cost;
///                               the surface: channel opening, mouth, readout reports)
///   --check channels-real          dev tree only, never part of --check: the pair contact on REAL models and clips, a
///                               measurement (ANIMA_PAIR_REAL_DIR = a directory of scripts/make_pair_real_fixture.py;
///                               ANIMA_PAIR_REAL_SHOTS = where its table and, with a real renderer, pictures go)
///   --check animals | --check=animals only the animals section (fixtures/animals: FBX takes, texture UV, leg chains,
///                               procedural gait, Task 34)
///   --check nav | --check=nav         only the navigation section (fixtures/nav: bake, thresholds, links, locks, plan E2 Task 3)
///   --check orders                 NPC furniture approaches played from orders on the orders world (E3 Task 5)
///   --check navcompare             the nav bake measured per fixture (time, polygons, edge error; not in the full run, E2 Task 5)
///   --check embody                 embodied camera, first person and scene keys (Task 48)
///   --check minimap                the minimap state, cadence and relief over the bridge (Task 55)
///   --check photo                  free camera, exact restore, JPEG upload, HUD handoff and cancellation (Task 95)
///   --check propactions            the six prop-action scenarios of fixtures/propactions (Task 57)
///   --check residency              live location rings, pins and rollback (Task 44)
///   --check update                 anonymous version check and verified AppImage swap on temporary files (Task 69)
///   --check loginlook              native title layout, focus, login errors and boot states (Task 74)
///   --check-bench               offline bench smoke: fixture world + a 2 s drive, then quit
/// </summary>
public sealed record CliOptions(string? Server, string? User, string? Goto, bool Check)
{
    public bool ShowVersion { get; init; }
    public static readonly Vector2I DefaultBenchSize = new(1920, 1080);

    public bool Bench { get; init; }
    /// <summary><c>--bench-matrix[=A,B,…]</c>: null = no matrix; "" = every variant; else the comma list (Task 26b).</summary>
    public string? BenchMatrix { get; init; }
    /// <summary>The distance fog as the compute pass (the default, Task 26c); false = <c>--fog=pass</c>, the screen pass.</summary>
    public bool FogCompute { get; init; } = true;
    public bool CheckBench { get; init; }
    public bool QuitAfterBench { get; init; }
    /// <summary>Both scatter layers on — the default, like the browser; <c>--no-scatter</c> = the browser's <c>&amp;scatter=0</c>.</summary>
    public bool Scatter { get; init; }
    /// <summary><c>--plain-ground</c>: keep the plain vertex-colour terrain (no layer masks, no surface textures).</summary>
    public bool PlainGround { get; init; }
    /// <summary><c>--no-hud</c>: skip the gdCEF HUD overlay (Task S4) even when the extension is linked.</summary>
    public bool NoHud { get; init; }
    /// <summary><c>--no-water</c>: no water lift / water variant — the browser bench's <c>&amp;water=0</c> (Task S3c).</summary>
    public bool NoWater { get; init; }
    /// <summary>Paket 3: <c>--bench-lights</c> — the drive with the lamp load of <see cref="Bench.BenchLightLoad"/> (32 lit + 60 halos/pools).</summary>
    public bool BenchLights { get; init; }
    /// <summary>Paket 4: <c>--bench-rain</c> — the drive in full rain (rain 1, wetness 1, the graphics option's rain level).</summary>
    public bool BenchRain { get; init; }
    /// <summary>Paket 5: <c>--bench=kessel-blocks</c> — the drive through <see cref="Bench.BenchBlocks.Count"/> backdrop buildings.</summary>
    public bool BenchBlocks { get; init; }
    /// <summary>Paket 6: <c>--bench=kessel-motion</c> — the drive with everything that moves (<see cref="Bench.BenchMotion"/>).</summary>
    public bool BenchMotion { get; init; }
    /// <summary><c>--garment-push</c>: the GPU garment push on (<see cref="Figures.GarmentPushModifier.Enabled"/>); default off.</summary>
    public bool GarmentPush { get; init; }
    /// <summary><c>--offline=DIR</c>: the payload dump to build from (Task S3c), null = online.</summary>
    public string? Offline { get; init; }
    /// <summary>true = keep V-sync during the bench run (<c>--vsync=on</c>).</summary>
    public bool Vsync { get; init; }
    /// <summary>Explicit <c>--size</c>; null = the project default (the bench uses <see cref="DefaultBenchSize"/>).</summary>
    public Vector2I? Size { get; init; }
    /// <summary><c>--verify</c>: the full § B5a table per mounted location (the browser's <c>?verify=1</c>).</summary>
    public bool Verify { get; init; }
    /// <summary>
    /// <c>--msaa=N</c> as given; null = not given. Given, it wins over the menu's Graphics tab for the whole run;
    /// <see cref="StartMsaa"/> is what the viewport starts with.
    /// </summary>
    public Viewport.Msaa? Msaa { get; init; }

    /// <summary>A bench run without <c>--msaa</c> keeps 4×, the value every earlier bench result was measured at.</summary>
    public const Viewport.Msaa BenchDefaultMsaa = Viewport.Msaa.Msaa4X;

    /// <summary>
    /// The viewport's MSAA at start: <c>--msaa</c>, else 4× for a bench run, else the Graphics tab's default level
    /// (<see cref="GraphicsPrefs.Defaults"/>, 2×) until the stored prefs are read after the login.
    /// </summary>
    public Viewport.Msaa StartMsaa
        => Msaa ?? (Bench ? BenchDefaultMsaa : MsaaOfSamples(GraphicsPrefs.MsaaSamplesOf(GraphicsPrefs.Defaults.AntiAliasing)));

    /// <summary>A sample count (<see cref="GraphicsPrefs.MsaaSamplesOf"/>) → Godot's MSAA mode; 0 and anything unknown = off.</summary>
    public static Viewport.Msaa MsaaOfSamples(int samples) => samples switch
    {
        2 => Viewport.Msaa.Msaa2X,
        4 => Viewport.Msaa.Msaa4X,
        8 => Viewport.Msaa.Msaa8X,
        _ => Viewport.Msaa.Disabled,
    };
    /// <summary><c>--shot=DIR</c>: the look-switch picture series of an offline world (null = none).</summary>
    public string? Shot { get; init; }
    /// <summary><c>--shot-hour=H</c>: the game hour the pictures are taken at (null = the dump's clock).</summary>
    public double? ShotHour { get; init; }
    /// <summary><c>--shot-time=S</c>: the motion second the pictures are taken at (null = the running clock).</summary>
    public double? ShotTime { get; init; }
    /// <summary><c>--shot-cam=DIST,YAW,PITCH[,X,Z[,Y]]</c>: camera distance, yaw and pitch in degrees and an optional target (null = the boot camera).</summary>
    public (double Dist, double YawDeg, double PitchDeg, double? X, double? Z, double? Y)? ShotCam { get; init; }
    /// <summary><c>--shot-name=PREFIX</c>: the file name prefix of the pictures.</summary>
    public string ShotName { get; init; } = "shot";
    /// <summary><c>--shot-sets=A,B</c>: only these pictures of <see cref="Main.ShotSet"/> (null = all of them).</summary>
    public IReadOnlyList<string>? ShotSets { get; init; }
    /// <summary><c>--fly=M[,DEG]</c>: the streaming sanity drive (distance in metres, heading in degrees); null = none.</summary>
    public (double Distance, double HeadingDeg)? Fly { get; init; }
    /// <summary><c>--check verify</c>: run only that section of the self-test; null = all of it.</summary>
    public string? CheckOnly { get; init; }
    /// <summary>Task 62: explicit cache root for tests/checks; online default is user://cache/.</summary>
    public string? CacheDir { get; init; }
    /// <summary>Task 65: cold start, before any cache-backed worker is created.</summary>
    public bool ClearCache { get; init; }

    public static CliOptions FromGodot() => Parse(OS.GetCmdlineUserArgs());

    public static CliOptions Parse(IEnumerable<string> args)
    {
        string? server = null;
        string? user = null, gotoQuery = null;
        bool check = false, bench = false, checkBench = false, quit = false, vsync = false, scatter = true, noHud = false, plainGround = false;
        bool benchLights = false;
        bool benchRain = false;
        bool benchBlocks = false, benchMotion = false;
        bool noWater = false, garmentPush = false, verify = false, fogCompute = true, clearCache = false, showVersion = false;
        string? matrix = null;
        string? offline = null, checkOnly = null, cacheDir = null, shot = null, shotName = null, shotSets = null;
        double? shotHour = null, shotTime = null;
        (double, double, double, double?, double?, double?)? shotCam = null;
        Vector2I? size = null;
        Viewport.Msaa? msaa = null;
        (double, double)? fly = null;
        foreach (var raw in args)
        {
            var arg = raw.Trim();
            if (arg == "--version") showVersion = true;
            else if (arg == "--check") check = true;
            else if (TryValue(arg, "--check", out var only)) { check = true; checkOnly = CheckSection(only); }
            else if (check && checkOnly is null && IsSection(arg)) checkOnly = arg;
            else if (arg == "--clear-cache") clearCache = true;
            else if (TryValue(arg, "--cache-dir", out var cachePath)) cacheDir = cachePath;
            else if (arg == "--verify") verify = true;
            else if (arg == "--bench") bench = true;
            else if (TryValue(arg, "--bench", out var load))
            {
                if (load is not (AnimaNative.Bench.BenchBlocks.Name or AnimaNative.Bench.BenchMotion.Name))
                    throw new ArgumentException($"--bench= knows only '{AnimaNative.Bench.BenchBlocks.Name}' and '{AnimaNative.Bench.BenchMotion.Name}', got '{load}'");
                bench = true;
                benchBlocks |= load == AnimaNative.Bench.BenchBlocks.Name;
                benchMotion |= load == AnimaNative.Bench.BenchMotion.Name;
            }
            else if (arg == "--bench-lights") { bench = true; benchLights = true; }
            else if (arg == "--bench-rain") { bench = true; benchRain = true; }
            else if (arg == "--bench-matrix") { bench = true; matrix = ""; }
            else if (TryValue(arg, "--bench-matrix", out var list))
            {
                bench = true;
                matrix = list;
                AnimaNative.Bench.BenchMatrix.Select(list);   // unknown names refuse the start
            }
            else if (TryValue(arg, "--fog", out var fogMode))
                fogCompute = fogMode switch
                {
                    "compute" => true,
                    "pass" => false,
                    _ => throw new ArgumentException($"--fog must be pass or compute, got '{fogMode}'"),
                };
            else if (arg == "--check-bench") checkBench = true;
            else if (arg == "--quit-after-bench") quit = true;
            else if (arg == "--no-scatter") scatter = false;
            else if (arg == "--scatter") scatter = true;
            else if (arg == "--no-hud") noHud = true;
            else if (arg == "--plain-ground") plainGround = true;
            else if (arg == "--no-water") noWater = true;
            else if (arg == "--garment-push") garmentPush = true;
            else if (TryValue(arg, "--offline", out var off)) offline = off;
            else if (TryValue(arg, "--fly", out var flyArg)) fly = ParseFly(flyArg);
            else if (TryValue(arg, "--shot", out var shotDir)) shot = shotDir;
            else if (TryValue(arg, "--shot-name", out var prefix)) shotName = prefix;
            else if (TryValue(arg, "--shot-sets", out var setsArg)) shotSets = setsArg;
            else if (TryValue(arg, "--shot-hour", out var hourArg))
                shotHour = double.TryParse(hourArg, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var hour)
                           && hour >= 0 && hour < 24 ? hour : throw new ArgumentException($"--shot-hour must be 0 ≤ H < 24, got '{hourArg}'");
            else if (TryValue(arg, "--shot-time", out var timeArg))
                shotTime = double.TryParse(timeArg, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var second)
                           && second >= 0 && double.IsFinite(second) ? second : throw new ArgumentException($"--shot-time must be seconds ≥ 0, got '{timeArg}'");
            else if (TryValue(arg, "--shot-cam", out var camArg)) shotCam = ParseShotCam(camArg);
            else if (TryValue(arg, "--server", out var v))
                server = Ui.LauncherSettings.NormalizeServer(v)
                         ?? throw new ArgumentException($"--server must be an http(s) URL, got '{v}'");
            else if (TryValue(arg, "--user", out v)) user = v;
            else if (TryValue(arg, "--goto", out v)) gotoQuery = v;
            else if (TryValue(arg, "--size", out v)) size = ParseSize(v);
            else if (TryValue(arg, "--msaa", out v)) msaa = ParseMsaa(v);
            else if (TryValue(arg, "--vsync", out v))
                vsync = v switch
                {
                    "on" => true,
                    "off" => false,
                    _ => throw new ArgumentException($"--vsync must be on or off, got '{v}'"),
                };
            else if (arg.StartsWith("--password", StringComparison.Ordinal))
                throw new ArgumentException("--password is not accepted; type it into the login screen");
            else GD.PushWarning($"[cli] ignoring unknown argument '{arg}'");
        }
        return new CliOptions(server, string.IsNullOrWhiteSpace(user) ? null : user,
                              string.IsNullOrWhiteSpace(gotoQuery) ? null : gotoQuery, check)
        {
            ShowVersion = showVersion,
            Bench = bench,
            BenchMatrix = matrix,
            FogCompute = fogCompute,
            CheckBench = checkBench,
            QuitAfterBench = quit,
            Scatter = scatter,
            NoHud = noHud,
            PlainGround = plainGround,
            NoWater = noWater,
            BenchLights = benchLights,
            BenchRain = benchRain,
            BenchBlocks = benchBlocks,
            BenchMotion = benchMotion,
            GarmentPush = garmentPush,
            Offline = string.IsNullOrWhiteSpace(offline) ? null : offline,
            Vsync = vsync,
            Size = size,
            Verify = verify,
            CheckOnly = checkOnly,
            CacheDir = cacheDir,
            ClearCache = clearCache,
            Msaa = msaa,
            Fly = fly,
            Shot = string.IsNullOrWhiteSpace(shot) ? null : shot,
            ShotHour = shotHour,
            ShotTime = shotTime,
            ShotCam = shotCam,
            ShotName = string.IsNullOrWhiteSpace(shotName) ? "shot" : shotName,
            ShotSets = ParseShotSets(shotSets),
        };
    }

    /// <summary><c>--shot-cam=DIST,YAW,PITCH[,X,Z[,Y]]</c>: a positive distance, yaw and pitch in degrees and an optional target x/z and its height above the ground there.</summary>
    /// <summary><c>--shot-sets=A,B</c>: names of <see cref="Main.ShotSet"/>; an unknown name is refused.</summary>
    public static IReadOnlyList<string>? ParseShotSets(string? v)
    {
        if (string.IsNullOrWhiteSpace(v)) return null;
        var names = v.Split(',', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries);
        foreach (var n in names)
            if (!Main.ShotSet.Any(s => s.Name == n))
                throw new ArgumentException($"--shot-sets knows only {string.Join(", ", Main.ShotSet.Select(s => s.Name))}, got '{n}'");
        return names;
    }

    public static (double Dist, double YawDeg, double PitchDeg, double? X, double? Z, double? Y) ParseShotCam(string v)
    {
        var ci = System.Globalization.CultureInfo.InvariantCulture;
        var parts = v.Split(',');
        var nums = new double[parts.Length];
        for (int i = 0; i < parts.Length; i++)
            if (!double.TryParse(parts[i], System.Globalization.NumberStyles.Float, ci, out nums[i]) || !double.IsFinite(nums[i]))
                throw new ArgumentException($"--shot-cam must be DIST,YAW,PITCH[,X,Z[,Y]] in numbers, got '{v}'");
        if (parts.Length is not (3 or 5 or 6) || !(nums[0] > 0))
            throw new ArgumentException($"--shot-cam must be DIST,YAW,PITCH[,X,Z[,Y]] with DIST > 0, got '{v}'");
        return (nums[0], nums[1], nums[2], parts.Length > 3 ? nums[3] : null, parts.Length > 3 ? nums[4] : null, parts.Length > 5 ? nums[5] : null);
    }

    /// <summary><c>--fly=M[,DEG]</c>: a positive distance in metres, an optional heading in degrees (invariant culture).</summary>
    public static (double Distance, double HeadingDeg) ParseFly(string v)
    {
        var parts = v.Split(',');
        var ci = System.Globalization.CultureInfo.InvariantCulture;
        if (parts.Length is < 1 or > 2
            || !double.TryParse(parts[0], System.Globalization.NumberStyles.Float, ci, out var d) || !(d > 0) || !double.IsFinite(d))
            throw new ArgumentException($"--fly must be METRES[,DEGREES] with METRES > 0, got '{v}'");
        double heading = 0;
        if (parts.Length == 2 && (!double.TryParse(parts[1], System.Globalization.NumberStyles.Float, ci, out heading) || !double.IsFinite(heading)))
            throw new ArgumentException($"--fly heading must be a number of degrees, got '{parts[1]}'");
        return (d, heading);
    }

    private static bool IsSection(string v)
        => v is "graphics" or "grounddetail" or "loginlook" or "update" or "cache" or "verify" or "storeys" or "fidelity" or "props" or "light" or "signs" or "motion" or "blocks" or "weather" or "fog" or "zones" or "backdrop" or "terrain" or "stream" or "water"
             or "scatter" or "veil" or "matrix" or "figures" or "shadow" or "placement" or "walk" or "bridges" or "pairs" or "clips" or "meshdata" or "rest" or "secondary" or "cloth" or "poseshapes" or "channels" or "channels-real" or "animals" or "travel" or "residency" or "embody" or "propactions" or "items" or "minimap" or "audio" or "resume" or "photo" or "nav" or "navcompare" or "orders";

    private static string CheckSection(string v) => IsSection(v)
        ? v : throw new ArgumentException("--check= knows only 'graphics', 'grounddetail', 'loginlook', 'update', 'verify', 'storeys', 'fidelity', 'props', 'light', 'signs', 'motion', 'blocks', 'weather', 'fog', 'zones', 'backdrop', "
                                          + $"'terrain', 'stream', 'water', 'scatter', 'veil', 'matrix', 'figures', 'shadow', 'placement', 'walk', 'bridges', 'pairs', 'clips', 'meshdata', 'rest', 'secondary', 'cloth', 'poseshapes', 'channels', 'channels-real', 'animals', 'travel', 'residency', 'propactions', 'items', 'embody', 'minimap', 'photo', 'nav', 'navcompare', 'orders' and 'audio', got '{v}'");

    public static Viewport.Msaa ParseMsaa(string v) => v switch
    {
        "0" or "off" => Viewport.Msaa.Disabled,
        "2" => Viewport.Msaa.Msaa2X,
        "4" => Viewport.Msaa.Msaa4X,
        "8" => Viewport.Msaa.Msaa8X,
        _ => throw new ArgumentException($"--msaa must be 0, 2, 4 or 8, got '{v}'"),
    };

    private static Vector2I ParseSize(string v)
    {
        var m = Regex.Match(v, @"^(\d{2,5})x(\d{2,5})$");
        if (!m.Success) throw new ArgumentException($"--size must be WIDTHxHEIGHT, got '{v}'");
        int w = int.Parse(m.Groups[1].Value), h = int.Parse(m.Groups[2].Value);
        if (w < 64 || h < 64) throw new ArgumentException($"--size is too small: '{v}'");
        return new Vector2I(w, h);
    }

    private static bool TryValue(string arg, string name, out string value)
    {
        value = "";
        if (!arg.StartsWith(name + "=", StringComparison.Ordinal)) return false;
        value = arg[(name.Length + 1)..];
        return true;
    }
}
