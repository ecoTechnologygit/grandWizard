import Foundation
import XCTest
@testable import GrandWizardClient

final class AccessPassTests: XCTestCase {
    func testParsesSupportedAccessPassShapes() throws {
        XCTAssertEqual(try AccessPassParser.parse("owner-token").ownerToken, "owner-token")
        XCTAssertEqual(try AccessPassParser.parse("gw:owner-token").ownerToken, "owner-token")
        XCTAssertEqual(try AccessPassParser.parse("https://owner.example/setup#gw=owner-token%2Eabc").ownerToken, "owner-token.abc")

        let envelope = base64URL("""
        {"endpoint":"https://backend.example///","owner-token":"envelope-token","owner-id":"owner-ios"}
        """)
        let parsed = try AccessPassParser.parse(envelope)
        XCTAssertEqual(parsed.ownerToken, "envelope-token")
        XCTAssertEqual(parsed.backendURL, "https://backend.example")
        XCTAssertEqual(parsed.ownerID, "owner-ios")
    }

    func testSettingsRestoresReplacesAndClearsTokenWithoutDisplayingIt() throws {
        let defaults = UserDefaults(suiteName: "GrandWizardClientTests-\(UUID().uuidString)")!
        let store = InMemoryOwnerTokenStore()
        let settings = OwnerSettings(appConfiguration: AppConfiguration(defaultBackendURL: "https://default.example", defaultOwnerID: "owner-default"), defaults: defaults, tokenStore: store)

        XCTAssertFalse(settings.ownerTokenRestored)
        try settings.importPass(base64URL("{" + "\"backendUrl\":\"https://backend.example\",\"ownerToken\":\"secret-one\",\"ownerId\":\"owner-ios\"" + "}"))
        XCTAssertTrue(settings.ownerTokenRestored)
        XCTAssertEqual(settings.backendURL, "https://backend.example")
        XCTAssertEqual(settings.ownerID, "owner-ios")
        XCTAssertEqual(try settings.currentConfiguration().ownerToken, "secret-one")

        try settings.importPass("gw:secret-two")
        XCTAssertEqual(try settings.currentConfiguration().ownerToken, "secret-two")
        XCTAssertEqual(settings.backendURL, "https://backend.example")
        XCTAssertEqual(settings.ownerID, "owner-ios")

        let relaunched = OwnerSettings(appConfiguration: AppConfiguration(defaultBackendURL: "https://default.example", defaultOwnerID: "owner-default"), defaults: defaults, tokenStore: store)
        XCTAssertTrue(relaunched.ownerTokenRestored)
        XCTAssertEqual(try relaunched.currentConfiguration().ownerToken, "secret-two")

        try relaunched.clearPass()
        XCTAssertFalse(relaunched.ownerTokenRestored)
        XCTAssertThrowsError(try relaunched.currentConfiguration()) { error in
            let clientError = error as? ClientError
            XCTAssertEqual(clientError?.stage, .auth)
            XCTAssertFalse(clientError?.errorDescription?.contains("secret-two") ?? true)
        }
    }

    func testKeychainStoreRestoresReplacesAndClearsToken() throws {
        let store = KeychainOwnerTokenStore(service: "com.grandwizard.tests.\(UUID().uuidString)", account: "owner")
        try? store.clearToken()
        XCTAssertNil(try store.loadToken())

        try store.saveToken("keychain-secret-one")
        XCTAssertEqual(try store.loadToken(), "keychain-secret-one")
        try store.saveToken("keychain-secret-two")
        XCTAssertEqual(try store.loadToken(), "keychain-secret-two")

        try store.clearToken()
        XCTAssertNil(try store.loadToken())
    }

    func testInvalidPassesProduceSafeAuthError() {
        XCTAssertThrowsError(try AccessPassParser.parse("gw:   ")) { error in
            let clientError = error as? ClientError
            XCTAssertEqual(clientError?.stage, .auth)
            XCTAssertFalse(clientError?.message.contains("gw:") ?? true)
        }
    }
}

final class VideoMetadataTests: XCTestCase {
    func testLoadsReadableVideoMetadataWithoutReadingFileIntoMemory() async throws {
        let url = try temporaryFile(named: "clip.mov", bytes: Data(repeating: 0x42, count: 128))
        let loader = LocalVideoMetadataLoader(durationLoader: StubDurationLoader(duration: 61_000))

        let video = try await loader.load(url: url)

        XCTAssertEqual(video.fileURL, url)
        XCTAssertEqual(video.filename, "clip.mov")
        XCTAssertTrue(video.contentType.hasPrefix("video/"))
        XCTAssertEqual(video.byteSize, 128)
        XCTAssertEqual(video.durationMilliseconds, 61_000)
    }

