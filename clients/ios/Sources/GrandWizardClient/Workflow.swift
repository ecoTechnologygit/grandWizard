import Foundation

public struct WorkflowEvent: Equatable, Sendable {
    public var stage: WorkflowStage
    public var status: String
    public var jobID: String?
    public var jobState: String?
    public var failureReason: String?

    public init(stage: WorkflowStage, status: String, jobID: String? = nil, jobState: String? = nil, failureReason: String? = nil) {
        self.stage = stage
        self.status = status
        self.jobID = jobID
        self.jobState = jobState
        self.failureReason = failureReason
    }
}

public struct GrandWizardWorkflow: Sendable {
    private let transport: any HTTPTransport
    private let encoder: JSONEncoder
    private let decoder: JSONDecoder
    private let timeoutNanoseconds: UInt64?
    private let maximumAdvanceCalls: Int

    public init(
        transport: any HTTPTransport = URLSessionHTTPTransport(),
        timeoutSeconds: TimeInterval? = 60,
        maximumAdvanceCalls: Int = 64
    ) {
        self.transport = transport
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        self.encoder = encoder
        self.decoder = JSONDecoder()
        self.timeoutNanoseconds = timeoutSeconds.map { UInt64(max(0.001, $0) * 1_000_000_000) }
        self.maximumAdvanceCalls = maximumAdvanceCalls
    }

    public func run(
        video: LocalVideo,
        configuration: OwnerConfiguration,
        accountID: String = "default",
        publishingPresetIDs: [String] = ["instagram-clean-insight", "tiktok-fast-insight"],
        onEvent: @Sendable (WorkflowEvent) -> Void = { _ in }
    ) async throws -> WorkflowResult {
        guard configuration.isReadyForUpload else {
            throw ClientError(stage: .auth, message: "Import the owner access pass before submitting.")
        }
        guard !publishingPresetIDs.isEmpty else {
            throw ClientError(stage: .jobCreate, message: "Select at least one publishing preset before submitting.")
        }
        let backendURL = try normalizedBackendURL(configuration.backendURL)
        let authHeaders = backendHeaders(token: configuration.ownerToken)
        var uploadSession: UploadSessionResponse?
        let scoped = video.fileURL.startAccessingSecurityScopedResource()
        defer { if scoped { video.fileURL.stopAccessingSecurityScopedResource() } }

        onEvent(WorkflowEvent(stage: .uploadSession, status: "active"))
        let sessionRequest = UploadSessionRequest(
            owner_id: configuration.ownerID,
            filename: video.filename,
            content_type: video.contentType,
            byte_size: video.byteSize,
            duration_ms: video.durationMilliseconds,
            account_id: accountID
        )
        let session: UploadSessionResponse = try await sendJSON(
            stage: .uploadSession,
            expectedStatus: 201,
            url: backendURL.appendingPathComponent("uploads"),
            method: "POST",
            headers: authHeaders,
            payload: sessionRequest
        )
        try validate(session, stage: .uploadSession)
        uploadSession = session
        onEvent(WorkflowEvent(stage: .uploadSession, status: "done"))

        onEvent(WorkflowEvent(stage: .directUpload, status: "active"))
        try await uploadVideo(video, using: session.upload)
        onEvent(WorkflowEvent(stage: .directUpload, status: "done"))

        onEvent(WorkflowEvent(stage: .jobCreate, status: "active"))
        let jobRequest = JobCreateRequest(
            owner_id: configuration.ownerID,
            source_uri: session.source_uri,
            filename: session.filename ?? video.filename,
            duration_ms: session.duration_ms ?? video.durationMilliseconds,
            content_type: session.content_type ?? video.contentType,
            publishing_preset_ids: publishingPresetIDs,
            upload_session_id: session.upload_session_id,
            account_id: accountID
        )
        var job: ClipJob = try await sendJSON(
            stage: .jobCreate,
            expectedStatus: 201,
            url: backendURL.appendingPathComponent("jobs"),
            method: "POST",
            headers: authHeaders,
            payload: jobRequest
        )
        onEvent(WorkflowEvent(stage: .jobCreate, status: "done", jobID: job.job_id, jobState: job.state))
        emitStateHistory(job, stage: .jobProcess, onEvent: onEvent)

        var advanceCalls = 0
        while job.state != "delivered" {
            if job.state == "failed" {
                let reason = OwnerConfiguration.sanitize(job.failure_reason).isEmpty ? "The job failed before delivery." : OwnerConfiguration.sanitize(job.failure_reason)
                onEvent(WorkflowEvent(stage: .jobProcess, status: "failed", jobID: job.job_id, jobState: job.state, failureReason: reason))
                throw ClientError(stage: .jobProcess, message: "Processing failed: \(reason)", statusCode: 200)
            }
            guard advanceCalls < maximumAdvanceCalls else {
                throw ClientError(stage: .timeout, message: "Clip job processing did not reach a terminal state before the client timeout.")
            }
            advanceCalls += 1
            onEvent(WorkflowEvent(stage: .jobProcess, status: "active", jobID: job.job_id, jobState: job.state))
            job = try await sendJSON(
                stage: .jobProcess,
                url: backendURL.appendingPathComponent("jobs").appendingPathComponent(job.job_id).appendingPathComponent("advance"),
                method: "POST",
                headers: authHeaders,
                payload: ["account_id": accountID]
            )
            emitStateHistory(job, stage: .jobProcess, onEvent: onEvent)
        }
        onEvent(WorkflowEvent(stage: .jobProcess, status: "done", jobID: job.job_id, jobState: job.state))

        onEvent(WorkflowEvent(stage: .deliveryFetch, status: "active", jobID: job.job_id, jobState: job.state))
        let resultURL = try jobResultURL(backendURL: backendURL, jobID: job.job_id, ownerID: configuration.ownerID, accountID: accountID)
        let delivery: DeliveryResult = try await sendBackendRequest(
            stage: .deliveryFetch,
            request: request(url: resultURL, method: "GET", headers: authHeaders)
        )
        onEvent(WorkflowEvent(stage: .deliveryFetch, status: "done", jobID: delivery.job.job_id, jobState: delivery.job.state))
        return WorkflowResult(uploadSession: uploadSession ?? session, job: delivery.job, deliveryResult: delivery)
    }

