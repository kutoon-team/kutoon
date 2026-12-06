import Foundation

enum Repo {
    /// `<repo>/app/EngineKit/Tests/EngineKitTests/Support.swift` → `<repo>`
    static let root: URL = URL(filePath: #filePath)
        .deletingLastPathComponent()  // EngineKitTests
        .deletingLastPathComponent()  // Tests
        .deletingLastPathComponent()  // EngineKit
        .deletingLastPathComponent()  // app
        .deletingLastPathComponent()

    static let engine = root.appending(path: "engine", directoryHint: .isDirectory)
    static let samples = root.appending(path: "shared/schema/samples", directoryHint: .isDirectory)

    static func sample(_ stem: String) throws -> Data {
        try Data(contentsOf: samples.appending(path: "\(stem).sample.json"))
    }

    static var engineInstalled: Bool {
        FileManager.default.isExecutableFile(atPath: engine.appending(path: ".venv/bin/python").path(percentEncoded: false))
    }
}