    func testRejectsMissingNonVideoUnreadableAndNonPositiveDuration() async throws {
        let loader = LocalVideoMetadataLoader(durationLoader: StubDurationLoader(duration: 1))
        await assertClientError(stage: .metadata) { _ = try await loader.load(url: nil) }

        let textURL = try temporaryFile(named: "notes.txt", bytes: Data("not video".utf8))
        await assertClientError(stage: .metadata) { _ = try await loader.load(url: textURL) }

        let missingURL = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString).appendingPathExtension("mov")
        await assertClientError(stage: .metadata) { _ = try await loader.load(url: missingURL) }

        let videoURL = try temporaryFile(named: "zero.mov", bytes: Data([1, 2, 3]))
        let zeroDuration = LocalVideoMetadataLoader(durationLoader: StubDurationLoader(duration: 0))
        await assertClientError(stage: .metadata) { _ = try await zeroDuration.load(url: videoURL) }
    }
}

final class WorkflowContractTests: XCTestCase {
    func testOwnerWorkflowUsesExistingRequestContractAndReturnedStorageInstructions() async throws {
        let fileURL = try temporaryFile(named: "match.mov", bytes: Data(repeating: 0x7A, count: 64))
        let video = LocalVideo(fileURL: fileURL, filename: "match.mov", contentType: "video/quicktime", byteSize: 64, durationMilliseconds: 61_000)
        let transport = MockTransport()
        transport.enqueueData(status: 201, json: [
            "upload_session_id": "upload-session-ios",
            "owner_id": "owner-ios",
            "filename": "stored.mov",
            "content_type": "video/quicktime",
            "byte_size": 64,
            "duration_ms": 61_000,
            "source_uri": "gs://bucket/uploads/owner-ios/upload-session-ios/stored.mov",
            "upload": [
                "mode": "firebase-resumable",
                "method": "PATCH",
                "url": "https://storage-upload.example/session-1?signature=redacted",
                "headers": ["Content-Type": "video/quicktime", "X-Goog-Upload-Command": "upload, finalize"],
                "storage_path": "uploads/owner-ios/upload-session-ios/stored.mov",
            ],
        ])
        transport.enqueueUpload(status: 204)
        transport.enqueueData(status: 201, json: job("job-ios", state: "created", history: ["created"]))
        transport.enqueueData(status: 200, json: job("job-ios", state: "transcribed", history: ["created", "video_ingested", "transcribed"]))
        transport.enqueueData(status: 200, json: job("job-ios", state: "delivered", history: ["created", "video_ingested", "transcribed", "delivered"]))
        transport.enqueueData(status: 200, json: deliveryResult(jobID: "job-ios"))
        let workflow = GrandWizardWorkflow(transport: transport, timeoutSeconds: 1)
        let events = EventRecorder()

        let result = try await workflow.run(
            video: video,
            configuration: OwnerConfiguration(backendURL: "https://backend.example///", ownerID: "owner-ios", ownerToken: "secret-token"),
            onEvent: { events.append($0) }
        )

        XCTAssertEqual(result.job.job_id, "job-ios")
        XCTAssertEqual(result.job.state, "delivered")
        XCTAssertEqual(events.values.filter { $0.jobState == "delivered" }.isEmpty, false)

        let calls = transport.calls
        XCTAssertEqual(calls.map(\.kind), [.data, .upload, .data, .data, .data, .data])
        XCTAssertEqual(calls[0].request.url?.absoluteString, "https://backend.example/uploads")
        XCTAssertEqual(calls[0].request.httpMethod, "POST")
        XCTAssertEqual(calls[0].request.value(forHTTPHeaderField: "Authorization"), "Bearer secret-token")
        XCTAssertEqual(calls[0].request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertEqual(try decodedBody(calls[0].request), [
            "owner_id": "owner-ios",
            "filename": "match.mov",
            "content_type": "video/quicktime",
            "byte_size": 64,
            "duration_ms": 61_000,
        ] as NSDictionary)

        XCTAssertEqual(calls[1].request.url?.absoluteString, "https://storage-upload.example/session-1?signature=redacted")
        XCTAssertEqual(calls[1].request.httpMethod, "PATCH")
        XCTAssertEqual(calls[1].request.allHTTPHeaderFields, ["Content-Type": "video/quicktime", "X-Goog-Upload-Command": "upload, finalize"])
        XCTAssertNil(calls[1].request.value(forHTTPHeaderField: "Authorization"))
        XCTAssertEqual(calls[1].fileURL, fileURL)

        XCTAssertEqual(calls[2].request.url?.absoluteString, "https://backend.example/jobs")
        XCTAssertEqual(try decodedBody(calls[2].request), [
            "content_type": "video/quicktime",
            "duration_ms": 61_000,
            "filename": "stored.mov",
            "owner_id": "owner-ios",
            "platform_ids": [],
            "source_uri": "gs://bucket/uploads/owner-ios/upload-session-ios/stored.mov",
            "upload_session_id": "upload-session-ios",
        ] as NSDictionary)
        XCTAssertEqual(calls[3].request.url?.absoluteString, "https://backend.example/jobs/job-ios/advance")
        XCTAssertEqual(try decodedBody(calls[3].request), ["platform_config_selection": "default", "platform_ids": []] as NSDictionary)
        XCTAssertEqual(calls[5].request.url?.absoluteString, "https://backend.example/jobs/job-ios/result?owner_id=owner-ios")
        XCTAssertEqual(calls[5].request.httpMethod, "GET")
    }

    func testFailedDirectUploadDoesNotCreateAJobAndKeepsSignedURLSafe() async throws {
        let transport = MockTransport()
        transport.enqueueData(status: 201, json: [
            "source_uri": "gs://bucket/raw.mov",
            "upload": ["method": "POST", "url": "https://storage-upload.example/session-secret", "headers": ["X-Test": "1"]],
        ])
        transport.enqueueUpload(status: 403, json: ["error": "https://storage-upload.example/session-secret rejected"])
        let workflow = GrandWizardWorkflow(transport: transport, timeoutSeconds: 1)

        await assertClientError(stage: .directUpload, status: 403) {
            _ = try await workflow.run(video: sampleVideo(), configuration: sampleConfiguration())
        }
        XCTAssertEqual(transport.calls.map(\.kind), [.data, .upload])
    }

    func testFailedJobStateIsTerminalAndDoesNotFetchDelivery() async throws {
        let transport = MockTransport()
        enqueueSuccessfulUploadAndCreate(on: transport)
        transport.enqueueData(status: 200, json: job("job-failed", state: "failed", history: ["created", "failed"], failureReason: "transcription failed"))
        let workflow = GrandWizardWorkflow(transport: transport, timeoutSeconds: 1)
        let events = EventRecorder()

        await assertClientError(stage: .jobProcess, status: 200) {
            _ = try await workflow.run(video: sampleVideo(), configuration: sampleConfiguration(), onEvent: { events.append($0) })
        }
        XCTAssertTrue(events.values.contains { $0.jobState == "failed" && $0.failureReason == "transcription failed" })
        XCTAssertFalse(transport.calls.contains { $0.request.url?.absoluteString.contains("/result?") == true })
    }

    func testSafeAuthMalformedNetworkAndTimeoutFailures() async throws {
        let authTransport = MockTransport()
        authTransport.enqueueData(status: 401, json: ["message": "bad secret-token"])
        await assertClientError(stage: .auth, status: 401) {
            _ = try await GrandWizardWorkflow(transport: authTransport, timeoutSeconds: 1).run(video: sampleVideo(), configuration: sampleConfiguration())
        }

        let malformedTransport = MockTransport()
        malformedTransport.enqueueData(status: 201, json: ["source_uri": "gs://bucket/raw.mov"])
        await assertClientError(stage: .malformedResponse, status: 201) {
            _ = try await GrandWizardWorkflow(transport: malformedTransport, timeoutSeconds: 1).run(video: sampleVideo(), configuration: sampleConfiguration())
        }

        let networkTransport = MockTransport()
        networkTransport.enqueueData(error: URLError(.notConnectedToInternet))
        await assertClientError(stage: .network) {
            _ = try await GrandWizardWorkflow(transport: networkTransport, timeoutSeconds: 1).run(video: sampleVideo(), configuration: sampleConfiguration())
        }

        let timeoutTransport = MockTransport()
        timeoutTransport.enqueueData(delayNanoseconds: 1_000_000_000, status: 201, json: [:])
        await assertClientError(stage: .timeout) {
            _ = try await GrandWizardWorkflow(transport: timeoutTransport, timeoutSeconds: 0.001).run(video: sampleVideo(), configuration: sampleConfiguration())
        }
    }
}

final class DeliveryPresentationTests: XCTestCase {
    func testRendersOnlyReturnedDeliveryLinksCaptionsAndSourceUnavailableReason() {
        let presentation = DeliveryPresentation(result: deliveryResult(jobID: "job-ios", sourceURL: nil))

        XCTAssertEqual(presentation.clipDownloadLinks, [DeliveryLink(title: "clip-1.mp4", url: "https://cdn.example/clip-1.mp4")])
        XCTAssertEqual(presentation.summary, "A concise summary")
        XCTAssertEqual(presentation.transcriptText, "Full transcript")
        XCTAssertEqual(presentation.captions.map(\.caption), ["Caption for TikTok"])
        XCTAssertNil(presentation.sourceVideoDownloadURL)
        XCTAssertEqual(presentation.sourceVideoUnavailableReason, "Original source video access is unavailable.")
    }
}

private struct StubDurationLoader: VideoDurationLoading {
    let duration: Int
    func durationMilliseconds(for fileURL: URL) async throws -> Int { duration }
}

private final class EventRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var stored: [WorkflowEvent] = []

