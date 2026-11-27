using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace ArchiveBrowser
{
    public sealed class TabData
    {
        public string Address { get; set; } = BrowserPolicy.Home;
        public string Title { get; set; } = "";
        public string Feed { get; set; } = "";
        public List<string> Back { get; set; } = new List<string>();
        public List<string> Forward { get; set; } = new List<string>();
    }

    public sealed class TabGroup
    {
        public string Name { get; set; } = "Основные";
        public int ActiveTab { get; set; }
        public List<TabData> Tabs { get; set; } = new List<TabData>();
    }

    public sealed class WorkspaceData
    {
        public int ActiveGroup { get; set; }
        public List<long> Viewed { get; set; } = new List<long>();
        public List<long> Saved { get; set; } = new List<long>();
        public List<TabGroup> Groups { get; set; } = new List<TabGroup>();

        public void Normalize()
        {
            if (Groups == null)
                Groups = new List<TabGroup>();
            Groups = Groups.Where(item => item != null).ToList();
            if (Groups.Count == 0)
                Groups.Add(new TabGroup());
            Viewed = Viewed ?? new List<long>();
            Saved = Saved ?? new List<long>();
            ActiveGroup = Math.Max(0, Math.Min(Groups.Count - 1, ActiveGroup));
            foreach (TabGroup group in Groups)
            {
                if (string.IsNullOrWhiteSpace(group.Name))
                    group.Name = "Группа";
                if (group.Tabs == null)
                    group.Tabs = new List<TabData>();
                group.Tabs = group.Tabs.Where(tab => tab != null && BrowserPolicy.CanLoad(tab.Address)).ToList();
                foreach (TabData tab in group.Tabs)
                {
                    tab.Back = (tab.Back ?? new List<string>()).Where(url => BrowserPolicy.CanLoad(url)).ToList();
                    tab.Forward = (tab.Forward ?? new List<string>()).Where(url => BrowserPolicy.CanLoad(url)).ToList();
                }
                group.ActiveTab = Math.Max(0, Math.Min(group.Tabs.Count - 1, group.ActiveTab));
            }
        }
    }

    public sealed class BotSettings
    {
        public string Token { get; set; } = "";
        public string Chat { get; set; } = "";

        public bool Configured =>
            Regex.IsMatch(Token ?? "", @"\A[0-9]+:[A-Za-z0-9_-]{18,}\z") &&
            Regex.IsMatch(Chat ?? "", @"\A(?:-?[0-9]+|@[A-Za-z0-9_]{3,})\z");
    }

    internal sealed class BrowserStorage
    {
        private readonly string directory;
        public static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
        private string TabsPath => Path.Combine(directory, "tabs.json");
        private string SecretsPath => Path.Combine(directory, "telegram.bin");
        public string Profile => Path.Combine(directory, "webview");

        public BrowserStorage(string directory)
        {
            this.directory = directory;
            Directory.CreateDirectory(directory);
        }

        public WorkspaceData ReadWorkspace()
        {
            WorkspaceData state = null;
            try
            {
                if (File.Exists(TabsPath))
                    state = Json.Deserialize<WorkspaceData>(File.ReadAllText(TabsPath));
            }
            catch (Exception error) when (error is IOException || error is ArgumentException || error is InvalidOperationException)
            {
                // A malformed preference file can be replaced on the next saved change.
            }
            state = state ?? new WorkspaceData();
            state.Normalize();
            return state;
        }

        public void SaveWorkspace(WorkspaceData state)
        {
            Atomic(TabsPath, Encoding.UTF8.GetBytes(Json.Serialize(state)));
        }

        public BotSettings ReadBot()
        {
            try
            {
                if (!File.Exists(SecretsPath))
                    return new BotSettings();
                byte[] clear = ProtectedData.Unprotect(File.ReadAllBytes(SecretsPath), null, DataProtectionScope.CurrentUser);
                return Json.Deserialize<BotSettings>(Encoding.UTF8.GetString(clear)) ?? new BotSettings();
            }
            catch (Exception error) when (error is IOException || error is CryptographicException ||
                                          error is ArgumentException || error is InvalidOperationException)
            {
                return new BotSettings();
            }
        }

        public void SaveBot(BotSettings bot)
        {
            if (!bot.Configured)
            {
                File.Delete(SecretsPath);
                return;
            }
            byte[] clear = Encoding.UTF8.GetBytes(Json.Serialize(bot));
            Atomic(SecretsPath, ProtectedData.Protect(clear, null, DataProtectionScope.CurrentUser));
            Array.Clear(clear, 0, clear.Length);
        }

        public static void Atomic(string path, byte[] content)
        {
            string temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllBytes(temporary, content);
                if (File.Exists(path))
                    File.Replace(temporary, path, null);
                else
                    File.Move(temporary, path);
            }
            finally
            {
                if (File.Exists(temporary))
                    File.Delete(temporary);
            }
        }
    }
}
