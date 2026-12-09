using System;
using System.Collections.Generic;
using AnimaNative.Nav;
using AnimaNative.Scatter;
using AnimaNative.Water;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// Foreign avatars (plan E4 Task 6): another player's avatar reports its point only on events (contract § A15), and its
/// row carries the stamp of that report (<c>pos_report</c>, § A1.4). Between two reports the figure glides to the last
/// reported point and extrapolates the reported velocity for at most 2.0 s (<see cref="RemoteWalk"/>), instead of being
/// set onto each polled point or walked by the NPC rule. <see cref="ApplyPlan"/> decides the branch.
/// </summary>
public partial class FigureManager
{
    /// <summary>
    /// The report a foreign avatar's row hands its walk (plan E4 Task 6): a figure other than the own avatar whose row
    /// carries <c>pos_report</c> and neither a place nor an interaction, and that plays no order; null otherwise.
    /// </summary>
    private RemoteReport? RemoteReportOf(Figure fig)
        => fig.CharacterName != AvatarName && _rowByName.TryGetValue(fig.CharacterName, out var row)
           && row.PosReport is { } report && row.Place is null && row.Interaction is null && !HoldsOrderPlacement(fig)
            ? report : null;

    /// <summary>
    /// One frame of a foreign avatar's walk (plan E4 Task 6): the point from <see cref="RemoteWalk.Step"/>, inside a
    /// location clamped onto its navmesh (<see cref="NavClamp.Step"/>; the clamped point becomes the shown one, and a step the clamp holds on the spot stands —
    /// <see cref="RemoteWalk.ClampedMoving"/>); the
    /// height as the ordinary walk — the ground under the point in the open, the room floor of the reported point in a
    /// location — eased and floated; the walk clip while it moves, the standing clip once it stands.
    /// </summary>
    private void StepRemote(Figure fig, RemoteWalkState remote, double dt, double camDist)
    {
        var from = new P2(fig.Position.X, fig.Position.Z);
        var (next, moving) = RemoteWalk.Step(remote, dt);
        string loc = _rowByName.TryGetValue(fig.CharacterName, out var row) ? row.LocationId : "";
        if (loc.Length > 0 && NavOf?.Invoke(loc) is { } nav)
        {
            double storeyM = Slots?.Invoke().GetValueOrDefault(loc)?.Scene is { StoreyM: > 0 } scene ? scene.StoreyM : 3;
            var clamped = NavClamp.Step(from, next, fig.Position.Y, storeyM, nav);
            if (clamped != next)
            {
                remote.Shown = next = clamped;
                moving = RemoteWalk.ClampedMoving(from, clamped, moving);
            }
        }
        double rootYBefore = fig.Position.Y;
        var ground = WordAt(next.X, next.Z);
        double bedY = loc.Length == 0 ? ground.BedY : fig.Target.Y;
        var raw = ground.Raw;
        if (fig.Portrait is null) fig.SetSubmerged(WaterGates.GhostCutY(bedY, WaterGates.GroundWaterLevel(raw.Water, raw.Scope)));
        string idle = FigureClips.IdleClip(ground.Word.Movement, fig.Poses);
        double sink = WalkGround.GroundSink(WalkGround.SinkForState(moving, idle, ground.Word.Sink), WalkGround.SinkScope(raw));
        double goalY = WalkGround.FloatRootY(bedY, ground.Word.Water, sink);
        string clip = moving ? FigureClips.MoveClip(ground.Word.Movement, false, fig.Poses)
            : FigureClips.StandingClipFor(fig.Activity, idle, fig.Poses);
        double dx = next.X - from.X, dz = next.Z - from.Z, d = Math.Sqrt(dx * dx + dz * dz);
        if (moving && d > 1e-6 && !fig.HoldsFacing) fig.FaceTowards(new Vector3((float)(dx / d), 0, (float)(dz / d)));
        fig.Position = new Vector3((float)next.X, (float)EaseRootY(fig, rootYBefore, goalY, dt), (float)next.Z);
        fig.SetMotion(moving, false, ground.Word.Movement);
        PlayLifting(fig, clip, moving || idle.Length > 0, sink, rootYBefore, goalY, moving ? "ground" : fig.SurfaceGroup);
        if (moving && dt > 0) fig.ScaleClip(GaitScale(fig, d / dt));
        fig.SecondaryFrozen = WorldFrozen;
        fig.UpdateFigure(dt);
        fig.Portrait?.Tick(dt, camDist, moving);
    }
}
