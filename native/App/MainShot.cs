using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Bench;
using AnimaNative.World;
using Godot;

namespace AnimaNative;

/// <summary>
/// <c>--offline=DIR --shot=OUT</c> (terrain look stage 1): before/after pictures of the look switches on a real renderer.
/// Once the offline world and its scatter have settled, the camera is put where <c>--shot-cam</c> says and the clock on
/// <c>--shot-hour</c>; then each picture switches its features off through the bench-matrix switches
/// (<see cref="BenchSwitches"/>, the same code the Graphics tab uses), waits a few frames, saves the viewport as
/// <c>OUT/&lt;name&gt;-&lt;set&gt;.png</c> and restores. The dummy renderer of <c>--headless</c> draws nothing: run it with a display.
/// </summary>
public partial class Main
{
    /// <summary>The picture series: the name and the switches off in it.</summary>
    public static readonly IReadOnlyList<(string Name, string[] Off)> ShotSet = new (string, string[])[]
    {
        ("all-on", Array.Empty<string>()),
        ("no-vegetation-shadows", new[] { "no-vegetation-shadows" }),
        ("no-ssao", new[] { "no-ssao" }),
        ("no-sky", new[] { "no-sky" }),
        ("all-off", new[] { "no-vegetation-shadows", "no-ssao", "no-sky" }),
        // Terrain look stage 3: the ground detail off as a whole (= the Graphics tab's "Ground detail" off) and per part.
        ("no-ground-detail", new[] { "no-slope-rock", "no-ground-normals", "no-ground-macro", "no-far-undergrowth" }),
        ("no-slope-rock", new[] { "no-slope-rock" }),
        ("no-ground-normals", new[] { "no-ground-normals" }),
        ("no-ground-macro", new[] { "no-ground-macro" }),
        // Terrain look stage 5: the far undergrowth pattern off.
        ("no-far-undergrowth", new[] { "no-far-undergrowth" }),
        // Paket 2 (contract § A17b): the world atmosphere's bloom off, and the whole atmosphere off (= today's look).
        ("no-bloom", new[] { "no-bloom" }),
        ("no-atmosphere", new[] { "no-atmosphere" }),
        // § A17d: the atmosphere zones off (= the same world without them).
        ("no-zones", new[] { "no-zones" }),
        // Paket 3: the prop lights off, and the light budget forced to 6.
        ("no-prop-lights", new[] { "no-prop-lights" }),
        ("budget-6", new[] { "budget-6" }),
        // Paket 4: the drops, splashes and sound off (the wet look stays), and the whole weather off (= a world without it).
        ("no-rain", new[] { "no-rain" }),
        ("dry", new[] { "dry" }),
        // Paket 5: every neon sign and its light off.
        ("no-signs", new[] { "no-signs" }),
        // Paket 5: fire escapes, air conditioners, pipes and awnings off.
        ("no-facade-props", new[] { "no-facade-props" }),
        // Paket 6: screens and holograms standing still.
        ("no-motion", new[] { "no-motion" }),
    };

    /// <summary>
    /// Paket 6 <c>--shot-time</c>: the lamps' flicker and the signs' stutter stand at that second (<see cref="SceneryTime"/>
    /// pins the screens and holograms), and the shaders' TIME stands at 0 — the renderer takes it modulo the rollover.
    /// Figures and raindrops keep running.
    /// </summary>
    private static void PinShotTime(double second, WorldBuilder builder)
    {
        if (builder.PropLights is { } pool) pool.State.PinnedTime = second;
        SignTubes.PinnedTime = second;
        ProjectSettings.SetSetting("rendering/limits/time/time_rollover_secs", 1e-6);
    }

    private async Task Frames(int n)
    {
        for (int i = 0; i < n; i++) await ToSignal(GetTree(), SceneTree.SignalName.ProcessFrame);
    }

    private async Task RealSeconds(double s)
    {
        ulong start = Time.GetTicksMsec();
        while (Time.GetTicksMsec() - start < s * 1000) await Frames(1);
    }

