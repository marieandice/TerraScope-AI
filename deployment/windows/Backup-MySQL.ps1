param(
    [Parameter(Mandatory)][string]$Destination,
    [string]$Config = (Join-Path $env:LOCALAPPDATA 'TerraScope MySQL/connection.json')
)

$ErrorActionPreference = 'Stop'
$settings = Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json
$private = Split-Path -Parent (Resolve-Path -LiteralPath $Config).Path
$outputPath = [IO.Path]::GetFullPath($Destination)
if (Test-Path -LiteralPath $outputPath) { throw 'Choose a new backup file.' }
foreach ($schema in $settings.staff, $settings.studio) {
    if ($schema -notmatch '^[a-zA-Z][a-zA-Z0-9_]{0,63}$') { throw 'Invalid MySQL schema name.' }
}

function Quote-MySQLOption([string]$Value) {
    if ($Value -match '[\x00-\x1f]') { throw 'Invalid line break in MySQL connection settings.' }
    return '"' + $Value.Replace('\','\\').Replace('"','\"') + '"'
}

$tool = Join-Path $env:ProgramFiles 'MySQL/MySQL Server 8.4/bin/mysqldump.exe'
if (!(Test-Path -LiteralPath $tool -PathType Leaf)) { throw 'Install MySQL Server 8.4 to use mysqldump.' }
$credentials = Join-Path $private ('backup-' + [guid]::NewGuid().ToString('N') + '.cnf')
$partial = $outputPath + '.' + [guid]::NewGuid().ToString('N') + '.partial'
try {
    [IO.File]::WriteAllLines($credentials, @(
        '[client]',
        ('host=' + (Quote-MySQLOption $settings.host)),
        ('port=' + [int]$settings.port),
        ('user=' + (Quote-MySQLOption $settings.user)),
        ('password=' + (Quote-MySQLOption $settings.password))
    ), [Text.UTF8Encoding]::new($false))
    & $tool "--defaults-extra-file=$credentials" --single-transaction --no-tablespaces --set-gtid-purged=OFF --hex-blob "--result-file=$partial" --databases $settings.staff $settings.studio
    if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $partial -PathType Leaf)) { throw 'MySQL backup failed.' }
    Move-Item -LiteralPath $partial -Destination $outputPath
    Write-Output $outputPath
} finally {
    if (Test-Path -LiteralPath $credentials -PathType Leaf) { Remove-Item -LiteralPath $credentials }
    if (Test-Path -LiteralPath $partial -PathType Leaf) { Remove-Item -LiteralPath $partial }
}
