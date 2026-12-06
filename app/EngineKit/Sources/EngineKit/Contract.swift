import Foundation

/// Wire contract mirrored from `engine/src/kutoon_engine/schemas.py`.
/// Both sides decode `shared/schema/samples/*.sample.json` in their tests to catch drift.
public enum EngineContract {
    /// Must equal `kutoon_engine.API_VERSION`; the app refuses to talk to any other version.
    public static let apiVersion = 1
}

public struct HealthResponse: Codable, Sendable, Equatable {
    public enum Status: String, Codable, Sendable {
        case starting
        case ready
    }

    public enum ModelState: String, Codable, Sendable {
        case unloaded, loading, warmingUp, ready, failed
    }

    public struct Model: Codable, Sendable, Equatable {
        public var name: String
        public var device: String
        public var state: ModelState
    }

    public struct Memory: Codable, Sendable, Equatable {
        public var rssBytes: Int64
        public var systemTotalBytes: Int64
        public var systemAvailableBytes: Int64
    }

    public var status: Status
    public var version: String
    public var apiVersion: Int
    public var pid: Int32
    public var uptimeSeconds: Double
    public var models: [Model]
    public var memory: Memory
}

public struct ErrorResponse: Codable, Sendable, Equatable {
    public struct Body: Codable, Sendable, Equatable {
        /// Kept as a string so new engine error codes never break decoding.
        public var code: String
        public var message: String
        public var retryable: Bool
    }

    public var error: Body
}

/// The single line the engine prints on stdout once its socket is bound.
public struct EngineHandshake: Decodable, Sendable, Equatable {
    public static let prefix = "COMIC_ENGINE_HANDSHAKE "

    public var event: String
    public var port: Int
    public var pid: Int32
    public var apiVersion: Int

    /// Returns nil for any stdout line that is not a well-formed handshake.
    public static func parse(_ line: String) -> EngineHandshake? {
        guard line.hasPrefix(prefix) else { return nil }
        let json = Data(line.dropFirst(prefix.count).utf8)
        guard let handshake = try? JSONDecoder().decode(EngineHandshake.self, from: json),
              handshake.event == "listening",
              (1...65535).contains(handshake.port)
        else { return nil }
        return handshake
    }
}
