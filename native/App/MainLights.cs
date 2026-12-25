using System.Linq;
using System.Text.Json;
using AnimaNative.Figures;
using AnimaNative.Scene;
using AnimaNative.World;
using Godot;
using CoreVec3 = AnimaNative.Overview.Vec3;
using ShareSet = System.Collections.Generic.IReadOnlyList<(string Id, double Share, AnimaNative.Sky.AtmosphereZone? Zone)>;

namespace AnimaNative;

/// <summary>
/// Main, lights: the world clock (<c>engine.setGameHour</c>: sun, sky, colours, intensities and the night gate), the
/// prop lights / mirror passes / door swing of the frame, the room ambience eased onto the clock base
/// (<c>engine.applyAmbience</c>), the sun following the camera target (engine.ts frame()) and the far backdrop
/// (backdrop.ts: payload, day/night tint, following the target).
/// </summary>
public partial class Main : Node3D
{
    /// <summary>main.ts <c>setInterval(takeGameHour, 60_000)</c>.</summary>
    private const double GameHourIntervalS = 60;

    private StageAmbience? _stage;
    /// <summary>The last published &lt;c&gt;focusRoom&lt;/c&gt; ("" = null), so the HUD field is set on a change only.</summary>
    private string _focusRoomKey = "";

    /// <summary>
    /// Spectator mode: the room the camera is zoomed into — the open location and the room under the focus
    /// (&lt;c&gt;roomId&lt;/c&gt; "" = the location as a whole) — as the HUD field &lt;c&gt;focusRoom&lt;/c&gt;; null while nothing is
    /// open or the avatar is embodied. Sent on a change only, never per frame.
    /// </summary>
    private void PublishFocusRoom(Vector3 focus)
    {
        string? open = Embodied ? null : _openView.OpenId;
        string room = open is null ? "" : _builder?.RoomAt(open, focus, shownStorey: true) ?? "";
        string key = open is null ? "" : open + "\n" + room;
        if (key == _focusRoomKey) return;
        _focusRoomKey = key;
        _hud?.SetState("focusRoom", open is null ? null
            : new System.Text.Json.Nodes.JsonObject { ["locationId"] = open, ["roomId"] = room });
    }
    /// <summary>The far backdrop (§ A17), under the world once it stands; null before.</summary>
    private WorldBackdrop? _backdrop;
    /// <summary><c>engine.nightFactor</c>: 0 = day until the first clock reading (the browser's engine starts at 0 too).</summary>
    private double _night;
    private AmbienceState _ambience = AmbienceState.Neutral;

    /// <summary>
    /// <c>takeGameHour</c> → <c>engine.setGameHour</c>: a map with a numeric <c>game_time.hour_fraction</c> moves the sun,
    /// the sky and the light colours/intensities and sets the night factor (<c>onDayNight</c>).
    /// </summary>
    private void TakeGameHour(JsonElement map)
    {
        if (Ambience.GameHourOf(map) is not { } hour) return;
        bool changed = _stage?.Hour != hour;
        _stage?.SetHour(hour);
        // Under a world atmosphere the night follows the VISIBLE hour and the daylight cap (§ A17b); without one the
        // frame's night is NightFactorAt(hour) itself.
        double night = _stage is { Hour: not null } st ? st.Frame.Night : Ambience.NightFactorAt(hour);
        if (changed && _stage is not null)
        {
            var f = _stage.Frame;
            Log($"world clock {hour:0.00} h → night {night:0.###}, sun {f.Sun.Energy:0.###} hemi {f.Ambient.Energy:0.###} "
                + $"fill {f.Fill.Energy:0.###} (Godot energy = three intensity / π)");
        }
        // With atmosphere zones the night belongs to a place: the next frame's TickZones hands it on.
        if (_stage is not null && _zoneLight.Running) return;
        _night = night;
        if (_stage is not null) _shownSky = _stage.Frame.Background;
        _soundtrack?.Tick(); // Task 60: engine.onDayNight re-ticks from the GAME clock, not wall time.
        // engine.onDayNight → backdrop.setDayNight(night, scene.background): the rings take the clock's sky.
        if (_stage is not null && _backdrop is not null && IsInstanceValid(_backdrop))
            _backdrop.SetDayNight(_stage.Frame.Night, _stage.Frame.Background.Linear);
    }

