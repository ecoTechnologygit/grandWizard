import Foundation

public struct HTTPResponse: Sendable {
    public var statusCode: Int
    public var headers: [String: String]
    public var body: Data

    public init(statusCode: Int, headers: [String: String] = [:], body: Data = Data()) {
        self.statusCode = statusCode
        self.headers = headers
        self.body = body
    }

    public var isSuccess: Bool { (200..<300).contains(statusCode) }
}

public protocol HTTPTransport: Sendable {
    func data(for request: URLRequest) async throws -> HTTPResponse
    func upload(for request: URLRequest, fromFile fileURL: URL) async throws -> HTTPResponse
}

public struct URLSessionHTTPTransport: HTTPTransport {
    private let session: URLSession

    public init(session: URLSession = .shared) {
        self.session = session
    }

    public func data(for request: URLRequest) async throws -> HTTPResponse {
        let (data, response) = try await session.data(for: request)
        return try Self.response(from: response, body: data)
    }

    public func upload(for request: URLRequest, fromFile fileURL: URL) async throws -> HTTPResponse {
        let (data, response) = try await session.upload(for: request, fromFile: fileURL)
        return try Self.response(from: response, body: data)
    }

    private static func response(from response: URLResponse, body: Data) throws -> HTTPResponse {
        guard let http = response as? HTTPURLResponse else {
            throw ClientError(stage: .network, message: "The server did not return an HTTP response.")
        }
        let headers = http.allHeaderFields.reduce(into: [String: String]()) { result, item in
            if let key = item.key as? String, let value = item.value as? CustomStringConvertible {
                result[key] = value.description
            }
        }
        return HTTPResponse(statusCode: http.statusCode, headers: headers, body: body)
    }
}