    var values: [WorkflowEvent] {
        lock.withLock { stored }
    }

    func append(_ event: WorkflowEvent) {
        lock.withLock { stored.append(event) }
    }
}

private final class MockTransport: HTTPTransport, @unchecked Sendable {
    struct Call: Equatable {
        enum Kind { case data, upload }
        var kind: Kind
        var request: URLRequest
        var fileURL: URL?
    }

    private struct Stub {
        var delayNanoseconds: UInt64
        var response: HTTPResponse?
        var error: Error?
    }

    private(set) var calls: [Call] = []
    private var dataStubs: [Stub] = []
    private var uploadStubs: [Stub] = []
    private let lock = NSLock()

    func enqueueData(delayNanoseconds: UInt64 = 0, status: Int, json: Any) {
        enqueue(&dataStubs, delayNanoseconds: delayNanoseconds, status: status, json: json)
    }

    func enqueueData(error: Error) {
        lock.withLock { dataStubs.append(Stub(delayNanoseconds: 0, response: nil, error: error)) }
    }

    func enqueueUpload(delayNanoseconds: UInt64 = 0, status: Int, json: Any? = nil) {
        enqueue(&uploadStubs, delayNanoseconds: delayNanoseconds, status: status, json: json ?? [:])
    }

    func data(for request: URLRequest) async throws -> HTTPResponse {
        try await respond(kind: .data, request: request, fileURL: nil)
    }

