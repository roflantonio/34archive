using System;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;

namespace ArchiveBrowser
{
    public sealed class SitePage
    {
        public long Id { get; set; }
        public string Address { get; set; }
        public string Media { get; set; }
        public string Date { get; set; }
    }

    // The web view opens the site itself. This client only saves the selected file.
    internal sealed class Rule34Client : IDisposable
    {
        private readonly HttpClient http;

        public Rule34Client(HttpMessageHandler handler = null)
        {
            http = new HttpClient(handler ?? new HttpClientHandler
            {
                AllowAutoRedirect = false,
                AutomaticDecompression = DecompressionMethods.GZip | DecompressionMethods.Deflate,
                UseCookies = false,
            }) { Timeout = TimeSpan.FromSeconds(38) };
            http.DefaultRequestHeaders.UserAgent.ParseAdd("34archive/1.5");
        }

        public static string SearchUrl(string tags) =>
            BrowserPolicy.Home + "&tags=" + Uri.EscapeDataString(tags ?? "");

        public async Task Download(string address, string referer, string target, CancellationToken stop)
        {
            Uri current = new Uri(address);
            for (int i = 0; i <= 4; i++)
            {
                if (BrowserPolicy.MediaExtension(current.AbsoluteUri) == null)
                    throw new InvalidDataException("Переход за пределы источника заблокирован.");
                using (var request = new HttpRequestMessage(HttpMethod.Get, current))
                {
                    if (BrowserPolicy.CanNavigate(referer))
                        request.Headers.Referrer = new Uri(referer);
                    using (HttpResponseMessage response = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, stop))
                    {
                        if ((int)response.StatusCode >= 300 && (int)response.StatusCode < 400 && response.Headers.Location != null)
                        {
                            Uri next = response.Headers.Location;
                            current = next.IsAbsoluteUri ? next : new Uri(current, next);
                            continue;
                        }
                        if (!response.IsSuccessStatusCode)
                            throw new InvalidDataException($"Файл недоступен. HTTP {(int)response.StatusCode}.");
                        string mime = response.Content.Headers.ContentType?.MediaType ?? "";
                        if (mime.StartsWith("text/", StringComparison.OrdinalIgnoreCase) || mime == "application/json")
                            throw new InvalidDataException("Источник вернул страницу вместо медиафайла.");
                        using (Stream incoming = await response.Content.ReadAsStreamAsync())
                        using (var file = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                                                        128 * 1024, useAsync: true))
                            await incoming.CopyToAsync(file, 128 * 1024, stop);
                        if (new FileInfo(target).Length == 0)
                            throw new InvalidDataException("Источник вернул пустой файл.");
                        return;
                    }
                }
            }
            throw new InvalidDataException("Слишком много перенаправлений источника.");
        }

        public void Dispose() => http.Dispose();
    }
}
