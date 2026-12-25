using System;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using AnimaNative.Api;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// A download may take as long as it moves: the limit is the time WITHOUT a byte. With a limit of 400 ms, ten parts
/// 100 ms apart take 1 s, 2.5 times the limit, and arrive whole; a line that goes silent after two parts, or
/// before the answer, ends as a <see cref="TimeoutException"/> that names the address.
/// </summary>
public sealed class SlowDownloadTests
{
    private const string Url = "/assets/animation-pack?v=0123456789abcdef";
    private static readonly TimeSpan Limit = TimeSpan.FromMilliseconds(400), Part = TimeSpan.FromMilliseconds(100);

    private sealed class Line(int parts, int silentAfter) : Stream
    {
        private int _sent;
        public override async ValueTask<int> ReadAsync(Memory<byte> into, CancellationToken ct = default)
        {
            if (_sent == silentAfter) await Task.Delay(Timeout.Infinite, ct);
            if (_sent == parts) return 0;
            await Task.Delay(Part, ct);
            into.Span[0] = (byte)_sent++;
            return 1;
        }
        public override Task<int> ReadAsync(byte[] b, int o, int c, CancellationToken ct) => ReadAsync(b.AsMemory(o, c), ct).AsTask();
        public override int Read(byte[] b, int o, int c) => throw new NotSupportedException();
        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override long Seek(long o, SeekOrigin s) => throw new NotSupportedException();
        public override void SetLength(long v) => throw new NotSupportedException();
        public override void Write(byte[] b, int o, int c) => throw new NotSupportedException();
    }

    private sealed class Server(Func<CancellationToken, Task<HttpResponseMessage>> answer) : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct) => answer(ct);
    }

    private static AnimaApi Api(Func<CancellationToken, Task<HttpResponseMessage>> answer)
        => new("https://fixture.test", new Server(answer), downloadStall: Limit);
    private static AnimaApi Api(Line line)
        => Api(_ => Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = new StreamContent(line) }));

    [Fact]
    public async Task ASlowLineMayTakeLongerThanTheLimit()
    {
        using var api = Api(new Line(10, silentAfter: -1));
        Assert.Equal(Enumerable.Range(0, 10).Select(i => (byte)i), await api.GetBytesAsync(Url));
    }

    [Fact]
    public async Task ASilentLineEnds()
    {
        using var api = Api(new Line(10, silentAfter: 2));
        var e = await Assert.ThrowsAsync<TimeoutException>(() => api.GetBytesAsync(Url).WaitAsync(TimeSpan.FromSeconds(20)));
        Assert.Contains("/assets/animation-pack", e.Message);
    }

    [Fact]
    public async Task ASilentServerEnds()
    {
        using var api = Api(async ct => { await Task.Delay(Timeout.Infinite, ct); throw new InvalidOperationException(); });
        await Assert.ThrowsAsync<TimeoutException>(() => api.GetBytesAsync(Url).WaitAsync(TimeSpan.FromSeconds(20)));
    }
}
