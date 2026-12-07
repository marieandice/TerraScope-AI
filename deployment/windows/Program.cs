using System.Diagnostics;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static class Program
{
    internal static bool UseMySqlWorkspace
    {
        get
        {
#if TERRASCOPE_MYSQL_LAUNCHER
            return true;
#else
            return false;
#endif
        }
    }

    internal static string InstallRoot => AppContext.BaseDirectory;
    internal static string DefaultDataHome => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        UseMySqlWorkspace ? "TerraScope AI MySQL" : "TerraScope AI Preview");

    [STAThread]
    private static int Main(string[] args)
    {
        ApplicationConfiguration.Initialize();
        string? Value(string key)
        {
            var position = Array.IndexOf(args, key);
            return position >= 0 && position + 1 < args.Length ? args[position + 1] : null;
        }

        var testFile = Value("--test-result");
        var dataHome = Path.GetFullPath(Value("--data-home") ?? DefaultDataHome);
        try
        {
            if (UseMySqlWorkspace && args.Contains("--create-admin"))
                throw new InvalidOperationException("Use TerraScope Administration to manage accounts in the shared MySQL workspace.");
            var mysql = UseMySqlWorkspace ? LocalMySqlWorkspace.Resolve(Value("--workspace"), Value("--port")) : null;
            if (args.Contains("--create-admin"))
            {
                using var setup = new FirstAdministratorDialog(dataHome);
                return setup.ShowDialog() == DialogResult.OK ? 0 : 1;
            }
            if (args.Contains("--self-test"))
            {
                if (testFile is null) throw new ArgumentException("Supply --test-result for a diagnostic run.");
                TestEngine(dataHome, testFile, mysql).GetAwaiter().GetResult();
                return 0;
            }
            var instanceName = UseMySqlWorkspace ? "Local\\TerraScopeAI.MySQL" : "Local\\TerraScopeAI.PrivateWindowsPreview";
            using var instance = new Mutex(true, instanceName, out var first);
            if (!first && testFile is null)
            {
                MessageBox.Show("TerraScope AI is already open.", "TerraScope AI");
                return 1;
            }
            var signIn = false;
            if (mysql is null && testFile is null && !File.Exists(Path.Combine(dataHome, "staff", "auth.sqlite3")))
            {
                using var setup = new FirstAdministratorDialog(dataHome);
                signIn = setup.ShowDialog() == DialogResult.OK;
            }
            using var window = new DesktopWindow(dataHome, testFile, signIn, mysql);
            Application.Run(window);
            return window.ExitCode;
        }
        catch (Exception error)
        {
            if (testFile is not null) File.WriteAllText(testFile, JsonSerializer.Serialize(new { error = error.Message }));
            else MessageBox.Show(error.Message, "TerraScope AI", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static async Task TestEngine(string dataHome, string resultFile, LocalMySqlWorkspace? mysql)
    {
        await using var engine = mysql is null ? new EngineProcess(dataHome, "8171") : null;
        var address = mysql is null ? await engine!.Ready(CancellationToken.None) : await mysql.Ready(CancellationToken.None);
        using var client = new HttpClient(new HttpClientHandler { UseProxy = false }) { BaseAddress = address, Timeout = TimeSpan.FromSeconds(45) };
        using var upload = new MultipartFormDataContent();
        var sample = Path.Combine(mysql?.Project ?? Path.Combine(InstallRoot, "app"), "frontend", "assets", "philippine-patches", "Forest.png");
        upload.Add(new StreamContent(File.OpenRead(sample)), "file", "Forest.png");
        using var response = await client.PostAsync("api/predict/auto", upload);
        response.EnsureSuccessStatusCode();
        var prediction = await response.Content.ReadFromJsonAsync<JsonElement>();
        var label = prediction.GetProperty("predicted_class").GetString();
        if (label != "Forest") throw new InvalidOperationException("The packaged model did not match the reference patch.");
        File.WriteAllText(resultFile, JsonSerializer.Serialize(new {
            ready = true, port = address.Port, classification = label,
            database = mysql is null ? "SQLite" : "MySQL",
            confidence = prediction.GetProperty("original_confidence").GetDouble(),
            checkpoint = prediction.GetProperty("checkpoint_sha256").GetString(),
        }));
    }
}

internal sealed class EngineProcess : IAsyncDisposable
{
    private readonly string runFolder;
    private readonly Process process;
    private static readonly HttpClient HealthClient = new(new HttpClientHandler { UseProxy = false })
    { Timeout = TimeSpan.FromSeconds(2) };

    internal static ProcessStartInfo Settings(string dataHome, params string[] arguments)
    {
        var start = new ProcessStartInfo(Path.Combine(Program.InstallRoot, "engine", "TerraScopeEngine.exe"))
        { UseShellExecute = false, WorkingDirectory = Program.InstallRoot };
        start.ArgumentList.Add("--data-home");
        start.ArgumentList.Add(dataHome);
        foreach (var argument in arguments) start.ArgumentList.Add(argument);
        return start;
    }

    internal EngineProcess(string dataHome, string port)
    {
        runFolder = Path.Combine(dataHome, "runs", Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(runFolder);
        var start = Settings(dataHome, "--run-dir", runFolder, "--port", port);
        start.CreateNoWindow = true;
        start.RedirectStandardError = true;
        process = Process.Start(start) ?? throw new InvalidOperationException("TerraScope Engine could not start.");
        var log = Path.Combine(runFolder, "engine.log");
        process.ErrorDataReceived += (_, entry) =>
        {
            if (entry.Data is not null) File.AppendAllText(log, entry.Data + Environment.NewLine);
        };
        process.BeginErrorReadLine();
    }

    internal async Task<Uri> Ready(CancellationToken cancellation)
    {
        var timer = Stopwatch.StartNew();
        var receipt = Path.Combine(runFolder, "ready.json");
        Uri? address = null;
        while (timer.Elapsed < TimeSpan.FromSeconds(90))
        {
            cancellation.ThrowIfCancellationRequested();
            if (process.HasExited) throw new InvalidOperationException($"TerraScope Engine stopped. See {Path.Combine(runFolder, "engine.log")}");
            if (address is null && File.Exists(receipt))
            {
                using var content = JsonDocument.Parse(await File.ReadAllTextAsync(receipt, cancellation));
                var port = content.RootElement.GetProperty("port").GetInt32();
                if (port is < 1 or > 65535) throw new InvalidOperationException("The engine supplied an invalid port.");
                address = new Uri($"http://127.0.0.1:{port}/");
            }
            if (address is not null)
            {
                try
                {
                    using var response = await HealthClient.GetAsync(new Uri(address, "api/ready"), cancellation);
                    if (response.IsSuccessStatusCode) return address;
                }
                catch (HttpRequestException) { }
                catch (TaskCanceledException) when (!cancellation.IsCancellationRequested) { }
            }
            await Task.Delay(200, cancellation);
        }
        throw new TimeoutException($"TerraScope did not become ready. See {Path.Combine(runFolder, "engine.log")}");
    }

    public async ValueTask DisposeAsync()
    {
        try
        {
            if (process.HasExited) return;
            File.WriteAllText(Path.Combine(runFolder, "stop"), "stop");
            try
            {
                await process.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(25));
            }
            catch (TimeoutException)
            {
                if (!process.HasExited) process.Kill(entireProcessTree: true);
                await process.WaitForExitAsync();
            }
        }
        finally { process.Dispose(); }
    }
}

internal sealed class DesktopWindow : Form
{
    private readonly string dataHome;
    private readonly string? testFile;
    private readonly bool signIn;
    private readonly LocalMySqlWorkspace? mysql;
    private readonly CancellationTokenSource lifetime = new();
    private readonly WebView2 web = new() { Dock = DockStyle.Fill, Visible = false };
    private readonly Label status = new() { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter,
        Text = "Starting TerraScope AI…", ForeColor = Color.Honeydew, Padding = new Padding(30) };
    private EngineProcess? engine;
    private bool closing;
    private bool stopped;
    internal int ExitCode { get; private set; }

    internal DesktopWindow(string dataHome, string? testFile, bool signIn, LocalMySqlWorkspace? mysql)
    {
        this.dataHome = dataHome;
        this.testFile = testFile;
        this.signIn = signIn;
        this.mysql = mysql;
        Text = mysql is null ? "TerraScope AI" : "TerraScope AI · MySQL";
        BackColor = Color.FromArgb(10, 23, 20);
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(1320, 820);
        MinimumSize = new Size(780, 540);
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Controls.Add(status);
        Controls.Add(web);
        if (testFile is not null) { ShowInTaskbar = false; Opacity = 0; }
        Shown += async (_, _) => await OpenWorkspace();
        FormClosing += StopWorkspace;
    }

    private async Task OpenWorkspace()
    {
        try
        {
            if (mysql is null) engine = new EngineProcess(dataHome, testFile is null ? "8171" : "0");
            var address = mysql is null ? await engine!.Ready(lifetime.Token) : await mysql.Ready(lifetime.Token);
            var environment = await CoreWebView2Environment.CreateAsync(userDataFolder: Path.Combine(dataHome, "WebView2"));
            if (closing) return;
            await web.EnsureCoreWebView2Async(environment);
            if (closing) return;
            var view = web.CoreWebView2;
            view.Settings.IsWebMessageEnabled = false;
            view.Settings.AreHostObjectsAllowed = false;
            view.NavigationStarting += (_, args) =>
            {
                if (Uri.TryCreate(args.Uri, UriKind.Absolute, out var target) && address.IsBaseOf(target)) return;
                args.Cancel = true;
                if (args.IsUserInitiated) OpenExternal(args.Uri);
            };
            view.NewWindowRequested += (_, args) =>
            {
                args.Handled = true;
                if (args.IsUserInitiated) OpenExternal(args.Uri);
            };
            web.Visible = true;
            web.BringToFront();
            if (testFile is not null)
            {
                view.NavigationCompleted += async (_, args) =>
                {
                    try
                    {
                        if (!args.IsSuccess) throw new InvalidOperationException($"WebView2 navigation: {args.WebErrorStatus}");
                        var title = JsonSerializer.Deserialize<string>(await view.ExecuteScriptAsync("document.title"));
                        if (title is null || !title.Contains("TerraScope AI")) throw new InvalidOperationException("Unexpected WebView2 page title.");
                        File.WriteAllText(testFile, JsonSerializer.Serialize(new { title, port = address.Port, database = mysql is null ? "SQLite" : "MySQL" }));
                    }
                    catch (Exception error) { ShowFailure(error); }
                    finally { Close(); }
                };
            }
            view.Navigate(signIn ? new Uri(address, "#login").AbsoluteUri : address.AbsoluteUri);
        }
        catch (OperationCanceledException) when (closing) { }
        catch (Exception error)
        {
            ShowFailure(error);
            if (testFile is not null) Close();
        }
    }

    private static void OpenExternal(string raw)
    {
        if (Uri.TryCreate(raw, UriKind.Absolute, out var url) && url.Scheme == Uri.UriSchemeHttps)
            Process.Start(new ProcessStartInfo(url.AbsoluteUri) { UseShellExecute = true });
    }

    private void ShowFailure(Exception error)
    {
        ExitCode = 1;
        if (testFile is not null) File.WriteAllText(testFile, JsonSerializer.Serialize(new { error = error.Message }));
        web.Visible = false;
        status.Text = error.Message;
    }

    private async void StopWorkspace(object? _, FormClosingEventArgs args)
    {
        if (stopped) return;
        args.Cancel = true;
        if (closing) return;
        closing = true;
        lifetime.Cancel();
        web.Dispose();
        status.Text = "Closing TerraScope AI…";
        try { if (engine is not null) await engine.DisposeAsync(); }
        finally { stopped = true; lifetime.Dispose(); BeginInvoke(Close); }
    }
}
