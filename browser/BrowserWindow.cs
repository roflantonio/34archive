using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace ArchiveBrowser
{
    internal sealed class BrowserWindow : Form
    {
        private static readonly Color Background = Color.FromArgb(168, 226, 159);
        private static readonly Color ButtonColor = Color.FromArgb(215, 239, 208);
        private static readonly Color Outline = Color.FromArgb(101, 140, 93);
        internal static readonly Color PanelColor = Color.FromArgb(230, 245, 224);
        internal static readonly Color FieldColor = Color.FromArgb(243, 250, 239);
        internal static readonly Color Ink = Color.FromArgb(24, 50, 30);
        internal static readonly Color Accent = Color.FromArgb(37, 79, 45);
        internal static readonly Color OnAccent = Color.FromArgb(244, 250, 241);

        private const string VerificationSelectors = ".cf-turnstile, iframe[src^='https://" +
            BrowserPolicy.VerificationHost + "/' i]";
        private const string AdsCss = ":is([id^='ad_'], .ad, .advertisement, [class*='ad-banner'], [id*='popunder']," +
            " iframe[src^='https://ads.' i], iframe[src^='//ads.' i])" +
            ":not(" + VerificationSelectors + ", :has(" + VerificationSelectors + ")){display:none!important}";
        private const string VerificationPageScript = @"(() =>
            Boolean(document.querySelector('form#challenge-form, #challenge-stage, #cf-challenge-running')) ||
            /Please enter the CAPTCHA to continue/i.test(document.body?.textContent?.slice(0, 2048) ?? ''))()";
        private const string FeedCss = @"
            #post-list > :has(> .postListSidebarRight) { display: none !important; }
            #post-list > .content { flex: 1 1 0; min-width: 0; }
            #post-list > .content > .image-list {
                display: grid; gap: 10px;
                grid-template-columns: repeat(auto-fill, minmax(min(100%, 162px), 1fr));
            }
            #post-list .image-list > .thumb { width: 100%; height: auto; min-width: 0; aspect-ratio: 1; }
            #post-list .image-list .thumb :is(img, video) { width: 100%; height: 100%; object-fit: contain; }
        ";
        private const string VideoRepeatScript = @"(() => {
            if (window !== window.top) return;
            const loop = video => { video.loop = true; };
            const apply = root => {
                if (root instanceof HTMLVideoElement) loop(root);
                root.querySelectorAll?.('video').forEach(loop);
            };
            new MutationObserver(records => {
                for (const record of records)
                    for (const added of record.addedNodes) apply(added);
            }).observe(document, {childList: true, subtree: true});
            document.addEventListener('play', event => {
                if (event.target instanceof HTMLVideoElement) loop(event.target);
            }, true);
        })()";
        private const string MiddleClickWindow = "34archive-middle-click";
        private const string MiddleClickScript = @"(() => {
            if (window !== window.top) return;
            document.addEventListener('auxclick', event => {
                if (!event.isTrusted || event.button !== 1 || !(event.target instanceof Element)) return;
                const link = event.target.closest('a[href]');
                if (!link || link.hasAttribute('download') || link.protocol !== 'https:') return;
                event.preventDefault();
                event.stopImmediatePropagation();
                window.open(link.href, '" + MiddleClickWindow + @"');
            }, true);
        })()";
        private const string ImageViewScript = @"((mode, reveal) => {
            const image = document.getElementById('image') ||
                (document.contentType.startsWith('image/') ? document.querySelector('img') : null);
            if (!(image instanceof HTMLImageElement)) return false;
            const originals = window.archiveOriginalImageStyles ??= new WeakMap();
            if (originals.has(image)) {
                const original = originals.get(image);
                if (original === null) image.removeAttribute('style');
                else image.setAttribute('style', original);
            }
            if (image.parentElement?.id === 'archive-frame') image.parentElement.replaceWith(image);
            if (mode === 'original') {
                originals.delete(image);
                return true;
            }
            if (!originals.has(image)) originals.set(image, image.getAttribute('style'));
            if (mode === 'fit') {
                image.style.cssText = 'display:block !important;width:auto !important;height:auto !important;' +
                    'max-width:min(100%,calc(100vw - 16px)) !important;max-height:calc(100vh - 16px) !important;' +
                    'object-fit:contain;margin:8px auto;';
                if (reveal) image.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
            } else {
                const frame = document.createElement('div');
                frame.id = 'archive-frame';
                frame.style.cssText = 'width:min(95vw,calc(72vh * 4 / 3));aspect-ratio:4/3;overflow:auto;margin:12px auto;';
                image.before(frame); frame.append(image);
                image.style.cssText = 'display:block;width:100%;height:auto;max-width:none;max-height:none;';
                if (reveal) frame.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});
            }
            return true;
        })";
        private const string MediaScript = @"(() => {
            const video = document.querySelector('video');
            const image = document.querySelector('#image');
            const original = Array.from(document.querySelectorAll('a[href]'))
              .find(link => /original image/i.test(link.textContent));
            const file = video?.currentSrc || video?.querySelector('source')?.src ||
              video?.src || original?.href || image?.src || '';
            return {Media: file};
        })()";

        private readonly WebView2 web = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = Background };
        private readonly ComboBox groups = new ComboBox { Width = 142, DropDownStyle = ComboBoxStyle.DropDownList };
        private readonly FlowLayoutPanel tabs = new FlowLayoutPanel { Dock = DockStyle.Fill, WrapContents = false, AutoScroll = true };
        private readonly TextBox address = new TextBox { Dock = DockStyle.Fill };
        private readonly TextBox tags = new TextBox { Width = 150 };
        private readonly Label status = new Label { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft };
        private readonly RowStyle transferRow = new RowStyle(SizeType.Absolute, 0);
        private readonly TransferMeter diskMeter = new TransferMeter("На ПК");
        private readonly TransferMeter telegramMeter = new TransferMeter("Telegram");
        private readonly System.Windows.Forms.Timer transferTimer = new System.Windows.Forms.Timer { Interval = 150 };
        private readonly BrowserStorage storage;
        private readonly WorkspaceData workspace;
        private readonly Rule34Client mediaClient;
        private readonly TelegramUploader botClient = new TelegramUploader();
        private readonly CancellationTokenSource shutdown = new CancellationTokenSource();
        private readonly Collection collection;
        private readonly bool smoke;
        private readonly IntPtr parent;
        private DockedWindow docking;
        private TabData navigating;
        private ulong navigationId;
        private string feedScrollScript;
        private (TabData Tab, string Url, string Key) feedDocument;
        private Button backwards;
        private Button forwards;
        private Button collect;
        private Button frameButton;
        private Button fitButton;
        private bool refreshing;
        private bool collecting;
        private bool closing;
        private bool framed;
        private bool smokeReachedSite;
        private int smokeStep;
        public int TestStatus { get; private set; } = 1;

        private TabGroup Group => workspace.Groups[workspace.ActiveGroup];
        private TabData Tab => Group.Tabs[Group.ActiveTab];
        private CoreWebView2 Core => web.CoreWebView2;

        public BrowserWindow(string directory, string archive, bool smoke, IntPtr parent)
        {
            this.smoke = smoke;
            this.parent = parent;
            mediaClient = smoke ? Tests.FixtureMedia() : new Rule34Client();
            storage = new BrowserStorage(directory);
            workspace = storage.ReadWorkspace();
            collection = new Collection(archive, mediaClient, botClient);
            EnsureTab();
            Text = "34archive — браузер";
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            ClientSize = new Size(1160, 800);
            MinimumSize = parent == IntPtr.Zero ? new Size(780, 560) : Size.Empty;
            BackColor = Background;
            ForeColor = Ink;
            Font = new Font("Segoe UI", 9f);
            StartPosition = parent == IntPtr.Zero ? FormStartPosition.CenterScreen : FormStartPosition.Manual;
            if (parent != IntPtr.Zero)
            {
                FormBorderStyle = FormBorderStyle.None;
                ShowInTaskbar = false;
            }
            BuildLayout();
            transferTimer.Tick += (_, __) => UpdateTransfers();
            ShowWorkspace();
            Shown += async (_, __) => await Initialize();
        }

        private Button Button(string label, EventHandler action, bool primary = false)
        {
            var button = new Button
            {
                Text = label, AutoSize = true, Height = 30, FlatStyle = FlatStyle.Flat,
                Margin = new Padding(2, 1, 3, 1), Padding = new Padding(5, 0, 5, 0), Cursor = Cursors.Hand
            };
            SetButtonHighlight(button, primary);
            button.Click += action;
            return button;
        }

        private static void SetButtonHighlight(Button button, bool highlighted)
        {
            button.ForeColor = highlighted ? OnAccent : Ink;
            button.BackColor = highlighted ? Accent : ButtonColor;
            button.FlatAppearance.BorderColor = highlighted ? Accent : Outline;
            button.FlatAppearance.MouseOverBackColor = highlighted
                ? Color.FromArgb(57, 109, 67) : Color.FromArgb(185, 229, 174);
        }

        private static FlowLayoutPanel Row()
        {
            return new FlowLayoutPanel
            {
                Dock = DockStyle.Fill, WrapContents = false, AutoScroll = true,
                BackColor = PanelColor, Padding = new Padding(5, 4, 5, 0), Margin = Padding.Empty
            };
        }

        private void BuildLayout()
        {
            var root = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 7 };
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 37));
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 52));
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 38));
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 37));
            root.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            root.RowStyles.Add(transferRow);
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 24));
            root.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));

            var work = Row();
            string logoPath = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "web", "rule34-logo.png");
            if (File.Exists(logoPath))
            {
                var logo = new PictureBox { Width = 71, Height = 28, SizeMode = PictureBoxSizeMode.Zoom, Margin = new Padding(1) };
                using (var image = Image.FromFile(logoPath))
                    logo.Image = new Bitmap(image);
                work.Controls.Add(logo);
            }
            groups.Margin = new Padding(6, 3, 4, 0);
            groups.BackColor = FieldColor;
            groups.ForeColor = Ink;
            groups.FlatStyle = FlatStyle.Flat;
            groups.SelectedIndexChanged += (_, __) =>
            {
                if (refreshing || groups.SelectedIndex < 0 || groups.SelectedIndex == workspace.ActiveGroup)
                    return;
                workspace.ActiveGroup = groups.SelectedIndex;
                EnsureTab();
                SaveAndOpen();
            };
            work.Controls.Add(groups);
            work.Controls.Add(Button("+ Группа", (_, __) => CreateGroup()));
            work.Controls.Add(Button("В группу…", (_, __) => MoveTab()));
            work.Controls.Add(Button("+ Вкладка", (_, __) => OpenTab(BrowserPolicy.Home)));
            work.Controls.Add(Button("Закрыть вкладку", (_, __) =>
            {
                Group.Tabs.RemoveAt(Group.ActiveTab);
                EnsureTab();
                SaveAndOpen();
            }));
            root.Controls.Add(work, 0, 0);

            tabs.BackColor = Background;
            tabs.Margin = Padding.Empty;
            tabs.Padding = new Padding(4, 4, 4, 0);
            root.Controls.Add(tabs, 0, 1);

            var navigation = new TableLayoutPanel { ColumnCount = 6, RowCount = 1, Dock = DockStyle.Fill,
                BackColor = PanelColor, Padding = new Padding(5, 3, 5, 0), Margin = Padding.Empty };
            foreach (int column in new[] { 35, 35, 38, 65 })
                navigation.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, column));
            navigation.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            navigation.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 67));
            backwards = Button("‹", (_, __) => History(Tab.Back, Tab.Forward));
            forwards = Button("›", (_, __) => History(Tab.Forward, Tab.Back));
            backwards.AccessibleName = "Назад";
            forwards.AccessibleName = "Вперёд";
            navigation.Controls.Add(backwards, 0, 0);
            navigation.Controls.Add(forwards, 1, 0);
            navigation.Controls.Add(Button("↻", (_, __) => OpenCurrent()), 2, 0);
            navigation.Controls.Add(Button("Лента", (_, __) => Navigate(BrowserPolicy.Home)), 3, 0);
            address.Margin = new Padding(3, 4, 4, 0);
            address.BackColor = FieldColor;
            address.ForeColor = Ink;
            address.AccessibleName = "Адрес страницы";
            address.KeyDown += (_, e) => OnEnter(e, GoToAddress);
            navigation.Controls.Add(address, 4, 0);
            navigation.Controls.Add(Button("Перейти", (_, __) => GoToAddress()), 5, 0);
            root.Controls.Add(navigation, 0, 2);

            var actions = Row();
            tags.BackColor = FieldColor;
            tags.ForeColor = Ink;
            tags.AccessibleName = "Поиск по тегам";
            tags.Margin = new Padding(2, 3, 3, 0);
            tags.KeyDown += (_, e) => OnEnter(e, Search);
            actions.Controls.Add(tags);
            actions.Controls.Add(Button("По тегам", (_, __) => Search()));
            frameButton = Button("Кадр 4:3", async (_, __) => await ToggleFrame());
            fitButton = Button("Вписать в экран", async (_, __) => await ToggleFit(), workspace.FitImages);
            UpdateFitButton();
            actions.Controls.Add(frameButton);
            actions.Controls.Add(fitButton);
            collect = Button("Добавить в коллекцию", async (_, __) => await AddToCollection(), primary: true);
            actions.Controls.Add(collect);
            actions.Controls.Add(Button("Telegram", (_, __) => Settings()));
            actions.Controls.Add(Button("Нету в ТГК", (_, __) => OpenAlbum()));
            root.Controls.Add(actions, 0, 3);
            root.Controls.Add(web, 0, 4);
            var transfers = new TableLayoutPanel
            {
                Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 1, Margin = Padding.Empty,
                BackColor = PanelColor, Padding = new Padding(7, 1, 7, 2), Visible = false
            };
            transfers.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50));
            transfers.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50));
            transfers.Controls.Add(diskMeter, 0, 0);
            transfers.Controls.Add(telegramMeter, 1, 0);
            root.Controls.Add(transfers, 0, 5);
            status.Padding = new Padding(7, 1, 0, 0);
            status.ForeColor = Color.FromArgb(48, 76, 54);
            root.Controls.Add(status, 0, 6);
            Controls.Add(root);
        }

        private static void OnEnter(KeyEventArgs input, Action action)
        {
            if (input.KeyCode != Keys.Enter)
                return;
            input.SuppressKeyPress = true;
            action();
        }

        private async Task Initialize()
        {
            try
            {
                if (parent != IntPtr.Zero)
                    docking = new DockedWindow(this, parent);
                const string options = "--disable-background-networking --disable-sync --disable-extensions";
                var environment = await CoreWebView2Environment.CreateAsync(
                    userDataFolder: storage.Profile, options: new CoreWebView2EnvironmentOptions(options));
                await web.EnsureCoreWebView2Async(environment);
                Core.Settings.AreDefaultContextMenusEnabled = false;
                Core.Settings.AreDevToolsEnabled = false;
                Core.Settings.AreHostObjectsAllowed = false;
                Core.Settings.IsWebMessageEnabled = true;
                Core.Settings.IsStatusBarEnabled = false;
                Core.Settings.IsSwipeNavigationEnabled = false;
                Core.Profile.PreferredColorScheme = CoreWebView2PreferredColorScheme.Light;
                Core.NavigationStarting += OnNavigationStarting;
                Core.NavigationCompleted += OnNavigationCompleted;
                Core.DOMContentLoaded += TrackFeedScroll;
                Core.WebMessageReceived += RememberFeedScroll;
                Core.FrameNavigationStarting += (_, e) => e.Cancel = !BrowserPolicy.CanOpenFrame(e.Uri, e.IsUserInitiated);
                Core.NewWindowRequested += (_, e) =>
                {
                    e.Handled = true;
                    string target = BrowserPolicy.ParseAddress(e.Uri);
                    if (e.IsUserInitiated && target != null)
                    {
                        bool activate = e.Name != MiddleClickWindow;
                        BeginInvoke(new Action(() => OpenTab(target, activate)));
                    }
                };
                Core.DownloadStarting += (_, e) => { e.Cancel = true; e.Handled = true; };
                Core.LaunchingExternalUriScheme += (_, e) => e.Cancel = true;
                Core.PermissionRequested += (_, e) => e.State = CoreWebView2PermissionState.Deny;
                Core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All,
                    CoreWebView2WebResourceRequestSourceKinds.All);
                Core.WebResourceRequested += (_, e) =>
                {
                    if (!BrowserPolicy.CanRequest(e.Request.Uri))
                    {
                        e.Response = environment.CreateWebResourceResponse(null, 403, "Blocked", "");
                        return;
                    }
                    if (smoke)
                    {
                        string content = Tests.Resource(e.Request.Uri, out string mime);
                        bool verificationPage = e.Request.Uri == Tests.FixtureVerificationPage;
                        e.Response = content == null
                            ? environment.CreateWebResourceResponse(null, 404, "Fixture not found", "")
                            : environment.CreateWebResourceResponse(new MemoryStream(Encoding.UTF8.GetBytes(content)),
                                                                   verificationPage ? 403 : 200, verificationPage ? "Forbidden" : "OK",
                                                                   "Content-Type: " + mime + "; charset=utf-8\r\n" +
                                                                   "Access-Control-Allow-Origin: https://rule34.xxx");
                    }
                };
                string css = BrowserStorage.Json.Serialize(AdsCss + FeedCss);
                await Core.AddScriptToExecuteOnDocumentCreatedAsync(
                    "if (location.hostname !== '" + BrowserPolicy.VerificationHost +
                    "' && !location.pathname.startsWith('" + BrowserPolicy.ChallengePath + "')) " +
                    "document.addEventListener('DOMContentLoaded',()=>{" +
                    "const style=document.createElement('style');" +
                    "style.textContent=" + css + ";document.head?.append(style);});");
                await Core.AddScriptToExecuteOnDocumentCreatedAsync(VideoRepeatScript);
                await Core.AddScriptToExecuteOnDocumentCreatedAsync(MiddleClickScript);
                feedScrollScript = File.ReadAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "web", "feed-scroll.js"));
                OpenCurrent();
            }
            catch (Exception error)
            {
                if (smoke)
                {
                    File.WriteAllText(Path.Combine(Path.GetTempPath(), "34archive-browser-test.log"), error.ToString());
                    Close();
                }
                else
                    Status("Браузер не запустился. Проверьте Microsoft Edge WebView2 Runtime. " + error.Message);
            }
        }

        private void OnNavigationStarting(object sender, CoreWebView2NavigationStartingEventArgs e)
        {
            string target = BrowserPolicy.ParseAddress(e.Uri);
            if (target == null)
            {
                e.Cancel = true;
                Status("Переход за пределы Rule34 заблокирован.");
                if (smoke && smokeReachedSite)
                {
                    TestStatus = 0;
                    BeginInvoke(new Action(Close));
                }
                return;
            }
            if (!e.IsRedirected && Tab.Address != target)
            {
                Push(Tab.Back, Tab.Address);
                Tab.Forward.Clear();
                Tab.Address = target;
            }
            navigating = Tab;
            navigationId = e.NavigationId;
            framed = false;
            SetButtonHighlight(frameButton, false);
            address.Text = target;
            Status("Загрузка страницы…");
        }

        private async void OnNavigationCompleted(object sender, CoreWebView2NavigationCompletedEventArgs e)
        {
            if (closing || e.NavigationId != navigationId || !ReferenceEquals(navigating, Tab))
                return;
            if (!e.IsSuccess && e.HttpStatusCode < 400)
            {
                if (e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                    Status("Страницу не удалось открыть. " + e.WebErrorStatus);
                return;
            }
            try
            {
                string url = BrowserPolicy.ParseAddress(Core.Source);
                if (url == null)
                    return;
                bool verification = await Core.ExecuteScriptAsync(VerificationPageScript) == "true";
                if (e.NavigationId != navigationId || !ReferenceEquals(navigating, Tab))
                    return;
                if (verification)
                {
                    Status("Пройдите проверку Cloudflare. Если окно не появилось, нажмите ↻.");
                    if (smoke)
                        await TestBrowserPage(url);
                    return;
                }
                if (!e.IsSuccess)
                {
                    Status("Страницу не удалось открыть. " + e.WebErrorStatus);
                    return;
                }
                Tab.Address = url;
                Tab.Title = Core.DocumentTitle ?? "";
                if (Tab.Title.Length > 120)
                    Tab.Title = Tab.Title.Substring(0, 120);
                long id = BrowserPolicy.PostId(url);
                if (id > 0 && !workspace.Viewed.Contains(id))
                    workspace.Viewed.Add(id);
                if (BrowserPolicy.IsFeed(url))
                    Tab.Feed = url;
                SaveWorkspace();
                if (BrowserPolicy.IsFeed(url))
                    await ApplyMarkers();
                else if (workspace.FitImages &&
                         (id > 0 || BrowserPolicy.MediaExtension(url) != null))
                    await ApplyImageView("fit", reveal: true);
                else if (id > 0)
                {
                    string tall = await Core.ExecuteScriptAsync(
                        "(() => {const img=document.querySelector('#image');return !!img && img.naturalWidth>0 && img.naturalHeight>=img.naturalWidth*2.2;})()");
                    if (tall == "true" && !framed && !workspace.FitImages && e.NavigationId == navigationId && Core.Source == url)
                        await ApplyImageView("frame");
                }
                if (e.NavigationId != navigationId || !ReferenceEquals(navigating, Tab))
                    return;
                if (smoke)
                {
                    await TestBrowserPage(url);
                    return;
                }
                Status("");
            }
            catch (Exception error)
            {
                if (smoke)
                {
                    File.WriteAllText(Path.Combine(Path.GetTempPath(), "34archive-browser-test.log"), error.ToString());
                    Close();
                }
                else
                    Status("Не удалось обновить состояние браузера.");
            }
        }

        private async Task TestBrowserPage(string url)
        {
            if (smokeStep == 5 && url == Tests.FixtureVerificationPage)
            {
                string widget = await WaitForScript("document.querySelector('.cf-turnstile iframe')" +
                    "?.getBoundingClientRect().height > 0", "true");
                if (widget != "true" || !status.Text.Contains("Cloudflare"))
                    throw new InvalidOperationException("The 403 verification page did not display its widget and retry hint.");
                smokeReachedSite = true;
                Core.Navigate("https://outside.example/");
                return;
            }
            if (smokeStep == 1 && url == Tests.FixturePost)
            {
                if (await Core.ExecuteScriptAsync(Tests.CheckFit) != "true")
                    throw new InvalidOperationException("Fit mode did not show the entire portrait in the viewport.");
                await ToggleFrame();
                if (storage.ReadWorkspace().FitImages ||
                    await Core.ExecuteScriptAsync("!!document.getElementById('archive-frame')") != "true")
                    throw new InvalidOperationException("Selecting 4:3 did not switch away from persistent fit mode.");
                await ToggleFit();
                smokeStep = 2;
                if (!backwards.Enabled)
                    throw new InvalidOperationException("The browser did not keep the feed in its back history.");
                backwards.PerformClick();
                return;
            }
            if (smokeStep == 3 && url == Tests.FixturePost)
            {
                smokeStep = 4;
                await AddToCollection();
                return;
            }
            if (url != BrowserPolicy.Home)
                throw new InvalidOperationException("Unexpected fixture URL: " + url);
            if (smokeStep == 2)
            {
                if (await WaitForScript("window.scrollY === " + Tests.FixtureScroll, "true") != "true")
                    throw new InvalidOperationException("Back did not restore the feed after its layout changed.");
                smokeStep = 3;
                await OpenFixturePost(Tests.FixtureScroll + 200);
                return;
            }
            if (smokeStep == 4)
            {
                string restored = await WaitForScript("window.scrollY === " + (Tests.FixtureScroll + 200) +
                    " && document.querySelector('#fixture-post .archive-mark')?.textContent === 'Сохранено'", "true");
                if (restored != "true")
                    throw new InvalidOperationException("Saving media did not restore the original feed position and mark the post.");
                smokeStep = 5;
                Navigate(Tests.FixtureVerificationPage);
                return;
            }

            string result = await WaitForScript(Tests.ReadResult, Tests.ExpectedResult);
            if (result != Tests.ExpectedResult || await Core.ExecuteScriptAsync(Tests.CheckFeed) != "true")
                throw new InvalidOperationException("Unexpected browser fixture state: " + result);
            await Core.ExecuteScriptAsync("document.body.append(Object.assign(document.createElement('video'),{id:'late-video'}))");
            if (await Core.ExecuteScriptAsync("document.getElementById('late-video').loop") != "true")
                throw new InvalidOperationException("Dynamically added browser video did not loop.");
            await TestMiddleClick();
            await ToggleFit();
            if (!storage.ReadWorkspace().FitImages)
                throw new InvalidOperationException("Fit mode was not saved.");
            if (await WaitForScript("document.body.style.minHeight === '3200px'", "true") != "true")
                throw new InvalidOperationException("The fixture feed did not expand.");
            smokeStep = 1;
            await OpenFixturePost(Tests.FixtureScroll);
        }

        private async Task TestMiddleClick()
        {
            int tabsBefore = Group.Tabs.Count;
            TabData origin = Tab;
            string coordinates = await Core.ExecuteScriptAsync("(() => {" +
                "const rect = document.getElementById('fixture-post').getBoundingClientRect();" +
                "return [rect.left + rect.width / 2, rect.top + rect.height / 2];})()");
            var point = BrowserStorage.Json.Deserialize<double[]>(coordinates);
            foreach (string type in new[] { "mousePressed", "mouseReleased" })
            {
                string input = BrowserStorage.Json.Serialize(new
                {
                    type, x = point[0], y = point[1], button = "middle", clickCount = 1
                });
                await Core.CallDevToolsProtocolMethodAsync("Input.dispatchMouseEvent", input);
            }
            for (int attempt = 0; attempt < 20 && Group.Tabs.Count == tabsBefore; attempt++)
                await Task.Delay(50);
            if (Group.Tabs.Count != tabsBefore + 1 || Group.Tabs[tabsBefore].Address != Tests.FixturePost ||
                !ReferenceEquals(origin, Tab) || Core.Source != BrowserPolicy.Home)
                throw new InvalidOperationException("Middle click did not open the link in a background tab.");
        }

        private Task OpenFixturePost(int scroll) =>
            Core.ExecuteScriptAsync("window.dispatchEvent(new WheelEvent('wheel'));window.scrollTo(0," + scroll +
                ");setTimeout(() => document.getElementById('fixture-post').click(), 0);");

        private async Task<string> WaitForScript(string script, string expected)
        {
            string result = await Core.ExecuteScriptAsync(script);
            for (int attempt = 0; attempt < 30 && result != expected; attempt++)
            {
                await Task.Delay(75);
                result = await Core.ExecuteScriptAsync(script);
            }
            return result;
        }

        private void EnsureTab()
        {
            if (Group.Tabs.Count == 0)
                Group.Tabs.Add(new TabData());
            Group.ActiveTab = Math.Max(0, Math.Min(Group.ActiveTab, Group.Tabs.Count - 1));
        }

        private void ShowWorkspace()
        {
            refreshing = true;
            groups.Items.Clear();
            foreach (TabGroup group in workspace.Groups)
                groups.Items.Add(group.Name);
            groups.SelectedIndex = workspace.ActiveGroup;
            refreshing = false;

            while (tabs.Controls.Count > 0)
                tabs.Controls[0].Dispose();
            for (int i = 0; i < Group.Tabs.Count; i++)
            {
                int index = i;
                TabData item = Group.Tabs[index];
                string title = string.IsNullOrWhiteSpace(item.Title) ? "Новая вкладка" : item.Title;
                if (title.Length > 30)
                    title = title.Substring(0, 29) + "…";
                tabs.Controls.Add(Button(title, (_, __) =>
                {
                    if (index == Group.ActiveTab)
                        return;
                    Group.ActiveTab = index;
                    SaveAndOpen();
                }, index == Group.ActiveTab));
            }
            address.Text = Tab.Address;
            backwards.Enabled = Tab.Back.Count > 0;
            forwards.Enabled = Tab.Forward.Count > 0;
            collect.Enabled = !collecting;
        }

        private void SaveWorkspace()
        {
            storage.SaveWorkspace(workspace);
            ShowWorkspace();
        }

        private void SaveAndOpen()
        {
            try
            {
                SaveWorkspace();
                OpenCurrent();
            }
            catch (Exception error) when (error is IOException || error is InvalidOperationException ||
                                          error is UnauthorizedAccessException)
            {
                Status("Не удалось открыть вкладку. " + error.Message);
            }
        }

        private void OpenCurrent()
        {
            if (Core == null)
                return;
            Core.Stop();
            Core.Navigate(Tab.Address);
        }

        private void GoToAddress()
        {
            string target = BrowserPolicy.ParseAddress(address.Text);
            if (target == null)
                Status("Укажите HTTPS-адрес Rule34 или его поддомена.");
            else
                Navigate(target);
        }

        private void Search()
        {
            string query = tags.Text.Trim();
            if (query.Length <= 600)
                Navigate(Rule34Client.SearchUrl(query));
        }

        private void Navigate(string target)
        {
            if (target != Tab.Address)
            {
                Push(Tab.Back, Tab.Address);
                Tab.Forward.Clear();
                Tab.Address = target;
            }
            SaveAndOpen();
        }

        private void OpenTab(string target, bool activate = true)
        {
            var next = new TabData { Address = target };
            if (BrowserPolicy.IsFeed(Tab.Feed) &&
                (BrowserPolicy.PostId(target) > 0 || BrowserPolicy.MediaExtension(target) != null))
            {
                next.Feed = Tab.Feed;
                next.FeedSourceTab = Tab.FeedSourceTab ?? Tab;
            }
            Group.Tabs.Add(next);
            if (activate)
            {
                Group.ActiveTab = Group.Tabs.Count - 1;
                SaveAndOpen();
            }
            else
                SaveWorkspace();
        }

        private void History(List<string> from, List<string> to)
        {
            if (from.Count == 0)
                return;
            Push(to, Tab.Address);
            Tab.Address = from[from.Count - 1];
            from.RemoveAt(from.Count - 1);
            SaveAndOpen();
        }

        private static void Push(List<string> history, string value)
        {
            history.Add(value);
            if (history.Count > 60)
                history.RemoveAt(0);
        }

        private void CreateGroup()
        {
            using (var dialog = new GroupDialog("Создать группу"))
            {
                if (dialog.ShowDialog(this) != DialogResult.OK)
                    return;
                string name = dialog.Value;
                if (workspace.Groups.Exists(g => string.Equals(g.Name, name, StringComparison.OrdinalIgnoreCase)))
                {
                    Status("Группа с этим именем уже существует.");
                    return;
                }
                workspace.Groups.Add(new TabGroup { Name = name });
                workspace.ActiveGroup = workspace.Groups.Count - 1;
                EnsureTab();
                SaveAndOpen();
            }
        }

        private void MoveTab()
        {
            var choices = workspace.Groups.FindAll(item => !ReferenceEquals(item, Group));
            if (choices.Count == 0)
            {
                Status("Сначала создайте вторую группу.");
                return;
            }
            using (var dialog = new GroupDialog("Перенести вкладку", choices.ConvertAll(item => item.Name).ToArray()))
            {
                if (dialog.ShowDialog(this) != DialogResult.OK)
                    return;
                TabData moved = Tab;
                Group.Tabs.RemoveAt(Group.ActiveTab);
                EnsureTab();
                workspace.ActiveGroup = workspace.Groups.IndexOf(choices[dialog.Index]);
                Group.Tabs.Add(moved);
                Group.ActiveTab = Group.Tabs.Count - 1;
                SaveAndOpen();
            }
        }

        private async Task ToggleFrame()
        {
            if (!await ApplyImageView(framed ? "original" : "frame", reveal: !framed))
            {
                Status("Рамка доступна после загрузки изображения.");
                return;
            }
            if (workspace.FitImages && !SaveFitMode(false))
                await ApplyImageView("fit", reveal: true);
        }

        private async Task ToggleFit()
        {
            if (SaveFitMode(!workspace.FitImages))
                await ApplyImageView(workspace.FitImages ? "fit" : "original", reveal: workspace.FitImages);
        }

        private bool SaveFitMode(bool enabled)
        {
            bool previous = workspace.FitImages;
            workspace.FitImages = enabled;
            try
            {
                storage.SaveWorkspace(workspace);
                UpdateFitButton();
                return true;
            }
            catch (Exception error) when (error is IOException || error is UnauthorizedAccessException)
            {
                workspace.FitImages = previous;
                Status("Не удалось сохранить режим просмотра.");
                return false;
            }
        }

        private void UpdateFitButton()
        {
            SetButtonHighlight(fitButton, workspace.FitImages);
            fitButton.AccessibleName = "Вписать в экран · " + (workspace.FitImages ? "включено" : "выключено");
        }

        private async Task<bool> ApplyImageView(string mode, bool reveal = false)
        {
            if (closing || Core == null || !BrowserPolicy.CanNavigate(Core.Source))
                return false;
            ulong current = navigationId;
            try
            {
                string result = await Core.ExecuteScriptAsync(ImageViewScript + "('" + mode + "'," +
                                                               (reveal ? "true" : "false") + ")");
                if (result != "true" || current != navigationId)
                    return false;
                framed = mode == "frame";
                SetButtonHighlight(frameButton, framed);
                return true;
            }
            catch (Exception error) when (error is InvalidOperationException || error is System.Runtime.InteropServices.COMException)
            {
                return false;
            }
        }

        private async Task ApplyMarkers()
        {
            string viewed = BrowserStorage.Json.Serialize(workspace.Viewed);
            string saved = BrowserStorage.Json.Serialize(workspace.Saved);
            await Core.ExecuteScriptAsync("(() => {const viewed=new Set(" + viewed + "),saved=new Set(" + saved + ");" +
                @"document.querySelectorAll('.thumb a[href]').forEach(link=>{
                    const id=Number(new URL(link.href).searchParams.get('id'));
                    if ((!viewed.has(id)&&!saved.has(id))||link.querySelector('.archive-mark')) return;
                    const mark=document.createElement('span');
                    mark.className='archive-mark';
                    mark.textContent=saved.has(id)?'Сохранено':'Просмотрено';
                    mark.style.cssText='position:absolute;top:5px;left:5px;z-index:5;border-radius:5px;background:#254f2d;color:#f4faf1;font:11px Segoe UI;padding:2px 5px';
                    link.style.position='relative';link.style.display='inline-block';link.append(mark);
                });})()");
        }

        private async void TrackFeedScroll(object sender, CoreWebView2DOMContentLoadedEventArgs e)
        {
            if (closing || e.NavigationId != navigationId || !ReferenceEquals(navigating, Tab))
                return;
            string url = BrowserPolicy.ParseAddress(Core.Source);
            if (!BrowserPolicy.IsFeed(url))
                return;

            TabData tab = Tab;
            TabData previous = tab.FeedSourceTab;
            tab.FeedSourceTab = null;
            tab.Feed = url;
            tab.FeedPositions.TryGetValue(url, out FeedPosition point);
            if (point == null && previous != null)
                previous.FeedPositions.TryGetValue(url, out point);
            string key = Guid.NewGuid().ToString("N");
            feedDocument = (tab, url, key);
            try
            {
                string args = BrowserStorage.Json.Serialize(key) + "," + BrowserStorage.Json.Serialize(point);
                await Core.ExecuteScriptAsync(feedScrollScript + "(" + args + ")");
            }
            catch (Exception error) when (error is InvalidOperationException || error is System.Runtime.InteropServices.COMException)
            {
                // Navigation can dispose the old document while the tracker is being assigned.
            }
        }

        private void RememberFeedScroll(object sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            var document = feedDocument;
            if (closing || document.Tab == null || BrowserPolicy.ParseAddress(e.Source) != document.Url)
                return;
            try
            {
                string json = e.WebMessageAsJson;
                if (json.Length > 512)
                    return;
                FeedPosition point = BrowserStorage.Json.Deserialize<FeedPosition>(json);
                if (point?.Page != document.Key || !ValidScroll(point.X) || !ValidScroll(point.Y) ||
                    !ValidScroll(point.Offset) || point.Y < 0 || point.Post < 0)
                    return;

                var positions = document.Tab.FeedPositions;
                if (positions.Count >= 60 && !positions.ContainsKey(document.Url))
                {
                    using (var oldest = positions.Keys.GetEnumerator())
                    {
                        oldest.MoveNext();
                        positions.Remove(oldest.Current);
                    }
                }
                positions[document.Url] = point;
            }
            catch (Exception error) when (error is ArgumentException || error is InvalidOperationException ||
                error is OverflowException || error is FormatException || error is System.Runtime.InteropServices.COMException)
            {
                // Page messages only carry scroll samples for the current feed document.
            }
        }

        private static bool ValidScroll(double value) => Math.Abs(value) <= 10000000;

        private async Task AddToCollection()
        {
            if (collecting || Core == null || !BrowserPolicy.CanNavigate(Core.Source))
                return;
            DateTimeOffset clickedAt = DateTimeOffset.Now;
            var download = new TransferProgress();
            var upload = new TransferProgress();
            collecting = true;
            collect.Enabled = false;
            try
            {
                string current = Core.Source;
                TabData tab = Tab;
                ulong origin = navigationId;
                var post = BrowserPolicy.MediaExtension(current) != null
                    ? new SitePage { Media = current }
                    : BrowserStorage.Json.Deserialize<SitePage>(await Core.ExecuteScriptAsync(MediaScript));
                if (!ReferenceEquals(tab, Tab) || origin != navigationId)
                    return;
                if (post == null || BrowserPolicy.MediaExtension(post.Media) == null)
                {
                    Status("Откройте публикацию с фото, видео или GIF.");
                    return;
                }
                post.Address = current;
                post.Id = BrowserPolicy.PostId(current);
                ShowTransfers(download, upload);
                Status("Добавление в коллекцию…");
                string result = await collection.Add(post, storage.ReadBot(), clickedAt, download, upload, shutdown.Token);
                if (closing)
                    return;
                if (post.Id > 0 && !workspace.Saved.Contains(post.Id))
                    workspace.Saved.Add(post.Id);
                SaveWorkspace();
                if (ReferenceEquals(tab, Tab) && origin == navigationId && current == Core.Source && BrowserPolicy.IsFeed(tab.Feed))
                    Navigate(tab.Feed);
                Status(result);
            }
            catch (Exception error) when (error is IOException || error is InvalidDataException ||
                error is HttpRequestException || error is OperationCanceledException ||
                error is UnauthorizedAccessException || error is ArgumentException || error is InvalidOperationException ||
                error is System.Runtime.InteropServices.COMException)
            {
                if (download.State == TransferState.Waiting)
                    download.State = TransferState.Failed;
                if (upload.State == TransferState.Waiting)
                    upload.State = TransferState.Skipped;
                if (!closing)
                    Status("Файл не удалось сохранить. " + error.Message);
            }
            finally
            {
                transferTimer.Stop();
                UpdateTransfers();
                collecting = false;
                if (closing)
                    Close();
                else
                    collect.Enabled = true;
            }
        }

        private void ShowTransfers(TransferProgress download, TransferProgress upload)
        {
            diskMeter.Progress = download;
            telegramMeter.Progress = upload;
            diskMeter.Parent.Visible = true;
            transferRow.Height = 43;
            UpdateTransfers();
            transferTimer.Start();
        }

        private void UpdateTransfers()
        {
            diskMeter.UpdateProgress();
            telegramMeter.UpdateProgress();
        }

        private void Settings()
        {
            using (var dialog = new BotDialog(storage.ReadBot()))
            {
                if (dialog.ShowDialog(this) != DialogResult.OK)
                    return;
                try
                {
                    storage.SaveBot(dialog.Value);
                    Status(dialog.Value.Configured ? "Настройки Telegram сохранены." : "Включено сохранение на ПК.");
                }
                catch (Exception error) when (error is IOException || error is UnauthorizedAccessException ||
                                              error is CryptographicException)
                {
                    Status("Не удалось сохранить настройки Telegram.");
                }
            }
        }

        private void OpenAlbum()
        {
            try
            {
                if (Directory.Exists(collection.PendingPath))
                    Process.Start("explorer.exe", "\"" + collection.PendingPath + "\"");
                else
                    Status("Альбом появится после первого локального сохранения.");
            }
            catch (Exception error) when (error is System.ComponentModel.Win32Exception || error is InvalidOperationException)
            {
                Status("Не удалось открыть папку альбома.");
            }
        }

        private void Status(string value) => status.Text = value;

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (collecting)
            {
                e.Cancel = true;
                closing = true;
                shutdown.Cancel();
                return;
            }
            base.OnFormClosing(e);
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            closing = true;
            docking?.Dispose();
            shutdown.Cancel();
            transferTimer.Dispose();
            mediaClient.Dispose();
            botClient.Dispose();
            base.OnFormClosed(e);
        }
    }

    internal sealed class TransferMeter : TableLayoutPanel
    {
        private readonly string destination;
        private readonly Label caption = new Label { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft };
        private readonly ProgressBar bar = new ProgressBar { Dock = DockStyle.Fill, MarqueeAnimationSpeed = 40 };
        public TransferProgress Progress { get; set; }

        public TransferMeter(string destination)
        {
            this.destination = destination;
            Dock = DockStyle.Fill;
            ColumnCount = 1;
            RowCount = 2;
            Margin = new Padding(0, 0, 7, 0);
            RowStyles.Add(new RowStyle(SizeType.Absolute, 21));
            RowStyles.Add(new RowStyle(SizeType.Absolute, 16));
            caption.Margin = Padding.Empty;
            bar.Margin = Padding.Empty;
            bar.AccessibleName = destination;
            Controls.Add(caption, 0, 0);
            Controls.Add(bar, 0, 1);
        }

        public void UpdateProgress()
        {
            if (Progress == null)
                return;
            TransferState state = Progress.State;
            long total = Progress.Total;
            long bytes = Progress.Bytes;
            ProgressBarStyle style = state == TransferState.Running && total < 0
                ? ProgressBarStyle.Marquee : ProgressBarStyle.Continuous;
            if (bar.Style != style)
                bar.Style = style;
            int percent = state == TransferState.Complete ? 100 :
                total > 0 ? (int)Math.Min(100, 100.0 * bytes / total) : 0;
            if (style != ProgressBarStyle.Marquee && bar.Value != percent)
                bar.Value = percent;

            string detail = state switch
            {
                TransferState.Complete => "Готово",
                TransferState.Skipped => "Пропущено",
                TransferState.Failed => "Ошибка",
                TransferState.Waiting => "Подготовка…",
                _ when total < 0 => bytes < 1048576 ? $"{bytes / 1024.0:0.#} КиБ" : $"{bytes / 1048576.0:0.#} МиБ",
                _ when percent == 100 => "100 % · Завершение…",
                _ => $"{percent} %"
            };
            string label = destination + " · " + detail;
            if (caption.Text != label)
                caption.Text = label;
        }
    }

    internal sealed class GroupDialog : Form
    {
        private readonly TextBox text = new TextBox { MaxLength = 42 };
        private readonly ComboBox list = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList };
        public string Value => text.Text.Trim();
        public int Index => list.SelectedIndex;

        public GroupDialog(string title, string[] choices = null)
        {
            Text = title;
            BackColor = BrowserWindow.PanelColor;
            ForeColor = BrowserWindow.Ink;
            ClientSize = new Size(300, 102);
            StartPosition = FormStartPosition.CenterParent;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = MinimizeBox = false;
            var panel = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(12), RowCount = 2, ColumnCount = 1 };
            if (choices != null)
            {
                list.Items.AddRange(choices);
                list.SelectedIndex = 0;
            }
            Control field = choices == null ? (Control)text : list;
            field.Dock = DockStyle.Top;
            field.BackColor = BrowserWindow.FieldColor;
            field.ForeColor = BrowserWindow.Ink;
            panel.Controls.Add(field, 0, 0);
            var save = new Button { Text = "Готово", AutoSize = true, Anchor = AnchorStyles.Right };
            save.Click += (_, __) =>
            {
                if (choices == null && Value.Length == 0)
                    return;
                DialogResult = DialogResult.OK;
                Close();
            };
            panel.Controls.Add(save, 0, 1);
            AcceptButton = save;
            Controls.Add(panel);
        }
    }

    internal sealed class BotDialog : Form
    {
        private readonly TextBox token = new TextBox { UseSystemPasswordChar = true, Dock = DockStyle.Fill };
        private readonly TextBox channel = new TextBox { Dock = DockStyle.Fill };
        public BotSettings Value { get; private set; }

        public BotDialog(BotSettings settings)
        {
            Text = "Telegram · отправка в канал";
            BackColor = BrowserWindow.PanelColor;
            ForeColor = BrowserWindow.Ink;
            ClientSize = new Size(535, 188);
            StartPosition = FormStartPosition.CenterParent;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            token.Text = settings.Token;
            channel.Text = settings.Chat;
            token.BackColor = channel.BackColor = BrowserWindow.FieldColor;
            token.ForeColor = channel.ForeColor = BrowserWindow.Ink;
            var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(15), ColumnCount = 2, RowCount = 4 };
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 26));
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 74));
            layout.Controls.Add(new Label { Text = "Токен бота", AutoSize = true }, 0, 0);
            layout.Controls.Add(token, 1, 0);
            layout.Controls.Add(new Label { Text = "ID канала", AutoSize = true }, 0, 1);
            layout.Controls.Add(channel, 1, 1);
            var hint = new Label
            {
                Text = "Добавьте бота в канал с правом публикации. Можно указать @имя или числовой ID.\nПустые поля включают сохранение только на ПК.",
                AutoSize = true,
                MaximumSize = new Size(495, 0),
                Padding = new Padding(0, 8, 0, 5),
            };
            layout.Controls.Add(hint, 0, 2);
            layout.SetColumnSpan(hint, 2);
            var save = new Button { Text = "Сохранить", AutoSize = true, Anchor = AnchorStyles.Right };
            save.Click += (_, __) =>
            {
                var value = new BotSettings { Token = token.Text.Trim(), Chat = channel.Text.Trim() };
                if (!value.Configured && (value.Token.Length > 0 || value.Chat.Length > 0))
                {
                    MessageBox.Show(this, "Проверьте токен бота и ID канала.", "Telegram");
                    return;
                }
                Value = value;
                DialogResult = DialogResult.OK;
                Close();
            };
            layout.Controls.Add(save, 1, 3);
            AcceptButton = save;
            Controls.Add(layout);
        }
    }
}