    /// <summary>
    /// The worldmap's <c>atmosphere</c> block (§ A17b), every poll: an unchanged block changes nothing; a new one re-lights
    /// the stage and hands the new night to the lamps, the music and the backdrop tint.
    /// </summary>
    private void TakeAtmosphere(JsonElement map)
    {
        TakeLightBudget(map);
        if (_stage is not null) TakeZones(map);
        TakeWeather(map);
        if (_stage is null) return;
        var spec = AnimaNative.Sky.AtmosphereSpec.Of(map);
        if (spec?.Key == _stage.Atmosphere?.Key) return;
        _stage.Atmosphere = spec;
        Log(spec is null ? "atmosphere: none (today's look)" : $"atmosphere: preset {spec.Preset}, visible hour {spec.VisualMode}, "
            + $"daylight max {spec.DaylightMax:0.##}, fog {spec.Fog.StartM:0}–{spec.Fog.EndM:0} m, bloom {(spec.Bloom ? "on" : "off")}, {spec.Tonemap}");
        if (!_zoneLight.Running) RefreshNight();
    }

    /// <summary>The atmosphere zones (§ A17d) and the look mixed from them; idle in a world without zones.</summary>
    private readonly StageZones _zoneLight = new();
    private AnimaNative.Sky.AtmosphereZones? _zones => _zoneLight.Zones;
    /// <summary>The zones' shares shown at the focus, null while no zones are drawn.</summary>
    private ShareSet? _zoneShares => _zoneLight.Shares;

    private void TakeZones(JsonElement map)
    {
        if (!_zoneLight.Take(AnimaNative.Sky.AtmosphereZones.Of(map))) return;
        _zoneLight.Instant = _options is { } o && (o.Bench || o.Shot is not null);
        if (_zones is not null) _stage!.PrepareVariants();
        Log(_zones is { } zones ? $"atmosphere zones: {zones.Zones.Count}" : "atmosphere zones: none");
    }

    /// <summary>
    /// The frame's look between the zones, before anything of the frame reads the night, the fog or the lamps' budget. Does
    /// nothing in a world without zones.
    /// </summary>
    private void TickZones(double delta, Vector3 focus)
    {
        if (_stage is null || !_zoneLight.Running) return;
        var (at, inside, place) = _builder!.ZonePointAt(_openView.OpenId, focus);
        _zoneLight.Step(_stage, _worldLightBudget, at.X, at.Z, inside, place, delta);
        ApplyLightBudget();
        if (_stage.Hour is not { } hour) return;
        var (night, sky) = (_stage.Frame.Night, _stage.Frame.Background);
        if (night != _night || sky != _shownSky)
        {
            (_night, _shownSky) = (night, sky);
            if (_backdrop is not null && IsInstanceValid(_backdrop)) _backdrop.SetDayNight(night, sky.Linear);
        }
        if (_zoneLight.MusicDue(hour, night)) _soundtrack?.Tick();
    }

    /// <summary>The sky that was last handed on together with <see cref="_night"/>.</summary>
    private AnimaNative.Sky.GodotSrgb _shownSky;

    /// <summary>Paket 4 (§ A17b <c>atmosphere.weather</c>): the weather layer — made only once a world or one of its
    /// zones (§ A17d) sends weather (or a bench forces it), so a world without weather never has one and draws exactly what it drew before.</summary>
    private WeatherLayer? _weather;

    private void TakeWeather(JsonElement map)
    {
        var spec = AnimaNative.Sky.WeatherSpec.Of(map);
        int raining = 0;
        foreach (var zone in _zones?.Zones ?? System.Array.Empty<AnimaNative.Sky.AtmosphereZone>())
            if (zone.Weather is not null) raining++;
        if (spec is null && raining == 0 && _weather is null) return;
        var layer = EnsureWeather();
        string before = layer.Spec?.Key ?? "";
        layer.Take(spec, _zones);
        if (raining != _weatherZones) Log($"weather: {_weatherZones = raining} zones with weather of their own");
        if ((spec?.Key ?? "") != before)
            Log(spec is null ? "weather: none (dry)" : $"weather: {spec.Mode}, now rain {spec.NowRain:0.##} wetness {spec.NowWetness:0.##}, "
                + $"wind {spec.Wind:0.##} toward {spec.WindDeg:0}° — 10 s ramp");
    }

    private int _weatherZones;

    internal WeatherLayer EnsureWeather()
    {
        if (_weather is not null && IsInstanceValid(_weather)) return _weather;
        _weather = new WeatherLayer { Name = "Weather", Level = AnimaNative.Sky.RainLevel.Of(_graphicsPrefs.RainLevel) };
        _weather.Instant = _options is { } o && (o.Bench || o.Shot is not null);
        _weather.Sound.Allowed = () => _audio?.Prefs.AmbientOn ?? true;
        AddChild(_weather);
        return _weather;
    }

