import Foundation

public enum WorkflowStage: String, Codable, Sendable {
    case auth
    case metadata
    case uploadSession = "upload-session"
    case directUpload = "direct-upload"
    case jobCreate = "job-create"
    case jobProcess = "job-process"
    case deliveryFetch = "delivery-fetch"
    case malformedResponse = "malformed-response"
    case timeout
    case network

    public var label: String {
        switch self {
        case .auth: return "Owner authentication"
        case .metadata: return "Video metadata"
        case .uploadSession: return "Upload session"
        case .directUpload: return "Direct storage upload"
        case .jobCreate: return "Clip job creation"
        case .jobProcess: return "Clip job processing"
        case .deliveryFetch: return "Delivery fetch"
        case .malformedResponse: return "Malformed response"
        case .timeout: return "Request timeout"
        case .network: return "Network"
        }
    }
}

public struct ClientError: Error, Equatable, LocalizedError, Sendable {
    public var stage: WorkflowStage
    public var message: String
    public var statusCode: Int?

    public init(stage: WorkflowStage, message: String, statusCode: Int? = nil) {
        self.stage = stage
        self.message = ClientError.safeMessage(message)
        self.statusCode = statusCode
    }

    public var errorDescription: String? {
        if let statusCode {
            return "\(stage.label) failed (HTTP \(statusCode)): \(message)"
        }
        return "\(stage.label) failed: \(message)"
    }

    static func safeMessage(_ value: String) -> String {
        let sanitized = OwnerConfiguration.sanitize(value)
        if sanitized.isEmpty { return "Request failed." }
        if sanitized.contains("Bearer ") || sanitized.contains("X-Goog-") || sanitized.contains("storage-upload") || sanitized.contains("uploadType=resumable") {
            return "Request failed with credentials or upload URL details redacted."
        }
        return sanitized
    }
}
