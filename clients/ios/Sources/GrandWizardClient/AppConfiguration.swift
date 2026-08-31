import Foundation

public struct OwnerConfiguration: Equatable, Sendable {
    public var backendURL: String
    public var ownerID: String
    public var ownerToken: String

    public init(backendURL: String, ownerID: String, ownerToken: String) {
        self.backendURL = OwnerConfiguration.normalizedBackendURL(backendURL)
        self.ownerID = OwnerConfiguration.sanitize(ownerID)
        self.ownerToken = OwnerConfiguration.sanitize(ownerToken)
    }

    public var isReadyForUpload: Bool {
        !backendURL.isEmpty && !ownerID.isEmpty && !ownerToken.isEmpty
    }

    public static func sanitize(_ value: String?) -> String {
        String((value ?? "").unicodeScalars.map { scalar in
            scalar.value < 0x20 || scalar.value == 0x7F ? " " : Character(scalar)
        }).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    public static func normalizedBackendURL(_ value: String?) -> String {
        var text = sanitize(value)
        while text.hasSuffix("/") {
            text.removeLast()
        }
        return text
    }
}

public struct AppConfiguration: Equatable, Sendable {
    public var defaultBackendURL: String
    public var defaultOwnerID: String

    public init(defaultBackendURL: String = "http://127.0.0.1:8000", defaultOwnerID: String = "owner-browser") {
        let backend = OwnerConfiguration.normalizedBackendURL(defaultBackendURL)
        let owner = OwnerConfiguration.sanitize(defaultOwnerID)
        self.defaultBackendURL = backend.isEmpty ? "http://127.0.0.1:8000" : backend
        self.defaultOwnerID = owner.isEmpty ? "owner-browser" : owner
    }

    public static func fromBundle(_ bundle: Bundle = .main) -> AppConfiguration {
        let backend = bundle.object(forInfoDictionaryKey: "GWBackendURL") as? String
        let owner = bundle.object(forInfoDictionaryKey: "GWOwnerID") as? String
        return AppConfiguration(
            defaultBackendURL: backend ?? "http://127.0.0.1:8000",
            defaultOwnerID: owner ?? "owner-browser"
        )
    }
}
