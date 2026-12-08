using System.IO;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Plan E5 Task 4 (decision 12): a pair, a solo scene and a finale play from the order alone. The worldmap row parser
/// (native/Core/Figures/CharacterRows.cs) reads no clip clock of its own any more — no <c>clip_s</c>, no
/// <c>elapsed_s</c>, no <c>rate</c> in the interaction block — and no row <c>finale</c>.
/// </summary>
public class PairSourceTests
{
    private static string RowParser()
    {
        var dir = new DirectoryInfo(System.AppContext.BaseDirectory);
        while (dir is not null && !File.Exists(Path.Combine(dir.FullName, "native", "Core", "Figures", "CharacterRows.cs")))
            dir = dir.Parent;
        Assert.NotNull(dir);
        return File.ReadAllText(Path.Combine(dir!.FullName, "native", "Core", "Figures", "CharacterRows.cs"));
    }

    [Theory]
    [InlineData("\"clip_s\"")]
    [InlineData("\"elapsed_s\"")]
    [InlineData("\"rate\"")]
    [InlineData("\"finale\"")]
    public void TheRowParserReadsNoClockOfItsOwn(string key) => Assert.DoesNotContain(key, RowParser());
}
