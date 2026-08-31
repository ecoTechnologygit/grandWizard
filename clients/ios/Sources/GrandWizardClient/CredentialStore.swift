import Foundation
import Security

public protocol OwnerTokenStore: Sendable {
    func loadToken() throws -> String?
    func saveToken(_ token: String) throws
    func clearToken() throws
}

public final class KeychainOwnerTokenStore: OwnerTokenStore, @unchecked Sendable {
    private let service: String
    private let account: String

    public init(service: String = "com.grandwizard.owner-token", account: String = "single-owner") {
        self.service = service
        self.account = account
    }

    public func loadToken() throws -> String? {
        var query = baseQuery()
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess else { throw keychainError(status, action: "restore") }
        guard let data = item as? Data, let token = String(data: data, encoding: .utf8) else {
            throw ClientError(stage: .auth, message: "The saved owner token could not be restored.")
        }
        return OwnerConfiguration.sanitize(token)
    }

    public func saveToken(_ token: String) throws {
        let sanitized = OwnerConfiguration.sanitize(token)
        guard !sanitized.isEmpty else {
            throw ClientError(stage: .auth, message: "The owner token cannot be blank.")
        }
        try clearToken()
        var item = baseQuery()
        item[kSecValueData as String] = Data(sanitized.utf8)
        #if os(iOS)
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        #endif
        let status = SecItemAdd(item as CFDictionary, nil)
        guard status == errSecSuccess else { throw keychainError(status, action: "save") }
    }

    public func clearToken() throws {
        let status = SecItemDelete(baseQuery() as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw keychainError(status, action: "clear") }
    }

    private func baseQuery() -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
    }

    private func keychainError(_ status: OSStatus, action: String) -> ClientError {
        ClientError(stage: .auth, message: "Could not \(action) the owner token in Keychain (status \(status)).")
    }
}

public final class InMemoryOwnerTokenStore: OwnerTokenStore, @unchecked Sendable {
    private var token: String?
    public init(token: String? = nil) { self.token = token }
    public func loadToken() throws -> String? { token }
    public func saveToken(_ token: String) throws { self.token = OwnerConfiguration.sanitize(token) }
    public func clearToken() throws { token = nil }
}
