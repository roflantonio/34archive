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
                foreach (TabData tab in group.Tabs)
                {
                    if (tab == null)
                        continue;
                    tab.Address = Rule34Client.NormalizePage(tab.Address);
                    tab.Feed = Rule34Client.NormalizePage(tab.Feed) ?? "";
                    tab.Back = CleanHistory(tab.Back);
                    tab.Forward = CleanHistory(tab.Forward);
                }
                group.Tabs = group.Tabs.Where(tab => tab?.Address != null).ToList();
                group.ActiveTab = Math.Max(0, Math.Min(group.Tabs.Count - 1, group.ActiveTab));
            }
        }

        private static List<string> CleanHistory(List<string> history) =>
            (history ?? new List<string>()).Select(Rule34Client.NormalizePage).Where(url => url != null).ToList();
    }

    public sealed class BotSettings
    {
        public string Token { get; set; } = "";
        public string Chat { get; set; } = "";

        public bool Configured =>
            Regex.IsMatch(Token ?? "", @"\A[0-9]+:[A-Za-z0-9_-]{18,}\z") &&
            Regex.IsMatch(Chat ?? "", @"\A(?:-?[0-9]+|@[A-Za-z0-9_]{3,})\z");
    }

    public sealed class Rule34Settings
    {
        public string ApiKey { get; set; } = "";
        public string UserId { get; set; } = "";

        public bool Configured =>
            Regex.IsMatch(ApiKey ?? "", @"\A[A-Za-z0-9_-]{16,256}\z") &&
            Regex.IsMatch(UserId ?? "", @"\A[0-9]{1,18}\z");
    }

    internal sealed class BrowserStorage
    {
        private readonly string directory;
        public static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
        private string TabsPath => Path.Combine(directory, "tabs.json");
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

        public BotSettings ReadBot() => ReadProtected<BotSettings>("telegram.bin");

        public void SaveBot(BotSettings bot) => SaveProtected("telegram.bin", bot.Configured ? bot : null);

        public Rule34Settings ReadRule34() => ReadProtected<Rule34Settings>("rule34.bin");

        public void SaveRule34(Rule34Settings api) => SaveProtected("rule34.bin", api.Configured ? api : null);

        public Rule34Settings PrepareRule34(string seedFile)
        {
            Rule34Settings settings = ReadRule34();
            if (!File.Exists(seedFile))
                return settings;
            if (!settings.Configured)
            {
                Rule34Settings seed = Json.Deserialize<Rule34Settings>(File.ReadAllText(seedFile));
                if (seed?.Configured != true)
                    return settings;
                SaveRule34(seed);
                settings = seed;
            }
            File.Delete(seedFile);
            return settings;
        }

        private T ReadProtected<T>(string name) where T : class, new()
        {
            string path = Path.Combine(directory, name);
            try
            {
                if (!File.Exists(path))
                    return new T();
                byte[] clear = ProtectedData.Unprotect(File.ReadAllBytes(path), null, DataProtectionScope.CurrentUser);
                try { return Json.Deserialize<T>(Encoding.UTF8.GetString(clear)) ?? new T(); }
                finally { Array.Clear(clear, 0, clear.Length); }
            }
            catch (Exception error) when (error is IOException || error is CryptographicException ||
                                          error is ArgumentException || error is InvalidOperationException)
            {
                return new T();
            }
        }

        private void SaveProtected(string name, object settings)
        {
            string path = Path.Combine(directory, name);
            if (settings == null)
            {
                File.Delete(path);
                return;
            }
            byte[] clear = Encoding.UTF8.GetBytes(Json.Serialize(settings));
            try { Atomic(path, ProtectedData.Protect(clear, null, DataProtectionScope.CurrentUser)); }
            finally { Array.Clear(clear, 0, clear.Length); }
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
