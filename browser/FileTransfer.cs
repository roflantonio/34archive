using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

namespace ArchiveBrowser
{
    internal enum TransferState
    {
        Waiting, Running, Complete, Skipped, Failed
    }

    internal sealed class TransferProgress
    {
        private long bytes;
        private long total = -1;
        public long Bytes => Interlocked.Read(ref bytes);
        public long Total => Interlocked.Read(ref total);
        public volatile TransferState State;

        public void Start(long? length)
        {
            Interlocked.Exchange(ref total, length ?? -1);
            State = TransferState.Running;
        }

        public void Advance(int count) => Interlocked.Add(ref bytes, count);
    }

    // The Telegram request reads bytes already written by the single site download.
    // Both handles share deletion so the completed file can appear in the album
    // while Telegram is still consuming it.
    internal sealed class FileTransfer : IDisposable
    {
        private const int BufferSize = 128 * 1024;
        private const FileShare Sharing = FileShare.ReadWrite | FileShare.Delete;
        private readonly FileStream writer;
        private readonly FileStream reader;
        private readonly object sync = new object();
        private TaskCompletionSource<bool> changed = Signal();
        private long available;
        private bool complete;
        private bool failed;

        public FileTransfer(string partialPath)
        {
            writer = new FileStream(partialPath, FileMode.CreateNew, FileAccess.Write, Sharing, BufferSize, true);
            try
            {
                reader = new FileStream(partialPath, FileMode.Open, FileAccess.Read, Sharing, BufferSize, true);
            }
            catch
            {
                writer.Dispose();
                throw;
            }
        }

        public async Task Save(Stream source, long? total, string path, DateTimeOffset clickedAt,
                               TransferProgress progress, CancellationToken stop)
        {
            progress.Start(total);
            try
            {
                long saved = 0;
                using (writer)
                {
                    var buffer = new byte[BufferSize];
                    int count;
                    while ((count = await source.ReadAsync(buffer, 0, buffer.Length, stop).ConfigureAwait(false)) != 0)
                    {
                        await writer.WriteAsync(buffer, 0, count, stop).ConfigureAwait(false);
                        await writer.FlushAsync(stop).ConfigureAwait(false);
                        saved += count;
                        progress.Advance(count);
                        lock (sync)
                        {
                            available = saved;
                            NotifyReader();
                        }
                    }
                }
                if (saved == 0 || (total.HasValue && saved != total.Value))
                    throw new InvalidDataException("Источник вернул неполный или пустой файл.");
                File.SetCreationTimeUtc(writer.Name, clickedAt.UtcDateTime);
                File.Move(writer.Name, path);
                progress.State = TransferState.Complete;
            }
            catch
            {
                progress.State = TransferState.Failed;
                throw;
            }
            finally
            {
                lock (sync)
                {
                    failed = progress.State == TransferState.Failed;
                    complete = true;
                    NotifyReader();
                }
            }
        }

        public async Task<int> Read(byte[] buffer, int count, CancellationToken stop)
        {
            int ready;
            while (true)
            {
                stop.ThrowIfCancellationRequested();
                Task update;
                lock (sync)
                {
                    if (failed)
                        throw new IOException("Скачивание файла прервалось.");
                    long unread = available - reader.Position;
                    if (unread > 0)
                    {
                        ready = (int)Math.Min(count, unread);
                        break;
                    }
                    if (complete)
                        return 0;
                    update = changed.Task;
                }
                var cancelled = Signal();
                using (stop.Register(() => cancelled.TrySetCanceled()))
                    await (await Task.WhenAny(update, cancelled.Task).ConfigureAwait(false)).ConfigureAwait(false);
            }
            int read = await reader.ReadAsync(buffer, 0, ready, stop).ConfigureAwait(false);
            if (read == 0)
                throw new IOException("Не удалось прочитать скачанную часть файла.");
            return read;
        }

        private static TaskCompletionSource<bool> Signal() =>
            new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);

        private void NotifyReader()
        {
            var previous = changed;
            changed = Signal();
            previous.SetResult(true);
        }

        public void Dispose()
        {
            reader.Dispose();
            writer.Dispose();
        }
    }
}
