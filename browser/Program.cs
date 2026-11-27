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
            if (arguments.Length == 3 && arguments[0] == "--desktop-shortcut")
            {
                try
                {
                    return DesktopShortcut.Create(arguments[1], arguments[2],
                        Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory));
                }
                catch (Exception error) when (error is IOException || error is UnauthorizedAccessException ||
                                              error is ArgumentException || error is System.Runtime.InteropServices.COMException)
                {
                    return 1;
                }
            }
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
                    using (var window = new PlayerWindow(playerFile, ValueAfter(arguments, "--ffmpeg"), directory, smoke, parent))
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
        private const string VerificationOrigin = "https://challenges.cloudflare.com";
        private const string VerificationScript = VerificationOrigin + "/turnstile/v0/api.js";
        private const string VerificationFrame = VerificationOrigin +
            "/cdn-cgi/challenge-platform/h/b/turnstile/if/fixture?context=ads.example";
        internal const string FixtureVerificationPage = "https://rule34.xxx/verification-fixture";
        internal const string FixturePost = "https://rule34.xxx/index.php?page=post&s=view&id=54";
        private const string FixtureImage = "https://rule34.xxx/test-image.jpg";
        internal const int FixtureScroll = 1077;
        private static readonly string Feed = "<!doctype html><html><head><title>Rule34 fixture</title>" +
            "<style>#post-list{display:flex}.sidebar{width:180px}" +
            ".postListSidebarRight{width:170px}.thumb{display:block;width:200px;height:200px}</style></head>" +
            "<body><main id='embedded-source'>Rule34 fixture</main>" +
            "<div id='post-list'><div class='sidebar'>Tags</div><div class='content'><div class='image-list'>" +
            "<span class='thumb'><a id='fixture-post' href='" + FixturePost + "'>Post</a></span>" +
            string.Concat(Enumerable.Repeat("<span class='thumb'>Preview</span>", 11)) +
            "</div></div><span><div class='postListSidebarRight'></div></span></div>" +
            "<video id='fixture-video'></video>" +
            "<div class='ad'><div class='cf-turnstile'></div></div><div class='ad' id='fixture-ad'>Ad</div>" +
            "<script>Object.defineProperty(window,'sessionStorage',{get(){throw new Error('Storage disabled');}});" +
            "addEventListener('load',()=>{setTimeout(()=>document.body.style.minHeight='3200px',350);});" +
            "addEventListener('message',e=>{" +
                "if(e.origin==='https://widget.example')window.fixtureFrame=e.data;" +
                "if(e.origin==='" + VerificationOrigin + "')window.fixtureVerification=e.data;" +
            "});" +
            "fetch('" + ExternalApi + "').then(r=>r.json()).then(r=>window.fixtureApi=r.result).catch(()=>{});</script>" +
            "<script src='" + ExternalScript + "'></script><script src='" + AdScript + "'></script>" +
            "<script src='" + VerificationScript + "'></script>" +
            "<iframe src='" + ExternalFrame + "'></iframe></body></html>";
        internal const string ReadResult = "[document.getElementById('embedded-source')?.textContent," +
            "window.fixtureExternal,window.fixtureApi,window.fixtureFrame,window.fixtureAd?'ad':'blocked'," +
            "window.fixtureVerification].join('|')";
        internal const string ExpectedResult = "\"Rule34 fixture|script|api|frame|blocked|visible\"";
        internal const string CheckFeed = @"(() => {
            const grid = document.querySelector('.image-list');
            const styles = getComputedStyle(grid);
            const sidebar = document.querySelector('.postListSidebarRight').parentElement;
            const expected = Math.floor((grid.clientWidth + 10) / 172);
            const verification = document.querySelector('.cf-turnstile iframe');
            return getComputedStyle(sidebar).display === 'none' && styles.display === 'grid' &&
                expected > 1 && styles.gridTemplateColumns.split(' ').length === expected &&
                verification?.getBoundingClientRect().height > 0 &&
                getComputedStyle(document.getElementById('fixture-ad')).display === 'none' &&
                document.getElementById('fixture-video').loop;
        })()";
        internal const string CheckFit = @"(() => {
            const image = document.getElementById('image');
            const box = image.getBoundingClientRect();
            return image.naturalHeight > innerHeight && box.height > 0 &&
                box.top >= 0 && box.bottom <= innerHeight && box.width <= innerWidth &&
                Math.abs(box.width / box.height - image.naturalWidth / image.naturalHeight) < 0.01 &&
                !document.getElementById('archive-frame');
        })()";

        internal static Rule34Client FixtureMedia() => new Rule34Client(new RecordedMedia());

        internal static string Resource(string address, out string mime)
        {
            switch (address)
            {
                case BrowserPolicy.Home:
                    mime = "text/html";
                    return Feed;
                case FixturePost:
                    mime = "text/html";
                    return "<!doctype html><img id='image' src='" + FixtureImage + "' style='display:inline'>";
                case FixtureImage:
                    mime = "image/svg+xml";
                    return "<svg xmlns='http://www.w3.org/2000/svg' width='800' height='2400'>" +
                        "<rect width='800' height='2400' fill='green'/></svg>";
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
                case VerificationScript:
                    mime = "text/javascript";
                    return "const widget=document.createElement('iframe');widget.src='" + VerificationFrame + "';" +
                        "document.querySelector('.cf-turnstile').append(widget);";
                case VerificationFrame:
                    mime = "text/html";
                    return "<!doctype html><button id='ad_control'>Verification fixture</button><script>" +
                        "addEventListener('load',()=>{const control=document.getElementById('ad_control');" +
                        "parent.postMessage(getComputedStyle(control).display==='none'?'hidden':'visible','https://rule34.xxx');});" +
                        "</script>";
                case FixtureVerificationPage:
                    mime = "text/html";
                    return "<!doctype html><p>Please enter the CAPTCHA to continue to rule34.xxx.</p>" +
                        "<div class='cf-turnstile'></div><script src='" + VerificationScript + "'></script>";
                default:
                    mime = null;
                    return null;
            }
        }

        internal static async Task Run(string directory)
        {
            DesktopShortcut.Verify(directory, Application.ExecutablePath);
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
            Assert(BrowserPolicy.CanRequest(VerificationScript), "Cloudflare verification script allowed");
            Assert(BrowserPolicy.CanOpenFrame(VerificationFrame, false) && BrowserPolicy.CanOpenFrame(VerificationFrame, true),
                   "Cloudflare verification frame and its user navigation allowed");
            Assert(!BrowserPolicy.CanNavigate(VerificationFrame), "verification remains inside the site frame");
            Assert(!BrowserPolicy.CanOpenFrame(VerificationOrigin + "/unrelated", true),
                   "verification rule does not allow other Cloudflare paths");
            Assert(!BrowserPolicy.CanOpenFrame(VerificationFrame.Replace(".com/", ".com.example/"), true),
                   "verification origin lookalike denied");
            Assert(!BrowserPolicy.CanOpenFrame(VerificationFrame.Replace("https:", "http:"), true),
                   "insecure verification origin denied");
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
                Id = 32, Media = "https://v.rule34.xxx/clip.mp4"
            };
            Assert(!BrowserPolicy.ParseAddress(post.Address + "&api_key=fixture").Contains("api_key"),
                   "legacy credentials removed from tab URLs");

            var storage = new BrowserStorage(Path.Combine(directory, "state"));
            var workspace = new WorkspaceData { FitImages = true };
            workspace.Groups.Add(new TabGroup { Name = "Посмотреть позже" });
            workspace.Groups[0].Tabs.Add(new TabData { Address = post.Address });
            workspace.Viewed.Add(32);
            storage.SaveWorkspace(workspace);
            var loaded = storage.ReadWorkspace();
            Assert(loaded.Groups[0].Name == "Посмотреть позже" && loaded.Viewed[0] == 32 && loaded.FitImages,
                   "persistent workspace and fit mode");

            string image = Path.Combine(directory, "sample.jpg");
            File.WriteAllBytes(image, new byte[] { 1, 2, 3 });
            var settings = new BotSettings { Token = "100000:synthetic_token_for_unit_test", Chat = "-100123456" };
            var fake = new RecordedBot();
            using (var uploader = new TelegramUploader(fake))
            {
                Assert((await uploader.Send(new BotSettings(), image, new TransferProgress(), CancellationToken.None)) != null,
                       "local fallback without token");
                Assert(fake.Requests == 0, "no outbound request without token");
                Assert((await uploader.Send(settings, image, new TransferProgress(), CancellationToken.None)) == null,
                       "confirmed upload");
                Assert(fake.Method == "/bot100000:synthetic_token_for_unit_test/sendPhoto", "upload route");
                Assert(fake.Fields.SequenceEqual(new[] { "chat_id", "photo" }), "photo upload has no caption");
                fake.Fail = true;
                Assert((await uploader.Send(settings, image, new TransferProgress(), CancellationToken.None)).Contains("11 с"),
                       "retry interval");
                string archive = Path.Combine(directory, "archive");
                var media = new RecordedMedia();
                using (var client = new Rule34Client(media))
                {
                    var collection = new Collection(archive, client, uploader);
                    var clickedAt = new DateTimeOffset(2026, 11, 27, 23, 14, 8, TimeSpan.FromHours(3));
                    var disk = new TransferProgress();
                    var telegram = new TransferProgress();
                    string fallback = await collection.Add(post, settings, clickedAt, disk, telegram, CancellationToken.None);
                    Assert(fallback.Contains("Нету в ТГК") && disk.State == TransferState.Complete &&
                           telegram.State == TransferState.Failed,
                           "failed upload retains the file in the local album");
                    string pending = Directory.GetFiles(collection.PendingPath, "*.mp4", SearchOption.AllDirectories).Single();
                    Assert(Path.GetFileName(pending) == "post_32@27-11-2026_23-14-08.mp4",
                           "download date and time appear in the filename");
                    Assert(Math.Abs((File.GetCreationTimeUtc(pending) - clickedAt.UtcDateTime).TotalSeconds) < 1,
                           "Windows file creation time matches the click");
                    fake.Fail = false;
                    string success = await collection.Add(post, settings, clickedAt.AddDays(1),
                                                          new TransferProgress(), new TransferProgress(), CancellationToken.None);
                    Assert(success.Contains("отправлено") && media.Requests == 1 &&
                           Directory.GetFiles(collection.PendingPath, "*.mp4", SearchOption.AllDirectories).Length == 0,
                           "confirmed upload moves the file without re-downloading");
                    string confirmed = Directory.GetFiles(Path.Combine(archive, Collection.MainFolder), "*.mp4",
                                                          SearchOption.AllDirectories).Single();
                    Assert(Path.GetFileName(pending) == Path.GetFileName(confirmed),
                           "retry retains the original filename");
                    Assert(Math.Abs((File.GetCreationTimeUtc(confirmed) - clickedAt.UtcDateTime).TotalSeconds) < 1,
                           "retry retains the original creation time");
                    Assert(fake.Fields.SequenceEqual(new[] { "chat_id", "video" }),
                           "collection sends the video without including the post URL");
                    int before = fake.Requests;
                    await collection.Add(post, settings, clickedAt,
                                         new TransferProgress(), new TransferProgress(), CancellationToken.None);
                    Assert(fake.Requests == before, "re-adding a confirmed file does not re-upload");
                }
                using (var input = new PausedMedia())
                using (var stop = new CancellationTokenSource(TimeSpan.FromSeconds(6)))
                {
                    var pausedMedia = new RecordedMedia(input);
                    using var client = new Rule34Client(pausedMedia);
                    var disk = new TransferProgress();
                    var telegram = new TransferProgress();
                    string parallelArchive = Path.Combine(directory, "parallel");
                    var collection = new Collection(parallelArchive, client, uploader);
                    Task<string> work = collection.Add(post, settings, DateTimeOffset.Now, disk, telegram, stop.Token);
                    try
                    {
                        while (telegram.Bytes == 0 && !work.IsCompleted)
                            await Task.Delay(10, stop.Token);
                        Assert(disk.Bytes == 2 && telegram.Bytes == 2 && disk.State == TransferState.Running &&
                               disk.Total == -1 && telegram.Total == -1,
                               "Telegram receives bytes while the local download is still in progress");
                    }
                    finally
                    {
                        input.Resume();
                        await work;
                    }
                    string saved = Directory.GetFiles(Path.Combine(parallelArchive, Collection.MainFolder), "*.mp4",
                                                      SearchOption.AllDirectories).Single();
                    Assert(disk.State == TransferState.Complete && telegram.State == TransferState.Complete &&
                           pausedMedia.Requests == 1 && fake.FileBytes.SequenceEqual(new byte[] { 1, 2, 3, 4 }) &&
                           File.ReadAllBytes(saved).SequenceEqual(fake.FileBytes),
                           "both destinations receive the complete file from one download");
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
            public byte[] FileBytes { get; private set; }
            public bool Fail { get; set; }

            protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
            {
                Requests++;
                Method = request.RequestUri.AbsolutePath;
                var parts = (MultipartFormDataContent)request.Content;
                Fields = parts.Select(part => part.Headers.ContentDisposition.Name.Trim('"')).ToArray();
                if (!Fail)
                    FileBytes = await parts.Last().ReadAsByteArrayAsync();
                return new HttpResponseMessage(Fail ? (HttpStatusCode)429 : HttpStatusCode.OK)
                {
                    Content = new StringContent(Fail
                        ? "{\"ok\":false,\"error_code\":429,\"parameters\":{\"retry_after\":11}}"
                        : "{\"ok\":true,\"result\":{\"message_id\":1}}")
                };
            }
        }

        private sealed class RecordedMedia : HttpMessageHandler
        {
            public int Requests { get; private set; }
            private readonly Stream input;

            public RecordedMedia(Stream input = null) => this.input = input;

            protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
            {
                Requests++;
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
                {
                    Content = input == null ? (HttpContent)new ByteArrayContent(new byte[] { 1, 2, 3 }) : new StreamContent(input)
                });
            }
        }

        private sealed class PausedMedia : MemoryStream
        {
            private readonly TaskCompletionSource<bool> resumed =
                new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);

            public PausedMedia() : base(new byte[] { 1, 2, 3, 4 }) { }
            public override bool CanSeek => false;
            public void Resume() => resumed.TrySetResult(true);

            public override async Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken stop)
            {
                using (stop.Register(() => resumed.TrySetCanceled()))
                {
                    if (Position >= 2)
                        await resumed.Task;
                    return await base.ReadAsync(buffer, offset, Math.Min(count, 2), stop);
                }
            }
        }

    }
}
