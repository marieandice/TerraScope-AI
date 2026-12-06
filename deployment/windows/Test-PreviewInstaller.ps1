param([Parameter(Mandatory)][string]$Msi)

$ErrorActionPreference = 'Stop'
$installer = (Resolve-Path -LiteralPath $Msi).Path
$installed = Get-ChildItem 'HKCU:/Software/Microsoft/Windows/CurrentVersion/Uninstall' -ErrorAction SilentlyContinue |
  Get-ItemProperty | Where-Object DisplayName -eq 'TerraScope AI Preview'
if ($installed) { throw 'Remove the existing preview before running the disposable installer rehearsal.' }

$testRoot = Join-Path ([IO.Path]::GetTempPath()) ('terra-installer-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testRoot | Out-Null
$application = Join-Path $testRoot 'Program Files'
$working = Join-Path $testRoot 'Private Data'
$result = Join-Path $testRoot 'engine.json'
$installLog = Join-Path $testRoot 'install.log'
$removeLog = Join-Path $testRoot 'uninstall.log'
$menuLink = Join-Path ([Environment]::GetFolderPath('Programs')) 'TerraScope AI Preview.lnk'
$desktopLink = Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'TerraScope AI Preview.lnk'
if ((Test-Path -LiteralPath $menuLink) -or (Test-Path -LiteralPath $desktopLink)) {
  throw 'The preview shortcuts already exist. Leave them in place and use a fresh test profile.'
}

$applicationInstalled = $false
try {
  $installArgs = '/i "{0}" /qn /norestart /l*v "{1}" INSTALLFOLDER="{2}"' -f $installer,$installLog,$application
  $install = Start-Process msiexec.exe -ArgumentList $installArgs -WindowStyle Hidden -Wait -PassThru
  if ($install.ExitCode -ne 0) { throw "Installation failed with exit code $($install.ExitCode). See $installLog" }
  $applicationInstalled = $true
  if (!(Test-Path -LiteralPath $menuLink) -or !(Test-Path -LiteralPath $desktopLink)) { throw 'The installer did not create both shortcuts.' }

  $exe = Join-Path $application 'TerraScopeAI.exe'
  $exeArgs = '--self-test --data-home "{0}" --test-result "{1}"' -f $working,$result
  $run = Start-Process -FilePath $exe -ArgumentList $exeArgs -WindowStyle Hidden -Wait -PassThru
  if (!(Test-Path -LiteralPath $result)) { throw "Installed executable produced no diagnostic. See $testRoot" }
  $evidence = Get-Content -LiteralPath $result -Raw | ConvertFrom-Json
  if ($run.ExitCode -ne 0 -or $evidence.classification -ne 'Forest') { throw 'Installed model diagnostic failed.' }
  $evidence | ConvertTo-Json -Compress
} finally {
  if ($applicationInstalled) {
    $uninstallArgs = '/x "{0}" /qn /norestart /l*v "{1}" INSTALLFOLDER="{2}"' -f $installer,$removeLog,$application
    $remove = Start-Process msiexec.exe -ArgumentList $uninstallArgs -WindowStyle Hidden -Wait -PassThru
    if ($remove.ExitCode -ne 0) { throw "Uninstallation failed with exit code $($remove.ExitCode). See $removeLog" }
  }
}

if ((Test-Path -LiteralPath (Join-Path $application 'TerraScopeAI.exe')) -or
    (Test-Path -LiteralPath $menuLink) -or (Test-Path -LiteralPath $desktopLink)) {
  throw 'The installer left an executable or shortcut behind.'
}
if (!(Test-Path -LiteralPath (Join-Path $working 'datasets/studio.sqlite3'))) {
  throw 'The uninstall did not preserve the separate private dataset store.'
}
Write-Output "Installed, ran model inference, removed both shortcuts and preserved private data. Logs in $testRoot"
