using System;
using System.Globalization;
using System.IO;
using Microsoft.Web.WebView2.Core;

namespace ArchiveBrowser
{
    internal static class PlayerMedia
    {
        internal static CoreWebView2WebResourceResponse Respond(CoreWebView2Environment environment,
                                                               string path, CoreWebView2WebResourceRequest request)
        {
            if (request.Method != "GET" && request.Method != "HEAD")
                return environment.CreateWebResourceResponse(null, 405, "Method Not Allowed", "Allow: GET, HEAD");
            var info = new FileInfo(path);
            if (!info.Exists)
                return environment.CreateWebResourceResponse(null, 404, "Not Found", "");
            long length = info.Length;
            long start = 0, end = length - 1;
            bool partial = request.Headers.Contains("Range");
            if (partial && !TryRange(request.Headers.GetHeader("Range"), length, out start, out end))
                return environment.CreateWebResourceResponse(null, 416, "Range Not Satisfiable",
                                                             $"Content-Range: bytes */{length}");
            long count = end - start + 1;
            string headers = $"Content-Type: {ContentType(path)}\r\nAccept-Ranges: bytes\r\n" +
                             $"Content-Length: {count}\r\nCache-Control: no-store\r\n";
            if (partial)
                headers += $"Content-Range: bytes {start}-{end}/{length}\r\n";
            Stream stream = request.Method == "HEAD" ? null : new FileSlice(path, start, count);
            try
            {
                return environment.CreateWebResourceResponse(stream, partial ? 206 : 200,
                                                             partial ? "Partial Content" : "OK", headers);
            }
            catch
            {
                stream?.Dispose();
                throw;
            }
        }

        private static string ContentType(string path)
        {
            switch (Path.GetExtension(path).ToLowerInvariant())
            {
                case ".mp4": case ".m4v": return "video/mp4";
                case ".webm": return "video/webm";
                case ".ogv": return "video/ogg";
                case ".mov": return "video/quicktime";
                default: return "application/octet-stream";
            }
        }

        private static bool TryRange(string header, long length, out long start, out long end)
        {
            start = 0;
            end = length - 1;
            if (length == 0 || !header.StartsWith("bytes=", StringComparison.Ordinal))
                return false;
            string[] range = header.Substring(6).Split('-');
            if (range.Length != 2)
                return false;
            if (range[0].Length == 0)
            {
                if (!TryOffset(range[1], out long suffix) || suffix == 0)
                    return false;
                start = Math.Max(0, length - suffix);
                return true;
            }
            if (!TryOffset(range[0], out start) || start >= length)
                return false;
            if (range[1].Length != 0)
            {
                if (!TryOffset(range[1], out long last) || last < start)
                    return false;
                end = Math.Min(last, end);
            }
            return true;
        }

        private static bool TryOffset(string text, out long value) =>
            long.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out value);

        private sealed class FileSlice : Stream
        {
            private readonly FileStream file;
            private readonly long start;

            internal FileSlice(string path, long start, long length)
            {
                file = File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete);
                this.start = start;
                Length = length;
                file.Position = start;
            }

            public override bool CanRead => true;
            public override bool CanSeek => true;
            public override bool CanWrite => false;
            public override long Length { get; }
            public override long Position
            {
                get => file.Position - start;
                set
                {
                    if (value < 0 || value > Length)
                        throw new ArgumentOutOfRangeException(nameof(value));
                    file.Position = start + value;
                }
            }

            public override int Read(byte[] buffer, int offset, int count) =>
                file.Read(buffer, offset, (int)Math.Min(count, Length - Position));

            public override long Seek(long offset, SeekOrigin origin)
            {
                switch (origin)
                {
                    case SeekOrigin.Begin: Position = offset; break;
                    case SeekOrigin.Current: Position += offset; break;
                    case SeekOrigin.End: Position = Length + offset; break;
                    default: throw new ArgumentOutOfRangeException(nameof(origin));
                }
                return Position;
            }

            public override void Flush() { }
            public override void SetLength(long value) => throw new NotSupportedException();
            public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
            protected override void Dispose(bool disposing)
            {
                if (disposing)
                    file.Dispose();
                base.Dispose(disposing);
            }
        }
    }
}
