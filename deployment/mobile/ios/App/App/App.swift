import SwiftUI
import Capacitor

@main
struct CapacitorApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) var appDelegate
    @AppStorage("terrascopeServer") private var savedServer = ""
    @State private var draft = ""
    @State private var configuring = false
    @State private var failure: String?
    @State private var attempt = UUID()

    private var origin: URL? {
        if !savedServer.isEmpty { return WorkspaceOrigin.parse(savedServer) }
        guard let file = Bundle.main.url(forResource: "capacitor.config", withExtension: "json"),
              let data = try? Data(contentsOf: file),
              let config = try? JSONDecoder().decode(StarterConfig.self, from: data) else { return nil }
        return config.server.flatMap { WorkspaceOrigin.parse($0.url) }
    }

    private struct StarterConfig: Decodable {
        struct Server: Decodable { let url: String }
        let server: Server?
    }

    var body: some Scene {
        WindowGroup {
            ZStack(alignment: .topTrailing) {
                Color(red: 0.04, green: 0.09, blue: 0.08).ignoresSafeArea()
                if let origin {
                    CapacitorView(origin: origin, failure: $failure)
                        .id(attempt)
                    if let failure {
                        VStack(spacing: 16) {
                            Image(systemName: "wifi.exclamationmark").font(.largeTitle)
                            Text("Can't connect to TerraScope AI").font(.headline)
                            Text(failure).multilineTextAlignment(.center)
                            Button("Try Again") { reconnect() }.buttonStyle(.borderedProminent)
                            Button("Change Server") { openSettings() }.buttonStyle(.bordered)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity).padding(24)
                        .background(Color(red: 0.04, green: 0.09, blue: 0.08))
                        .foregroundStyle(.white)
                    }
                    Button(action: openSettings) {
                        Image(systemName: "network").padding(11)
                            .background(.regularMaterial, in: Circle())
                    }
                    .accessibilityLabel("Server connection settings")
                    .padding(.trailing, 8)
                    .padding(.top, 5)
                } else {
                    VStack(spacing: 16) {
                        Image(systemName: "globe.asia.australia").font(.system(size: 48))
                        Text("TerraScope AI").font(.largeTitle.bold())
                        Text("Connect to the TerraScope server running on your Windows PC.")
                            .multilineTextAlignment(.center)
                        Button("Connect to Server") { openSettings() }.buttonStyle(.borderedProminent)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity).padding(24)
                    .foregroundStyle(.white)
                }
            }
            .tint(Color(red: 0.25, green: 0.75, blue: 0.51))
            .sheet(isPresented: $configuring) {
                NavigationStack {
                    Form {
                        Section("Windows server address") {
                            TextField("https://192.168.0.10:8443", text: $draft)
                                .keyboardType(.URL).textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                            Text("Enter the HTTPS address shown by the Windows launcher. Your iPhone must trust the server certificate.")
                        }
                        Button("Connect") {
                            guard let address = WorkspaceOrigin.parse(draft) else { return }
                            savedServer = address.absoluteString
                            configuring = false
                            reconnect()
                        }.disabled(WorkspaceOrigin.parse(draft) == nil)
                    }
                    .navigationTitle("Server Connection")
                    .toolbar { ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") { configuring = false }
                    } }
                }
            }
        }
    }

    private func openSettings() {
        draft = origin?.absoluteString ?? ""
        configuring = true
    }

    private func reconnect() {
        failure = nil
        attempt = UUID()
    }
}
