#if canImport(UIKit)
import UIKit
import WebInspectorDataKit
import WebInspectorProxyKit
import WebInspectorUIBase

@MainActor
package final class ConsoleViewController: UIViewController, UISearchResultsUpdating, UISearchControllerDelegate, ConsoleTranscriptObserver {
    private let context: WebInspectorContext
    private var runtimes: [WebInspectorTarget.ID: RuntimeInspector] = [:]
    private var evaluating: RuntimeInspector?
    let prompt = ConsolePrompt()
    private(set) var evaluationTask: Task<Void, Never>?
    let output = ConsoleOutputView()
    private let search = UISearchController(searchResultsController: nil)

    package init(context: WebInspectorContext) {
        self.context = context
        super.init(nibName: nil, bundle: nil)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        nil
    }

    isolated deinit {
        evaluating?.discardConsoleResults()
    }

    package override func viewDidLoad() {
        super.viewDidLoad()
        applyBackgroundFromTraits()
        if #available(iOS 26.0, *) {
            webInspectorRegisterForBackgroundTraitChanges { controller in
                controller.applyBackgroundFromTraits()
            }
            registerForTraitChanges(UITraitCollection.systemTraitsAffectingColorAppearance) { (controller: ConsoleViewController, _) in
                controller.applyBackgroundFromTraits()
            }
        }

        definesPresentationContext = true
        search.obscuresBackgroundDuringPresentation = false
        search.searchResultsUpdater = self
        search.searchBar.placeholder = String(
            localized: "console.filter",
            table: "Console",
            bundle: WebInspectorUILocalization.bundle
        )
        search.delegate = self
        if #available(iOS 26.0, *) {
            navigationItem.searchController = search
            navigationItem.preferredSearchBarPlacement = .integratedButton
            navigationItem.searchBarPlacementAllowsToolbarIntegration = false
            // iOS 26 only accepts the placement item in a UIToolbar.
            if #available(iOS 27.0, *) {
                navigationItem.rightBarButtonItem = navigationItem.searchBarPlacementBarButtonItem
            }
        } else {
            navigationItem.rightBarButtonItem = UIBarButtonItem(
                systemItem: .search,
                primaryAction: UIAction { [weak self] _ in
                    guard let self else { return }
                    present(search, animated: true)
                }
            )
        }

        output.translatesAutoresizingMaskIntoConstraints = false
        output.viewport.viewportBoundsProvider = { [weak self] in
            guard let self else { return .zero }
            var region = view.bounds
            region.size.height = min(region.height, view.keyboardLayoutGuide.layoutFrame.minY + view.safeAreaInsets.bottom)
            return output.viewport.convert(region, from: view)
        }
        output.onInspect = { [weak self] objects in
            guard let self, let navigationController, navigationController.topViewController === self else { return }
            let detail = ConsoleObjectViewController(objects: objects, context: context)
            navigationController.pushViewController(detail, animated: true)
        }
        view.addSubview(output)
        prompt.translatesAutoresizingMaskIntoConstraints = false
        prompt.onSubmit = { [weak self] command in
            self?.evaluate(command)
        }
        view.addSubview(prompt)
        if #available(iOS 26.0, *) {
            let interaction = UIScrollEdgeElementContainerInteraction()
            interaction.edge = .bottom
            interaction.scrollView = output
            prompt.addInteraction(interaction)
        }
        let safe = view.safeAreaLayoutGuide
        let availableHeight = safe.topAnchor.anchorWithOffset(to: view.keyboardLayoutGuide.topAnchor)
        let promptLimit = prompt.heightAnchor.constraint(lessThanOrEqualTo: availableHeight, multiplier: 0.4)
        promptLimit.priority = UILayoutPriority(998)
        let minimumHeight = prompt.heightAnchor.constraint(greaterThanOrEqualToConstant: 40)
        minimumHeight.priority = UILayoutPriority(999)
        NSLayoutConstraint.activate([
            output.leadingAnchor.constraint(equalTo: safe.leadingAnchor),
            output.trailingAnchor.constraint(equalTo: safe.trailingAnchor),
            output.topAnchor.constraint(equalTo: view.topAnchor),
            output.bottomAnchor.constraint(equalTo: view.bottomAnchor),
            prompt.leadingAnchor.constraint(equalTo: safe.leadingAnchor, constant: 16),
            prompt.trailingAnchor.constraint(equalTo: safe.trailingAnchor, constant: -16),
            prompt.bottomAnchor.constraint(equalTo: view.keyboardLayoutGuide.topAnchor, constant: -8),
            promptLimit,
            minimumHeight
        ])

        context.observeConsoleTranscript(self)
    }

    private func applyBackgroundFromTraits() {
        view.backgroundColor = webInspectorBackgroundPolicy.backgroundColor
        webInspectorConfigureScrollEdgeObservedScrollView(
            output, backgroundColor: webInspectorBackgroundPolicy.backgroundColor, traitCollection: traitCollection
        )
    }

    package override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        let inset = view.safeAreaLayoutGuide.layoutFrame.maxY - prompt.frame.minY + 8
        if output.contentInset.bottom != inset {
            output.contentInset.bottom = inset
            output.verticalScrollIndicatorInsets.bottom = inset
        }
    }

    package func consoleMessagesDidChange(_ change: WebInspectorCollectionChange<ConsoleMessage>) {
        if case .removedAll = change {
            evaluating?.discardConsoleResults()
            runtimes.removeAll()
            endEvaluation()
        }
        output.apply(change)
    }

    package func consoleDidClearEvaluations(for targetID: WebInspectorTarget.ID) {
        guard let runtime = runtimes.removeValue(forKey: targetID) else { return }
        output.removeEvaluations(from: runtime)
        if evaluating === runtime {
            runtime.discardConsoleResults()
            endEvaluation()
        }
    }

    private func endEvaluation() {
        evaluating = nil
        prompt.evaluating = false
        evaluationTask = nil
    }

    private func evaluate(_ command: String) {
        let target: WebInspectorContext.EvaluationTarget
        do {
            target = try context.evaluationTarget()
        } catch {
            output.append(.init(text: command, level: "›"), reveal: true)
            output.append(.init(text: String(describing: error), level: "error"))
            return
        }
        let runtime = runtimes[target.id] ?? RuntimeInspector(consoleContext: context)
        runtimes[target.id] = runtime
        evaluating = runtime
        prompt.evaluating = true
        output.append(.init(text: command, level: "›", runtime: runtime), reveal: true)
        // Keep consuming a dispatched reply after dismissal so the runtime can release its handles.
        evaluationTask = Task { [weak self, runtime] in
            guard self?.evaluating === runtime else { return }
            let line: ConsoleOutputView.Line
            let boundary: UInt64?
            do {
                let (result, sequence) = try await runtime.evaluate(command, target: target)
                boundary = sequence
                line = .init(
                    text: result.object.consoleDescription,
                    level: result.isException ? "error" : "‹",
                    value: result.object,
                    runtime: runtime
                )
            } catch {
                boundary = nil
                line = .init(text: String(describing: error), level: "error", runtime: runtime)
            }
            guard let self, evaluating === runtime else { return }
            output.append(line, afterEvent: boundary)
            endEvaluation()
        }
    }

    package func didDismissSearchController(_ searchController: UISearchController) {
        searchController.searchBar.text = nil
        output.filter = ""
    }

    package func updateSearchResults(for searchController: UISearchController) {
        output.filter = searchController.searchBar.text ?? ""
    }
}
#endif
