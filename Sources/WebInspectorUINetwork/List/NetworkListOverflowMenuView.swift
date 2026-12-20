#if canImport(UIKit)
import WebInspectorUIBase
import SwiftUI

@MainActor
package struct NetworkListOverflowMenuView: View {
    package var model: NetworkPanelModel
    let shareSummary: @MainActor () -> Void

    package var body: some View {
        Button(action: shareSummary) {
            Label(String(localized: "network.action.export", defaultValue: "Share Filtered Summary (JSON)…", bundle: WebInspectorUILocalization.bundle), systemImage: "square.and.arrow.up")
        }
        .disabled(!model.hasClearableRequests)

        Button(role: .destructive) {
            model.clearRequests()
        } label: {
            Label(String(localized: "network.controls.clear", bundle: WebInspectorUILocalization.bundle), systemImage: "trash")
        }
        .disabled(model.hasClearableRequests == false)
    }
}
#endif
