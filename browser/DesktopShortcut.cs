using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;

namespace ArchiveBrowser
{
    internal static class DesktopShortcut
    {
        private const string AppName = "34archive";
        private const int RawPath = 4;
        private static readonly Guid ShellLink = new Guid("00021401-0000-0000-C000-000000000046");

        public static int Create(string executable, string icon, string desktop)
        {
            if (string.IsNullOrEmpty(desktop) || !Directory.Exists(desktop) ||
                !string.Equals(Path.GetFileName(executable), AppName + ".exe", StringComparison.OrdinalIgnoreCase) ||
                !File.Exists(executable) || !File.Exists(icon))
                return 3;

            string path = Path.Combine(desktop, AppName + ".lnk");
            var link = MakeLink();
            try
            {
                var file = (IPersistFile)link;
                if (File.Exists(path))
                {
                    file.Load(path, 0);
                    string oldTarget = ReadTarget(link);
                    if (!string.Equals(Path.GetFileName(oldTarget), AppName + ".exe", StringComparison.OrdinalIgnoreCase))
                        return 2;
                }
                link.SetPath(executable);
                link.SetWorkingDirectory(Path.GetDirectoryName(executable));
                link.SetIconLocation(icon, 0);
                link.SetDescription(AppName);
                file.Save(path, true);
                return 0;
            }
            finally
            {
                Marshal.ReleaseComObject(link);
            }
        }

        private static IShellLinkW MakeLink() => (IShellLinkW)Activator.CreateInstance(Type.GetTypeFromCLSID(ShellLink, true));

        private static string ReadTarget(IShellLinkW link)
        {
            var target = new StringBuilder(32768);
            link.GetPath(target, target.Capacity, IntPtr.Zero, RawPath);
            return target.ToString();
        }

        internal static void Verify(string root, string fixture)
        {
            string desktop = Directory.CreateDirectory(Path.Combine(root, "Рабочий стол (тест)")).FullName;
            string previous = Path.Combine(Directory.CreateDirectory(Path.Combine(root, "v1.8.6")).FullName, AppName + ".exe");
            string current = Path.Combine(Directory.CreateDirectory(Path.Combine(root, "v1.8.7")).FullName, AppName + ".exe");
            File.Copy(fixture, previous);
            File.Copy(fixture, current);
            string icon = Path.Combine(root, "Значок.ico");
            using (var picture = System.Drawing.Icon.ExtractAssociatedIcon(fixture))
            using (var output = File.Create(icon))
                picture.Save(output);
            if (Create(previous, icon, desktop) != 0 || Create(current, icon, desktop) != 0)
                throw new InvalidOperationException("Windows did not create and refresh the desktop shortcut.");
            var link = MakeLink();
            try
            {
                ((IPersistFile)link).Load(Path.Combine(desktop, AppName + ".lnk"), 0);
                var recordedIcon = new StringBuilder(32768);
                link.GetIconLocation(recordedIcon, recordedIcon.Capacity, out int index);
                if (!string.Equals(ReadTarget(link), current, StringComparison.OrdinalIgnoreCase) ||
                    !string.Equals(recordedIcon.ToString(), icon, StringComparison.OrdinalIgnoreCase) || index != 0)
                    throw new InvalidOperationException("The shortcut did not save the revised executable and icon paths.");
            }
            finally
            {
                Marshal.ReleaseComObject(link);
            }
        }

        [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        [Guid("000214F9-0000-0000-C000-000000000046")]
        private interface IShellLinkW
        {
            void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int capacity, IntPtr findData, int flags);
            void GetIDList(out IntPtr idList);
            void SetIDList(IntPtr idList);
            void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder description, int capacity);
            void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string description);
            void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder directory, int capacity);
            void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string directory);
            void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder arguments, int capacity);
            void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string arguments);
            void GetHotkey(out short hotkey);
            void SetHotkey(short hotkey);
            void GetShowCmd(out int command);
            void SetShowCmd(int command);
            void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int capacity, out int index);
            void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string file, int index);
            void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, int reserved);
            void Resolve(IntPtr window, int flags);
            void SetPath([MarshalAs(UnmanagedType.LPWStr)] string path);
        }
    }
}
