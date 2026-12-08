using System;
using System.Collections.Generic;
using System.Net.Http;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Embody;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>Task 51: catches early/duplicate writes, dropped interlocks and cooldowns measured from request instead of answer.</summary>
public sealed class RoomEntryTests
{
    private static PositionAnswer Answer(int status = 200)
    { using var doc = JsonDocument.Parse("{\"ok\":true}"); return new(status,doc.RootElement.Clone()); }

    [Fact]
    public async Task HoldFlightConfirmationAndRejectionUseIndependentClocks()
    {
        double now=0; int requests=0;
        var pending=new TaskCompletionSource<PositionAnswer>();
        using var channel=new RoomEntryChannel((_,_)=>{requests++; return pending.Task;},()=>now);
        var rooms=new List<ElevatorRoom> { new("a",0,new(-3,0)),new("b",0,new(3,0)) };
        channel.Walk("a",new P2(3,0),rooms,0);
        now=1499; channel.Walk("a",new(3,0),rooms,0); Assert.Equal(0,requests);
        now=1500; channel.Walk("a",new(3,0),rooms,0); Assert.Equal(1,requests);
        now=3500; channel.Walk("a",new(3,0),rooms,0); Assert.Equal(1,requests);
        Assert.False(await channel.EnterAsync("a"));
        pending.SetResult(Answer()); await channel.Pending!;
        now=11500; channel.Walk("a",new(3,0),rooms,0); Assert.Equal(1,requests);
        now=11501; channel.Walk("a",new(3,0),rooms,0); Assert.Equal(2,requests);

        using var refused=new RoomEntryChannel((_,_)=>Task.FromResult(Answer(403)),()=>now);
        Assert.False(await refused.EnterAsync("b"));
        now+=3999; Assert.True(refused.Rejected("b"));
        now+=1; Assert.False(refused.Rejected("b"));
    }

    [Fact]
    public async Task CancellationCannotAdoptLateSuccess()
    {
        var pending=new TaskCompletionSource<PositionAnswer>();
        using var channel=new RoomEntryChannel((_,_)=>pending.Task,()=>0);
        var write=channel.EnterAsync("b"); channel.Reset();
        pending.SetResult(Answer()); Assert.False(await write);
        Assert.Null(channel.RequestedRoom);
    }

    [Fact]
    public async Task NotInLocationBlocksUntilSetLocationChanges()
    {
        double now = 0; int requests = 0;
        var rooms = new List<ElevatorRoom> { new("a", 0, new(-3, 0)), new("b", 0, new(3, 0)) };
        PositionAnswer NotInLocation()
        {
            using var doc = JsonDocument.Parse("{\"detail\":{\"reason\":\"not_in_location\",\"location_id\":\"\"}}");
            return new(409, doc.RootElement.Clone());
        }
        using var channel = new RoomEntryChannel((_, _) =>
        {
            requests++;
            return Task.FromResult(requests == 1 ? NotInLocation() : Answer(200));
        }, () => now);

        channel.SetLocation("loc-a");
        channel.Walk("a", new P2(3, 0), rooms, 0);
        now = 1500; channel.Walk("a", new(3, 0), rooms, 0);
        await channel.Pending!;
        Assert.Equal(1, requests);

        // No resend after 5 s while confirmed location is unchanged (both Walk and EnterAsync refuse).
        now = 6500; channel.Walk("a", new(3, 0), rooms, 0);
        Assert.Equal(1, requests);
        Assert.False(await channel.EnterAsync("b"));
        Assert.Equal(1, requests);

        // Resends after SetLocation reports a different location.
        channel.SetLocation("loc-b");
        now = 8000; channel.Walk("a", new(3, 0), rooms, 0);
        await channel.Pending!;
        Assert.Equal(2, requests);
    }

    [Fact]
    public async Task OtherRefusalsStillRetryAfterFourSeconds()
    {
        double now = 0; int requests = 0;
        PositionAnswer Locked()
        {
            using var doc = JsonDocument.Parse("{\"detail\":{\"reason\":\"locked\",\"message\":\"Locked\"}}");
            return new(403, doc.RootElement.Clone());
        }
        using var channel = new RoomEntryChannel((_, _) =>
        {
            requests++;
            return Task.FromResult(requests == 1 ? Locked() : Answer(200));
        }, () => now);

        channel.SetLocation("loc-a");
        Assert.False(await channel.EnterAsync("b"));
        Assert.Equal(1, requests);
        now = 3999;
        Assert.False(await channel.EnterAsync("b"));
        Assert.Equal(1, requests);
        now = 4000;
        Assert.True(await channel.EnterAsync("b"));
        Assert.Equal(2, requests);
    }
    private static PositionAnswer Refusal(int status, string reason)
    { using var doc = JsonDocument.Parse("{\"detail\":{\"reason\":\"" + reason + "\",\"message\":\"No entry.\"}}"); return new(status, doc.RootElement.Clone()); }

