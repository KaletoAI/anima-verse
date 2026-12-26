using System.Threading.Tasks;

namespace AnimaNative.Api;

public partial interface IWorldSource
{
    /// <summary>
    /// <c>GET /characters/{name}/model/hair-strands</c> (the URL of <c>model.hair_strands</c>, docs/schnittstellen-3d.md
    /// "Hair strands"): the bytes of the record, null on 404 ("no strands"); any other failure throws.
    /// </summary>
    Task<byte[]?> GetHairStrandRecordAsync(string url) => Task.FromResult<byte[]?>(null);
}

public sealed partial class AnimaApi
{
    /// <summary>Through the byte cache: an address with the record's content version is asked for once.</summary>
    public Task<byte[]?> GetHairStrandRecordAsync(string url) => FetchBytes(url, allowMissing: true);
}
