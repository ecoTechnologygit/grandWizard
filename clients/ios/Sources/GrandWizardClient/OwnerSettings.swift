import Foundation
import Combine

public final class OwnerSettings: ObservableObject, @unchecked Sendable {
    @Published public private(set) var backendURL: String
    @Published public private(set) var ownerID: String
    @Published public private(set) var ownerTokenRestored: Bool

    private let defaults: UserDefaults
    private let tokenStore: any OwnerTokenStore
    private let appConfiguration: AppConfiguration
    private let backendKey = "grandWizard.backendUrl"
    private let ownerIDKey = "grandWizard.ownerId"

    public init(
        appConfiguration: AppConfiguration = .fromBundle(),
        defaults: UserDefaults = .standard,
        tokenStore: any OwnerTokenStore = KeychainOwnerTokenStore()
    ) {
        self.appConfiguration = appConfiguration
        self.defaults = defaults
        self.tokenStore = tokenStore
        self.backendURL = OwnerConfiguration.normalizedBackendURL(defaults.string(forKey: backendKey)).isEmpty
            ? appConfiguration.defaultBackendURL
            : OwnerConfiguration.normalizedBackendURL(defaults.string(forKey: backendKey))
        let savedOwner = OwnerConfiguration.sanitize(defaults.string(forKey: ownerIDKey))
        self.ownerID = savedOwner.isEmpty ? appConfiguration.defaultOwnerID : savedOwner
        self.ownerTokenRestored = ((try? tokenStore.loadToken()) ?? nil)?.isEmpty == false
    }

    public func currentConfiguration() throws -> OwnerConfiguration {
        guard let token = try tokenStore.loadToken(), !OwnerConfiguration.sanitize(token).isEmpty else {
            throw ClientError(stage: .auth, message: "Import the owner access pass before submitting.")
        }
        let config = OwnerConfiguration(backendURL: backendURL, ownerID: ownerID, ownerToken: token)
        guard config.isReadyForUpload else {
            throw ClientError(stage: .auth, message: "The backend URL, owner id, and owner token are required before upload.")
        }
        return config
    }

    public func importPass(_ rawValue: String) throws {
        let pass = try AccessPassParser.parse(rawValue)
        let config = try AccessPassParser.mergedConfiguration(
            from: pass,
            defaults: appConfiguration,
            savedBackendURL: backendURL,
            savedOwnerID: ownerID
        )
        try tokenStore.saveToken(config.ownerToken)
        defaults.set(config.backendURL, forKey: backendKey)
        defaults.set(config.ownerID, forKey: ownerIDKey)
        backendURL = config.backendURL
        ownerID = config.ownerID
        ownerTokenRestored = true
    }

    public func updateBackendURL(_ value: String) {
        backendURL = OwnerConfiguration.normalizedBackendURL(value)
        defaults.set(backendURL, forKey: backendKey)
    }

    public func updateOwnerID(_ value: String) {
        ownerID = OwnerConfiguration.sanitize(value)
        defaults.set(ownerID, forKey: ownerIDKey)
    }

    public func clearPass() throws {
        try tokenStore.clearToken()
        ownerTokenRestored = false
    }
}
