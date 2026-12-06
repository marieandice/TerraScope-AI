# TerraScope AI private iOS preview

For the Windows-only, free personal signing route, use [the iPhone installation guide](INSTALL-IPHONE.md). The manual GitHub Actions workflow builds the unsigned iPhone IPA, and the app has a runtime HTTPS server connection screen. The signed Mac workflow below is a separate deployment option.

The Capacitor project in `ios/App/App.xcodeproj` targets iPhone and iPad. It ships with an offline setup screen and the TerraScope icon and launch artwork. It uses the existing HTTPS TerraScope website for analysis, account access and Dataset Studio. The native project does not contain models, staff records, provider keys, network credentials, or a hard-coded network address.

## Build on a compatible Mac

1. Run `npm ci` and `npm test` in this folder using the Node version required by the pinned Capacitor CLI. Install Xcode and its iOS SDK from Apple. Open Xcode once to finish its setup. [Capacitor iOS setup](https://capacitorjs.com/docs/ios) · [Xcode system requirements](https://developer.apple.com/xcode/system-requirements/)
2. From the Mac and both test devices, verify the approved private TerraScope HTTPS gateway normally in Safari using a certificate those devices trust. Keep FastAPI behind the gateway. The current project only permits a DNS host over HTTPS.
3. Set `TERRASCOPE_IOS_ORIGIN` to that exact HTTPS origin in the shell that runs `npm run sync`. Confirm `ios/App/App/capacitor.config.json` contains the intended origin, then run `npm run open:ios`. The Capacitor remote URL configuration is used here for the controlled pilot. [Capacitor configuration](https://capacitorjs.com/docs/config)
4. Use your institution's authorized Apple development team and bundle identifier. `org.terrascope.preview` is the placeholder identifier. Select a connected iPhone, build and run, then repeat on an iPad. Exercise guest and approved Researcher sign-in, upload, analysis, approval notifications, PDF downloads, file sharing, background and foreground transitions, and logout. Test landscape and portrait with the onscreen keyboard.
5. After the private pilot and app review work, use **Product → Archive** in Xcode to make the signed archive. Validate the build from Organizer before approving any TestFlight upload. Confirm the privacy policy and in-app account deletion initiation before an App Store submission. [Apple Account Deletion](https://developer.apple.com/go/?id=ar-ad-support)

The project's configuration tests and Capacitor sync are runnable on Windows. A signed `.ipa`, device installation, and TestFlight require a Mac with Xcode and authorized signing.

### Export the signed build in one command

On a Mac already signed into the authorized team in Xcode, set these environment variables in the extracted project folder. The values below are examples. Team IDs and bundle IDs are identifiers, so the script needs no password or signing-key file. Verify that the iPhones or iPads can reach the configured server before distribution.

```sh
export TERRASCOPE_IOS_ORIGIN='https://terrascope.example.test'
export TERRASCOPE_IOS_TEAM_ID='ABCDE12345'
export TERRASCOPE_IOS_BUNDLE_ID='org.example.terrascope'
export TERRASCOPE_IOS_BUILD_NUMBER='1'
npm run build:ios
```

The script checks the server, installs pinned dependencies, tests and syncs the project, and requests Xcode to archive and export locally. It defaults to an App Store Connect export. Send testers the TestFlight invitation after uploading and configuring the build in App Store Connect. For a signed IPA for registered devices, set `TERRASCOPE_IOS_EXPORT=release-testing` before running the command. [Apple TestFlight](https://developer.apple.com/testflight/) · [Apple registered-device distribution](https://developer.apple.com/documentation/xcode/distributing-apps-to-your-development-devices)
