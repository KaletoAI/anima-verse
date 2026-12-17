using System.Text.Json;
using AnimaNative.Sync;
using Xunit;

namespace AnimaNative.Tests;

public sealed class ClientFeaturesTests
{
    private static JsonElement Map(string json) => JsonDocument.Parse(json).RootElement.Clone();

    [Fact]
    public void MissingFieldOffersNothing()
    {
        // An older server sends no field: no feature.
        Assert.Empty(ClientFeatures.Of(Map("""{"avatar":"A"}""")));
        Assert.False(ClientFeatures.Has(Map("""{"avatar":"A"}"""), ClientFeatures.SectionView));
    }

    [Fact]
    public void EmptyListOffersNothing()
        => Assert.False(ClientFeatures.Has(Map("""{"client_features":[]}"""), ClientFeatures.SectionView));

    [Fact]
    public void ListedWordIsOffered()
        => Assert.True(ClientFeatures.Has(Map("""{"client_features":["section_view"]}"""), ClientFeatures.SectionView));

    [Fact]
    public void NonStringEntriesAndOtherShapesAreIgnored()
    {
        // ["section_view", 7, null, "", "other"] -> {"section_view", "other"}: 7, null and "" are no words.
        var got = ClientFeatures.Of(Map("""{"client_features":["section_view",7,null,"","other","section_view"]}"""));
        Assert.Equal(2, got.Count);
        Assert.Contains("section_view", got);
        Assert.Contains("other", got);
        // A field that is no array, and a map that is no object, offer nothing.
        Assert.Empty(ClientFeatures.Of(Map("""{"client_features":"section_view"}""")));
        Assert.Empty(ClientFeatures.Of(Map("""[]""")));
    }

    [Fact]
    public void MatchIsExact()
        => Assert.False(ClientFeatures.Has(Map("""{"client_features":["Section_View"," section_view"]}"""),
                                           ClientFeatures.SectionView));
}