    private func sendJSON<RequestBody: Encodable, ResponseBody: Decodable>(
        stage: WorkflowStage,
        expectedStatus: Int? = nil,
        url: URL,
        method: String,
        headers: [String: String],
        payload: RequestBody
    ) async throws -> ResponseBody {
        var request = request(url: url, method: method, headers: headers)
        request.httpBody = try encoder.encode(payload)
        return try await sendBackendRequest(stage: stage, expectedStatus: expectedStatus, request: request)
    }

    private func sendBackendRequest<ResponseBody: Decodable>(
        stage: WorkflowStage,
        expectedStatus: Int? = nil,
        request: URLRequest
    ) async throws -> ResponseBody {
        let response = try await perform(stage: stage) { try await transport.data(for: request) }
        try validateHTTP(response, stage: stage, expectedStatus: expectedStatus)
        do {
            return try decoder.decode(ResponseBody.self, from: response.body)
        } catch {
            throw ClientError(stage: .malformedResponse, message: "Malformed response during \(stage.label.lowercased()).", statusCode: response.statusCode)
        }
    }

    private func uploadVideo(_ video: LocalVideo, using instructions: UploadInstructions) async throws {
        try validate(instructions)
        guard let url = URL(string: instructions.url) else {
            throw ClientError(stage: .malformedResponse, message: "Upload session did not include a usable direct storage URL.")
        }
        var request = URLRequest(url: url)
        request.httpMethod = instructions.method
        instructions.headers.forEach { request.setValue($0.value, forHTTPHeaderField: $0.key) }
        let storageRequest = request
        let response = try await perform(stage: .directUpload) { try await transport.upload(for: storageRequest, fromFile: video.fileURL) }
        if !response.isSuccess {
            throw ClientError(stage: .directUpload, message: "Storage rejected the direct upload.", statusCode: response.statusCode)
        }
    }

    private func perform(stage: WorkflowStage, operation: @escaping @Sendable () async throws -> HTTPResponse) async throws -> HTTPResponse {
        do {
            guard let timeoutNanoseconds else { return try await operation() }
            return try await withThrowingTaskGroup(of: HTTPResponse.self) { group in
                group.addTask { try await operation() }
                group.addTask {
                    try await Task.sleep(nanoseconds: timeoutNanoseconds)
                    throw ClientError(stage: .timeout, message: "Request timed out during \(stage.label.lowercased()).")
                }
                let first = try await group.next()!
                group.cancelAll()
                return first
            }
        } catch let error as ClientError {
            throw error
        } catch {
            throw ClientError(stage: .network, message: "Network request failed during \(stage.label.lowercased()).")
        }
    }