    /// <summary>
    /// Plan E4 Task 5: a walking switch reports its outcome. Rooms a (-3,0) and r-b (3,0), the figure at (3,0): the hold
    /// starts at 0 ms, the request goes at 1500 ms (HoldSeconds), its ok answer raises Entered("r-b") once; further
    /// walking frames before the confirmation (RequestedRoom gates) raise nothing more.
    /// </summary>
    [Fact]
    public async Task WalkingSwitchRaisesEntered()
    {
        double now = 0; int requests = 0;
        using var channel = new RoomEntryChannel((_, _) => { requests++; return Task.FromResult(Answer()); }, () => now);
        var entered = new List<string>(); int refused = 0;
        channel.Entered += entered.Add;
        channel.Refused += (_, _) => refused++;
        var rooms = new List<ElevatorRoom> { new("a", 0, new(-3, 0)), new("r-b", 0, new(3, 0)) };
        channel.Walk("a", new P2(3, 0), rooms, 0);
        now = 1499; channel.Walk("a", new(3, 0), rooms, 0);
        Assert.Empty(entered);
        now = 1500; channel.Walk("a", new(3, 0), rooms, 0);
        await channel.Pending!;
        Assert.Equal(new[] { "r-b" }, entered);
        now = 3000; channel.Walk("a", new(3, 0), rooms, 0);
        Assert.Equal(1, requests);
        Assert.Equal(new[] { "r-b" }, entered);
        Assert.Equal(0, refused);
        // A ride's own request (EnterAsync) gets its outcome from the task, never through the walking events.
        now = 20000;
        Assert.True(await channel.EnterAsync("c", true));
        Assert.Equal(new[] { "r-b" }, entered);
    }

    /// <summary>
    /// Plan E4 Task 5: a refused walking switch raises Refused with the answer (403 block_enter) once, never Entered; the
    /// room stays rejected for RejectMs = 4000 ms from the answer (1500 ms) — rejected at 5499, free at 5500. A 409
    /// not_in_location (a block of the location, not a refusal of the room) and a failed transport raise nothing.
    /// </summary>
    [Fact]
    public async Task WalkingRefusalRaisesRefused()
    {
        double now = 0;
        var answers = new Queue<Func<Task<PositionAnswer>>>();
        answers.Enqueue(() => Task.FromResult(Refusal(403, "block_enter")));
        answers.Enqueue(() => Task.FromResult(Refusal(409, "not_in_location")));
        answers.Enqueue(() => Task.FromException<PositionAnswer>(new HttpRequestException("down")));
        using var channel = new RoomEntryChannel((_, _) => answers.Dequeue()(), () => now);
        var refused = new List<(string Room, PositionAnswer Answer)>(); int entered = 0;
        channel.Refused += (room, answer) => refused.Add((room, answer));
        channel.Entered += _ => entered++;
        var rooms = new List<ElevatorRoom> { new("a", 0, new(-3, 0)), new("r-b", 0, new(3, 0)) };
        channel.Walk("a", new P2(3, 0), rooms, 0);
        now = 1500; channel.Walk("a", new(3, 0), rooms, 0);
        await channel.Pending!;
        Assert.Single(refused);
        Assert.Equal("r-b", refused[0].Room);
        Assert.Equal(403, refused[0].Answer.Status);
        Assert.Equal("block_enter", refused[0].Answer.Reason);
        Assert.Equal(0, entered);
        now = 5499; Assert.True(channel.Rejected("r-b"));
        now = 5500; Assert.False(channel.Rejected("r-b"));

        // The candidate has been held since 1500 ms, so the first free frame (5500 ms) asks again: 409 not_in_location
        // blocks this location and raises no Refused.
        channel.SetLocation("loc-a");
        channel.Walk("a", new(3, 0), rooms, 0);
        await channel.Pending!;
        Assert.Single(answers);
        Assert.Single(refused);
        // A new location frees the block; a failed transport (the timeout's path) sets the cooldown only, no Refused.
        channel.SetLocation("loc-b");
        now = 7000; channel.Walk("a", new(3, 0), rooms, 0);
        await channel.Pending!;
        Assert.Empty(answers);
        Assert.Single(refused);
        now = 10999; Assert.True(channel.Rejected("r-b"));
        Assert.Equal(0, entered);
    }
}
