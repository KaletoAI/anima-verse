using System;
using System.Collections.Generic;
using System.Threading.Tasks;

namespace AnimaNative.World;

/// <summary>
/// At most <see cref="Width"/> holders at a time. A free place is taken at once; a place that frees up goes to the waiter
/// whose way is the shortest NOW (the camera moves while it waits), the oldest of equals. One synchronisation context, like
/// <see cref="AnimaNative.Figures.FocusQueue"/>.
/// </summary>
public sealed class NearestGate
{
    private readonly List<(Func<double> Distance, TaskCompletionSource Granted)> _waiting = new();

    public NearestGate(int width) => Width = width > 0 ? width : throw new ArgumentOutOfRangeException(nameof(width));

    public int Width { get; }
    public int Active { get; private set; }
    public int Waiting => _waiting.Count;

    public Task Enter(Func<double> distance)
    {
        if (Active < Width)
        {
            Active++;
            return Task.CompletedTask;
        }
        var granted = new TaskCompletionSource();
        _waiting.Add((distance, granted));
        return granted.Task;
    }

    /// <summary>Gives the place back: the nearest waiter takes it over.</summary>
    public void Leave()
    {
        if (_waiting.Count == 0)
        {
            Active--;
            return;
        }
        int best = 0;
        double nearest = _waiting[0].Distance();
        for (int i = 1; i < _waiting.Count; i++)
        {
            double at = _waiting[i].Distance();
            if (at < nearest) (best, nearest) = (i, at);
        }
        var next = _waiting[best].Granted;
        _waiting.RemoveAt(best);
        next.SetResult();
    }
}
