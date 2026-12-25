using System.Collections.Generic;
using System.Threading.Tasks;
using AnimaNative.World;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>The model downloads side by side: width 2, five wishes. The first two go at once; then always the nearest.</summary>
public class NearestGateTests
{
    [Fact]
    public void A_free_place_is_taken_at_once_and_a_freed_one_goes_to_the_nearest()
    {
        var gate = new NearestGate(2);
        var order = new List<string>();
        double c = 30;
        void Ask(string name, System.Func<double> distance)
            => gate.Enter(distance).ContinueWith(_ => order.Add(name), TaskContinuationOptions.ExecuteSynchronously);

        Ask("a", () => 90);
        Ask("b", () => 80);
        Ask("c", () => c);
        Ask("d", () => 20);
        Ask("e", () => 20);
        Assert.Equal(new[] { "a", "b" }, order);
        Assert.Equal((2, 3), (gate.Active, gate.Waiting));

        gate.Leave();
        Assert.Equal("d", order[^1]);   // 20 before 30, the older of the two 20
        c = 5;                          // the camera has moved meanwhile
        gate.Leave();
        Assert.Equal("c", order[^1]);
        gate.Leave();
        Assert.Equal("e", order[^1]);
        Assert.Equal((2, 0), (gate.Active, gate.Waiting));
        gate.Leave();
        gate.Leave();
        Assert.Equal(0, gate.Active);
    }
}
