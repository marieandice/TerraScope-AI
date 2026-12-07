using System.Diagnostics;
using System.Text;
using System.Text.Json;

internal sealed class FirstAdministratorDialog : Form
{
    private static readonly Color Surface = Color.FromArgb(16, 39, 31);
    private static readonly Color TextColor = Color.FromArgb(235, 247, 240);
    private readonly TextBox name = Field(80);
    private readonly TextBox username = Field(48);
    private readonly TextBox email = Field(254);
    private readonly TextBox password = Field(128, true);
    private readonly TextBox confirmation = Field(128, true);
    private readonly Label status = new() { AutoSize = true, MaximumSize = new(410, 0), ForeColor = Color.MistyRose };
    private bool saving;

    internal FirstAdministratorDialog(string dataHome)
    {
        Text = "TerraScope AI · Administrator Setup";
        BackColor = Color.FromArgb(10, 23, 20);
        ForeColor = TextColor;
        Font = new Font("Segoe UI", 10);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = MinimizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);

        var layout = new TableLayoutPanel { AutoSize = true, ColumnCount = 1, Padding = new Padding(22), Dock = DockStyle.Fill };
        var title = new Label { Text = "Create your local administrator", Font = new Font(Font, FontStyle.Bold), AutoSize = true };
        var intro = new Label {
            Text = "Use this account to manage TerraScope AI on this laptop. Choose a password with at least 12 characters.",
            MaximumSize = new(410, 0), AutoSize = true, Margin = new Padding(3, 3, 3, 12),
        };
        layout.Controls.Add(title);
        layout.Controls.Add(intro);
        AddField(layout, "Display name", name);
        AddField(layout, "Username", username);
        AddField(layout, "Email address", email);
        AddField(layout, "Password", password);
        AddField(layout, "Confirm password", confirmation);
        layout.Controls.Add(status);

        var actions = new FlowLayoutPanel { AutoSize = true, Margin = new Padding(0, 10, 0, 0) };
        var create = new Button { Text = "Create Administrator", AutoSize = true, BackColor = Color.MediumSpringGreen, ForeColor = Surface, FlatStyle = FlatStyle.Flat };
        var skip = new Button { Text = "Continue as Guest", DialogResult = DialogResult.Cancel, AutoSize = true, BackColor = Surface, FlatStyle = FlatStyle.Flat };
        actions.Controls.Add(create);
        actions.Controls.Add(skip);
        layout.Controls.Add(actions);
        Controls.Add(layout);
        AcceptButton = create;
        CancelButton = skip;
        FormClosing += (_, args) => args.Cancel = saving;
        create.Click += async (_, _) =>
        {
            if (password.Text.Length < 12 || password.Text != confirmation.Text)
            {
                status.Text = "Enter a password of at least 12 characters and confirm it.";
                return;
            }
            saving = true;
            layout.Enabled = false;
            status.Text = "Creating account…";
            try
            {
                var error = await CreateAccount(dataHome);
                if (error is not null) status.Text = error;
                else
                {
                    saving = false;
                    DialogResult = DialogResult.OK;
                }
            }
            catch (Exception error) when (error is IOException or InvalidOperationException or System.ComponentModel.Win32Exception)
            {
                status.Text = "TerraScope could not start the account setup process. Try again.";
            }
            finally
            {
                password.Clear();
                confirmation.Clear();
                saving = false;
                layout.Enabled = true;
            }
        };
    }

    private static TextBox Field(int length, bool secret = false) => new() {
        Width = 410, MaxLength = length, UseSystemPasswordChar = secret, BackColor = Surface, ForeColor = TextColor,
    };

    private static void AddField(TableLayoutPanel layout, string label, TextBox input)
    {
        layout.Controls.Add(new Label { Text = label, AutoSize = true });
        input.AccessibleName = label;
        layout.Controls.Add(input);
    }

    private async Task<string?> CreateAccount(string dataHome)
    {
        var start = EngineProcess.Settings(dataHome, "--create-admin-from-stdin");
        start.CreateNoWindow = true;
        start.RedirectStandardInput = true;
        start.StandardInputEncoding = new UTF8Encoding(false);
        start.RedirectStandardError = true;
        using var engine = Process.Start(start) ?? throw new InvalidOperationException("Account setup process unavailable.");
        var errors = engine.StandardError.ReadToEndAsync();
        try
        {
            using var input = engine.StandardInput;
            await input.WriteLineAsync(JsonSerializer.Serialize(new {
                username = username.Text.Trim(), full_name = name.Text.Trim(), email = email.Text.Trim(), password = password.Text,
            }));
        }
        catch (IOException) { } // The engine can reject a second setup before receiving inputs.
        await engine.WaitForExitAsync();
        if (engine.ExitCode == 0) return null;
        var detail = (await errors).Trim();
        return detail.Length is > 0 and <= 400 && !detail.Contains("Traceback")
            ? detail : "TerraScope could not create the local administrator. Try again.";
    }
}