    /// <summary>Paket 3 (§ A17b): the world's <c>atmosphere.light_budget</c>, null = unset (today's six nearest lamps).</summary>
    private int? _worldLightBudget;
    /// <summary>A bench/shot run's fixed budget (<c>budget-6</c>), which wins over the world and the graphics option.</summary>
    internal int? BenchLightBudget;

    private void TakeLightBudget(JsonElement map)
    {
        int? budget = null;
        if (map.ValueKind == JsonValueKind.Object && map.TryGetProperty("atmosphere", out var a) && a.ValueKind == JsonValueKind.Object
            && a.TryGetProperty("light_budget", out var b) && b.ValueKind == JsonValueKind.Number && b.TryGetInt32(out var n))
            budget = n;
        if (budget == _worldLightBudget) return;
        _worldLightBudget = budget;
        ApplyLightBudget();
    }

    /// <summary>
    /// Paket 3 D1: the pool's budget = the world's <c>light_budget</c> (with atmosphere zones the one of the place) under the
    /// graphics option's cap; no budget = today's selection; a bench run's <see cref="BenchLightBudget"/> wins.
    /// </summary>
    internal void ApplyLightBudget()
    {
        if (_builder?.PropLights is not { } pool || !IsInstanceValid(pool)) return;
        int? before = pool.State.Budget;
        var mix = _zoneLight.Mix;
        int? budget = mix is not null ? mix.LightBudget : _worldLightBudget;
        pool.PoolShare = mix is not null && BenchLightBudget is null ? mix.PoolShare : 1;
        if (BenchLightBudget is { } bench) pool.SetBudget(bench, bench);
        else pool.SetBudget(budget, AnimaNative.Overview.GraphicsPrefs.LightBudgetCapOf(_graphicsPrefs.LightLevel));
        if (pool.State.Budget != before)
            Log($"lights: budget {(pool.State.Budget is { } b2 ? b2.ToString() : "unset (six nearest)")}"
                + $" — {(mix is null ? "world" : "zones")} {(budget is { } w ? w.ToString() : "unset")}, option {_graphicsPrefs.LightLevel}");
    }

    /// <summary>The stage's night after a change of the look: the lamps, the music and the backdrop tint follow it.</summary>
    private void RefreshNight()
    {
        if (_stage is not { Hour: not null }) return;
        (_night, _shownSky) = (_stage.Frame.Night, _stage.Frame.Background);
        _soundtrack?.Tick();
        if (_backdrop is not null && IsInstanceValid(_backdrop))
            _backdrop.SetDayNight(_stage.Frame.Night, _stage.Frame.Background.Linear);
    }

    /// <summary>
    /// main.ts <c>takeBackdrop</c>: the worldmap's <c>backdrop</c> or <c>backdrops</c> (every poll; the rings rebuild only on a changed
    /// key). The first call also hands the rings the current day/night (the browser's backdrop starts from the boot sky).
    /// </summary>
    private void TakeBackdrop(Node3D world, JsonElement map)
    {
        if (_backdrop is null || !IsInstanceValid(_backdrop))
        {
            _backdrop = new WorldBackdrop { Name = "Backdrop" };
            world.AddChild(_backdrop);
            if (_stage is not null) _backdrop.SetDayNight(_stage.Frame.Night, _stage.Frame.Background.Linear);
        }
        _backdrop.Sync(AnimaNative.Sky.BackdropSpec.ListOf(map));
    }

    private readonly AnimaNative.Orders.TravelClock _sceneryClock = new();

    /// <summary>
    /// Paket 6 D6: the motion second the moving scenery is shown at — the world's motion clock, smoothed between polls and
    /// standing while the world is frozen; <c>--shot-time</c> pins it.
    /// </summary>
    private double SceneryTime(double delta)
    {
        if (_options?.ShotTime is { } pinned) return pinned;
        if (_figures is not null) _sceneryClock.Step(_figures.MotionNow, delta, _figures.WorldFrozen);
        return _sceneryClock.Shown;
    }

