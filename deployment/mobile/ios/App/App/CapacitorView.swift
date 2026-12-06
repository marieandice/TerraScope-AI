import SwiftUI
import Capacitor
import WebKit

enum WorkspaceOrigin {
    static func parse(_ address: String) -> URL? {
        let value = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard var parts = URLComponents(string: value), parts.scheme?.lowercased() == "https",
              let host = parts.host?.lowercased(), host.contains("."),
              !host.hasSuffix(".localhost"), !host.hasSuffix("."), !host.hasPrefix("127."),
              host != "0.0.0.0", host.range(of: #"^[a-z0-9-]+(\.[a-z0-9-]+)+$"#, options: .regularExpression) != nil,
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              ["", "/"].contains(parts.path), parts.port.map({ (1...65535).contains($0) }) ?? true else { return nil }
        parts.scheme = "https"
        parts.host = host
        parts.path = ""
        if parts.port == 443 { parts.port = nil }
        return parts.url
    }

    static func matches(_ url: URL, _ origin: URL) -> Bool {
        url.scheme == "https" && url.host?.lowercased() == origin.host &&
            (url.port ?? 443) == (origin.port ?? 443) && url.user == nil && url.password == nil
    }
}

struct CapacitorView: UIViewControllerRepresentable {
    let origin: URL
    @Binding var failure: String?

    func makeUIViewController(context: Context) -> WorkspaceController {
        WorkspaceController(origin: origin) { message in
            DispatchQueue.main.async { failure = message }
        }
    }

    func updateUIViewController(_ controller: WorkspaceController, context: Context) {}
}

final class WorkspaceController: CAPBridgeViewController, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    private let origin: URL
    private let reportFailure: (String?) -> Void
    private var downloads: [ObjectIdentifier: URL] = [:]

    init(origin: URL, reportFailure: @escaping (String?) -> Void) {
        self.origin = origin
        self.reportFailure = reportFailure
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { return nil }

    override func instanceDescriptor() -> InstanceDescriptor {
        let descriptor = super.instanceDescriptor()
        descriptor.serverURL = origin.absoluteString
        descriptor.zoomingEnabled = true
        return descriptor
    }

    override func capacitorDidLoad() {
        guard let webView else { return }
        // The remote workspace uses its existing same-origin HTTP APIs, with no native JS permissions.
        let content = webView.configuration.userContentController
        content.removeScriptMessageHandler(forName: "bridge")
        content.removeAllUserScripts()
        if let file = Bundle.main.url(forResource: "workspace", withExtension: "js", subdirectory: "public"),
           let source = try? String(contentsOf: file, encoding: .utf8) {
            content.addUserScript(WKUserScript(source: source, injectionTime: .atDocumentEnd,
                                               forMainFrameOnly: true, in: .defaultClient))
        }
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        let sameOrigin = WorkspaceOrigin.matches(url, origin)
        if action.shouldPerformDownload && (sameOrigin || isWorkspaceBlob(url)) {
            decisionHandler(.download)
        } else if sameOrigin {
            decisionHandler(action.targetFrame == nil ? .cancel : .allow)
            if action.targetFrame == nil { webView.load(action.request) }
        } else {
            decisionHandler(.cancel)
            if url.scheme == "https" && action.navigationType == .linkActivated && action.sourceFrame.isMainFrame {
                UIApplication.shared.open(url)
            }
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        guard let url = response.response.url, WorkspaceOrigin.matches(url, origin) || isWorkspaceBlob(url) else {
            decisionHandler(.cancel)
            return
        }
        let http = response.response as? HTTPURLResponse
        if http?.value(forHTTPHeaderField: "Content-Disposition")?.lowercased().hasPrefix("attachment") == true ||
            !response.canShowMIMEType {
            decisionHandler(.download)
        } else {
            decisionHandler(.allow)
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        webView.isOpaque = true
        reportFailure(nil)
    }

    // The reconnect view is only used for top-level connection or certificate failures.
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        guard (error as NSError).code != NSURLErrorCancelled else { return }
        reportFailure("Use the same Wi-Fi as the PC and verify the Windows HTTPS address and trusted certificate.")
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }

    private func isWorkspaceBlob(_ url: URL) -> Bool {
        url.scheme == "blob" && url.absoluteString.hasPrefix("blob:" + origin.absoluteString + "/")
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        guard let url = response.url, WorkspaceOrigin.matches(url, origin) || isWorkspaceBlob(url) else {
            completionHandler(nil)
            return
        }
        let safeName = URL(fileURLWithPath: suggestedFilename).lastPathComponent
        guard !["", ".", "..", "/"].contains(safeName) else { completionHandler(nil); return }
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            let file = directory.appendingPathComponent(safeName)
            downloads[ObjectIdentifier(download)] = file
            completionHandler(file)
        } catch {
            completionHandler(nil)
            showExportError()
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let file = downloads.removeValue(forKey: ObjectIdentifier(download)) else { return }
        let share = UIActivityViewController(activityItems: [file], applicationActivities: nil)
        share.popoverPresentationController?.sourceView = view
        share.popoverPresentationController?.sourceRect = CGRect(x: view.bounds.midX, y: view.bounds.midY, width: 1, height: 1)
        share.completionWithItemsHandler = { _, _, _, _ in
            try? FileManager.default.removeItem(at: file.deletingLastPathComponent())
        }
        if presentedViewController == nil && view.window != nil { present(share, animated: true) }
        else { try? FileManager.default.removeItem(at: file.deletingLastPathComponent()) }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        if let file = downloads.removeValue(forKey: ObjectIdentifier(download)) {
            try? FileManager.default.removeItem(at: file.deletingLastPathComponent())
        }
        showExportError()
    }

    private func showExportError() {
        guard presentedViewController == nil, view.window != nil else { return }
        let dialog = UIAlertController(title: "Export couldn't be saved", message: "Try downloading the file again.", preferredStyle: .alert)
        dialog.addAction(UIAlertAction(title: "OK", style: .default))
        present(dialog, animated: true)
    }
}
