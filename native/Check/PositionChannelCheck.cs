using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Embody;
using AnimaNative.Scatter;

namespace AnimaNative.Check;

/// <summary>
/// Task 50 / plan E4 Task 2: async/timeout and exact fixture checks of the event position channel without VSTest's
/// sandbox-blocked socket. Hand derivations:
/// - cadence: samples at 60 Hz (t_k = k·1000/60 ms), seeded at k = 0 at (0,0); the avatar walks 1 m/s from frame 1 for
///   10 s (x_k = (min(k,601) − 1)/60, x_1 = 0), then stands at (10,0). Ticks fall on the first frames ≥ 2000 ms after
///   the last send: k = 120, 240, 360, 480, 600 (t = 2000 … 10000, x = 9.983 at the last) → 5 ticks; the walk ends at
///   k = 601 (x = 10), still from k = 602, a stop 300 ms later with an offset of 0.017 m ≥ 0.01 → 1 stop: 6 reports in
///   10 s where the 330 ms clock sent ~30.
/// - one flight: the first action (330) stays in flight; a server journey raises the floor to seq 2; Input reserves
///   seq 2 (CANCELLING). The late 409 of seq 1 lies below the floor and is ignored; the reserved action goes with the
///   first sample ≥ 330 + 250, t = 580, seq 2.
/// - the fixture table (native/fixtures/embody/pos_answers.json): an action at t 500, seq 1, from the seeded standing point.
/// </summary>
public static class PositionChannelCheck
{
    public static async Task<int> RunAsync(FixtureSource source)
    {
        int n=0;
        void Is(string label,bool value) { n++; if(!value) throw new InvalidOperationException("position channel "+label); }
        static PositionAnswer Answer(string json,int status=200)
        { using var doc=JsonDocument.Parse(json); return new(status,doc.RootElement.Clone()); }
        var ok=Answer("{\"ok\":true}");

        // Cadence: 10 s of walking → 5 ticks + 1 stop.
        double clock=0;
        var walk=new List<PositionReport>();
        using (var cadence=new PositionChannel((p,_)=>{walk.Add(p);return Task.FromResult(ok);},()=>clock,"fixture-session-46"))
        {
            for(int k=0;k<=1200;k++)
            {
                clock=k*1000.0/60;
                cadence.Sample(new(Math.Max(0,Math.Min(k,601)-1)/60.0,0),"",false);
            }
            Is("10 s walk sends 5 ticks + 1 stop",walk.Select(r=>r.reason).SequenceEqual(new[]{"tick","tick","tick","tick","tick","stop"}));
            Is("ticks every 2 s",walk.Take(5).Select(r=>r.t_ms).Zip(new[]{2000.0,4000,6000,8000,10000}).All(z=>Math.Abs(z.First-z.Second)<1e-6));
            Is("stop at the halt",walk.Count==6 && walk[5].x==10);
            // The figure reaches x = 10 in frame 601; frame 602 (10033.3 ms) is the first unmoved one; the stop goes with
            // the first frame ≥ 10033.3 + StopHoldMs 300 = 10333.3, frame 620 (620 · 1000/60 = 10333.3).
            Is("stop 300 ms after the first still frame",walk.Count==6 && Math.Abs(walk[5].t_ms-620*1000.0/60)<1e-6);
        }

        double facingClock = 330, facing = .8;
        var facingReports = new List<PositionReport>();
        using (var facingChannel = new PositionChannel((p, _) => {
            facingReports.Add(p); return Task.FromResult(ok);
        }, () => facingClock))
        {
            await facingChannel.ReportNowAsync(ReportReason.Action, new(1, 0));
            using var before = JsonDocument.Parse(JsonSerializer.Serialize(facingReports[0]));
            Is("no yaw before facing source", !before.RootElement.TryGetProperty("yaw", out var absent) || absent.ValueKind == JsonValueKind.Null);
            Is("reason on the wire", before.RootElement.GetProperty("reason").GetString() == "action");
            facingChannel.SetFacingSource(() => facing);
            facingClock = 660;
            await facingChannel.ReportNowAsync(ReportReason.Action, new(2, 0));
            using var after = JsonDocument.Parse(JsonSerializer.Serialize(facingReports[1]));
            Is("rendered yaw after facing source", after.RootElement.GetProperty("yaw").GetDouble() == .8);
        }
        double now=330;
        var pending=new TaskCompletionSource<PositionAnswer>();
        var sent=new List<PositionReport>();
        using(var channel=new PositionChannel((p,_)=>{sent.Add(p);return sent.Count==1 ? pending.Task : Task.FromResult(ok);},()=>now,"fixture-session-46"))
        {
            int adopted=0,corrected=0; channel.Adopted+=_=>adopted++; channel.Corrected+=_=>corrected++;
            // Plan E6 Task 4: while the server owns the avatar's motion (its own travel) the channel sends nothing, and the
            // answer to the report in flight when the journey began (seq 1) is below the floor 2 the journey set.
            bool owns=false; channel.ServerOwns=()=>owns;
            _=channel.ReportNowAsync(ReportReason.Action,new(1,0));
            owns=true; channel.DiscardPendingAnswers();
            now=580; channel.Sample(new(3,0),"",false); await channel.ReportNowAsync(ReportReason.Action,new(3,0));
            Is("server-owned motion sends nothing",sent.Count==1 && channel.Seq==1 && channel.AnswerFloor==2);
            pending.SetResult(Answer("{\"error\":\"late refusal\",\"pos\":{\"x\":99,\"z\":99}}",409));
            await channel.WhenIdle;
            Is("late refusal below floor ignored",sent.Count==1 && adopted==0 && corrected==0);
            owns=false; now=830; await channel.ReportNowAsync(ReportReason.Action,new(3,0)); await channel.WhenIdle;
            Is("the action after giving up is sent and adopted",sent.Count==2 && adopted==1 && corrected==0);
            Is("its seq and timestamp",sent[1].seq==2 && sent[1].t_ms==830 && sent[1].reason=="action");
        }
        now=330;
        using(var quiet=new PositionChannel((_,_)=>Task.FromResult(Answer("{\"detail\":{\"message\":\"Keep out.\",\"reason\":\"locked\"}}",409)),()=>now))
        {
            var messages=new List<string>();quiet.Toast+=messages.Add;
            await quiet.ReportNowAsync(ReportReason.Action,new(1,0));now=660;await quiet.ReportNowAsync(ReportReason.Action,new(1,0));
            Is("quiet for 4 seconds",messages.Count==1 && messages[0]=="Keep out.");
            now=4331;await quiet.ReportNowAsync(ReportReason.Action,new(1,0));Is("quiet expires",messages.Count==2);
        }
        using(var network=new PositionChannel((_,_)=>Task.FromException<PositionAnswer>(new InvalidOperationException("offline")),()=>now))
        { await network.ReportNowAsync(ReportReason.Action,new(1,0)); Is("network keeps the report due",network.Waiting==1); }
        using(var auth=new PositionChannel((_,_)=>Task.FromResult(Answer("{\"detail\":\"Login\"}",401)),()=>now))
        { int hints=0;auth.Toast+=_=>hints++;await auth.ReportNowAsync(ReportReason.Action,new(1,0));Is("auth keeps the report due without walk toast",auth.Waiting==1 && hints==0); }
        source.SelectPositionScenario("stale");
        double staleClock=0;
        using(var stale=new PositionChannel(source.ReportPositionAsync,()=>staleClock,"fixture-session-46"))
        {
            stale.Sample(new(-3,0),"",false);
            staleClock=500; await stale.ReportNowAsync(ReportReason.Action,new(-3,0));
            Is("stale drops the report",stale.Waiting==0 && source.PositionRequests.Count==1);
            staleClock=800; stale.Sample(new(-3,0),"",false);
            Is("stale is not repeated",source.PositionRequests.Count==1);
        }
        foreach(var scenario in new[]{"accepted","party-follower","refusal-snap"})
        {
            source.SelectPositionScenario(scenario);
            var p=new PositionReport(scenario=="refusal-snap"?10:-3,scenario=="refusal-snap"?2:0,1,500,"fixture-session-46","action");
            var answer=await source.ReportPositionAsync(p);
            Is("table "+scenario,scenario=="accepted" ? answer.Ok : scenario=="party-follower" ? answer.Status==403 && answer.Reason=="party_follower" : answer.Status==409 && answer.Pos?.X==-3);
            bool exhausted=false;
            try{await source.ReportPositionAsync(p);}catch(InvalidOperationException){exhausted=true;}
            Is("strict exhaustion "+scenario,exhausted);
        }
        source.SelectPositionScenario("accepted"); bool mismatch=false;
        try { await source.ReportPositionAsync(new(42,0,1,500,"fixture-session-46","action")); } catch(InvalidOperationException){mismatch=true;}
        Is("strict request matching",mismatch && source.PositionRequests.Count==0);
        foreach(var reason in new[]{"","walk"})
        {
            source.SelectPositionScenario("accepted"); bool refused=false;
            try { await source.ReportPositionAsync(new(-3,0,1,500,"fixture-session-46",reason)); } catch(InvalidOperationException){refused=true;}
            Is($"fixture refuses reason '{reason}'",refused && source.PositionRequests.Count==0);
        }
        var lost=new TaskCompletionSource<PositionAnswer>();bool aborted=false;int lateCorrections=0;
        using(var timeout=new PositionChannel((_,ct)=>{ct.Register(()=>aborted=true);return lost.Task;},()=>now))
        {
            timeout.Corrected+=_=>lateCorrections++;
            var elapsed=Stopwatch.StartNew();_=timeout.ReportNowAsync(ReportReason.Action,new(1,0));
            await timeout.WhenIdle.WaitAsync(TimeSpan.FromSeconds(12));
            Is("8 second timeout aborts flight",aborted && !timeout.InFlight && timeout.Waiting==1 && elapsed.ElapsedMilliseconds>=7900 && elapsed.ElapsedMilliseconds<12000);
            lost.SetResult(Answer("{\"error\":\"abandoned\",\"pos\":{\"x\":99,\"z\":99}}",409));
            Is("abandoned answer cannot correct",lateCorrections==0);
        }
        var late=new TaskCompletionSource<PositionAnswer>();
        using(var guarded=new PositionChannel((_,_)=>late.Task,()=>now))
        {
            int corrected=0;guarded.Corrected+=_=>corrected++;
            _=guarded.ReportNowAsync(ReportReason.Action,new(1,0));guarded.DiscardPendingAnswers();
            late.SetResult(Answer("{\"error\":\"pre-prop\",\"pos\":{\"x\":99,\"z\":99}}",409));
            await guarded.WhenIdle;Is("room/exit floor fences previous flight",corrected==0);
        }
        return n;
    }
}
