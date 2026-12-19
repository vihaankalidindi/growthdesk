import SwiftUI
import WebKit

struct AdvisorView: View {
    let url: URL
    let token: String
    var onChecked: (() -> Void)?
    @State private var error: String?
    @State private var attempt = UUID()

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let error {
                Text(error).foregroundStyle(.orange)
                Button("Reload Advisor") { self.error = nil; attempt = UUID() }
            } else {
                AdvisorWebView(url: url, token: token, onChecked: onChecked,
                               onError: { error = $0 }).id(attempt)
            }
        }
    }
}

private struct AdvisorWebView: NSViewRepresentable {
    let url: URL
    let token: String
    let onChecked: (() -> Void)?
    let onError: (String) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = context.coordinator
        guard let cookie = HTTPCookie(properties: [
            .name: "growthdesk_advisor", .value: token, .domain: "127.0.0.1", .path: "/",
            HTTPCookiePropertyKey(rawValue: "HttpOnly"): "TRUE", .originURL: url
        ]) else {
            DispatchQueue.main.async { onError("Could not authorize the local Advisor view.") }
            return view
        }
        configuration.websiteDataStore.httpCookieStore.setCookie(cookie) { [weak view] in
            view?.load(URLRequest(url: url))
        }
        return view
    }

    func updateNSView(_ view: WKWebView, context: Context) {}

    final class Coordinator: NSObject, WKNavigationDelegate {
        private let owner: AdvisorWebView
        init(_ owner: AdvisorWebView) { self.owner = owner }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            let destination = action.request.url
            decisionHandler(destination?.scheme == "http" && destination?.host == owner.url.host &&
                            destination?.port == owner.url.port ? .allow : .cancel)
        }

        func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                     decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
            if let http = response.response as? HTTPURLResponse, http.statusCode >= 400 {
                owner.onError("Advisor could not open. Reload it to connect to the local service.")
                decisionHandler(.cancel)
            } else {
                decisionHandler(.allow)
            }
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                     withError error: Error) {
            owner.onError("Advisor could not reach its local service. Reload Advisor to try again.")
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            guard let onChecked = owner.onChecked else { return }
            // CI uses the normal Market check button with a new, empty portfolio.
            Task { @MainActor in
                let checked = try? await webView.callAsyncJavaScript("""
                const button = document.getElementById('refresh-market');
                if (!button) return false;
                button.click();
                for (let i = 0; i < 30; i++) {
                    await new Promise(resolve => setTimeout(resolve, 100));
                    if (document.getElementById('market-result')?.textContent.includes('Add a holding')) return true;
                }
                return false;
                """, arguments: [:], in: nil, contentWorld: .page)
                if checked as? Bool == true { onChecked() }
            }
        }
    }
}
