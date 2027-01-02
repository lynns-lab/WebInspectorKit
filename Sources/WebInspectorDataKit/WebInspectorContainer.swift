import Foundation
import WebKit
import WebInspectorProxyKit

/// Owns one proxy connection and the domain leases shared by its contexts.
/// An attachment can be superseded before it needs to start its main context.
@MainActor
package final class WebInspectorContainer {
    let proxy: WebInspectorProxy
    let domainEnablement: WebInspectorDomainEnablementRegistry

    private var _mainContext: WebInspectorContext?

    /// The main-actor context for UIKit/AppKit clients.
    ///
    /// The context is created lazily and starts observing the inspected page
    /// when first accessed.
    package var mainContext: WebInspectorContext {
        if let context = _mainContext {
            return context
        }
        let context = WebInspectorContext(self)
        _mainContext = context
        context.start()
        return context
    }

    /// Creates a container from an existing proxy connection.
    package init(proxy: WebInspectorProxy) {
        self.proxy = proxy
        domainEnablement = WebInspectorDomainEnablementRegistry()
    }

    /// Attaches to a web view and creates a container for the resulting proxy.
    package convenience init(
        attachingTo webView: WKWebView,
        configuration: WebInspectorProxy.Configuration = .init()
    ) async throws {
        let proxy = try await WebInspectorProxy(attachingTo: webView, configuration: configuration)
        self.init(proxy: proxy)
    }

    /// Stops the main context and closes the underlying proxy connection.
    package func close() async {
        await _mainContext?.stop()
        await proxy.close()
    }
}