    /// <summary>
    /// What this frame shows of the figures (<see cref="FigureManager.Sight"/>): the drawing camera's view and the sun's
    /// shadows. Null while a mirror draws the world a second time from its own side, or no camera stands.
    /// </summary>
    private FigureSight? SightNow()
    {
        if (GetViewport().GetCamera3D() is not { } camera || _builder?.Mirrors is { LastGrants: > 0 }) return null;
        static CoreVec3 V(Vector3 v) => new(v.X, v.Y, v.Z);
        Vector3? sun = _stage is { Shadows: true } stage && IsInstanceValid(stage.Sun) ? -stage.Sun.GlobalBasis.Z.Normalized() : null;
        return new FigureSight(V(camera.GlobalPosition), camera.GetFrustum().Select(p => (V(p.Normal), (double)p.D)).ToArray(), sun is { } s ? V(s) : null);
    }

    /// <summary>
    /// The frame's lights: the focus is the camera target (the overview — Task 48 embodied focus is the avatar root); the prop lights,
    /// mirrors and doors tick; the room under the focus in the open location gives the ambience target, eased with τ 0.5.
    /// </summary>
    private void TickLights(double delta)
    {
        if (_builder is null || _camera is null) return;
        using var hitch = Ui.HitchLog.Time("Main.TickLights");
        var focus = Embodied && AvatarFigure() is { } avatar ? avatar.GlobalPosition : _camera.Target;
        var map = _figures?.LatestMap ?? _builder.FirstMap;
        string room = Embodied ? _playerSteering?.RoomId ?? "" : map is { } m ? AvatarRoomOf(m) : "";
        // Acceptance Paket 4 H1: the lit windows of the building the view is inside stay plain glass — a room of the open
        // location under the look point, else the building the camera itself stands in.
        var eyeAt = GetViewport().GetCamera3D()?.GlobalPosition ?? focus;
        string? insideLoc = _builder.InteriorAt(_openView.OpenId, focus) ? _openView.OpenId : _builder.BuildingAt(eyeAt);
        if (_builder.Viaducts is { } rails)
        {
            rails.Indoor = insideLoc is not null;
            rails.SoundAllowed = () => _audio?.Prefs.AmbientOn ?? true;
        }
        if (_builder.Flights is { } flights)
        {
            flights.Indoor = insideLoc is not null;
            flights.SoundAllowed = () => _audio?.Prefs.AmbientOn ?? true;
        }
        double scenery = SceneryTime(delta);
        TickZones(delta, focus);
        // Paket 6: the air the lanterns and the steam move in, with zones the one of the place.
        SmallMotion.Air = _weather is not null && IsInstanceValid(_weather) ? _weather.AirAt(_zoneShares) : (Vector3.Forward, SmallMotion.CalmWind, 0);
        _builder.TickProps(delta, _camera, focus, _night, AvatarFigure()?.GlobalPosition, room,
            _hud?.HudOwned("groundRoomId")?.GetValue<string>() ?? "", insideLoc, scenery, Embodied);
        var target = Ambience.Target(_builder.AmbienceAt(_openView.OpenId, focus));
        PublishFocusRoom(focus);
        _ambience = Ambience.Step(_ambience, target, delta);
        _stage?.Apply(_ambience);
        _stage?.Track(focus, _camera.Distance);
        // main.ts' frame hook: the backdrop rides on the camera target (position only).
        if (_backdrop is not null && IsInstanceValid(_backdrop)) _backdrop.Follow(_camera.Target);
        // § A17b/§ A17c: only a world with an atmosphere block, zones or a skyline does anything here.
        if (_stage is not null)
        {
            if (_stage.Effective is not null) _stage.Interior = _builder.InteriorAt(_openView.OpenId, focus);
            if (_stage.Fog is { } fog && GodotObject.IsInstanceValid(fog)) fog.SetBand(_stage.FogBandFor(_camera.Distance));
            var skylines = _backdrop is not null && IsInstanceValid(_backdrop) ? _backdrop.Skylines : System.Array.Empty<AnimaNative.Sky.BackdropSpec>();
            _stage.SetSkylines(skylines, skylines.Count > 0 && _backdrop!.Visible);
            _stage.TrackSkyline(_camera.Target);
            _stage.TickTraffic(scenery, !MotionProps.Still);
        }
        // Paket 4: the rain round the camera; inside a room of the open location it stops and the sound is muffled.
        if (_weather is not null && IsInstanceValid(_weather))
        {
            var eye = GetViewport().GetCamera3D()?.GlobalPosition ?? focus;
            _weather.Tick(delta, new WeatherFrame(eye, focus, _builder.InteriorAt(_openView.OpenId, focus), _builder, _stage?.Env, _zoneShares));
        }
    }
}
