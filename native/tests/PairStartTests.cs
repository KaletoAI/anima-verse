using AnimaNative.Orders;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// <see cref="PairStart.StartAt"/> on the numbers of plan E5 decision 7 / Task 6 [N1] (derivation
/// native/tests/Derivations/scene_clock.md [7]): Ann stands at (0; 0), Ben walks from (6; 0) to his access (0.8; 0),
/// L = 5.2 m at 1.4 m/s, issued 0 ⇒ eta = 5.2 / 1.4 + 0.5 = 4.2143 (START_SLACK_S 0.5).
/// </summary>
public class PairStartTests
{
    private const double Eta = 5.2 / 1.4 + 0.5; // 4.2142857
    private const double BenArrives = 5.2 / 1.4; // 3.7142857: the client walks without START_SLACK_S

    [Fact]
    public void GraceIsTheHealGrace()
    {
        Assert.Equal(5.0, PairStart.GraceS);
        Assert.Equal(OrderPlayer.HealGraceS, PairStart.GraceS);
    }

    [Fact]
    public void AllArrived()
    {
        Assert.Equal(BenArrives, PairStart.StartAt(new double?[] { 0, BenArrives }, Eta, 3.8)!.Value, 9);
        Assert.Equal(3.7143, PairStart.StartAt(new double?[] { 0, BenArrives }, Eta, 3.8)!.Value, 4);
    }

    [Fact]
    public void Deadline()
    {
        Assert.Null(PairStart.StartAt(new double?[] { 0, null }, Eta, 9.2142));
        var t0 = PairStart.StartAt(new double?[] { 0, null }, Eta, 9.2143);
        Assert.NotNull(t0);
        Assert.Equal(9.2143, t0!.Value, 4); // = 4.2143 + 5
        Assert.Equal(Eta + 5, t0.Value, 9);
    }

    [Fact]
    public void Empty()
    {
        // Only held actors (or none drawn): the max over an empty list is the moment of the question itself.
        Assert.Equal(2.5, PairStart.StartAt(System.Array.Empty<double?>(), Eta, 2.5));
    }
}
