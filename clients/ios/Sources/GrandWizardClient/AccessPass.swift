import Foundation

public struct AccessPass: Equatable, Sendable {
    public var ownerToken: String
    public var backendURL: String?
    public var ownerID: String?

    public init(ownerToken: String, backendURL: String? = nil, ownerID: String? = nil) {
        self.ownerToken = OwnerConfiguration.sanitize(ownerToken)
        self.backendURL = OwnerConfiguration.normalizedBackendURL(backendURL)
        if self.backendURL?.isEmpty == true { self.backendURL = nil }
        self.ownerID = OwnerConfiguration.sanitize(ownerID)
        if self.ownerID?.isEmpty == true { self.ownerID = nil }
    }
}

public enum AccessPassParser {
    private static let tokenAliases = ["token", "owner_token", "ownertoken", "owner-token", "access_token", "accesstoken", "access-token", "gw"]
    private static let endpointAliases = ["endpoint", "backend", "backend_url", "backendurl", "backend-url", "api_url", "apiurl", "api-url", "base_url", "baseurl", "base-url", "url"]
    private static let ownerAliases = ["owner_id", "ownerid", "owner-id", "owner"]

    public static func parse(_ rawValue: String) throws -> AccessPass {
        let text = OwnerConfiguration.sanitize(rawValue)
        guard !text.isEmpty else {
            throw ClientError(stage: .auth, message: "Paste the owner access pass before submitting.")
        }

        if let token = fragmentToken(in: text) {
            return try plainPass(token)
        }
        if text.lowercased().hasPrefix("gw:") {
            return try plainPass(String(text.dropFirst(3)))
        }
        if let envelope = try? envelopePass(from: text) {
            return envelope
        }
        return try plainPass(text)
    }

    public static func mergedConfiguration(
        from pass: AccessPass,
        defaults: AppConfiguration,
        savedBackendURL: String? = nil,
        savedOwnerID: String? = nil
    ) throws -> OwnerConfiguration {
        let savedBackend = OwnerConfiguration.normalizedBackendURL(savedBackendURL)
        let savedOwner = OwnerConfiguration.sanitize(savedOwnerID)
        let backendURL = pass.backendURL ?? (savedBackend.isEmpty ? defaults.defaultBackendURL : savedBackend)
        let ownerID = pass.ownerID ?? (savedOwner.isEmpty ? defaults.defaultOwnerID : savedOwner)
        let config = OwnerConfiguration(backendURL: backendURL, ownerID: ownerID, ownerToken: pass.ownerToken)
        guard config.isReadyForUpload else {
            throw ClientError(stage: .auth, message: "The owner access pass is missing the backend URL, owner id, or token.")
        }
        return config
    }

    private static func plainPass(_ token: String) throws -> AccessPass {
        let sanitized = OwnerConfiguration.sanitize(token)
        guard isPracticalToken(sanitized) else {
            throw ClientError(stage: .auth, message: "The owner access pass is invalid.")
        }
        return AccessPass(ownerToken: sanitized)
    }

    private static func envelopePass(from text: String) throws -> AccessPass {
        guard let data = Data(base64URLEncoded: text),
              let object = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        else {
            throw ClientError(stage: .auth, message: "The owner access pass is invalid.")
        }
        guard let token = firstText(in: object, aliases: tokenAliases), isPracticalToken(token) else {
            throw ClientError(stage: .auth, message: "The owner access pass is missing the owner token.")
        }
        return AccessPass(
            ownerToken: token,
            backendURL: firstText(in: object, aliases: endpointAliases),
            ownerID: firstText(in: object, aliases: ownerAliases)
        )
    }

    private static func firstText(in object: [String: Any], aliases: [String]) -> String? {
        let byNormalizedKey = Dictionary(uniqueKeysWithValues: object.map { (normalizeKey($0.key), $0.value) })
        for alias in aliases {
            guard let value = byNormalizedKey[normalizeKey(alias)] else { continue }
            if let text = value as? String {
                let sanitized = OwnerConfiguration.sanitize(text)
                if !sanitized.isEmpty { return sanitized }
            }
        }
        return nil
    }

    private static func normalizeKey(_ value: String) -> String {
        value.replacingOccurrences(of: "-", with: "").replacingOccurrences(of: "_", with: "").lowercased()
    }

    private static func fragmentToken(in text: String) -> String? {
        guard let components = URLComponents(string: text), let fragment = components.percentEncodedFragment else {
            return nil
        }
        for part in fragment.split(separator: "&") {
            let pair = part.split(separator: "=", maxSplits: 1).map(String.init)
            guard pair.count == 2, pair[0].lowercased() == "gw" else { continue }
            return pair[1].removingPercentEncoding ?? pair[1]
        }
        return nil
    }

    private static func isPracticalToken(_ value: String) -> Bool {
        !value.isEmpty && value.rangeOfCharacter(from: .whitespacesAndNewlines) == nil
    }
}

private extension Data {
    init?(base64URLEncoded value: String) {
        var base64 = value.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        let remainder = base64.count % 4
        if remainder > 0 {
            base64 += String(repeating: "=", count: 4 - remainder)
        }
        self.init(base64Encoded: base64)
    }
}
