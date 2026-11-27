using System;
using System.Drawing;
using System.Windows.Forms;

namespace ArchiveBrowser
{
    internal sealed class Rule34Dialog : Form
    {
        private readonly TextBox key = new TextBox { UseSystemPasswordChar = true, Dock = DockStyle.Fill };
        private readonly TextBox user = new TextBox { Dock = DockStyle.Fill };
        public Rule34Settings Value { get; private set; }

        public Rule34Dialog(Rule34Settings settings)
        {
            Text = "34archive · API источника";
            ClientSize = new Size(580, 220);
            StartPosition = FormStartPosition.CenterParent;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = MinimizeBox = false;
            key.Text = settings.ApiKey;
            user.Text = settings.UserId;

            var layout = new TableLayoutPanel
            {
                Dock = DockStyle.Fill, Padding = new Padding(15), ColumnCount = 2, RowCount = 4
            };
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 25));
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 75));
            layout.Controls.Add(new Label { Text = "API-ключ", AutoSize = true }, 0, 0);
            layout.Controls.Add(key, 1, 0);
            layout.Controls.Add(new Label { Text = "ID пользователя", AutoSize = true }, 0, 1);
            layout.Controls.Add(user, 1, 1);
            var hint = new Label
            {
                Text = "В поле API-ключ можно вставить всю строку с api_key и user_id.\nДанные сохраняются в защищённых настройках Windows.",
                AutoSize = true,
                MaximumSize = new Size(535, 0),
                Padding = new Padding(0, 10, 0, 4)
            };
            layout.Controls.Add(hint, 0, 2);
            layout.SetColumnSpan(hint, 2);
            var save = new Button { Text = "Сохранить", AutoSize = true, Anchor = AnchorStyles.Right };
            save.Click += (_, __) =>
            {
                string text = key.Text.Trim();
                var value = new Rule34Settings { ApiKey = text, UserId = user.Text.Trim() };
                int queryStart = text.IndexOf("api_key=", StringComparison.OrdinalIgnoreCase);
                if (queryStart >= 0)
                {
                    var address = new Uri("https://api.rule34.xxx/?" + text.Substring(queryStart));
                    value.ApiKey = BrowserPolicy.QueryValue(address, "api_key") ?? "";
                    value.UserId = BrowserPolicy.QueryValue(address, "user_id") ?? value.UserId;
                }
                if (!value.Configured && (value.ApiKey.Length != 0 || value.UserId.Length != 0))
                {
                    MessageBox.Show(this, "Проверьте API-ключ и числовой ID пользователя.", "API источника");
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
