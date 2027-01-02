import Foundation
import WebInspectorProxyKit

/// One ordered feed. A command captures its progress before sending, so a
/// reply can only wait for events from the subscription that received it.
@MainActor
final class WebInspectorEventPump {
    let progress = Progress()
    private let apply: (WebInspectorProxyEvent, UInt64) -> Void
    private let onFailure: (any Error) -> Void
    private var task: Task<Void, Never>?

    init(
        apply: @escaping (WebInspectorProxyEvent, UInt64) -> Void,
        onFailure: @escaping (any Error) -> Void
    ) {
        self.apply = apply
        self.onFailure = onFailure
    }

    deinit {
        task?.cancel()
        performInspectorCleanup { [progress] in progress.finish() }
    }

    func start(_ feed: WebInspectorProxyOrderedEventFeed) {
        let consumer = Task(priority: .userInitiated) { [weak self] in
            do {
                for try await event in feed.events {
                    guard let self, !Task.isCancelled else { return }
                    receive(event)
                }
                self?.stop()
            } catch {
                self?.stop(throwing: error)
            }
        }
        // Stop can run while the proxy is setting up the feed. Cancel its
        // consumer as well to unregister the producer in that case.
        guard !progress.isFinished else {
            consumer.cancel()
            return
        }
        progress.advance(to: feed.initialSequence)
        task = consumer
    }

    func receive(_ event: WebInspectorProxyOrderedEvent) {
        guard !progress.isFinished else { return }
        precondition(event.sequence > progress.sequence, "Ordered event sequence must increase monotonically.")
        if let value = event.event {
            apply(value, event.sequence)
        }
        // A subscriber can stop the feed synchronously during application.
        progress.advance(to: event.sequence)
    }

    func stop(throwing error: (any Error)? = nil) {
        guard !progress.isFinished else { return }
        progress.finish()
        task?.cancel()
        task = nil
        if let error { onFailure(error) }
    }

    @MainActor
    final class Progress {
        private struct Waiter {
            let sequence: UInt64
            let resume: () -> Void
        }

        private(set) var sequence: UInt64 = 0
        private(set) var isFinished = false
        private var waiters: [UUID: Waiter] = [:]

        /// Cancellation ends only this wait. A discarded reply is cleaned up
        /// once preceding events have been applied or the feed has ended.
        func wait(
            through boundary: UInt64,
            registration: ReplyPromise<Void>? = nil,
            onDiscardedReply: (() -> Void)? = nil
        ) async -> Bool {
            if !isFinished, !Task.isCancelled, sequence < boundary {
                let promise = ReplyPromise<Void>()
                let id = UUID()
                waiters[id] = Waiter(sequence: boundary) { promise.fulfill(.success(())) }
                registration?.fulfill(.success(()))
                _ = try? await promise.value()
                waiters[id] = nil
            }
            guard isFinished || Task.isCancelled else { return true }
            if let onDiscardedReply {
                if isFinished || sequence >= boundary {
                    onDiscardedReply()
                } else {
                    waiters[UUID()] = Waiter(sequence: boundary, resume: onDiscardedReply)
                }
            }
            return false
        }

        func advance(to sequence: UInt64) {
            guard !isFinished else { return }
            self.sequence = sequence
            for (id, waiter) in waiters where waiter.sequence <= sequence {
                waiters[id] = nil
                waiter.resume()
            }
        }

        func finish() {
            isFinished = true
            for waiter in waiters.values {
                waiter.resume()
            }
            waiters.removeAll()
        }
    }
}
