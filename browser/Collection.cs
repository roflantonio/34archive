using System;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace ArchiveBrowser
{
    internal sealed class TelegramReply
    {
        public bool ok { get; set; }
        public int error_code { get; set; }
        public TelegramParameters parameters { get; set; }
    }

    internal sealed class TelegramParameters
    {
        public int retry_after { get; set; }
    }

    internal sealed class TelegramUploader : IDisposable
    {
        private readonly HttpClient http;

        public TelegramUploader(HttpMessageHandler handler = null)
        {
            http = new HttpClient(handler ?? new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false })
            {
                Timeout = TimeSpan.FromMinutes(4)
            };
        }

        public async Task<string> Send(BotSettings settings, string path, string caption, CancellationToken stop)
        {
            if (!settings.Configured)
                return "Настройте бота, чтобы отправлять файлы в Telegram.";

            string extension = Path.GetExtension(path).ToLowerInvariant();
            string field = extension == ".mp4" ? "video" : extension == ".gif" ? "animation" :
                extension == ".jpg" || extension == ".jpeg" || extension == ".png" ? "photo" : "document";
            long maxSize = (field == "photo" ? 10L : 50L) * 1024 * 1024;
            if (new FileInfo(path).Length > maxSize)
                return "Файл превышает допустимый размер для этого типа отправки через Bot API.";

            string method = "send" + char.ToUpperInvariant(field[0]) + field.Substring(1);
            var url = new Uri("https://api.telegram.org/bot" + settings.Token + "/" + method);
            using (var request = new HttpRequestMessage(HttpMethod.Post, url))
            using (var form = new MultipartFormDataContent())
            using (var file = File.OpenRead(path))
            {
                form.Add(new StringContent(settings.Chat), "chat_id");
                if (!string.IsNullOrEmpty(caption))
                    form.Add(new StringContent(caption), "caption");
                var payload = new StreamContent(file);
                payload.Headers.ContentType = new MediaTypeHeaderValue("application/octet-stream");
                form.Add(payload, field, Path.GetFileName(path));
                request.Content = form;
                try
                {
                    using (HttpResponseMessage result = await http.SendAsync(request, stop))
                    {
                        TelegramReply reply = null;
                        try
                        {
                            reply = BrowserStorage.Json.Deserialize<TelegramReply>(await result.Content.ReadAsStringAsync());
                        }
                        catch (Exception error) when (error is ArgumentException || error is InvalidOperationException)
                        {
                            // Use the HTTP status when the Bot API has no JSON response.
                        }
                        if (result.IsSuccessStatusCode && reply?.ok == true)
                            return null;
                        int code = reply?.error_code > 0 ? reply.error_code : (int)result.StatusCode;
                        if (code == 429 && reply?.parameters?.retry_after > 0)
                            return $"Лимит Telegram. Повторить можно через {reply.parameters.retry_after} с.";
                        if (code == 401)
                            return "Telegram отклонил токен бота.";
                        if (code == 403)
                            return "У бота нет доступа к каналу.";
                        return $"Telegram не подтвердил отправку (код {code}).";
                    }
                }
                catch (Exception error) when (error is HttpRequestException || error is TaskCanceledException)
                {
                    return "Telegram не подтвердил отправку.";
                }
            }
        }

        public void Dispose() => http.Dispose();
    }

    internal sealed class Collection
    {
        public const string MainFolder = "Канал Rule34";
        public const string PendingFolder = "Канал Rule34 — Нету в ТГК";
        private readonly string root;
        private readonly Rule34Client site;
        private readonly TelegramUploader uploader;
        public string PendingPath => Path.Combine(root, PendingFolder);

        public Collection(string root, Rule34Client site, TelegramUploader uploader)
        {
            this.root = Path.GetFullPath(root);
            this.site = site;
            this.uploader = uploader;
        }

        private static string SafeFolder(string parent, string name)
        {
            string result = Path.Combine(parent, name);
            Directory.CreateDirectory(result);
            if ((File.GetAttributes(result) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Папка коллекции указывает за пределы архива.");
            return result;
        }

        public async Task<string> Add(SitePage post, BotSettings bot, Action<string> status, CancellationToken stop)
        {
            string extension = BrowserPolicy.MediaExtension(post.Media);
            if (extension == null)
                throw new InvalidDataException("Медиафайл вне разрешённого источника.");

            Directory.CreateDirectory(root);
            if ((File.GetAttributes(root) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Папка архива указывает за пределы выбранного пути.");

            string category = extension == ".gif" ? "GIF" : extension == ".mp4" || extension == ".webm"
                ? "Видео" : "Изображения";
            string identity = post.Id.ToString(CultureInfo.InvariantCulture);
            if (post.Id <= 0)
            {
                using (var sha = System.Security.Cryptography.SHA256.Create())
                    identity = BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(post.Media)), 0, 12).Replace("-", "");
            }
            string safeDate = "";
            if (DateTime.TryParseExact(post.Date, "yyyy-MM-dd", CultureInfo.InvariantCulture,
                                      DateTimeStyles.None, out DateTime stamp))
                safeDate = "@" + stamp.ToString("dd-MM-yyyy", CultureInfo.InvariantCulture);
            string name = "post_" + identity + safeDate + extension;

            string pending = SafeFolder(SafeFolder(root, PendingFolder), category);
            string confirmed = SafeFolder(SafeFolder(root, MainFolder), category);
            string store = SafeFolder(root, ".34archive-rule34");
            string key = identity + "-" + extension.TrimStart('.');
            string receipt = Path.Combine(store, key + ".sent");
            string gate = Path.Combine(store, key + ".lock");
            using (var lease = new FileStream(gate, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None))
            {
                string local = Find(pending, identity, extension) ?? Path.Combine(pending, name);
                string done = Find(confirmed, identity, extension);
                if (done != null)
                    return "Файл уже в коллекции и в Telegram.";

                if (!File.Exists(local))
                {
                    status("Сохранение файла на ПК…");
                    string part = Path.Combine(pending, "." + Guid.NewGuid().ToString("N") + ".part");
                    try
                    {
                        await site.Download(post.Media, post.Address, part, stop);
                        File.Move(part, local);
                    }
                    finally
                    {
                        if (File.Exists(part))
                            File.Delete(part);
                    }
                }
                if (!File.Exists(receipt))
                {
                    if (bot.Configured)
                        status("Файл на ПК. Отправка в Telegram…");
                    string problem = await uploader.Send(bot, local, post.Id > 0 ? post.Address : null, stop);
                    if (problem != null)
                        return "Сохранено в «Нету в ТГК». " + problem;
                    BrowserStorage.Atomic(receipt, Encoding.UTF8.GetBytes(DateTime.UtcNow.ToString("O")));
                }
                string final = Path.Combine(confirmed, Path.GetFileName(local));
                File.Move(local, final);
                return "Добавлено в коллекцию и отправлено в Telegram.";
            }
        }

        private static string Find(string folder, string identity, string extension)
        {
            foreach (string path in Directory.EnumerateFiles(folder, "post_" + identity + "*" + extension))
            {
                string name = Path.GetFileNameWithoutExtension(path);
                if (name == "post_" + identity || name.StartsWith("post_" + identity + "@", StringComparison.Ordinal))
                {
                    if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                        throw new IOException("Файл коллекции указывает за пределы архива.");
                    return path;
                }
            }
            return null;
        }
    }
}