    func upload(for request: URLRequest, fromFile fileURL: URL) async throws -> HTTPResponse {
        try await respond(kind: .upload, request: request, fileURL: fileURL)
    }

    private func enqueue(_ stubs: inout [Stub], delayNanoseconds: UInt64, status: Int, json: Any) {
        let body = try! JSONSerialization.data(withJSONObject: json, options: [.sortedKeys])
        lock.withLock { stubs.append(Stub(delayNanoseconds: delayNanoseconds, response: HTTPResponse(statusCode: status, body: body), error: nil)) }
    }

    private func respond(kind: Call.Kind, request: URLRequest, fileURL: URL?) async throws -> HTTPResponse {
        let stub: Stub = lock.withLock {
            calls.append(Call(kind: kind, request: request, fileURL: fileURL))
            return kind == .data ? dataStubs.removeFirst() : uploadStubs.removeFirst()
        }
        if stub.delayNanoseconds > 0 { try await Task.sleep(nanoseconds: stub.delayNanoseconds) }
        if let error = stub.error { throw error }
        return stub.response!
    }
}

private extension NSLock {
    func withLock<T>(_ body: () throws -> T) rethrows -> T {
        lock()
        defer { unlock() }
        return try body()
    }
}

private func base64URL(_ text: String) -> String {
    Data(text.utf8)
        .base64EncodedString()
        .trimmingCharacters(in: CharacterSet(charactersIn: "="))
        .replacingOccurrences(of: "+", with: "-")
        .replacingOccurrences(of: "/", with: "_")
}

