using System;
using System.IO;
using System.Text.RegularExpressions;

namespace ArchiveBrowser
{
    internal static class BrowserPolicy
    {
        public const string Home = "https://rule34.xxx/index.php?page=post&s=list";
        public const string VerificationHost = "challenges.cloudflare.com";
        public const string ChallengePath = "/cdn-cgi/challenge-platform/";
        private static readonly Regex Ads = new Regex(
            @"(?:^|/)(?:ad|ads|adserver|advert|advertising|popunder|popunders|trackers?)(?:/|[._-]|$)",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
        private static readonly Regex AdLabels = new Regex(
            @"(?:^|\.)(?:ad|ads|adserver|advertising|popunder|trackers?)(?:\.|-|$)",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
        private static readonly string[] AdNetworks =
        {
            "exoclick.com", "exosrv.com", "juicyads.com", "popads.net", "doubleclick.net", "googlesyndication.com",
        };
        private static readonly string[] LocalNames = { "localhost", "local", "internal", "lan", "home.arpa" };
        private static readonly Regex Media = new Regex(
            @"^\.(?:jpe?g|png|gif|webp|avif|mp4|webm)$",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        private static bool InDomain(string host, string domain) =>
            host.Equals(domain, StringComparison.OrdinalIgnoreCase) ||
            host.EndsWith("." + domain, StringComparison.OrdinalIgnoreCase);

        private static bool AllowHttps(Uri uri)
        {
            if (uri.Scheme != Uri.UriSchemeHttps || !uri.IsDefaultPort || uri.UserInfo.Length != 0 ||
                uri.HostNameType != UriHostNameType.Dns || uri.IsLoopback)
                return false;
            string host = uri.IdnHost.TrimEnd('.');
            return host.Contains(".") && !Array.Exists(LocalNames, domain => InDomain(host, domain)) &&
                !AdLabels.IsMatch(host) && !Array.Exists(AdNetworks, domain => InDomain(host, domain)) &&
                !Ads.IsMatch(Uri.UnescapeDataString(uri.AbsolutePath));
        }

        private static bool IsVerificationResource(Uri uri) =>
            uri.Scheme == Uri.UriSchemeHttps && uri.IsDefaultPort && uri.UserInfo.Length == 0 &&
            uri.IdnHost.Equals(VerificationHost, StringComparison.OrdinalIgnoreCase) &&
            (uri.AbsolutePath.StartsWith("/turnstile/", StringComparison.Ordinal) ||
             uri.AbsolutePath.StartsWith(ChallengePath, StringComparison.Ordinal));

        public static bool CanNavigate(string address) =>
            Uri.TryCreate(address, UriKind.Absolute, out Uri uri) && AllowHttps(uri) && InDomain(uri.IdnHost, "rule34.xxx");

        public static bool CanRequest(string address)
        {
            if (!Uri.TryCreate(address, UriKind.Absolute, out Uri uri))
                return false;
            if (uri.Scheme == "data")
                return true;
            if (uri.Scheme == "blob")
                return Uri.TryCreate(address.Substring(5), UriKind.Absolute, out Uri origin) && AllowHttps(origin);
            return IsVerificationResource(uri) || AllowHttps(uri);
        }

        public static bool CanOpenFrame(string address, bool userInitiated)
        {
            if (address == "about:blank" || address == "about:srcdoc")
                return true;
            if (Uri.TryCreate(address, UriKind.Absolute, out Uri uri) && IsVerificationResource(uri))
                return true;
            return userInitiated ? CanNavigate(address) : CanRequest(address);
        }

        public static string ParseAddress(string value)
        {
            value = (value ?? "").Trim();
            if (value.StartsWith("/") && !value.StartsWith("//") && !value.StartsWith("/\\"))
                value = new Uri(new Uri(Home), value).AbsoluteUri;
            else if (!value.Contains("://"))
                value = "https://" + value;
            if (!CanNavigate(value))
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
            if (!CanNavigate(address))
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
            if (!CanNavigate(address))
                return 0;
            var uri = new Uri(address);
            return QueryValue(uri, "page") == "post" && QueryValue(uri, "s") == "view" &&
                long.TryParse(QueryValue(uri, "id"), out long id) && id > 0 ? id : 0;
        }

        public static bool IsFeed(string address)
        {
            if (!CanNavigate(address))
                return false;
            var uri = new Uri(address);
            return QueryValue(uri, "page") == "post" && QueryValue(uri, "s") == "list";
        }
    }
}
