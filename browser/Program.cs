using System;
using System.IO;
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
            string directory = smoke
                ? Path.Combine(Path.GetTempPath(), "34archive-browser-" + Guid.NewGuid().ToString("N"))
                : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "34archive", "browser");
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
                if (smoke)
                    Tests.Run(directory).GetAwaiter().GetResult();
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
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
                    File.WriteAllText(Path.Combine(Path.GetTempPath(), "34archive-browser-test.log"), error.ToString());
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
    }

    internal static class Tests
    {
        internal const string Feed = "<html><body><div id='content'>" +
            "<span class='thumb'><a href='/index.php?page=post&amp;s=view&amp;id=987654321'><img src='https://static.rule34.xxx/thumb.jpg'></a></span>" +
            "<span class='thumb'><a href='https://outside.example/index.php?page=post&amp;s=view&amp;id=1'><img src='https://outside.example/ad.jpg'></a></span>" +
            "<div id='paginator'><a href='?page=post&amp;s=list&amp;pid=42'>2</a></div></div></body></html>";

        internal static async Task Run(string directory)
        {
            Assert(BrowserPolicy.CanLoad("https://media.rule34.xxx/files/image.jpg"), "media host");
            Assert(!BrowserPolicy.CanLoad("https://rule34.xxx.outside.example/image.jpg"), "lookalike hostname");
            Assert(!BrowserPolicy.CanLoad("https://rule34.xxx@outside.example/image.jpg"), "userinfo");
            Assert(!BrowserPolicy.CanLoad("https://rule34.xxx:444/image.jpg"), "port");
            Assert(!BrowserPolicy.CanLoad("https://rule34.xxx/ads/popup.js"), "advertising URL");
            Assert(!BrowserPolicy.CanLoad("https://api.telegram.org/bot/request"), "Telegram excluded from browser");
            Assert(Rule34Client.NormalizePage("rule34.xxx") == BrowserPolicy.Home, "bare address");
            Assert(Rule34Client.NormalizePage("https://rule34.xxx/index.php?page=account&s=login") == null, "no site account page");

            SitePage feed = Rule34Client.Parse(BrowserPolicy.Home, Feed);
            Assert(feed.Cards.Count == 1 && feed.Cards[0].Id == 987654321, "feed parse and ad filtering");
            Assert(feed.Next?.Contains("pid=42") == true, "feed pagination");
            var post = Rule34Client.Parse("https://rule34.xxx/index.php?page=post&s=view&id=32",
                "<ul><li class='tag-type-general'><a href='?page=post&s=list&tags=example_tag'>example tag</a></li></ul>" +
                "<img src='https://outside.example/ad.jpg'><video><source src='https://v.rule34.xxx/clip.mp4'></video>" +
                "<p>Posted: 2026-11-23</p>");
            Assert(post.Media.EndsWith("clip.mp4"), "post video");
            Assert(post.Date == "2026-11-23", "post date");
            Assert(post.Tags.Count == 1, "post tags");

            var storage = new BrowserStorage(Path.Combine(directory, "state"));
            var workspace = new WorkspaceData();
            workspace.Groups.Add(new TabGroup { Name = "Посмотреть позже" });
            workspace.Groups[0].Tabs.Add(new TabData { Address = post.Address });
            workspace.Viewed.Add(32);
            storage.SaveWorkspace(workspace);
            var loaded = storage.ReadWorkspace();
            Assert(loaded.Groups[0].Name == "Посмотреть позже" && loaded.Viewed[0] == 32, "persistent workspace");

            string bootstrap = Path.Combine(directory, "personal-api.json");
            var api = new Rule34Settings { ApiKey = "fixture_key_for_api_test", UserId = "123456" };
            File.WriteAllText(bootstrap, BrowserStorage.Json.Serialize(api));
            var parsedSettings = storage.PrepareRule34(bootstrap);
            Assert(parsedSettings.Configured && storage.ReadRule34().ApiKey == api.ApiKey && !File.Exists(bootstrap),
                   "personal API initialization");
            Assert(!Rule34Client.NormalizePage(post.Address + "&api_key=fixture").Contains("api_key"),
                   "query credentials never persisted with tab addresses");
            var apiHandler = new RecordedApi();
            using (var apiSite = new Rule34Client(apiHandler))
            {
                SitePage apiPost = await apiSite.Load(post.Address, CancellationToken.None, api);
                Assert(apiPost.Media.EndsWith("sample.webp") && apiPost.Tags.Count == 2,
                       "official API post parsing");
                Assert(apiHandler.Host == "api.rule34.xxx" && apiHandler.PostId == "32" &&
                       apiHandler.GotSettings, "credentials and post ID sent only to official API");
            }

            string image = Path.Combine(directory, "sample.jpg");
            File.WriteAllBytes(image, new byte[] { 1, 2, 3 });
            var settings = new BotSettings { Token = "100000:synthetic_token_for_unit_test", Chat = "-100123456" };
            var fake = new RecordedBot();
            using (var uploader = new TelegramUploader(fake))
            {
                Assert((await uploader.Send(new BotSettings(), image, null, CancellationToken.None)) != null,
                       "local fallback without token");
                Assert(fake.Requests == 0, "no outbound request without token");
                Assert((await uploader.Send(settings, image, null, CancellationToken.None)) == null, "confirmed upload");
                Assert(fake.Method == "/bot100000:synthetic_token_for_unit_test/sendPhoto", "upload route");
                fake.Fail = true;
                Assert((await uploader.Send(settings, image, null, CancellationToken.None)).Contains("11 с"), "retry interval");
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
            public bool Fail { get; set; }

            protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
            {
                Requests++;
                Method = request.RequestUri.AbsolutePath;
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

        private sealed class RecordedApi : HttpMessageHandler
        {
            public string Host { get; private set; }
            public string PostId { get; private set; }
            public bool GotSettings { get; private set; }
            protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
            {
                Host = request.RequestUri.Host;
                PostId = BrowserPolicy.QueryValue(request.RequestUri, "id");
                GotSettings = BrowserPolicy.QueryValue(request.RequestUri, "user_id") == "123456" &&
                    BrowserPolicy.QueryValue(request.RequestUri, "api_key") == "fixture_key_for_api_test";
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
                {
                    Content = new StringContent("[{\"id\":32,\"file_url\":\"https://static.rule34.xxx/sample.webp\"," +
                                                "\"tags\":\"example second_tag\",\"created_at\":\"2026-11-23T10:00:00Z\"}]")
                });
            }
        }
    }
}
