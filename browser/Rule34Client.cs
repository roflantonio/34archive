using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using HtmlAgilityPack;

namespace ArchiveBrowser
{
    public sealed class PageCard
    {
        public long Id { get; set; }
        public string Address { get; set; }
        public string Thumbnail { get; set; }
        public bool Viewed { get; set; }
        public bool Saved { get; set; }
    }

    public sealed class SitePage
    {
        public string Kind { get; set; }
        public long Id { get; set; }
        public string Address { get; set; }
        public string Media { get; set; }
        public string Date { get; set; }
        public string Previous { get; set; }
        public string Next { get; set; }
        public string Search { get; set; }
        public List<string> Tags { get; set; } = new List<string>();
        public List<PageCard> Cards { get; set; } = new List<PageCard>();
    }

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
            http.DefaultRequestHeaders.UserAgent.ParseAdd("34archive/1.3");
        }

        public static string SearchUrl(string tags, int offset = 0)
        {
            return BrowserPolicy.Home + "&tags=" + Uri.EscapeDataString(tags ?? "") + "&pid=" + offset;
        }

        public static string NormalizePage(string address)
        {
            string parsed = BrowserPolicy.ParseAddress(address);
            if (parsed == null)
                return null;
            Uri url = new Uri(parsed);
            if (url.AbsolutePath == "/" && url.Query.Length == 0)
                return BrowserPolicy.Home;
            if (BrowserPolicy.MediaExtension(parsed) != null)
                return parsed;
            if (url.AbsolutePath == "/index.php" &&
                (BrowserPolicy.PostId(parsed) > 0 || BrowserPolicy.IsFeed(parsed)))
                return parsed;
            return null;
        }

        public async Task<SitePage> Load(string address, CancellationToken stop)
        {
            if (BrowserPolicy.MediaExtension(address) != null)
                return new SitePage { Kind = "post", Address = address, Media = address };
            string content;
            using (HttpResponseMessage response = await Open(address, null, false, stop))
            {
                if (response.StatusCode == (HttpStatusCode)429)
                    throw new InvalidDataException("Источник ограничил частоту запросов. Подождите перед повторной попыткой.");
                if (!response.IsSuccessStatusCode)
                    throw new InvalidDataException($"Источник вернул HTTP {(int)response.StatusCode}.");
                content = await response.Content.ReadAsStringAsync();
            }
            stop.ThrowIfCancellationRequested();
            return Parse(address, content);
        }

        public async Task Download(string address, string referer, string target, CancellationToken stop)
        {
            using (HttpResponseMessage response = await Open(address, referer, true, stop))
            {
                if (!response.IsSuccessStatusCode)
                    throw new InvalidDataException($"Файл недоступен. HTTP {(int)response.StatusCode}.");
                string mime = response.Content.Headers.ContentType?.MediaType ?? "";
                if (mime.StartsWith("text/", StringComparison.OrdinalIgnoreCase) || mime == "application/json")
                    throw new InvalidDataException("Источник вернул страницу вместо медиафайла.");
                using (Stream incoming = await response.Content.ReadAsStreamAsync())
                using (FileStream file = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                                                       128 * 1024, useAsync: true))
                    await incoming.CopyToAsync(file, 128 * 1024, stop);
                if (new FileInfo(target).Length == 0)
                    throw new InvalidDataException("Источник вернул пустой файл.");
            }
        }

        private async Task<HttpResponseMessage> Open(string address, string referer, bool media, CancellationToken stop)
        {
            Uri current = new Uri(address);
            for (int i = 0; i <= 4; i++)
            {
                if (!BrowserPolicy.CanLoad(current.AbsoluteUri) ||
                    (media && BrowserPolicy.MediaExtension(current.AbsoluteUri) == null) ||
                    (!media && NormalizePage(current.AbsoluteUri) == null))
                    throw new InvalidDataException("Переход за пределы разрешённого источника заблокирован.");
                using (var request = new HttpRequestMessage(HttpMethod.Get, current))
                {
                    if (BrowserPolicy.CanLoad(referer))
                        request.Headers.Referrer = new Uri(referer);
                    request.Headers.Accept.ParseAdd(media ? "image/*,video/*,application/octet-stream" : "text/html");
                    HttpResponseMessage response = await http.SendAsync(
                        request, media ? HttpCompletionOption.ResponseHeadersRead : HttpCompletionOption.ResponseContentRead, stop);
                    if ((int)response.StatusCode >= 300 && (int)response.StatusCode < 400 && response.Headers.Location != null)
                    {
                        Uri next = response.Headers.Location;
                        current = next.IsAbsoluteUri ? next : new Uri(current, next);
                        response.Dispose();
                        continue;
                    }
                    return response;
                }
            }
            throw new InvalidDataException("Слишком много перенаправлений источника.");
        }

        private static string Resolved(Uri page, string reference)
        {
            if (string.IsNullOrWhiteSpace(reference) || !Uri.TryCreate(page, HtmlEntity.DeEntitize(reference.Trim()), out Uri uri))
                return null;
            return BrowserPolicy.CanLoad(uri.AbsoluteUri) ? uri.AbsoluteUri : null;
        }

        private static IEnumerable<HtmlNode> Nodes(HtmlNode node, string query)
        {
            return (IEnumerable<HtmlNode>)node.SelectNodes(query) ?? Enumerable.Empty<HtmlNode>();
        }

        public static SitePage Parse(string address, string html)
        {
            var source = new HtmlDocument();
            source.LoadHtml(html);
            var root = source.DocumentNode;
            Uri uri = new Uri(address);
            var output = new SitePage
            {
                Id = BrowserPolicy.PostId(address),
                Address = address,
                Search = (BrowserPolicy.QueryValue(uri, "tags") ?? "").Replace("+", " "),
            };
            output.Kind = output.Id > 0 ? "post" : "feed";
            output.Tags = Nodes(root, "//li[contains(@class,'tag-type-')]//a[contains(@href,'s=list')]")
                .Select(node => HtmlEntity.DeEntitize(node.InnerText).Trim())
                .Where(value => value.Length > 0 && value.Length <= 140 && value != "?")
                .Distinct(StringComparer.OrdinalIgnoreCase).Take(120).ToList();

            if (output.Id > 0)
            {
                var candidates = new List<string>();
                foreach (HtmlNode video in Nodes(root, "//video/source|//video[@src]"))
                    candidates.Add(Resolved(uri, video.GetAttributeValue("src", "")));
                foreach (HtmlNode node in Nodes(root, "//*[@id='stats']//a|//*[@id='tag-sidebar']//a|//a"))
                {
                    if (node.InnerText.IndexOf("Original image", StringComparison.OrdinalIgnoreCase) >= 0)
                        candidates.Add(Resolved(uri, node.GetAttributeValue("href", "")));
                }
                HtmlNode image = root.SelectSingleNode("//img[@id='image' or contains(@class,'main-image')]");
                if (image != null)
                    candidates.Add(Resolved(uri, image.GetAttributeValue("src", "")));
                output.Media = candidates.FirstOrDefault(candidate => BrowserPolicy.MediaExtension(candidate) != null);
                if (output.Media == null)
                    throw new InvalidDataException("В публикации не найден доступный медиафайл.");
                string text = string.Join(" ", Nodes(root, "//text()[not(ancestor::script) and not(ancestor::style)]")
                    .Select(node => node.InnerText));
                Match date = Regex.Match(HtmlEntity.DeEntitize(text), @"\b(?:Posted|Date)\s*:\s*(\d{4}-\d{2}-\d{2})");
                if (date.Success && DateTime.TryParseExact(date.Groups[1].Value, "yyyy-MM-dd",
                        CultureInfo.InvariantCulture, DateTimeStyles.None, out DateTime parsed))
                    output.Date = parsed.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
                return output;
            }

            var ids = new HashSet<long>();
            foreach (HtmlNode link in Nodes(root, "//*[contains(concat(' ',normalize-space(@class),' '),' thumb ')]//a[.//img]"))
            {
                string post = Resolved(uri, link.GetAttributeValue("href", ""));
                long id = BrowserPolicy.PostId(post);
                HtmlNode image = link.SelectSingleNode(".//img");
                string thumb = Resolved(uri, image.GetAttributeValue("data-src", image.GetAttributeValue("src", "")));
                if (id > 0 && BrowserPolicy.MediaExtension(thumb) != null && ids.Add(id))
                    output.Cards.Add(new PageCard { Id = id, Address = post, Thumbnail = thumb });
            }

            int.TryParse(BrowserPolicy.QueryValue(uri, "pid"), out int current);
            var pageLinks = new SortedDictionary<int, string>();
            foreach (HtmlNode link in Nodes(root, "//*[@id='paginator']//a[@href]"))
            {
                string linkUrl = Resolved(uri, link.GetAttributeValue("href", ""));
                if (BrowserPolicy.IsFeed(linkUrl))
                {
                    var target = new Uri(linkUrl);
                    int.TryParse(BrowserPolicy.QueryValue(target, "pid"), out int offset);
                    pageLinks[offset] = linkUrl;
                }
            }
            output.Previous = pageLinks.Where(item => item.Key < current).LastOrDefault().Value;
            output.Next = pageLinks.Where(item => item.Key > current).FirstOrDefault().Value;
            if (output.Cards.Count == 0 && root.SelectSingleNode("//*[@id='content']") == null)
                throw new InvalidDataException("Источник не вернул ленту. Попробуйте обновить страницу позже.");
            return output;
        }

        public void Dispose() => http.Dispose();
    }
}
