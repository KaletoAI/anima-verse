using System;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using AnimaNative.Api;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Models, figures and clips share the line: of 20 files asked for at once, 12 are under way (8 to 12 wanted, review of
/// 2026-12-25), the other 8 follow as places free up, and a failed one gives its place back.
/// </summary>
public sealed class DownloadWidthTests
{
    private sealed class Server : HttpMessageHandler
    {
        private int _under, _asked, _most;
        public int Under => Volatile.Read(ref _under);
        public int Asked => Volatile.Read(ref _asked);
        public int Most => Volatile.Read(ref _most);
        public readonly TaskCompletionSource Open = new(TaskCreationOptions.RunContinuationsAsynchronously);
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct)
        {
            int nth = Interlocked.Increment(ref _asked);
            lock (Open) _most = Math.Max(_most, Interlocked.Increment(ref _under));
            await Open.Task;
            Interlocked.Decrement(ref _under);
            return new HttpResponseMessage(nth == 1 ? HttpStatusCode.InternalServerError : HttpStatusCode.OK) { Content = new ByteArrayContent(new byte[] { 1 }) };
        }
    }

    [Fact]
    public async Task TwelveFilesAtATime()
    {
        var server = new Server();
        using var api = new AnimaApi("https://fixture.test", server);
        var all = Enumerable.Range(0, 20).Select(i => api.GetBytesAsync($"/assets/props/p{i}/model")).ToArray();
        for (int i = 0; i < 200 && server.Under < 12; i++) await Task.Delay(10);
        await Task.Delay(100);
        Assert.Equal(12, server.Under);
        server.Open.SetResult();
        await Task.WhenAll(all.Select(t => t.ContinueWith(_ => { }))).WaitAsync(TimeSpan.FromSeconds(20));
        Assert.Equal((12, 20), (server.Most, server.Asked));
        Assert.Equal(1, all.Count(t => t.IsFaulted));
    }
}
