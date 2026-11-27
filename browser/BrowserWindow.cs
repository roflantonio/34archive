using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace ArchiveBrowser
{
    public sealed class UiCommand
    {
        public string Action { get; set; }
        public string Value { get; set; }
        public int Index { get; set; }
    }

    internal sealed class BrowserWindow : Form
    {
        private const string LocalHost = "browser.34archive.invalid";
        private const string StartPage = "https://" + LocalHost + "/index.html";
        private readonly WebView2 web = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = Color.FromArgb(15, 21, 34) };
        private readonly BrowserStorage storage;
        private readonly WorkspaceData workspace;
        private readonly Rule34Client site = new Rule34Client();
        private readonly TelegramUploader botClient = new TelegramUploader();
        private readonly CancellationTokenSource shutdown = new CancellationTokenSource();
        private readonly Dictionary<string, SitePage> pages = new Dictionary<string, SitePage>();
        private readonly Collection collection;
        private readonly bool smoke;
        private readonly IntPtr parent;
        private DockedWindow docking;
        private Rule34Settings api;
        private CancellationTokenSource pending;
        private SitePage active;
        private bool collecting;
        private bool closing;
        public int TestStatus { get; private set; } = 1;

        private TabGroup Group => workspace.Groups[workspace.ActiveGroup];
        private TabData Tab => Group.Tabs[Group.ActiveTab];

        public BrowserWindow(string directory, string archive, bool smoke, IntPtr parent)
        {
            this.smoke = smoke;
            this.parent = parent;
            storage = new BrowserStorage(directory);
            api = smoke ? new Rule34Settings() :
                storage.PrepareRule34(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "personal-api.json"));
            workspace = storage.ReadWorkspace();
            collection = new Collection(archive, site, botClient);
            EnsureTab();
            Text = "34archive — браузер";
            ClientSize = new Size(1210, 820);
            MinimumSize = parent == IntPtr.Zero ? new Size(820, 620) : Size.Empty;
            BackColor = Color.FromArgb(15, 21, 34);
            StartPosition = parent == IntPtr.Zero ? FormStartPosition.CenterScreen : FormStartPosition.Manual;
            if (parent != IntPtr.Zero)
            {
                FormBorderStyle = FormBorderStyle.None;
                ShowInTaskbar = false;
            }
            Controls.Add(web);
            Shown += async (_, __) => await Initialize();
        }

        private static bool Local(string address)
        {
            return Uri.TryCreate(address, UriKind.Absolute, out Uri url) && url.Scheme == "https" &&
                url.Host == LocalHost && url.UserInfo.Length == 0 && url.IsDefaultPort;
        }

        private async Task Initialize()
        {
            try
            {
                if (parent != IntPtr.Zero)
                    docking = new DockedWindow(this, parent);
                string options = "--disable-background-networking --disable-sync --disable-extensions " +
                    "--host-resolver-rules=\"MAP * ~NOTFOUND, EXCLUDE rule34.xxx, EXCLUDE *.rule34.xxx, EXCLUDE " + LocalHost + "\"";
                var environment = await CoreWebView2Environment.CreateAsync(
                    userDataFolder: storage.Profile, options: new CoreWebView2EnvironmentOptions(options));
                await web.EnsureCoreWebView2Async(environment);
                CoreWebView2 core = web.CoreWebView2;
                core.Settings.AreDevToolsEnabled = false;
                core.Settings.AreDefaultContextMenusEnabled = false;
                core.Settings.IsStatusBarEnabled = false;
                core.Settings.IsSwipeNavigationEnabled = false;
                string content = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "web");
                if (!File.Exists(Path.Combine(content, "index.html")))
                    throw new FileNotFoundException("Не найдены файлы интерфейса браузера.");
                core.SetVirtualHostNameToFolderMapping(LocalHost, content, CoreWebView2HostResourceAccessKind.DenyCors);
                core.NavigationStarting += (_, args) => args.Cancel = !Local(args.Uri);
                core.FrameNavigationStarting += (_, args) => args.Cancel = true;
                core.NewWindowRequested += (_, args) => args.Handled = true;
                core.DownloadStarting += (_, args) => { args.Cancel = true; args.Handled = true; };
                core.LaunchingExternalUriScheme += (_, args) => args.Cancel = true;
                core.PermissionRequested += (_, args) => args.State = CoreWebView2PermissionState.Deny;
                core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All,
                    CoreWebView2WebResourceRequestSourceKinds.All);
                core.WebResourceRequested += (_, args) =>
                {
                    if (Local(args.Request.Uri))
                        return;
                    bool mediaRequest = args.ResourceContext == CoreWebView2WebResourceContext.Image ||
                        args.ResourceContext == CoreWebView2WebResourceContext.Media;
                    if (!smoke && mediaRequest && BrowserPolicy.MediaExtension(args.Request.Uri) != null)
                    {
                        args.Request.Headers.SetHeader("Referer", BrowserPolicy.Home);
                        return;
                    }
                    args.Response = environment.CreateWebResourceResponse(null, 403, "Blocked", "");
                };
                core.WebMessageReceived += OnMessage;
                core.Navigate(StartPage);
            }
            catch (Exception error)
            {
                if (!smoke)
                    MessageBox.Show(this,
                        "Для браузера нужен Microsoft Edge WebView2 Runtime.\n\n" + error.Message,
                        "34archive", MessageBoxButtons.OK, MessageBoxIcon.Error);
                else
                    File.WriteAllText(Path.Combine(Path.GetTempPath(), "34archive-browser-test.log"), error.ToString());
                Close();
            }
        }

        private async void OnMessage(object sender, CoreWebView2WebMessageReceivedEventArgs args)
        {
            if (!Local(args.Source) || closing)
                return;
            try
            {
                UiCommand input = BrowserStorage.Json.Deserialize<UiCommand>(args.WebMessageAsJson);
                if (input == null)
                    return;
                switch (input.Action)
                {
                    case "ready":
                        PublishWorkspace();
                        if (smoke)
                        {
                            SitePage sample = Rule34Client.Parse(BrowserPolicy.Home, Tests.Feed);
                            Send(new { type = "page", data = sample, smoke = true });
                            return;
                        }
                        await LoadCurrent();
                        break;
                    case "smoke-confirm":
                        if (smoke)
                        {
                            TestStatus = input.Value == "1" ? 0 : 1;
                            Close();
                        }
                        break;
                    case "newTab":
                        Group.Tabs.Add(new TabData());
                        Group.ActiveTab = Group.Tabs.Count - 1;
                        await UpdateWorkspace();
                        break;
                    case "tab":
                        if (input.Index >= 0 && input.Index < Group.Tabs.Count && input.Index != Group.ActiveTab)
                        {
                            Group.ActiveTab = input.Index;
                            await UpdateWorkspace();
                        }
                        break;
                    case "closeTab":
                        if (Group.Tabs.Count > 0)
                        {
                            Group.Tabs.RemoveAt(Group.ActiveTab);
                            EnsureTab();
                            await UpdateWorkspace();
                        }
                        break;
                    case "group":
                        if (ValidGroup(input.Index) && input.Index != workspace.ActiveGroup)
                        {
                            workspace.ActiveGroup = input.Index;
                            EnsureTab();
                            await UpdateWorkspace();
                        }
                        break;
                    case "newGroup":
                        string name = input.Value?.Trim();
                        if (string.IsNullOrEmpty(name) || name.Length > 42)
                            break;
                        if (workspace.Groups.Any(item => string.Equals(item.Name, name, StringComparison.OrdinalIgnoreCase)))
                        {
                            Status("Группа с этим именем уже есть.");
                            break;
                        }
                        workspace.Groups.Add(new TabGroup { Name = name });
                        workspace.ActiveGroup = workspace.Groups.Count - 1;
                        EnsureTab();
                        await UpdateWorkspace();
                        break;
                    case "moveTab":
                        if (ValidGroup(input.Index) && input.Index != workspace.ActiveGroup)
                        {
                            TabData moved = Tab;
                            Group.Tabs.RemoveAt(Group.ActiveTab);
                            EnsureTab();
                            workspace.ActiveGroup = input.Index;
                            Group.Tabs.Add(moved);
                            Group.ActiveTab = Group.Tabs.Count - 1;
                            await UpdateWorkspace();
                        }
                        break;
                    case "address":
                        string destination = Rule34Client.NormalizePage(input.Value);
                        if (destination == null)
                            Status("Укажите HTTPS-адрес ленты, публикации или медиа Rule34.");
                        else
                            await Navigate(destination);
                        break;
                    case "search":
                        if ((input.Value ?? "").Length <= 600)
                            await Navigate(Rule34Client.SearchUrl(input.Value));
                        break;
                    case "home":
                        await Navigate(BrowserPolicy.Home);
                        break;
                    case "reload":
                        await LoadCurrent(refresh: true);
                        break;
                    case "back":
                        await History(Tab.Back, Tab.Forward);
                        break;
                    case "forward":
                        await History(Tab.Forward, Tab.Back);
                        break;
                    case "collect":
                        await Collect();
                        break;
                    case "api":
                        using (var dialog = new Rule34Dialog(api))
                            if (dialog.ShowDialog(this) == DialogResult.OK)
                            {
                                storage.SaveRule34(dialog.Value);
                                api = dialog.Value;
                                pages.Clear();
                                await LoadCurrent(refresh: true);
                            }
                        break;
                    case "settings":
                        using (var dialog = new BotDialog(storage.ReadBot()))
                            if (dialog.ShowDialog(this) == DialogResult.OK)
                            {
                                storage.SaveBot(dialog.Value);
                                Status(dialog.Value.Configured ? "Настройки Telegram сохранены." : "Включено сохранение на ПК.");
                            }
                        break;
                    case "album":
                        if (Directory.Exists(collection.PendingPath))
                            Process.Start("explorer.exe", "\""+collection.PendingPath+"\"");
                        else
                            Status("Альбом появится после первого локального сохранения без подтверждения Telegram.");
                        break;
                }
            }
            catch (OperationCanceledException)
            {
                if (!closing)
                    Status("Запрос отменён.");
            }
            catch (Exception error) when (error is InvalidOperationException || error is ArgumentException ||
                                          error is IOException || error is UnauthorizedAccessException ||
                                          error is InvalidDataException || error is CryptographicException)
            {
                if (!closing)
                    Status("Операция не выполнена. " + error.Message);
            }
        }

        private bool ValidGroup(int index) => index >= 0 && index < workspace.Groups.Count;

        private void EnsureTab()
        {
            if (Group.Tabs.Count == 0)
                Group.Tabs.Add(new TabData());
            Group.ActiveTab = Math.Max(0, Math.Min(Group.ActiveTab, Group.Tabs.Count - 1));
        }

        private async Task Navigate(string address)
        {
            if (address != Tab.Address)
            {
                Push(Tab.Back, Tab.Address);
                Tab.Forward.Clear();
                Tab.Address = address;
            }
            await UpdateWorkspace();
        }

        private async Task History(System.Collections.Generic.List<string> from, System.Collections.Generic.List<string> to)
        {
            if (from.Count == 0)
                return;
            Push(to, Tab.Address);
            Tab.Address = from[from.Count - 1];
            from.RemoveAt(from.Count - 1);
            await UpdateWorkspace();
        }

        private static void Push(System.Collections.Generic.List<string> history, string address)
        {
            history.Add(address);
            if (history.Count > 60)
                history.RemoveAt(0);
        }

        private async Task UpdateWorkspace()
        {
            storage.SaveWorkspace(workspace);
            PublishWorkspace();
            await LoadCurrent();
        }

        private async Task LoadCurrent(bool refresh = false)
        {
            pending?.Cancel();
            var request = CancellationTokenSource.CreateLinkedTokenSource(shutdown.Token);
            pending = request;
            TabData tab = Tab;
            string destination = tab.Address;
            active = null;
            try
            {
                SitePage page;
                if (refresh || !pages.TryGetValue(destination, out page))
                {
                    Send(new { type = "loading", address = destination });
                    page = await site.Load(destination, request.Token, api);
                    if (!request.IsCancellationRequested)
                    {
                        if (pages.Count >= 32 && !pages.ContainsKey(destination))
                            pages.Remove(pages.Keys.First());
                        pages[destination] = page;
                    }
                }
                if (request.IsCancellationRequested || closing)
                    return;
                if (page.Kind == "feed")
                    tab.Feed = destination;
                if (page.Id > 0 && !workspace.Viewed.Contains(page.Id))
                    workspace.Viewed.Add(page.Id);
                tab.Title = page.Id > 0 ? "Пост " + page.Id : page.Kind == "post" ? "Медиа" :
                    string.IsNullOrWhiteSpace(page.Search) ? "Лента" : page.Search;
                active = page;
                foreach (PageCard card in page.Cards)
                {
                    card.Viewed = workspace.Viewed.Contains(card.Id);
                    card.Saved = workspace.Saved.Contains(card.Id);
                }
                storage.SaveWorkspace(workspace);
                PublishWorkspace();
                Send(new { type = "page", data = page });
            }
            catch (Exception error) when (error is HttpRequestException || error is OperationCanceledException ||
                                          error is InvalidDataException)
            {
                if (!request.IsCancellationRequested && !closing)
                    Send(new { type = "error", message = error is InvalidDataException ? error.Message :
                        "Источник временно недоступен. Попробуйте обновить.", connect = !api.Configured });
            }
            finally
            {
                if (ReferenceEquals(pending, request))
                    pending = null;
                request.Dispose();
            }
        }

        private async Task Collect()
        {
            if (collecting || active?.Kind != "post" || active.Media == null)
                return;
            collecting = true;
            SitePage post = active;
            TabData tab = Tab;
            Send(new { type = "collecting", value = true });
            try
            {
                string result = await collection.Add(post, storage.ReadBot(), Status, shutdown.Token);
                if (closing)
                    return;
                if (post.Id > 0 && !workspace.Saved.Contains(post.Id))
                    workspace.Saved.Add(post.Id);
                storage.SaveWorkspace(workspace);
                PublishWorkspace();
                if (ReferenceEquals(tab, Tab) && ReferenceEquals(post, active) && BrowserPolicy.IsFeed(tab.Feed))
                    await Navigate(tab.Feed);
                Status(result);
            }
            catch (HttpRequestException)
            {
                if (!closing)
                    Status("Медиафайл временно недоступен. Коллекция не изменилась.");
            }
            finally
            {
                collecting = false;
                if (closing)
                    Close();
                else
                    Send(new { type = "collecting", value = false });
            }
        }

        private void PublishWorkspace()
        {
            Send(new
            {
                type = "workspace",
                group = workspace.ActiveGroup,
                tab = Group.ActiveTab,
                groups = workspace.Groups.Select(item => item.Name).ToArray(),
                tabs = Group.Tabs.Select(item => new
                {
                    title = string.IsNullOrWhiteSpace(item.Title) ? "Новая вкладка" : item.Title,
                    address = item.Address,
                }).ToArray(),
                back = Tab.Back.Count > 0,
                forward = Tab.Forward.Count > 0,
                viewed = workspace.Viewed.Count,
                saved = workspace.Saved.Count,
                connected = api.Configured,
            });
        }

        private void Status(string value) => Send(new { type = "status", message = value });

        private void Send(object message)
        {
            if (!closing && web.CoreWebView2 != null)
                web.CoreWebView2.PostWebMessageAsJson(BrowserStorage.Json.Serialize(message));
        }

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
            site.Dispose();
            botClient.Dispose();
            base.OnFormClosed(e);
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
            ClientSize = new Size(535, 188);
            StartPosition = FormStartPosition.CenterParent;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            token.Text = settings.Token;
            channel.Text = settings.Chat;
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
