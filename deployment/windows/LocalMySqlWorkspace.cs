using System.Diagnostics;
using System.Net.Http.Json;
using System.Net.Sockets;
using System.Text.Json;

internal sealed class LocalMySqlWorkspace
{
    private static readonly HttpClient Health = new(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false })
    { Timeout = TimeSpan.FromSeconds(3) };
    private readonly string configuration;
    private readonly string launchLog;
    private readonly Uri url;

    private LocalMySqlWorkspace(string project, string configuration, Uri url)
    {
        Project = project;
        this.configuration = configuration;
        this.url = url;
        launchLog = Path.Combine(Program.DefaultDataHome, $"server-{url.Port}.log");
    }

    internal string Project { get; }

    internal static LocalMySqlWorkspace Resolve(string? project, string? portValue)
    {
        var privateConfig = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "TerraScope MySQL");
        var projectPointer = Path.Combine(privateConfig, "project-root.txt");
        var configuredProject = File.Exists(projectPointer) ? File.ReadAllText(projectPointer).Trim() : null;
        var candidates = project is not null ? new[] { project } : new[] {
            Program.InstallRoot,
            Directory.GetParent(Program.InstallRoot.TrimEnd(Path.DirectorySeparatorChar))?.FullName,
            configuredProject,
        };
        var root = candidates.Where(path => !string.IsNullOrWhiteSpace(path)).Select(path => Path.GetFullPath(path!))
            .FirstOrDefault(path => File.Exists(Path.Combine(path, "deployment", "windows", "launch_mysql.py"))
                && File.Exists(Path.Combine(path, "frontend", "index.html")));
        if (root is null)
            throw new InvalidOperationException("The TerraScope project folder could not be found. Open this EXE from the project's output folder.");

        var config = Environment.GetEnvironmentVariable("TERRASCOPE_MYSQL_CONFIG") ?? Path.Combine(privateConfig, "connection.json");
        if (!File.Exists(config))
            throw new InvalidOperationException("This computer needs a configured TerraScope MySQL workspace before the desktop app can start.");
        var port = 8000;
        if (portValue is not null && (!int.TryParse(portValue, out port) || port is < 1024 or > 65535))
            throw new ArgumentException("Choose a local port between 1024 and 65535.");
        return new LocalMySqlWorkspace(root, Path.GetFullPath(config), new Uri($"http://127.0.0.1:{port}/"));
    }

    internal async Task<Uri> Ready(CancellationToken cancellation)
    {
        if (await Check(cancellation)) return url;
        using var serving = await PortOpen(cancellation) ? null : StartBackend();
        var timer = Stopwatch.StartNew();
        while (timer.Elapsed < TimeSpan.FromSeconds(90))
        {
            cancellation.ThrowIfCancellationRequested();
            if (await Check(cancellation)) return url;
            // The virtual environment launcher forwards its child process exit code.
            if (serving?.HasExited == true)
            {
                // A normal race with the browser launcher can leave a healthy listener.
                if (await Check(cancellation)) return url;
                throw new InvalidOperationException($"TerraScope could not start. See {launchLog}");
            }
            await Task.Delay(300, cancellation);
        }
        throw new TimeoutException($"TerraScope MySQL did not become ready on port {url.Port}. See {launchLog}");
    }

    private Process StartBackend()
    {
        var python = Path.Combine(Project, ".venv", "Scripts", "pythonw.exe");
        if (!File.Exists(python))
            throw new InvalidOperationException("Run Start-TerraScope.bat once to set up the project's Python environment.");
        Directory.CreateDirectory(Program.DefaultDataHome);
        var start = new ProcessStartInfo(python)
        {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Project,
        };
        start.ArgumentList.Add("-m");
        start.ArgumentList.Add("deployment.windows.launch_mysql");
        start.ArgumentList.Add(url.Port.ToString(System.Globalization.CultureInfo.InvariantCulture));
        start.Environment["TERRASCOPE_MYSQL_CONFIG"] = configuration;
        start.Environment["TERRASCOPE_LAUNCH_LOG"] = launchLog;
        var projectId = Environment.GetEnvironmentVariable("TERRASCOPE_EE_PROJECT")
            ?? Environment.GetEnvironmentVariable("TERRASCOPE_EE_PROJECT", EnvironmentVariableTarget.User);
        if (!string.IsNullOrWhiteSpace(projectId)) start.Environment["TERRASCOPE_EE_PROJECT"] = projectId;
        return Process.Start(start) ?? throw new InvalidOperationException("The TerraScope backend process could not start.");
    }

    private async Task<bool> PortOpen(CancellationToken cancellation)
    {
        using var socket = new TcpClient();
        try
        {
            await socket.ConnectAsync(url.Host, url.Port, cancellation);
            return true;
        }
        catch (SocketException) { return false; }
    }

    private async Task<bool> Check(CancellationToken cancellation)
    {
        try
        {
            using var response = await Health.GetAsync(new Uri(url, "api/ready"), cancellation);
            if (response.Content.Headers.ContentType?.MediaType != "application/json") return false;
            var status = await response.Content.ReadFromJsonAsync<JsonElement>(cancellation);
            if (status.ValueKind != JsonValueKind.Object || !status.TryGetProperty("database_engine", out var engine))
                return false;
            if (engine.GetString() != "MySQL")
                throw new InvalidOperationException($"The TerraScope server on port {url.Port} uses {engine.GetString()}. Close that server before opening the MySQL workspace.");
            return response.IsSuccessStatusCode
                && status.TryGetProperty("dataset_storage_ready", out var storage) && storage.ValueKind == JsonValueKind.True
                && status.TryGetProperty("scheduler_ready", out var scheduler) && scheduler.ValueKind == JsonValueKind.True;
        }
        catch (HttpRequestException) { return false; }
        catch (JsonException) { return false; }
        catch (TaskCanceledException) when (!cancellation.IsCancellationRequested) { return false; }
    }
}
