using System;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace ArchiveBrowser
{
    // The archive hosts the web view in a native child window on Windows.
    internal sealed class DockedWindow : IDisposable
    {
        private const int WindowStyle = -16;
        private const long Child = 0x40000000L;
        private const long Popup = 0x80000000L;
        private const long ClipChildren = 0x02000000L;
        private const long ClipSiblings = 0x04000000L;
        private const uint NoZOrder = 0x0004;
        private const uint NoActivate = 0x0010;
        private const uint FrameChanged = 0x0020;
        private readonly IntPtr parent;
        private readonly Form window;
        private readonly Timer sizing;
        private int width = -1;
        private int height = -1;

        public DockedWindow(Form window, IntPtr parent)
        {
            this.parent = parent;
            this.window = window;
            if (!IsWindow(parent))
                throw new InvalidOperationException("Панель браузера уже закрыта.");

            IntPtr handle = window.Handle;
            long style = (GetWindowLongPtr(handle, WindowStyle).ToInt64() & ~Popup) | Child | ClipChildren | ClipSiblings;
            SetWindowLongPtr(handle, WindowStyle, new IntPtr(style));
            SetParent(handle, parent);
            if (GetParent(handle) != parent)
                throw new InvalidOperationException("Не удалось разместить браузер в главном окне.");
            Resize(FrameChanged);

            sizing = new Timer { Interval = 120 };
            sizing.Tick += (_, __) =>
            {
                if (!IsWindow(parent))
                {
                    sizing.Stop();
                    window.Close();
                }
                else
                    Resize(0);
            };
            sizing.Start();
        }

        private void Resize(uint flags)
        {
            if (!GetClientRect(parent, out Rect bounds))
                return;
            int newWidth = Math.Max(1, bounds.Right);
            int newHeight = Math.Max(1, bounds.Bottom);
            if (newWidth == width && newHeight == height)
                return;
            width = newWidth;
            height = newHeight;
            SetWindowPos(window.Handle, IntPtr.Zero, 0, 0, width, height, NoActivate | NoZOrder | flags);
        }

        public void Dispose() => sizing.Dispose();

        [StructLayout(LayoutKind.Sequential)]
        private struct Rect
        {
            public int Left, Top, Right, Bottom;
        }

        [DllImport("user32.dll", SetLastError = true)]
        private static extern IntPtr SetParent(IntPtr child, IntPtr parent);

        [DllImport("user32.dll")]
        private static extern IntPtr GetParent(IntPtr child);

        [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")]
        private static extern IntPtr GetWindowLongPtr(IntPtr hwnd, int index);

        [DllImport("user32.dll", EntryPoint = "SetWindowLongPtrW")]
        private static extern IntPtr SetWindowLongPtr(IntPtr hwnd, int index, IntPtr value);

        [DllImport("user32.dll")]
        private static extern bool IsWindow(IntPtr hwnd);

        [DllImport("user32.dll")]
        private static extern bool GetClientRect(IntPtr hwnd, out Rect rect);

        [DllImport("user32.dll")]
        private static extern bool SetWindowPos(IntPtr hwnd, IntPtr after, int x, int y, int width, int height, uint flags);
    }
}
