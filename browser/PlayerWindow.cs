using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace ArchiveBrowser
{
    internal sealed class PlayerWindow : Form
    {
        private const string PlayerHost = "player.34archive.invalid";
        private const string Source = "https://" + PlayerHost + "/index.html";
        private readonly WebView2 view;
        private readonly string sourceFile;
        private readonly string ffmpeg;
        private readonly string profile;
        private readonly string tempFolder;
        private readonly bool smoke;
        private string allowedMedia;
        private string mediaPath;
        private DockedWindow dock;
        private Process encoder;
        private bool attemptedConversion;
        private bool closing;
        internal int ExitStatus { get; private set; }

        internal PlayerWindow(string path, string ffmpeg, string profile, bool smoke, IntPtr parent)
        {
            sourceFile = Path.GetFullPath(path);
            if (!File.Exists(sourceFile) || (File.GetAttributes(sourceFile) & FileAttributes.ReparsePoint) != 0)
                throw new FileNotFoundException("Файл для просмотра отсутствует.");
            this.ffmpeg = ffmpeg;
            this.profile = profile;
            this.smoke = smoke;
            ExitStatus = smoke ? 1 : 0;
            tempFolder = Path.Combine(Path.GetTempPath(), "34archive-player-" + Guid.NewGuid().ToString("N"));

            Text = "34archive";
            BackColor = Color.FromArgb(20, 39, 26);
            FormBorderStyle = parent == IntPtr.Zero ? FormBorderStyle.Sizable : FormBorderStyle.None;
            ClientSize = new Size(940, 580);
            ShowInTaskbar = parent == IntPtr.Zero;
            view = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor };
            Controls.Add(view);
            Shown += async (_, __) =>
            {
                try
                {
                    if (parent != IntPtr.Zero)
                        dock = new DockedWindow(this, parent);
                    await Initialize();
                }
                catch (Exception error)
                {
                    Fail(error.ToString());
                }
            };
        }

        private async Task Initialize()
        {
            var options = new CoreWebView2EnvironmentOptions("--autoplay-policy=no-user-gesture-required");
            var environment = await CoreWebView2Environment.CreateAsync(null, profile, options);
            if (closing)
                return;
            await view.EnsureCoreWebView2Async(environment);
            if (closing)
                return;
            var core = view.CoreWebView2;
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.NavigationStarting += (_, args) => args.Cancel = args.Uri != Source;
            core.FrameNavigationStarting += (_, args) => args.Cancel = true;
            core.NewWindowRequested += (_, args) => args.Handled = true;
            core.DownloadStarting += (_, args) => args.Cancel = true;
            core.PermissionRequested += (_, args) => args.State = CoreWebView2PermissionState.Deny;
            core.LaunchingExternalUriScheme += (_, args) => args.Cancel = true;
            core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All,
                                               CoreWebView2WebResourceRequestSourceKinds.All);
            core.WebResourceRequested += (_, args) =>
            {
                string url = args.Request.Uri;
                try
                {
                    if (url == allowedMedia)
                    {
                        args.Response = PlayerMedia.Respond(environment, mediaPath, args.Request);
                        Record($"Media {args.Request.Method} → {args.Response.StatusCode}");
                    }
                    else if (url == Source)
                        args.Response = ReadAsset(environment, "index.html", "text/html");
                    else if (url == "https://" + PlayerHost + "/player.js")
                        args.Response = ReadAsset(environment, "player.js", "text/javascript");
                    else if (url == "https://" + PlayerHost + "/player.css")
                        args.Response = ReadAsset(environment, "player.css", "text/css");
                    else
                        args.Response = environment.CreateWebResourceResponse(null, 403, "Forbidden", "");
                }
                catch (Exception error)
                {
                    Record(error.ToString());
                    args.Response = environment.CreateWebResourceResponse(null, 500, "Local media error", "");
                }
            };
            core.WebMessageReceived += async (_, args) =>
            {
                if (args.Source != Source || closing)
                    return;
                try
                {
                    string message = args.TryGetWebMessageAsString();
                    Record(message);
                    if (message.StartsWith("unsupported:", StringComparison.Ordinal))
                    {
                        if (attemptedConversion)
                            Fail("Этот файл не удалось воспроизвести.");
                        else
                            await ConvertAndLoad();
                        return;
                    }
                    switch (message)
                    {
                        case "ready":
                            if (Path.GetExtension(sourceFile).Equals(".gif", StringComparison.OrdinalIgnoreCase))
                                await ConvertAndLoad();
                            else
                                LoadMedia(sourceFile);
                            break;
                        case "played" when smoke:
                            ExitStatus = 0;
                            BeginInvoke(new Action(Close));
                            break;
                        case "seek-failed" when smoke:
                            Fail("The embedded player did not seek to the requested time.");
                            break;
                        case "repeat-failed" when smoke:
                            Fail("The embedded player did not toggle repeat.");
                            break;
                    }
                }
                catch (Exception error)
                {
                    Fail(error.ToString());
                }
            };
            core.Navigate(Source);
        }

        private static CoreWebView2WebResourceResponse ReadAsset(CoreWebView2Environment environment, string name,
                                                                 string contentType)
        {
            string path = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "player", name);
            var content = new MemoryStream(File.ReadAllBytes(path));
            return environment.CreateWebResourceResponse(content, 200, "OK", $"Content-Type: {contentType}; charset=utf-8");
        }

        private void Record(string detail)
        {
            if (smoke)
                File.AppendAllText(Path.Combine(Path.GetTempPath(), "34archive-player-test.log"), detail + Environment.NewLine);
        }

        private void LoadMedia(string path)
        {
            mediaPath = path;
            allowedMedia = "https://" + PlayerHost + "/media/" + Guid.NewGuid().ToString("N");
            Send(new { url = allowedMedia, smoke });
        }

        private async Task ConvertAndLoad()
        {
            attemptedConversion = true;
            if (string.IsNullOrEmpty(ffmpeg) || !File.Exists(ffmpeg))
            {
                Fail("Для этого формата нужен FFmpeg из папки media.");
                return;
            }

            Send(new { waiting = "Подготовка файла к воспроизведению…" });
            Directory.CreateDirectory(tempFolder);
            string target = Path.Combine(tempFolder, "playback.webm");
            bool gif = Path.GetExtension(sourceFile).Equals(".gif", StringComparison.OrdinalIgnoreCase);
            string audio = gif ? "-an" : "-c:a libopus -b:a 112k";
            var info = new ProcessStartInfo
            {
                FileName = ffmpeg,
                Arguments = "-hide_banner -loglevel error -nostdin -protocol_whitelist file -i \"" + sourceFile +
                            "\" -map 0:v:0 -map 0:a:0? -sn -vf scale=w=ceil(iw/2)*2:h=ceil(ih/2)*2 " +
                            "-pix_fmt yuv420p -c:v libvpx -deadline realtime -cpu-used 6 -crf 12 -b:v 0 " +
                            "-threads 4 " + audio + " \"" + target + "\"",
                UseShellExecute = false,
                CreateNoWindow = true,
            };
            using (var process = Process.Start(info))
            {
                encoder = process;
                try
                {
                    await Task.Run(() => process.WaitForExit());
                    if (!closing)
                    {
                        if (process.ExitCode == 0 && File.Exists(target))
                            LoadMedia(target);
                        else
                            Fail("Не удалось подготовить этот медиафайл.");
                    }
                }
                finally
                {
                    encoder = null;
                }
            }
        }

        private void Send(object value)
        {
            if (!closing)
                view.CoreWebView2.PostWebMessageAsJson(new JavaScriptSerializer().Serialize(value));
        }

        private void Fail(string detail)
        {
            if (closing)
                return;
            if (smoke)
            {
                Record(detail);
                BeginInvoke(new Action(Close));
            }
            else if (view.CoreWebView2 != null)
                Send(new { error = detail.StartsWith("Этот") || detail.StartsWith("Для") || detail.StartsWith("Не")
                    ? detail : "Не удалось загрузить медиафайл." });
            else
            {
                ExitStatus = 1;
                Close();
            }
        }

        protected override void OnFormClosed(FormClosedEventArgs args)
        {
            closing = true;
            if (encoder != null)
            {
                try
                {
                    if (!encoder.HasExited)
                        encoder.Kill();
                    encoder.WaitForExit(1500);
                }
                catch (InvalidOperationException) { }
                catch (System.ComponentModel.Win32Exception) { }
            }
            dock?.Dispose();
            view.Dispose();
            try { if (Directory.Exists(tempFolder)) Directory.Delete(tempFolder, true); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            base.OnFormClosed(args);
        }
    }
}
