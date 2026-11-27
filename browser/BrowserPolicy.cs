using System;
using System.IO;
using System.Text.RegularExpressions;

namespace ArchiveBrowser
{
    internal static class BrowserPolicy
    {
        public const string Home = "https://rule34.xxx/index.php?page=post&s=list";
        private static readonly Regex Ads = new Regex(
            @"(?:^|/)(?:ad|ads|adserver|advert|advertising|popunder|popunders|trackers?)(?:/|[._-]|$)",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
        private static readonly Regex Media = new Regex(
            @"^\.(?:jpe?g|png|gif|webp|avif|mp4|webm)$",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        public static bool IsSite(Uri uri)
        {
            if (uri == null || !uri.IsAbsoluteUri || uri.Scheme != Uri.UriSchemeHttps ||
                !uri.IsDefaultPort || uri.UserInfo.Length != 0)
                return false;
            string host = uri.IdnHost;
            return host.Equals("rule34.xxx", StringComparison.OrdinalIgnoreCase) ||
                host.EndsWith(".rule34.xxx", StringComparison.OrdinalIgnoreCase);
        }

        public static bool CanLoad(string address, bool inline = false)
        {
            if (!Uri.TryCreate(address, UriKind.Absolute, out Uri uri))
                return false;
            if (inline && uri.Scheme == "data")
                return true;
            if (inline && uri.Scheme == "blob")
                return Uri.TryCreate(address.Substring(5), UriKind.Absolute, out Uri origin) && IsSite(origin);
            return IsSite(uri) && !Ads.IsMatch(Uri.UnescapeDataString(uri.AbsolutePath));
        }

        public static string ParseAddress(string value)
        {
            value = (value ?? "").Trim();
            if (value.StartsWith("/") && !value.StartsWith("//") && !value.StartsWith("/\\"))
                value = new Uri(new Uri(Home), value).AbsoluteUri;
            else if (!value.Contains("://"))
                value = "https://" + value;
            if (!CanLoad(value))
                return null;
            var url = new UriBuilder(value);
            var fields = Array.FindAll(url.Query.TrimStart('?').Split('&'), field =>
            {
                string name = Uri.UnescapeDataString(field.Split('=')[0]);
                return !name.Equals("api_key", StringComparison.OrdinalIgnoreCase);
            });
            url.Query = string.Join("&", fields);
            return url.Uri.AbsoluteUri;
        }

        public static string MediaExtension(string address)
        {
            if (!CanLoad(address))
                return null;
            string extension = Path.GetExtension(new Uri(address).AbsolutePath).ToLowerInvariant();
            return Media.IsMatch(extension) ? extension : null;
        }

        public static string QueryValue(Uri uri, string key)
        {
            foreach (string segment in uri.Query.TrimStart('?').Split('&'))
            {
                string[] pair = segment.Split(new[] { '=' }, 2);
                if (pair.Length == 2 && pair[0] == key)
                    return Uri.UnescapeDataString(pair[1]);
            }
            return null;
        }

        public static long PostId(string address)
        {
            if (!CanLoad(address))
                return 0;
            var uri = new Uri(address);
            return QueryValue(uri, "page") == "post" && QueryValue(uri, "s") == "view" &&
                long.TryParse(QueryValue(uri, "id"), out long id) && id > 0 ? id : 0;
        }

        public static bool IsFeed(string address)
        {
            if (!CanLoad(address))
                return false;
            var uri = new Uri(address);
            return QueryValue(uri, "page") == "post" && QueryValue(uri, "s") == "list";
        }
    }
}
