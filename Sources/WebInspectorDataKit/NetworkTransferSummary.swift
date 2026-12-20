import WebInspectorProxyKit

/// Fields shared by the Headers panel and the filtered network export.
package struct NetworkTransferSummary: Encodable, Sendable {
    package let priority: String?
    package let durationMilliseconds: Double?
    package let dnsMilliseconds: Double?
    package let connectionMilliseconds: Double?
    package let tlsMilliseconds: Double?
    package let responseMilliseconds: Double?
    package let downloadMilliseconds: Double?
    package let requestHeaderBytes: Int?
    package let requestBodyBytes: Int?
    package let responseHeaderBytes: Int?
    package let responseBodyBytes: Int?
    package let decodedBodyBytes: Int?

    @MainActor
    package init(request: NetworkRequest) {
        func milliseconds(from start: Double?, to end: Double?) -> Double? {
            guard let start, let end, end >= start else { return nil }
            let duration = (end - start) * 1_000
            return duration.isFinite ? duration : nil
        }

        let timing = request.timing
        let fetch = timing?.fetchStart.flatMap { $0 >= (timing?.startTime ?? 0) ? $0 : nil } ?? timing?.startTime
        func timestamp(_ offset: Double?) -> Double? {
            guard let fetch, let offset, offset > 0 else { return nil }
            return fetch + offset / 1_000
        }

        let start = timing?.startTime ?? request.requestSentTimestamp ?? fetch
        let end = request.finishedOrFailedTimestamp
        let isHTTPTransfer = request.webSocket == nil && request.responseSource != "memory-cache"
        // The response event can be delivered after WebKit's recorded finish time.
        let response = timestamp(timing?.responseStart) ?? request.responseReceivedTimestamp
        durationMilliseconds = milliseconds(from: start, to: end)
        if let response, response >= (start ?? response), response <= (end ?? response) {
            responseMilliseconds = milliseconds(from: start, to: response)
            downloadMilliseconds = isHTTPTransfer ? milliseconds(from: response, to: end) : nil
        } else {
            responseMilliseconds = nil
            downloadMilliseconds = nil
        }
        dnsMilliseconds = milliseconds(from: timestamp(timing?.domainLookupStart), to: timestamp(timing?.domainLookupEnd))
        let connectionEnd = timestamp(timing?.connectEnd)
        connectionMilliseconds = milliseconds(from: timestamp(timing?.connectStart), to: connectionEnd)
        tlsMilliseconds = milliseconds(from: timestamp(timing?.secureConnectionStart), to: connectionEnd)
        let metrics = request.metrics
        priority = metrics?.priority
        requestHeaderBytes = metrics?.requestHeaderBytesSent.map { max(0, $0) }
        requestBodyBytes = metrics?.requestBodyBytesSent.map { max(0, $0) }
        responseHeaderBytes = metrics?.responseHeaderBytesReceived.map { max(0, $0) }
        // Only expose normalized totals when the corresponding metric was measured.
        responseBodyBytes = isHTTPTransfer && metrics?.encodedDataLength != nil ? request.encodedDataLength : nil
        decodedBodyBytes = isHTTPTransfer && metrics?.decodedBodyLength != nil ? request.decodedDataLength : nil
    }
}
