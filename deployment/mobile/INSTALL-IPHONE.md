# TerraScope AI on iPhone with Windows and AltStore Classic

This private build uses an iPhone app with an in-app server connection screen. The existing Windows FastAPI server provides inference, datasets, accounts and collection jobs. The iPhone must be running iOS 16 or later and must be on the same Wi-Fi as the Windows computer to use the LAN launcher.

## 1. Build the device IPA for free

1. Extract **TerraScopeAI-iPhone-Build-Source.zip** to its own folder on Windows. Open PowerShell in the extracted folder. It should contain `.github`, `deployment` and this guide.
2. Sign in to your personal GitHub Free account. Review **Settings → Billing and licensing** for remaining Actions usage. Use an account with no payment method, or verify a hard $0 Actions spending limit before running the workflow. Stop if GitHub asks for payment or the included allowance is exhausted. The workflow uses one standard macOS runner with a 12-minute timeout and retains its output for three days. [GitHub Actions billing](https://docs.github.com/en/actions/concepts/billing-and-usage) · [GitHub budgets](https://docs.github.com/en/billing/how-tos/set-up-budgets)
3. Create an empty **private** repository named `terrascope-iphone-build` in your account. Leave the README, license and .gitignore options unchecked. Use the extracted source folder as the only upload source. It contains no FastAPI code, models, collection data, accounts, provider credentials or server addresses.
4. Run the commands below. Replace **YOUR-GITHUB-USERNAME** with your own username. If Git asks to authenticate, follow Git Credential Manager's browser sign-in. If Git requests a commit identity, configure your name and your GitHub-provided no-reply email in this repository first.

   ```powershell
   git init -b main
   git add -- .github deployment README.md .gitignore
   git diff --cached --name-only
   git commit -m "Add TerraScope iPhone app"
   git remote add origin https://github.com/YOUR-GITHUB-USERNAME/terrascope-iphone-build.git
   git push -u origin main
   ```

5. In the repository, open **Actions → Build TerraScope iPhone IPA → Run workflow**. Select `main` and run it once. The workflow builds for an arm64 iPhone, verifies the device binary and creates an unsigned `TerraScopeAI.ipa`. No Apple credentials are needed for GitHub. [Running a GitHub workflow manually](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)
6. Open the finished run. In **Artifacts**, download **TerraScopeAI-iOS-Unsigned**, then extract the downloaded ZIP once. Use the **TerraScopeAI.ipa** file inside. [Downloading workflow artifacts](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts)

## 2. Install the IPA through AltStore Classic

1. Install the free **AltServer for Windows**, iTunes and iCloud as specified in the official Windows guide. Connect and unlock your iPhone using USB, trust the PC if prompted and enable Wi-Fi Sync in iTunes. [AltStore Classic for Windows](https://faq.altstore.io/altstore-classic/how-to-install-altstore-windows)
2. Use **AltServer → Install AltStore → your iPhone**. Enter your free Apple Account yourself in AltServer. On the phone, trust your development profile under **Settings → General → VPN & Device Management** and, if prompted, enable **Developer Mode** under **Privacy & Security**. [Apple Developer Mode](https://developer.apple.com/documentation/xcode/enabling-developer-mode-on-a-device)
3. Copy `TerraScopeAI.ipa` to **Files** on your iPhone using a transfer method you control. Open **AltStore → My Apps → +** and choose the IPA. AltStore signs and installs it with your personal account. Wait for **TerraScope AI** to appear on your Home Screen.
4. Before the seven-day expiration, open **AltStore → My Apps → Refresh All** while the iPhone can reach AltServer over Wi-Fi or USB. A free Personal Team has app/device limits. Your TerraScope research records are on Windows and are independent of the signing renewal. [AltStore app refresh](https://faq.altstore.io/altstore-classic/your-altstore) · [Apple free Personal Team limits](https://developer.apple.com/help/account/basics/about-your-developer-account)

## 3. Connect the installed app to the existing Windows server

1. On your PC, keep your existing project and Python environment. Download the free, standard [Windows Caddy binary](https://caddyserver.com/download) if you don't already have `caddy.exe`. Place it at `%LOCALAPPDATA%\TerraScope AI\Tools\caddy.exe`. Avoid using the extracted GitHub source folder as the backend.
2. Finish active work before stopping the original TerraScope server with **Ctrl+C**. This avoids running two Dataset Studio schedulers against the same database. Keep the same `TERRASCOPE_DATA_HOME`, staff database, and existing Earth Engine configuration, if you use custom paths or settings.
3. From the existing TerraScope project folder in PowerShell, launch the desktop and iPhone endpoints together. Find the PC's **Wi-Fi IPv4 Address** with `ipconfig` and substitute it for the example below. The launcher binds HTTPS to that specific private IP and loopback.

   ```powershell
   $CaddyPath = Join-Path $env:LOCALAPPDATA 'TerraScope AI\Tools\caddy.exe'
   .\.venv\Scripts\python.exe deployment\iphone_lan.py --ip 192.168.0.10 --caddy $CaddyPath
   ```

4. The launcher prints the HTTPS address and the public **TerraScope-iPhone-Root.cer** file. Transfer only the public `.cer` directly to your own iPhone using a trusted transfer. Verify its SHA-256 against the launcher output if using a separate transfer path. Install the downloaded profile in iOS Settings, then explicitly enable trust for the matching local root under **Settings → General → About → Certificate Trust Settings**. Keep the certificate directory and all private keys on the PC. [Apple local-network TLS](https://developer.apple.com/documentation/network/creating-an-identity-for-local-network-tls) · [Apple certificate profile trust](https://support.apple.com/en-us/102390)
5. In **TerraScope AI → Connect to Server**, enter the HTTPS address printed by the launcher, such as `https://192.168.0.10:8443`, and allow local-network access if iOS prompts. Sign in using the same TerraScope account you use on the PC. The globe icon opens the connection settings if the address changes. The regular desktop shortcut still uses `http://127.0.0.1:8000/`.
6. If the address times out, verify both devices are on the same trusted Wi-Fi and the launcher is still running. A firewall rule, if necessary, should allow inbound TCP 8443 from the local subnet on the private network profile only. Client isolation on some school or guest Wi-Fi networks prevents direct device-to-device connections. There is no need for port forwarding.

## Data and collection behavior

- Sign in as the same account on both devices to access its server-saved analyses, notifications, annotations, profile and account-scoped jobs, contributions and export history. The existing server still controls permissions and which dataset operations each account can perform. Guest history and results kept in a browser tab stay local to that device.
- Collection jobs run on Windows. You can close the app or lock the phone and reconnect later while the Windows server stays awake and running. This iPhone app does not set up a new Earth Engine project, account or billing. Live imagery and collection require the project's existing authorized Earth Engine setup and supported imagery.
- The Windows rehearsal and iPhone-sized WebKit check exercise the backend and phone layout. The macOS build, iPhone installation, native picker, share sheet, Developer Mode and real-device certificate trust still require physical-device verification.
- If the private GitHub account has exhausted its free allowance, wait for it to reset. A source-only public repository on a standard runner is free under GitHub's current rules, but exposes the iOS source, so choose it only if you decide to publish that source. If personal signing fails on your iOS version, GitHub compilation alone cannot produce a directly installable signed app.
