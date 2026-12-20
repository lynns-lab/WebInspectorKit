#if canImport(UIKit)
import WebInspectorUIBase
import WebInspectorDataKit
import ObservationBridge
import UIKit

@MainActor
package final class NetworkListCell: UICollectionViewListCell {
    private let statusIndicatorView = UIView(frame: CGRect(origin: .zero, size: CGSize(width: 8, height: 8)))
    private let fileTypeLabel = UILabel()
    private var entryObservation: PortableObservationTracking.Token?
    private weak var observedEntry: NetworkListEntry?
    private var isRenderingActive = true

    override init(frame: CGRect) {
        super.init(frame: frame)
        configureStaticViews()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        nil
    }

    isolated deinit {
        entryObservation?.cancel()
    }

    override package func prepareForReuse() {
        super.prepareForReuse()
        unbind()
    }

    package func bind(entry: NetworkListEntry, renderingActive: Bool) {
        if observedEntry !== entry {
            cancelEntryObservation()
            observedEntry = entry
        }
        setRenderingActive(renderingActive)
    }

    package func setRenderingActive(_ isActive: Bool) {
        guard isRenderingActive != isActive else {
            if isActive {
                renderObservedEntry()
                startRequestObservationIfNeeded()
            }
            return
        }

        isRenderingActive = isActive
        if isActive {
            renderObservedEntry()
            startRequestObservationIfNeeded()
        } else {
            cancelEntryObservation()
        }
    }

    package func unbind() {
        cancelEntryObservation()
        observedEntry = nil
        accessibilityValue = nil
        render(displayName: "", statusSeverity: .neutral, fileTypeLabel: "")
    }

    var boundEntry: NetworkListEntry? {
        observedEntry
    }

    private func startRequestObservationIfNeeded() {
        guard entryObservation == nil,
              let observedEntry else {
            return
        }
        entryObservation = withPortableContinuousObservation { [weak self, weak observedEntry] _ in
            guard let self,
                  let observedEntry,
                  self.isRenderingActive,
                  self.observedEntry === observedEntry else {
                return
            }
            render(entry: observedEntry)
        }
    }

    private func renderObservedEntry() {
        guard let observedEntry else {
            return
        }
        render(entry: observedEntry)
    }

    private func configureStaticViews() {
        statusIndicatorView.accessibilityIdentifier = "WebInspector.Network.List.StatusIndicator"
        statusIndicatorView.layer.cornerRadius = 4

        fileTypeLabel.accessibilityIdentifier = "WebInspector.Network.List.FileTypeLabel"
        fileTypeLabel.textColor = .secondaryLabel
        fileTypeLabel.font = .preferredFont(forTextStyle: .footnote)
        fileTypeLabel.adjustsFontForContentSizeCategory = true

        contentConfiguration = Self.makeContentConfiguration()
        updateAccessories()
    }

    override package func layoutSubviews() {
        updateAccessories()
        super.layoutSubviews()
    }

    private func updateAccessories() {
        // Leave room for the status dot, disclosure indicator and a readable name.
        let nameWidth = UIFont.preferredFont(forTextStyle: .subheadline, compatibleWith: traitCollection).pointSize * 9
        let availableWidth = bounds.width - layoutMargins.left - layoutMargins.right - 64
        let showsType = availableWidth >= nameWidth + fileTypeLabel.intrinsicContentSize.width
        guard accessories.isEmpty || showsType != (accessories.count == 3) else { return }

        var items: [UICellAccessory] = [
            .customView(configuration: .init(
                customView: statusIndicatorView,
                placement: .leading(),
                reservedLayoutWidth: .custom(8),
                maintainsFixedSize: true
            ))
        ]
        if showsType {
            items.append(.customView(configuration: .init(
                customView: fileTypeLabel,
                placement: .trailing(),
                reservedLayoutWidth: .actual,
                maintainsFixedSize: false
            )))
        }
        items.append(.disclosureIndicator())
        accessories = items
    }

    private func render(
        displayName: String,
        statusSeverity: NetworkDisplay.StatusSeverity,
        fileTypeLabel: String
    ) {
        render(displayName: displayName)
        renderAccessories(statusSeverity: statusSeverity, fileTypeLabel: fileTypeLabel)
    }

    private func render(entry: NetworkListEntry) {
        let requests = entry.requests
        let representativeRequest = entry.representativeRequest
        let countSuffix = requests.count > 1 ? " ×\(requests.count)" : ""
        let typeAndCount = representativeRequest.fileTypeLabel + countSuffix
        accessibilityValue = typeAndCount
        render(
            displayName: representativeRequest.displayName,
            statusSeverity: entry.statusSeverity,
            fileTypeLabel: typeAndCount
        )
    }

    private func render(displayName: String) {
        var content = (contentConfiguration as? UIListContentConfiguration) ?? Self.makeContentConfiguration()
        guard content.text != displayName else {
            return
        }
        content.text = displayName
        contentConfiguration = content
    }

    private func renderAccessories(
        statusSeverity: NetworkDisplay.StatusSeverity,
        fileTypeLabel: String
    ) {
        let color = statusSeverity.color
        if statusIndicatorView.backgroundColor?.isEqual(color) != true {
            statusIndicatorView.backgroundColor = color
        }
        if self.fileTypeLabel.text != fileTypeLabel {
            self.fileTypeLabel.text = fileTypeLabel
            setNeedsLayout()
        }
    }

    private func cancelEntryObservation() {
        entryObservation?.cancel()
        entryObservation = nil
    }

    private static func makeContentConfiguration() -> UIListContentConfiguration {
        var content = UIListContentConfiguration.cell()
        content.secondaryText = nil
        content.textProperties.numberOfLines = 2
        content.textProperties.lineBreakMode = .byTruncatingMiddle
        let descriptor = UIFontDescriptor.preferredFontDescriptor(
            withTextStyle: .subheadline
        ).addingAttributes([
            .traits: [UIFontDescriptor.TraitKey.weight: UIFont.Weight.semibold],
        ])
        content.textProperties.font = UIFont(descriptor: descriptor, size: 0)
        content.textProperties.adjustsFontForContentSizeCategory = true
        return content
    }
}

#if DEBUG
extension NetworkListCell {
    package var fileTypeLabelForTesting: String? {
        fileTypeLabel.text
    }

    package var hasActiveRequestObservationForTesting: Bool {
        entryObservation != nil
    }

    package var entryObservationForTesting: PortableObservationTracking.Token? {
        entryObservation
    }

    package var observedEntryForTesting: NetworkListEntry? {
        observedEntry
    }
}
#endif
#endif
