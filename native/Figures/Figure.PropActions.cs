using System;
using System.Text.Json.Nodes;
using AnimaNative.Props;
using AnimaNative.Scatter;
using Godot;

namespace AnimaNative.Figures;

public partial class Figure
{
    public bool PropEntryBlocked { get; internal set; }
    internal bool PropCommitPending { get; set; }
    internal string PropCommitKey { get; set; } = "";
    public double PropEntryLift { get; private set; }
    /// <summary>
    /// Task 57: playPropEntry uses the installed measured root path and fitted hips track. Phase seeks the actual
    /// Animation length, capped by 1e-6. There is no synthesized intro, height-derived clock or extra root offset.
    /// The borrowed Animation/ClipExtras stay immutable; figure owns the manual player and bridge state.
    /// </summary>
    public bool PlayPropEntry(JsonObject spec,double phase)
    {
        string kind=PropActionMotion.Text(spec["kind"]);
        if(Player is not { } player || !HasAction(kind) || !EnsureClip(kind) || PropActionMotion.Number(spec["height_cm"])<=0) return false;
        var animation=AnimOf(kind);
        if(animation is null || animation.Length<=0 || !Extras.TryGetValue(animation,out var extras) || extras.Path is null) return false;
        int hips=-1;
        for(int i=0;i<animation.GetTrackCount();i++) {
            string path=animation.TrackGetPath(i).ToString();
            if(animation.TrackGetType(i)==Animation.TrackType.Position3D && path.Contains("hips",StringComparison.OrdinalIgnoreCase)) { hips=i; break; }
        }
        if(hips<0) return false;
        double time=Math.Min(animation.Length-1e-6,Math.Max(0,phase)*animation.Length);
        double first=PropHipsHeight(animation,hips,0),last=PropHipsHeight(animation,hips,animation.Length);
        double? lift=PropActionMotion.EntrySupportLift(first,last,PropHipsHeight(animation,hips,time),
            PropActionMotion.Number(spec["access"]?["y"]),PropActionMotion.Number(spec["anchor"]?["y"]),PropActionMotion.Number(spec["root_offset"]));
        if(lift is null) return false;
        if(CurrentClip!=kind || _transition?.Kind!=kind) {
            ReleaseBridge(); TakeTravel(); player.Stop(); _runs.Clear(); _currentRun=null;
            var run=new BridgeRun { Kind=kind,Length=animation.Length,Extras=extras };
            _transition=_currentRun=run; _runs.Add(run); _travelAction=run;
            _travelPath=extras.Path; _travelOrigin=new P2(0,0); _bridgeUntil=double.PositiveInfinity; _bridgeAccel=0;
            Yaw=TargetYaw=PropActionMotion.Number(spec["access"]?["yaw"])*Math.PI/180; StartTurn(extras.Turn,run);
            double appliedTurn=(extras.Turn?.Yaw[^1] ?? 0)*180/Math.PI;
            GD.Print($"[prop] {CharacterName}: {kind} entry yaw start={Yaw*180/Math.PI:F1}° clip_turn={appliedTurn:F1}° end={Yaw*180/Math.PI+appliedTurn:F1}°");
            SetClipDrop(0); HeightCorrectionM=0; _terrainClip=false; _sink=0;
            var name=PlayName(kind,false); player.Play(name); CurrentClip=kind; CurrentKind=kind;
        }
        _transition!.Time=time; _travelAction=_transition;
        _unplayed=0; player.SpeedScale=0; PlaceClip(player,time);
        double yaw=PropActionMotion.Number(spec["access"]?["yaw"])*Math.PI/180;
        if(_turn is null) Yaw=TargetYaw=yaw;
        _lift=PropEntryLift=lift.Value;
        HorizontalCorrection=HeightOffsetsOf?.Invoke(kind).Shift ?? default; HorizontalScale=1;
        SecondaryFrozen=PropActionMotion.Number(spec["clock_rate"])<=0;
        UpdateFigure(0); return true;
    }
    /// <summary>The clip at a time of its own. A resting figure's skeleton takes it over on its next beat, or when it is seen.</summary>
    private void PlaceClip(AnimationPlayer player,double time) => player.Seek(time,!AtRest);
    // Imported humanoids can carry world-up on local Z. Support uses the parent frame, not a component name.
    private double PropHipsHeight(Animation animation,int track,double time)
    {
        var position=animation.PositionTrackInterpolate(track,time);
        if(Skeleton is not { } skeleton) return position.Y;
        int bone=skeleton.FindBone(animation.TrackGetPath(track).GetConcatenatedSubNames());
        int parent=bone>=0 ? skeleton.GetBoneParent(bone) : -1;
        var frame=skeleton.GlobalTransform.Basis*(parent>=0 ? skeleton.GetBoneGlobalRest(parent).Basis : Basis.Identity);
        return (frame*position).Y;
    }
    /// <summary>Answer-clock exit playback retains the measured root path and turn at the held seat.</summary>
    public bool PlayOwnPropDeparture(string kind,double phase,double startLift)
    {
        if(Player is not { } player || !EnsureClip(kind) || AnimOf(kind) is not { } animation) return false;
        double time=Math.Clamp(phase,0,1)*Math.Max(0,animation.Length-1e-6);
        if(CurrentClip!=kind || _transition?.Kind!=kind) {
            ReleaseBridge(); TakeTravel(); _runs.Clear(); _currentRun=null;
            var run=new BridgeRun { Kind=kind,Length=animation.Length,Extras=Extras.TryGetValue(animation,out var extras) ? extras : null };
            _transition=_currentRun=run; _runs.Add(run); _bridgeUntil=double.PositiveInfinity;
            _travelPath=run.Extras?.Path; _travelAction=run; _travelOrigin=new P2(0,0);
            StartTurn(run.Extras?.Turn,run);
            SetClipDrop(0); HeightCorrectionM=0; _terrainClip=false; _sink=0;
            player.Play(PlayName(kind,false)); CurrentClip=CurrentKind=kind;
        }
        double fraction=Math.Clamp(phase,0,1);
        int hips=-1;
        for(int i=0;i<animation.GetTrackCount();i++) if(animation.TrackGetType(i)==Animation.TrackType.Position3D
            && animation.TrackGetPath(i).ToString().Contains("hips",StringComparison.OrdinalIgnoreCase)) { hips=i; break; }
        if(hips>=0) {
            double first=PropHipsHeight(animation,hips,0),last=PropHipsHeight(animation,hips,animation.Length);
            if(Math.Abs(last-first)<1e-6) { if(Math.Abs(startLift)>1e-6) return false; fraction=1; }
            else fraction=Math.Clamp((PropHipsHeight(animation,hips,time)-first)/(last-first),0,1);
        } else if(Math.Abs(startLift)>1e-6) return false;
        _transition!.Time=time; _unplayed=0; player.SpeedScale=0; PlaceClip(player,time);
        _lift=startLift*(1-fraction);
        HorizontalCorrection=HeightOffsetsOf?.Invoke(kind).Shift ?? default; HorizontalScale=1;
        SecondaryFrozen=false; UpdateFigure(0); return true;
    }
    /// <summary>Hand back the exit heading, discarding facing requests queued while the bridge owned the root.</summary>
    public void HandBackPropYaw(double yaw)
    {
        _pendingYaw=null;
        Yaw=TargetYaw=yaw;
        ApplyRotation();
    }
    /// <summary>Bake the measured rendered displacement into the root before input takes ownership.</summary>
    public void ReleasePropAtRenderedPoint()
    {
        var travel=TakeTravel();
        Position+=new Vector3((float)(travel?.X ?? 0),(float)_lift,(float)(travel?.Z ?? 0)); Target=Position;
        HoldPropPoseAtAnchor();
    }
    /// <summary>Keep the current measured frame while removing its root displacement at the final anchor.</summary>
    public void HoldPropPoseAtAnchor()
    {
        ReleaseBridge(); TakeTravel(); _travelPath=null; _travelAction=null; _turn=null; _turnAction=null;
        _lift=PropEntryLift=0; ApplyBody();
        if(Player is { } player) player.SpeedScale=0;
    }
    /// <summary>Task 57: commit the played entry once, drop travel/lift, then play the direct pose without a bridge.</summary>
    public bool FinishPropEntry(string clip)
    {
        if(!EnsureClip(clip)) return false;
        ReleaseBridge(); TakeTravel(); _travelPath=null; _travelAction=null; _turn=null; _turnAction=null;
        _lift=PropEntryLift=0; ApplyBody();
        if(Player is { } player) player.SpeedScale=1;
        if(!PlayPair(clip,0,false,true)) return false;
        // A body replacement replays WantedClip before the next placement tick.
        WantedClip=(clip,false,0,"ground");
        return true;
    }
}
