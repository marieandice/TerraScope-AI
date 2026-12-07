param([Parameter(Mandatory)][string]$Config)

$ErrorActionPreference = 'Stop'
$settings = Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json
$state = Split-Path -Parent (Resolve-Path -LiteralPath $Config).Path
$ini = Join-Path $state 'my.ini'

function Test-MySQLPort {
    $client = [Net.Sockets.TcpClient]::new()
    try {
        return $client.ConnectAsync($settings.host, [int]$settings.port).Wait(750) -and $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

if (Test-MySQLPort) { exit 0 }
if ($settings.host -ne '127.0.0.1' -or !(Test-Path -LiteralPath $ini -PathType Leaf)) {
    throw 'The configured MySQL server is unreachable.'
}

$mysql = Join-Path $env:ProgramFiles 'MySQL/MySQL Server 8.4/bin/mysqld.exe'
if (!(Test-Path -LiteralPath $mysql -PathType Leaf)) {
    throw 'MySQL Community Server 8.4 is required for this local configuration.'
}
$server = Start-Process -FilePath $mysql -ArgumentList ('--defaults-file="{0}"' -f $ini) -WindowStyle Hidden -PassThru
for ($attempt = 0; $attempt -lt 40; $attempt++) {
    if (Test-MySQLPort) { exit 0 }
    if ($server.HasExited) { break }
    Start-Sleep -Milliseconds 500
}
throw "MySQL did not start. See the MySQL log in $state."
