using System.Text.Json;
using System.Threading.Tasks;

namespace AnimaNative.Api;

public partial interface IWorldSource
{
    /// <summary><c>GET /play/section-art</c> (ETag / 304 supported): the section view's drawings; null on 404 or an
    /// unsupported source (the client then draws the neutral fallback).</summary>
    Task<JsonDocument?> GetSectionArtAsync()
        => Task.FromResult<JsonDocument?>(null);
}

public sealed partial class AnimaApi
{
    public Task<JsonDocument?> GetSectionArtAsync() => FetchConditionalMemoryJson("/play/section-art");
}
