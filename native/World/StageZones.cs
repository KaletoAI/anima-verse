using System;
using AnimaNative.Sky;
using ShareSet = System.Collections.Generic.IReadOnlyList<(string Id, double Share, AnimaNative.Sky.AtmosphereZone? Zone)>;

namespace AnimaNative.World;

/// <summary>
/// The atmosphere zones of the world (contract § A17d) on the stage: <see cref="ZoneBlend"/> says which looks are shown at
/// a point, <see cref="AtmosphereMixer"/> mixes them, <see cref="StageAmbience.SetMix"/> draws the result. Main steps it once
/// a frame before anything reads the night; <c>--check zones</c> steps the same object.
///
/// A world without zones never gets here (<see cref="Running"/>): the stage has no mix and runs the code of a world before
/// the zones. The last zone's removal keeps it running until the look has faded back.
/// </summary>
public sealed class StageZones
{
    /// <summary>A point closer than this to the one last used stands still (an eased camera never quite stops).</summary>
    public const double StillM = 0.05;
    /// <summary>The night factor's change after which the music asks again.</summary>
    public const double HeardNight = 0.05;

    private readonly ZoneBlend _blend = new();
    private readonly AtmosphereMixer _mixer = new();
    private AtmosphereZones? _used;
    private bool _placed, _inside;
    private string? _place;
    private double _x, _z;
    private double? _heardHour;
    private double _heardNight;

    /// <summary>The payload's zones, null = none.</summary>
    public AtmosphereZones? Zones { get; private set; }
    /// <summary>The bench/shot switch <c>no-zones</c>: as if the payload had none, at once in both directions.</summary>
    public bool Off { get; set; }
    /// <summary>Never blend over time (shots, bench): every step shows its point's own look.</summary>
    public bool Instant { get; set; }

    /// <summary>The shares shown, null while no zones are drawn.</summary>
    public ShareSet? Shares { get; private set; }
    /// <summary>The look handed to the stage, null while no zones are drawn.</summary>
    public AtmosphereMix? Mix { get; private set; }

    /// <summary>There is something to step: zones, or a look that still fades out.</summary>
    public bool Running => Zones is not null || Shares is not null;

    /// <summary>The zones of a poll; true when they changed. An unchanged list keeps its object.</summary>
    public bool Take(AtmosphereZones? zones)
    {
        if (zones?.Key == Zones?.Key) return false;
        Zones = zones;
        return true;
    }

    /// <summary>The next step shows its point at once and chooses the hours' direction afresh.</summary>
    public void Snap()
    {
        _blend.Snap();
        _mixer.Reset();
        _placed = false;
    }

    /// <summary>
    /// One frame: the look at (<paramref name="x"/>, <paramref name="z"/>) onto the stage (<see cref="WorldBuilder.ZonePointAt"/>
    /// gives the point). Before the first clock reading the stage keeps its boot light. Nothing changed = nothing written.
    /// </summary>
    public void Step(StageAmbience stage, int? worldBudget, double x, double z, bool inside, string? place, double dt)
    {
        if (Off || !Running)
        {
            Drop(stage);
            return;
        }
        if (stage.Hour is not { } hour) return;
        double dx = x - _x, dz = z - _z;
        bool still = _placed && inside == _inside && place == _place && dx * dx + dz * dz < StillM * StillM;
        if (!still) (_placed, _x, _z, _inside, _place) = (true, x, z, inside, place);
        if (Instant && (!still || !ReferenceEquals(Zones, _used))) _blend.Snap();
        _used = Zones;
        var shares = _blend.Update(Zones, _x, _z, _inside, _place, dt);
        if (Zones is null && !_blend.Blending)
        {
            Drop(stage);
            return;
        }
        Shares = shares;
        Mix = _mixer.Mix(shares, stage.Atmosphere, worldBudget, hour);
        stage.SetMix(Mix);
    }

    private void Drop(StageAmbience stage)
    {
        if (Shares is null) return;
        (Shares, Mix, _used) = (null, null, null);
        Snap();
        stage.SetMix(null);
    }

    /// <summary>The music picks again on a new hour or a night that moved, not in every frame of a walk.</summary>
    public bool MusicDue(double hour, double night)
    {
        if (hour == _heardHour && Math.Abs(night - _heardNight) < HeardNight) return false;
        (_heardHour, _heardNight) = (hour, night);
        return true;
    }
}
