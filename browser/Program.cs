using System;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace ArchiveBrowser
{
    internal static class Program
    {
        [STAThread]
        private static int Main(string[] arguments)
        {
            bool smoke = Array.IndexOf(arguments, "--self-test") >= 0;
            string playerFile = ValueAfter(arguments, "--player");
            bool player = playerFile != null;
            string errorLog = Path.Combine(Path.GetTempPath(), player ? "34archive-player-test.log" :
                                           "34archive-browser-test.log");
            string directory = smoke
                ? Path.Combine(Path.GetTempPath(), "34archive-browser-" + Guid.NewGuid().ToString("N"))
                : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "34archive",
                               player ? "player" : "browser");
            int flag = Array.IndexOf(arguments, "--archive");
            int parentFlag = Array.IndexOf(arguments, "--parent");
            IntPtr parent = parentFlag >= 0 && parentFlag + 1 < arguments.Length &&
                long.TryParse(arguments[parentFlag + 1], out long handle) ? new IntPtr(handle) : IntPtr.Zero;
            string archive = flag >= 0 && flag + 1 < arguments.Length ? arguments[flag + 1] :
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Telegram Archive");
            Directory.CreateDirectory(directory);
            try
            {
                System.Net.ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
                if (smoke && !player)
                    Tests.Run(directory).GetAwaiter().GetResult();
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                if (player)
                {
                    using (var window = new PlayerWindow(playerFile, ValueAfter(arguments, "--ffmpeg"), directory,
                                                         Array.IndexOf(arguments, "--loop") >= 0, smoke, parent))
                    using (var timer = new System.Windows.Forms.Timer { Interval = 29000 })
                    {
                        if (smoke)
                        {
                            timer.Tick += (_, __) =>
                            {
                                File.AppendAllText(errorLog, "The player did not report playback.");
                                window.Close();
                            };
                            timer.Start();
                        }
                        Application.Run(window);
                        return window.ExitStatus;
                    }
                }
                using (var window = new BrowserWindow(directory, archive, smoke, parent))
                {
                    using (var timer = new System.Windows.Forms.Timer { Interval = 29000 })
                    {
                        if (smoke)
                        {
                            timer.Tick += (_, __) =>
                            {
                                File.WriteAllText(Path.Combine(Path.GetTempPath(), "34archive-browser-test.log"),
                                                  "The browser did not report a successful render.");
                                window.Close();
                            };
                            timer.Start();
                        }
                        Application.Run(window);
                    }
                    return smoke ? window.TestStatus : 0;
                }
            }
            catch (Exception error)
            {
                if (!smoke)
                    MessageBox.Show(error.Message, "34archive", MessageBoxButtons.OK, MessageBoxIcon.Error);
                else
                    File.WriteAllText(errorLog, error.ToString());
                return 1;
            }
            finally
            {
                if (smoke)
                {
                    try { Directory.Delete(directory, true); }
                    catch (IOException) { }
                    catch (UnauthorizedAccessException) { }
                }
            }
        }

        private static string ValueAfter(string[] arguments, string key)
        {
            int index = Array.IndexOf(arguments, key);
            return index >= 0 && index + 1 < arguments.Length ? arguments[index + 1] : null;
        }
    }

    internal static class Tests
    {
        private const string ExternalScript = "https://cdn.example/dependency.js";
        private const string ExternalApi = "https://cdn.example/api/data";
        private const string ExternalFrame = "https://widget.example/embed";
        private const string AdScript = "https://ads.example/creative.js";
        private const string Feed = "<!doctype html><html><head><title>Rule34 fixture</title></head>" +
            "<body><main id='embedded-source'>Rule34 fixture</main>" +
            "<script>addEventListener('message',e=>{if(e.origin==='https://widget.example')window.fixtureFrame=e.data;});" +
            "fetch('" + ExternalApi + "').then(r=>r.json()).then(r=>window.fixtureApi=r.result).catch(()=>{});</script>" +
            "<script src='" + ExternalScript + "'></script><script src='" + AdScript + "'></script>" +
            "<iframe src='" + ExternalFrame + "'></iframe></body></html>";
        internal const string ReadResult = "[document.getElementById('embedded-source')?.textContent," +
            "window.fixtureExternal,window.fixtureApi,window.fixtureFrame,window.fixtureAd?'ad':'blocked'].join('|')";
        internal const string ExpectedResult = "\"Rule34 fixture|script|api|frame|blocked\"";

        internal static string Resource(string address, out string mime)
        {
            switch (address)
            {
                case BrowserPolicy.Home:
                    mime = "text/html";
                    return Feed;
                case ExternalScript:
                    mime = "text/javascript";
                    return "window.fixtureExternal='script';";
                case ExternalApi:
                    mime = "application/json";
                    return "{\"result\":\"api\"}";
                case ExternalFrame:
                    mime = "text/html";
                    return "<!doctype html><script>parent.postMessage('frame','https://rule34.xxx');</script>";
                case AdScript:
                    mime = "text/javascript";
                    return "window.fixtureAd=true;";
                default:
                    mime = null;
                    return null;
            }
        }

        internal static async Task Run(string directory)
        {
            Assert(BrowserPolicy.CanNavigate("https://media.rule34.xxx/files/image.jpg"), "media host");
            Assert(!BrowserPolicy.CanNavigate("https://rule34.xxx.outside.example/image.jpg"), "lookalike hostname");
            Assert(!BrowserPolicy.CanNavigate("https://rule34.xxx@outside.example/image.jpg"), "userinfo");
            Assert(!BrowserPolicy.CanNavigate("https://rule34.xxx:444/image.jpg"), "port");
            Assert(!BrowserPolicy.CanNavigate("https://rule34.xxx/ads/popup.js"), "advertising URL");
            Assert(!BrowserPolicy.CanNavigate("https://api.telegram.org/bot/request"), "Telegram excluded from navigation");
            Assert(BrowserPolicy.ParseAddress("rule34.xxx") == "https://rule34.xxx/", "bare address");
            Assert(BrowserPolicy.ParseAddress("https://rule34.xxx/index.php?page=account&s=login") != null,
                   "the website's own login page");
            Assert(BrowserPolicy.CanRequest(ExternalScript), "third-party script allowed as a resource");
            Assert(BrowserPolicy.CanRequest(ExternalApi), "third-party HTTPS API allowed as a resource");
            Assert(BrowserPolicy.ParseAddress(ExternalScript) == null, "third-party URL excluded from address bar");
            Assert(!BrowserPolicy.CanNavigate(ExternalFrame), "third-party URL excluded from top-level navigation");
            Assert(BrowserPolicy.CanOpenFrame(ExternalFrame, false), "automatic third-party embed");
            Assert(!BrowserPolicy.CanOpenFrame(ExternalFrame, true), "user navigation outside Rule34 in an embed");
            Assert(!BrowserPolicy.CanRequest(AdScript), "advertising hostname denied");
            Assert(!BrowserPolicy.CanRequest("https://cdn.example/ads/popup.js"), "advertising resource path denied");
            Assert(!BrowserPolicy.CanRequest("https://cdn.exosrv.com/resource.js"), "ad network host denied");
            Assert(!BrowserPolicy.CanRequest("http://cdn.example/dependency.js"), "insecure resource denied");
            Assert(!BrowserPolicy.CanRequest("https://127.0.0.1/resource.js"), "IP literal denied");
            Assert(!BrowserPolicy.CanRequest("https://dev.local/resource.js"), "local hostname denied");
            Assert(!BrowserPolicy.CanRequest("file:///C:/secret.txt"), "local file scheme denied");
            Assert(BrowserPolicy.CanRequest("blob:https://cdn.example/123"), "blob media on an HTTPS dependency");
            Assert(!BrowserPolicy.CanNavigate("data:text/html,test"), "inline resource excluded from navigation");
            Assert(BrowserPolicy.MediaExtension("https://cdn.example/image.jpg") == null,
                   "native collection download retains its site restriction");
            var post = new SitePage
            {
                Address = "https://rule34.xxx/index.php?page=post&s=view&id=32",
                Id = 32, Media = "https://v.rule34.xxx/clip.mp4", Date = "2026-11-23"
            };
            Assert(!BrowserPolicy.ParseAddress(post.Address + "&api_key=fixture").Contains("api_key"),
                   "legacy credentials removed from tab URLs");

            var storage = new BrowserStorage(Path.Combine(directory, "state"));
            var workspace = new WorkspaceData();
            workspace.Groups.Add(new TabGroup { Name = "Посмотреть позже" });
            workspace.Groups[0].Tabs.Add(new TabData { Address = post.Address });
            workspace.Viewed.Add(32);
            storage.SaveWorkspace(workspace);
            var loaded = storage.ReadWorkspace();
            Assert(loaded.Groups[0].Name == "Посмотреть позже" && loaded.Viewed[0] == 32, "persistent workspace");

            string image = Path.Combine(directory, "sample.jpg");
            File.WriteAllBytes(image, new byte[] { 1, 2, 3 });
            var settings = new BotSettings { Token = "100000:synthetic_token_for_unit_test", Chat = "-100123456" };
            var fake = new RecordedBot();
            using (var uploader = new TelegramUploader(fake))
            {
                Assert((await uploader.Send(new BotSettings(), image, CancellationToken.None)) != null,
                       "local fallback without token");
                Assert(fake.Requests == 0, "no outbound request without token");
                Assert((await uploader.Send(settings, image, CancellationToken.None)) == null, "confirmed upload");
                Assert(fake.Method == "/bot100000:synthetic_token_for_unit_test/sendPhoto", "upload route");
                Assert(fake.Fields.SequenceEqual(new[] { "chat_id", "photo" }), "photo upload has no caption");
                fake.Fail = true;
                Assert((await uploader.Send(settings, image, CancellationToken.None)).Contains("11 с"), "retry interval");
                string archive = Path.Combine(directory, "archive");
                var media = new RecordedMedia();
                using (var client = new Rule34Client(media))
                {
                    var collection = new Collection(archive, client, uploader);
                    string fallback = await collection.Add(post, settings, _ => { }, CancellationToken.None);
                    Assert(fallback.Contains("Нету в ТГК") &&
                           Directory.GetFiles(collection.PendingPath, "*.mp4", SearchOption.AllDirectories).Length == 1,
                           "failed upload retains the file in the local album");
                    fake.Fail = false;
                    string success = await collection.Add(post, settings, _ => { }, CancellationToken.None);
                    Assert(success.Contains("отправлено") && media.Requests == 1 &&
                           Directory.GetFiles(collection.PendingPath, "*.mp4", SearchOption.AllDirectories).Length == 0,
                           "confirmed upload moves the file without re-downloading");
                    Assert(fake.Fields.SequenceEqual(new[] { "chat_id", "video" }),
                           "collection sends the video without including the post URL");
                    int before = fake.Requests;
                    await collection.Add(post, settings, _ => { }, CancellationToken.None);
                    Assert(fake.Requests == before, "re-adding a confirmed file does not re-upload");
                }
            }
        }

        private static void Assert(bool value, string description)
        {
            if (!value)
                throw new InvalidOperationException("Test failed: " + description);
        }

        private sealed class RecordedBot : HttpMessageHandler
        {
            public int Requests { get; private set; }
            public string Method { get; private set; }
            public string[] Fields { get; private set; }
            public bool Fail { get; set; }

            protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
            {
                Requests++;
                Method = request.RequestUri.AbsolutePath;
                Fields = ((MultipartFormDataContent)request.Content)
                    .Select(part => part.Headers.ContentDisposition.Name.Trim('"')).ToArray();
                return Task.FromResult(new HttpResponseMessage(Fail ? (HttpStatusCode)429 : HttpStatusCode.OK)
                {
                    Content = new StringContent(Fail
                        ? "{\"ok\":false,\"error_code\":429,\"parameters\":{\"retry_after\":11}}"
                        : "{\"ok\":true,\"result\":{\"message_id\":1}}")
                });
            }
        }

        private sealed class RecordedMedia : HttpMessageHandler
        {
            public int Requests { get; private set; }

            protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
            {
                Requests++;
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
                {
                    Content = new ByteArrayContent(new byte[] { 1, 2, 3 })
                });
            }
        }

    }
}
