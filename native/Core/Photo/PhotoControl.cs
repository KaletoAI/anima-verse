using System;
using System.Collections.Generic;
using AnimaNative.Overview;

namespace AnimaNative.Photo;

/// <summary>
/// How a flight handles: the speed it starts at, the wheel's speed range (m/s) and the look rate (radians per pixel).
/// </summary>
public readonly record struct PhotoFlight(double StartSpeed, double MinSpeed, double MaxSpeed, double LookRate);

/// <summary>Engine photo camera controls: real time, YXZ look and normalized view-plane flight.</summary>
public sealed class PhotoControl
{
    /// <summary>Photo mode (F2): flying through the world to frame a picture.</summary>
    public static readonly PhotoFlight PhotoModeFlight = new(4, .5, 20, .005);
    /// <summary>
    /// The free camera (F3): close-ups inside a room while an animation runs — a walking pace to start with, down to
    /// 0.1 m/s on the wheel, and half the photo look rate.
    /// </summary>
    public static readonly PhotoFlight FreeFlight = new(1, .1, 20, .0025);

    public bool Active { get; private set; }
    public bool Selecting { get; private set; }
    /// <summary>The handling of the current (or last) flight.</summary>
    public PhotoFlight Flight { get; private set; } = PhotoModeFlight;
    public double Speed { get; private set; } = PhotoModeFlight.StartSpeed;
    // The wheel speed each handling had last (kept for the session, per handling).
    private readonly Dictionary<PhotoFlight,double> _speeds = new();
    public double Yaw { get; private set; }
    public double Pitch { get; private set; }
    public Vec3 Position { get; private set; }
    private readonly HashSet<string> _keys = new();
    public IReadOnlySet<string> Keys => _keys;
    public void Enter(Vec3 position, double yaw, double pitch) => Enter(position, yaw, pitch, PhotoModeFlight);
    public void Enter(Vec3 position, double yaw, double pitch, PhotoFlight flight)
    {
        Position=position; Yaw=yaw; Pitch=pitch; Active=true; SetSelecting(false);
        Flight=flight; Speed=_speeds.TryGetValue(flight,out var kept) ? kept : flight.StartSpeed;
    }
    public void Leave() { Active=false; SetSelecting(false); }
    public void SetSelecting(bool value) { Selecting=value; ReleaseKeys(); }
    public void ReleaseKeys() => _keys.Clear();
    public void Key(string key, bool pressed) { if (pressed && Active && !Selecting) _keys.Add(key); else _keys.Remove(key); }
    public void Wheel(double deltaY)
    {
        if (Selecting) return;
        Speed=Math.Clamp(Speed*Math.Exp(-deltaY*.0012),Flight.MinSpeed,Flight.MaxSpeed);
        _speeds[Flight]=Speed;
    }
    public void Look(double dx,double dy)
    {
        if (Selecting) return;
        Yaw-=dx*Flight.LookRate; Pitch=Math.Clamp(Pitch-dy*Flight.LookRate,-Math.PI*.49,Math.PI*.49);
    }
    public void Step(double delta)
    {
        if (!Active || Selecting) return;
        int Axis(string plus,string minus) => (_keys.Contains(plus)?1:0)-(_keys.Contains(minus)?1:0);
        int f=Axis("w","s"), r=Axis("d","a"), y=Axis("e","q");
        double x=-Math.Sin(Yaw)*Math.Cos(Pitch)*f+Math.Cos(Yaw)*r;
        double dy=Math.Sin(Pitch)*f+y;
        double z=-Math.Cos(Yaw)*Math.Cos(Pitch)*f-Math.Sin(Yaw)*r;
        double length=Math.Sqrt(x*x+dy*dy+z*z);
        if (length==0) return;
        double step=Speed*(_keys.Contains("shift")?3:1)*Math.Clamp(delta,0,CameraMath.MaxFrameDt)/length;
        Position=new(Position.X+x*step,Position.Y+dy*step,Position.Z+z*step);
    }

    public static PhotoRect SelectionRect(double sx,double sy,double ex,double ey,
        double left,double top,double displayWidth,double displayHeight,int width,int height)
    {
        int X(double x)=>(int)Math.Floor(Math.Clamp((x-left)/displayWidth,0,1)*width+.5);
        int Y(double y)=>(int)Math.Floor(Math.Clamp((y-top)/displayHeight,0,1)*height+.5);
        return new(Math.Min(X(sx),X(ex)),Math.Min(Y(sy),Y(ey)),Math.Abs(X(ex)-X(sx)),Math.Abs(Y(ey)-Y(sy)));
    }
    public static PhotoRect ShotRect(PhotoRect rect,int width,int height) =>
        rect.Width<64 || rect.Height<64 ? new(0,0,width,height) : rect;
}
