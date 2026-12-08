using System;

namespace AnimaNative.Orders;

/// <summary>
/// The local clip clock of ONE scene (plan E5 decisions 3 and 6; spec 5c "seek once"): CLIP seconds since the clip began,
/// on the client's own clock, never snapped to a poll. The start value is read once at the accept
/// (<see cref="Accept"/>); after that only a revision changes the clock — a new <see cref="OrderScene.ClipKey"/>
/// restarts it at 0, a new <see cref="OrderScene.Tempo"/> opens a new section; <see cref="OrderScene.ClipS"/> and
/// <see cref="OrderScene.ClipAtS"/> of a revision are never read. A frozen world holds the clock.
/// Hand derivation: native/tests/Derivations/scene_clock.md.
/// </summary>
public sealed class SceneClock
{
    private double _base;        // clip seconds at the start of the running section
    private double _sectionAt;   // client time the running section starts at
    private double _frozenInSection; // frozen client seconds inside the running section (spans already ended)
    private bool _frozen;
    private double _frozenSince;

    private SceneClock(OrderScene scene)
    {
        SceneId = scene.SceneId;
        ClipKey = scene.ClipKey;
        Tempo = scene.Tempo;
    }

    public string SceneId { get; private set; }

    public string ClipKey { get; private set; }

    /// <summary>Clip seconds per real second of the running section.</summary>
    public double Tempo { get; private set; }

    /// <summary>The clock has a start (running at the accept, or <see cref="StartAt"/>); false = it reads 0.</summary>
    public bool Running { get; private set; }

    /// <summary>
    /// Takes over a scene. <paramref name="running"/> (its clip already runs, status <c>active</c> at the accept): the
    /// clock stands at <c>clip_s + max(0, motionNow − clip_at_motion_s) · tempo</c> at <paramref name="clientNow"/> and
    /// runs on; otherwise it reads 0 until <see cref="StartAt"/>.
    /// </summary>
    public static SceneClock Accept(OrderScene s, double clientNow, double motionNow, bool frozen, bool running)
    {
        var clock = new SceneClock(s) { _sectionAt = clientNow };
        if (running)
        {
            clock.Running = true;
            clock._base = s.ClipS + Math.Max(0, motionNow - s.ClipAtS) * s.Tempo;
        }
        clock.SetFrozen(frozen, clientNow);
        return clock;
    }

    /// <summary>
    /// The joint start: the clip clock runs from <paramref name="clientT"/> on, at 0. A <paramref name="clientT"/> in the
    /// past counts every second since then as run: it must not lie before a freeze span that has already ended.
    /// </summary>
    public void StartAt(double clientT)
    {
        Running = true;
        NewSection(0, clientT);
    }

    /// <summary>
    /// A revision of the scene: another clip key — or another scene id, which is another scene altogether — restarts the
    /// clock at 0 at <paramref name="clientNow"/> (running only when the old one ran); another tempo opens a new section
    /// there. Its <c>clip_s</c> is never read.
    /// </summary>
    public void Revise(OrderScene s, double clientNow)
    {
        if (s.ClipKey != ClipKey || s.SceneId != SceneId)
        {
            SceneId = s.SceneId;
            ClipKey = s.ClipKey;
            Tempo = s.Tempo;
            NewSection(0, clientNow);
            return;
        }
        if (s.Tempo != Tempo)
        {
            NewSection(ClipT(clientNow), clientNow);
            Tempo = s.Tempo;
        }
    }

    public void SetFrozen(bool frozen, double clientNow)
    {
        if (frozen == _frozen)
            return;
        if (frozen)
            _frozenSince = clientNow;
        else
            _frozenInSection += Math.Max(0, clientNow - Math.Max(_frozenSince, _sectionAt));
        _frozen = frozen;
    }

    /// <summary>Clip seconds at <paramref name="clientNow"/>: the sections summed without the frozen spans; 0 before the start.</summary>
    public double ClipT(double clientNow)
    {
        if (!Running)
            return 0;
        double end = _frozen ? Math.Min(clientNow, Math.Max(_frozenSince, _sectionAt)) : clientNow;
        double run = end - _sectionAt - _frozenInSection;
        return _base + Math.Max(0, run) * Tempo;
    }

    /// <summary>The phase a half is seeked to: a cycle replays (<c>t mod length</c>), a one-shot holds its end; no length = the clock.</summary>
    public static double PhaseOf(double clipT, bool loop, double durationS)
    {
        if (!(durationS > 0))
            return clipT;
        return loop ? clipT % durationS : Math.Min(clipT, durationS);
    }

    private void NewSection(double clipT, double clientAt)
    {
        _base = clipT;
        _sectionAt = clientAt;
        _frozenInSection = 0;
    }
}