private func temporaryFile(named name: String, bytes: Data) throws -> URL {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent("GrandWizardClientTests", isDirectory: true).appendingPathComponent(UUID().uuidString, isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let url = directory.appendingPathComponent(name)
    try bytes.write(to: url)
    return url
}

private func sampleConfiguration() -> OwnerConfiguration {
    OwnerConfiguration(backendURL: "https://backend.example", ownerID: "owner-ios", ownerToken: "secret-token")
}

private func sampleVideo() throws -> LocalVideo {
    let url = try temporaryFile(named: "sample.mov", bytes: Data([1, 2, 3, 4]))
    return LocalVideo(fileURL: url, filename: "sample.mov", contentType: "video/quicktime", byteSize: 4, durationMilliseconds: 1_000)
}

private func enqueueSuccessfulUploadAndCreate(on transport: MockTransport) {
    transport.enqueueData(status: 201, json: [
        "source_uri": "gs://bucket/raw.mov",
        "upload_session_id": "upload-session-ios",
        "filename": "sample.mov",
        "content_type": "video/quicktime",
        "duration_ms": 1_000,
        "upload": ["method": "PUT", "url": "https://storage.example/session", "headers": [:]],
    ])
    transport.enqueueUpload(status: 200)
    transport.enqueueData(status: 201, json: job("job-failed", state: "created", history: ["created"]))
}

private func job(_ jobID: String, state: String, history: [String], failureReason: String? = nil) -> [String: Any] {
    var payload: [String: Any] = [
        "job_id": jobID,
        "owner_id": "owner-ios",
        "state": state,
        "state_history": history.enumerated().map { ["state": $0.element, "step": $0.offset] },
    ]
    if let failureReason { payload["failure_reason"] = failureReason }
    return payload
}

private func deliveryResult(jobID: String, sourceURL: String? = nil) -> DeliveryResult {
    DeliveryResult(
        job: ClipJob(job_id: jobID, owner_id: "owner-ios", state: "delivered", state_history: nil, failure_reason: nil),
        delivery: DeliveryManifest(
            clip_assets: [
                ClipAsset(asset_id: "asset-1", highlight_id: "highlight-1", source_range: TimestampRange(start_ms: 1, end_ms: 2), uri: "gs://bucket/clip-1.mp4", filename: "clip-1.mp4", content_type: "video/mp4", byte_size: 20, download_url: "https://cdn.example/clip-1.mp4"),
                ClipAsset(asset_id: "asset-2", highlight_id: "highlight-2", source_range: nil, uri: "gs://bucket/clip-2.mp4", filename: "clip-2.mp4", content_type: "video/mp4", byte_size: 20, download_url: nil),
            ],
            full_text_output: FullTextOutput(asset_id: "text", uri: "gs://bucket/text.json", transcript_text: "Full transcript", summary: "A concise summary", segment_count: 1, download_url: "https://cdn.example/text.json"),
            highlight_text_outputs: [
                HighlightTextOutput(highlight_id: "highlight-1", by_platform: [
                    "tiktok": PlatformText(platform_id: "tiktok", headline: "Headline", caption: "Caption for TikTok", tags: ["#grandwizard"]),
                ]),
            ]
        ),
        source_video: SourceVideoAccess(filename: "source.mov", content_type: "video/quicktime", download_url: sourceURL, unavailable_reason: sourceURL == nil ? "Original source video access is unavailable." : nil)
    )
}

private func deliveryResult(jobID: String) -> [String: Any] {
    [
        "job": job(jobID, state: "delivered", history: ["created", "delivered"]),
        "delivery": [
            "clip_assets": [[
                "asset_id": "asset-1",
                "highlight_id": "highlight-1",
                "source_range": ["start_ms": 0, "end_ms": 10_000],
                "uri": "gs://bucket/clip-1.mp4",
                "filename": "clip-1.mp4",
                "content_type": "video/mp4",
                "byte_size": 20,
                "download_url": "https://cdn.example/clip-1.mp4",
            ]],
            "full_text_output": [
                "asset_id": "text",
                "uri": "gs://bucket/text.json",
                "transcript_text": "Full transcript",
                "summary": "A concise summary",
                "segment_count": 1,
                "download_url": "https://cdn.example/text.json",
            ],
            "highlight_text_outputs": [[
                "highlight_id": "highlight-1",
                "by_platform": ["tiktok": ["platform_id": "tiktok", "headline": "Headline", "caption": "Caption for TikTok", "tags": ["#grandwizard"]]],
            ]],
        ],
        "source_video": [
            "filename": "source.mov",
            "content_type": "video/quicktime",
            "download_url": NSNull(),
            "unavailable_reason": "Original source video access is unavailable.",
        ],
    ]
}

private func decodedBody(_ request: URLRequest) throws -> NSDictionary {
    let body = try XCTUnwrap(request.httpBody)
    let object = try XCTUnwrap(try JSONSerialization.jsonObject(with: body) as? NSDictionary)
    return object
}

private func assertClientError(stage: WorkflowStage, status: Int? = nil, operation: () async throws -> Void) async {
    do {
        try await operation()
        XCTFail("Expected ClientError")
    } catch let error as ClientError {
        XCTAssertEqual(error.stage, stage)
        XCTAssertEqual(error.statusCode, status)
        XCTAssertFalse(error.errorDescription?.contains("secret-token") ?? true)
        XCTAssertFalse(error.errorDescription?.contains("storage-upload.example") ?? true)
    } catch {
        XCTFail("Expected ClientError, got \(error)")
    }
}
