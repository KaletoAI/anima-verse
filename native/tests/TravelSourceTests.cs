using System;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Plan E6 Task 4, step 3: the route tracking (JourneyRoute, dead reckoning, catch-up, receipt age) and the journey driver
/// state machine are gone — no C# file of native/ names them again (this file excepted). A journey plays its travel order.
/// </summary>
public class TravelSourceTests
{
    private static readonly Regex Gone = new(
        "JourneyRoute|DeadReckon|CatchUpStep|AdoptTarget|HardSnapM|ErrWindow|TravelSync|AgeAtReceiptS|AdoptReckoning|AdoptRoute|"
        + "StepRoute|RouteBedY|DriverKind|AvatarDriver|SuppressedJourney|SuppressAvatarJourney|CancelledJourney", RegexOptions.CultureInvariant);

    private static string NativeDir()
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir is not null && !File.Exists(Path.Combine(dir.FullName, "project.godot"))) dir = dir.Parent;
        return dir?.FullName ?? throw new InvalidOperationException("native/ (project.godot) not found above " + AppContext.BaseDirectory);
    }

    [Fact]
    public void NoNativeSourceNamesTheDeletedTravelTracking()
    {
        string root = NativeDir();
        var hits = Directory.EnumerateFiles(root, "*.cs", SearchOption.AllDirectories)
            .Where(f => !f.Split(Path.DirectorySeparatorChar).Any(p => p is "obj" or "bin" or ".godot"))
            .Where(f => Path.GetFileName(f) != "TravelSourceTests.cs")
            .SelectMany(f => File.ReadLines(f).Select((line, i) => (f, i, line)))
            .Where(x => Gone.IsMatch(x.line))
            .Select(x => $"{Path.GetRelativePath(root, x.f)}:{x.i + 1}: {x.line.Trim()}")
            .ToList();
        Assert.True(hits.Count == 0, string.Join("\n", hits));
    }
}
