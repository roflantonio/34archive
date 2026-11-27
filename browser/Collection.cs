using System;
using System.Globalization;
using System.IO;
using System.Net;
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

        private const string TooLarge = "Файл превышает допустимый размер для этого типа отправки через Bot API.";

        public async Task<string> Send(BotSettings settings, string path, TransferProgress progress, CancellationToken stop)
        {
            using (var file = File.OpenRead(path))
                return await Send(settings, Path.GetFileName(path), file.Length,
                                  (buffer, count, token) => file.ReadAsync(buffer, 0, count, token), progress, stop);
        }

        public async Task<string> Send(BotSettings settings, string name, long? length,
                                       Func<byte[], int, CancellationToken, Task<int>> read,
                                       TransferProgress progress, CancellationToken stop)
        {
            if (!settings.Configured)
            {
                progress.State = TransferState.Skipped;
                return "Настройте бота, чтобы отправлять файлы в Telegram.";
            }

            string extension = Path.GetExtension(name).ToLowerInvariant();
            string field = extension == ".mp4" ? "video" : extension == ".gif" ? "animation" :
                extension == ".jpg" || extension == ".jpeg" || extension == ".png" ? "photo" : "document";
            long maxSize = (field == "photo" ? 10L : 50L) * 1024 * 1024;
            if (length > maxSize)
            {
                progress.State = TransferState.Failed;
                return TooLarge;
            }

            string method = "send" + char.ToUpperInvariant(field[0]) + field.Substring(1);
            var url = new Uri("https://api.telegram.org/bot" + settings.Token + "/" + method);
            using (var attempt = CancellationTokenSource.CreateLinkedTokenSource(stop))
            using (var request = new HttpRequestMessage(HttpMethod.Post, url))
            using (var form = new MultipartFormDataContent())
            {
                attempt.CancelAfter(http.Timeout);
                form.Add(new StringContent(settings.Chat), "chat_id");
                var payload = new UploadContent(read, length, maxSize, progress, attempt.Token);
                payload.Headers.ContentType = new MediaTypeHeaderValue("application/octet-stream");
                form.Add(payload, field, name);
                request.Content = form;
                if (!length.HasValue)
                    request.Headers.TransferEncodingChunked = true;
                progress.Start(length);
                try
                {
                    using (HttpResponseMessage result = await http.SendAsync(request, attempt.Token))
                    {
                        if (payload.ExceedsLimit)
                            return TooLarge;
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
                        {
                            progress.State = TransferState.Complete;
                            return null;
                        }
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
                catch (Exception error) when (error is HttpRequestException || error is IOException ||
                                              error is OperationCanceledException)
                {
                    return payload.ExceedsLimit ? TooLarge : "Telegram не подтвердил отправку.";
                }
                finally
                {
                    attempt.Cancel();
                    if (progress.State == TransferState.Running)
                        progress.State = TransferState.Failed;
                }
            }
        }

        private sealed class UploadContent : HttpContent
        {
            private readonly Func<byte[], int, CancellationToken, Task<int>> read;
            private readonly long? length;
            private readonly long maximum;
            private readonly TransferProgress progress;
            private readonly CancellationToken stop;
            public volatile bool ExceedsLimit;

            public UploadContent(Func<byte[], int, CancellationToken, Task<int>> read, long? length, long maximum,
                                 TransferProgress progress, CancellationToken stop)
            {
                this.read = read;
                this.length = length;
                this.maximum = maximum;
                this.progress = progress;
                this.stop = stop;
            }

            protected override bool TryComputeLength(out long size)
            {
                size = length.GetValueOrDefault();
                return length.HasValue;
            }

            protected override async Task SerializeToStreamAsync(Stream destination, TransportContext context)
            {
                var buffer = new byte[128 * 1024];
                long sent = 0;
                int count;
                while ((count = await read(buffer, buffer.Length, stop).ConfigureAwait(false)) != 0)
                {
                    sent += count;
                    if (sent > maximum)
                    {
                        ExceedsLimit = true;
                        throw new IOException(TooLarge);
                    }
                    await destination.WriteAsync(buffer, 0, count, stop).ConfigureAwait(false);
                    progress.Advance(count);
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

        public async Task<string> Add(SitePage post, BotSettings bot, DateTimeOffset clickedAt,
                                      TransferProgress download, TransferProgress upload, CancellationToken stop)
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
            string stamp = clickedAt.ToString("dd-MM-yyyy_HH-mm-ss", CultureInfo.InvariantCulture);
            string name = "post_" + identity + "@" + stamp + extension;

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
                {
                    download.State = upload.State = TransferState.Complete;
                    return "Файл уже в коллекции и в Telegram.";
                }

                string problem = null;
                if (!File.Exists(local))
                    problem = await Download(post, bot, clickedAt, local, receipt, download, upload, stop);
                else
                {
                    download.State = TransferState.Complete;
                    if (File.Exists(receipt))
                        upload.State = TransferState.Complete;
                    else
                        problem = Confirm(await uploader.Send(bot, local, upload, stop), receipt);
                }
                if (problem != null)
                    return "Сохранено в «Нету в ТГК». " + problem;
                File.Move(local, Path.Combine(confirmed, Path.GetFileName(local)));
                return "Добавлено в коллекцию и отправлено в Telegram.";
            }
        }

        private async Task<string> Download(SitePage post, BotSettings bot, DateTimeOffset clickedAt, string local,
                                            string receipt, TransferProgress download, TransferProgress upload,
                                            CancellationToken stop)
        {
            string part = Path.Combine(Path.GetDirectoryName(local), "." + Guid.NewGuid().ToString("N") + ".part");
            using (var sourceStop = CancellationTokenSource.CreateLinkedTokenSource(stop))
            {
                sourceStop.CancelAfter(TimeSpan.FromMinutes(4));
                try
                {
                    using (var media = await site.OpenMedia(post.Media, post.Address, sourceStop.Token))
                    using (var source = await media.Content.ReadAsStreamAsync())
                    using (var transfer = new FileTransfer(part))
                    {
                        long? size = media.Content.Headers.ContentLength;
                        Task save = transfer.Save(source, size, local, clickedAt, download, sourceStop.Token);
                        Task<string> send;
                        if (File.Exists(receipt))
                        {
                            upload.State = TransferState.Complete;
                            send = Task.FromResult<string>(null);
                        }
                        else
                            send = Upload(bot, local, receipt, size, transfer, upload, stop);
                        await Task.WhenAll(save, send);
                        return await send;
                    }
                }
                finally
                {
                    if (File.Exists(part))
                        File.Delete(part);
                }
            }
        }

        private async Task<string> Upload(BotSettings bot, string local, string receipt, long? size,
                                          FileTransfer transfer, TransferProgress upload, CancellationToken stop) =>
            Confirm(await uploader.Send(bot, Path.GetFileName(local), size, transfer.Read, upload, stop), receipt);

        private static string Confirm(string problem, string receipt)
        {
            if (problem == null)
                BrowserStorage.Atomic(receipt, Encoding.UTF8.GetBytes(DateTime.UtcNow.ToString("O")));
            return problem;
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