    private func validateHTTP(_ response: HTTPResponse, stage: WorkflowStage, expectedStatus: Int?) throws {
        if let expectedStatus, response.statusCode != expectedStatus {
            throw httpError(stage: stage, statusCode: response.statusCode, body: response.body)
        }
        if expectedStatus == nil, !response.isSuccess {
            throw httpError(stage: stage, statusCode: response.statusCode, body: response.body)
        }
    }

    private func httpError(stage: WorkflowStage, statusCode: Int, body: Data) -> ClientError {
        if statusCode == 401 || statusCode == 403 {
            return ClientError(stage: .auth, message: "Owner authentication failed. Check the saved backend URL and owner token.", statusCode: statusCode)
        }
        return ClientError(stage: stage, message: safeAPIMessage(body: body, fallback: "Request failed."), statusCode: statusCode)
    }

    private func safeAPIMessage(body: Data, fallback: String) -> String {
        guard let object = try? JSONSerialization.jsonObject(with: body) as? [String: Any] else { return fallback }
        let error = OwnerConfiguration.sanitize(object["error"] as? String)
        let message = OwnerConfiguration.sanitize(object["message"] as? String)
        if !error.isEmpty && !message.isEmpty { return "\(error): \(message)" }
        return error.isEmpty ? (message.isEmpty ? fallback : message) : error
    }

    private func validate(_ session: UploadSessionResponse, stage: WorkflowStage) throws {
        guard !OwnerConfiguration.sanitize(session.source_uri).isEmpty,
              !OwnerConfiguration.sanitize(session.upload.url).isEmpty,
              !OwnerConfiguration.sanitize(session.upload.method).isEmpty
        else {
            throw ClientError(stage: .malformedResponse, message: "Upload session response did not include source URI and direct storage instructions.")
        }
    }

    private func validate(_ instructions: UploadInstructions) throws {
        guard !OwnerConfiguration.sanitize(instructions.url).isEmpty,
              !OwnerConfiguration.sanitize(instructions.method).isEmpty
        else {
            throw ClientError(stage: .directUpload, message: "Upload session did not include direct storage instructions.")
        }
    }

    private func emitStateHistory(_ job: ClipJob, stage: WorkflowStage, onEvent: @Sendable (WorkflowEvent) -> Void) {
        if let history = job.state_history, !history.isEmpty {
            for event in history {
                onEvent(WorkflowEvent(stage: stage, status: "state", jobID: job.job_id, jobState: event.state, failureReason: job.failure_reason))
            }
        } else {
            onEvent(WorkflowEvent(stage: stage, status: "state", jobID: job.job_id, jobState: job.state, failureReason: job.failure_reason))
        }
    }

    private func backendHeaders(token: String) -> [String: String] {
        ["Authorization": "Bearer \(OwnerConfiguration.sanitize(token))", "Content-Type": "application/json"]
    }

    private func request(url: URL, method: String, headers: [String: String]) -> URLRequest {
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.timeoutInterval = timeoutNanoseconds.map { TimeInterval(Double($0) / 1_000_000_000) } ?? 60
        headers.forEach { request.setValue($0.value, forHTTPHeaderField: $0.key) }
        return request
    }

    private func normalizedBackendURL(_ value: String) throws -> URL {
        guard let url = URL(string: OwnerConfiguration.normalizedBackendURL(value)), url.scheme != nil, url.host != nil else {
            throw ClientError(stage: .auth, message: "Enter the live backend URL before submitting.")
        }
        return url
    }

    private func jobResultURL(backendURL: URL, jobID: String, ownerID: String, accountID: String) throws -> URL {
        let pathURL = backendURL.appendingPathComponent("jobs").appendingPathComponent(jobID).appendingPathComponent("result")
        guard var components = URLComponents(url: pathURL, resolvingAgainstBaseURL: false) else {
            throw ClientError(stage: .deliveryFetch, message: "Could not build the delivery result URL.")
        }
        components.queryItems = [
            URLQueryItem(name: "owner_id", value: ownerID),
            URLQueryItem(name: "account_id", value: accountID)
        ]
        guard let url = components.url else {
            throw ClientError(stage: .deliveryFetch, message: "Could not build the delivery result URL.")
        }
        return url
    }
}
