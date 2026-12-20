#if canImport(UIKit)
import UIKit
import UniformTypeIdentifiers
import WebInspectorDataKit
import WebInspectorUIBase

@MainActor
enum NetworkSharing {
    static var copyTitle: String {
        String(localized: "Copy", bundle: WebInspectorUILocalization.bundle)
    }

    static var shareTitle: String {
        String(localized: "network.action.share", defaultValue: "Share…", bundle: WebInspectorUILocalization.bundle)
    }

    static func copyAction(_ text: String, title: String = copyTitle) -> UIAction {
        UIAction(title: title, image: UIImage(systemName: "doc.on.doc")) { _ in
            UIPasteboard.general.string = text
        }
    }

    static func copyAccessibilityAction(_ text: String) -> UIAccessibilityCustomAction {
        UIAccessibilityCustomAction(name: copyTitle, image: UIImage(systemName: "doc.on.doc")) { _ in
            UIPasteboard.general.string = text
            return true
        }
    }

    static func copyMenu(_ text: String) -> UIContextMenuConfiguration {
        UIContextMenuConfiguration(identifier: nil, previewProvider: nil) { _ in
            UIMenu(children: [copyAction(text)])
        }
    }

    static func requestActions(_ request: NetworkRequest) -> [UIAction] {
        var actions = [copyAction(
            request.url,
            title: String(localized: "network.action.copy_url", defaultValue: "Copy URL", bundle: WebInspectorUILocalization.bundle)
        )]
        if !request.requestHeaders.isEmpty {
            actions.append(copyAction(
                headerText(request.requestHeaders),
                title: String(localized: "network.action.copy_request", defaultValue: "Copy Request Headers", bundle: WebInspectorUILocalization.bundle)
            ))
        }
        if !request.responseHeaders.isEmpty {
            actions.append(copyAction(
                headerText(request.responseHeaders),
                title: String(localized: "network.action.copy_response", defaultValue: "Copy Response Headers", bundle: WebInspectorUILocalization.bundle)
            ))
        }
        return actions
    }

    static func headerText(_ headers: [String: String]) -> String {
        headers.sorted { $0.key < $1.key }
            .map { "\($0.key): \($0.value)" }
            .joined(separator: "\n")
    }

    static func activityController(
        name: String,
        type: UTType,
        data: @escaping @Sendable () throws -> Data
    ) -> UIActivityViewController {
        let item = provider(name: name, type: type, data: data)
        let configuration = UIActivityItemsConfiguration(itemProviders: [item])
        return UIActivityViewController(activityItemsConfiguration: configuration)
    }

    static func provider(
        name: String,
        type: UTType,
        data: @escaping @Sendable () throws -> Data
    ) -> NSItemProvider {
        let provider = NSItemProvider()
        provider.suggestedName = name
        provider.registerDataRepresentation(forTypeIdentifier: type.identifier, visibility: .all) { completion in
            Task.detached {
                do {
                    completion(try data(), nil)
                } catch {
                    completion(nil, error)
                }
            }
            return nil
        }
        return provider
    }
}
#endif
