param(
  [Parameter(Mandatory)][string]$AssetStage,
  [Parameter(Mandatory)][string]$HostPublish,
  [Parameter(Mandatory)][string]$FrozenEngine,
  [Parameter(Mandatory)][string]$Destination
)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$stage = (Resolve-Path -LiteralPath $AssetStage).Path
$hostFiles = (Resolve-Path -LiteralPath $HostPublish).Path
$engineFiles = (Resolve-Path -LiteralPath $FrozenEngine).Path
$destinationPath = [IO.Path]::GetFullPath($Destination)

if (Test-Path -LiteralPath $destinationPath) { throw 'Choose a new preview output directory.' }
if (!(Test-Path -LiteralPath (Join-Path $hostFiles 'TerraScopeAI.exe')) -or
    !(Test-Path -LiteralPath (Join-Path $engineFiles 'TerraScopeEngine.exe'))) {
  throw 'Provide completed WebView2 and PyInstaller build folders.'
}

Push-Location -LiteralPath $project
try {
  & (Join-Path $project '.venv/Scripts/python.exe') -m tools.stage_release verify $stage
  if ($LASTEXITCODE -ne 0) { throw 'The source asset stage failed its allowlist or hash check.' }
} finally { Pop-Location }

New-Item -ItemType Directory -Path $destinationPath | Out-Null
$app = Join-Path $destinationPath 'app'
New-Item -ItemType Directory -Path $app | Out-Null
Get-ChildItem -LiteralPath $hostFiles | Copy-Item -Destination $destinationPath -Recurse
Copy-Item -LiteralPath $engineFiles -Destination (Join-Path $destinationPath 'engine') -Recurse
# TorchVision loads its Windows extensions through runtime file lookup.
$visionSource = Join-Path $project '.venv/Lib/site-packages/torchvision'
$visionTarget = Join-Path $destinationPath 'engine/_internal/torchvision'
if (!(Test-Path -LiteralPath $visionTarget) -or !(Test-Path -LiteralPath (Join-Path $visionSource '_C_stable.pyd'))) {
  throw 'The preview requires the TorchVision Windows native extensions from the packaging environment.'
}
foreach ($extension in '*.pyd','*.dll') {
  Get-ChildItem -LiteralPath $visionSource -File -Filter $extension | Copy-Item -Destination $visionTarget
}
# GDAL loads Rasterio's native helpers, schema and datum files from its package directory.
$rasterSource = Join-Path $project '.venv/Lib/site-packages/rasterio'
$rasterTarget = Join-Path $destinationPath 'engine/_internal/rasterio'
if (!(Test-Path -LiteralPath $rasterTarget) -or !(Test-Path -LiteralPath (Join-Path $rasterSource 'gdal_data'))) {
  throw 'The preview requires the Rasterio package and its GDAL schema files.'
}
Get-ChildItem -LiteralPath $rasterSource | Where-Object Name -ne '__pycache__' | Copy-Item -Destination $rasterTarget -Recurse -Force
foreach ($folder in 'frontend','models','results') {
  Copy-Item -LiteralPath (Join-Path $stage $folder) -Destination $app -Recurse
}
Copy-Item -LiteralPath (Join-Path $stage 'release-manifest.json') -Destination (Join-Path $app 'source-assets.json')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'PREVIEW.md') -Destination (Join-Path $destinationPath 'PREVIEW.md')

Get-ChildItem -LiteralPath $destinationPath -File -Recurse | Sort-Object FullName | ForEach-Object {
  $entry = Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256
  $relative = [IO.Path]::GetRelativePath($destinationPath, $_.FullName).Replace('\','/')
  "$($entry.Hash.ToLowerInvariant()) *$relative"
} | Set-Content -LiteralPath (Join-Path $destinationPath 'SHA256SUMS.txt') -Encoding utf8
Write-Output $destinationPath