    private async Task ShotsAsync(WorldBuilder builder)
    {
        string dir = _options!.Shot!;
        Directory.CreateDirectory(dir);
        if (DisplayServer.GetName() == "headless") Log("shot: the headless renderer draws nothing — the pictures will be empty");
        if (_options.ShotCam is { } cam && _camera is { } camera)
        {
            var t = camera.Target;
            float x = cam.X is { } cx ? (float)cx : t.X, z = cam.Z is { } cz ? (float)cz : t.Z;
            float y = builder.Height is { } h ? (float)(h.GroundAt(x, z) + (cam.Y ?? 1.5)) : t.Y;
            double yaw = cam.YawDeg * Math.PI / 180;
            camera.Control.Yaw = camera.Control.TargetYaw = yaw;
            camera.Control.MinPitchDeg = -60;
            camera.Control.PitchOffset = cam.PitchDeg - Overview.CameraFraming.BasePitchDeg(cam.Dist, camera.Control.NearPitchDeg);
            camera.JumpTo(new Vector3(x, y, z), cam.Dist);
        }
        if (_options.ShotHour is { } hour) SetShotHour(hour);
        if (_options.ShotTime is { } second) PinShotTime(second, builder);
        // The scatter window follows the camera target on the layer's 1 Hz tick (ScatterLayer.LodTickS): wait past one tick
        // in real time — a fast renderer draws the frames below in well under a second — then let it re-sample, its
        // meshes land and one more tick bin them against the camera.
        await RealSeconds(1.2);
        if (_scatter is not null) await ScatterSettled(_scatter);
        await RealSeconds(1.2);
        await Frames(60);
        var ctx = new BenchSwitchContext
        {
            Stage = _stage, Fog = _stage?.Fog, Builder = builder, Scatter = _scatter, Figures = _figures, Gate = _shadowGate,
            Backdrop = () => _backdrop, Weather = _weather, Zones = _zoneLight,
        };
        // The look of the place the camera was put on, whatever it passed on the way.
        _zoneLight.Snap();
        // Paket 4: a shot draws the weather the world has now, not a ramp toward it.
        _weather?.Snap();
        // …and every placement's materials wet at once (the live frame walks them a slice per frame).
        _weather?.WalkAll();
        foreach (var (name, off) in ShotSet)
        {
            if (_options.ShotSets is { } only && !only.Contains(name)) continue;
            if (_options.ShotHour is { } h2) SetShotHour(h2);
            var switches = off.Select(v => BenchSwitches.Apply(v, ctx)).ToList();
            await Frames(12);
            string path = Path.Combine(dir, $"{_options.ShotName}-{name}.png");
            var image = GetViewport().GetTexture().GetImage();
            var err = image.SavePng(path);
            Log($"shot {name}: {path} {image.GetWidth()}x{image.GetHeight()} {err}"
                + (switches.Count > 0 ? " — " + string.Join("; ", switches.Select(s => $"{s.Variant}: {s.Detail}")) : ""));
            foreach (var s in Enumerable.Reverse(switches)) s.Restore();
        }
    }

    /// <summary>The stage on a shot's game hour and the night the lamps and lit windows must take from it (a day shot from
    /// an evening dump is day for them too); <c>--check weather</c> N1 runs this very function.</summary>
    internal static double ShotNight(StageAmbience stage, double hour)
    {
        stage.SetHour(hour);
        return stage.Frame.Night;
    }

    private void SetShotHour(double hour)
    {
        // The lamps and the lit windows read _night (TickProps): a day shot from an evening dump must be day for them too.
        if (_stage is not null) _night = ShotNight(_stage, hour);
        // With atmosphere zones the next frame mixes the look at this hour and sets the night of the place (TickZones).
        _zoneLight.Snap();
        if (_stage is not null && _backdrop is not null && IsInstanceValid(_backdrop))
            _backdrop.SetDayNight(_stage.Frame.Night, _stage.Frame.Background.Linear);
    }
}
