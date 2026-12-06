import Foundation

/// Where the engine lives and which interpreter runs it.
public struct EngineLocation: Sendable, Equatable {
    public static let rootEnvironmentKey = "COMIC_ENGINE_ROOT"
    public static let rootInfoPlistKey = "CTEngineRoot"

    /// The `engine/` directory (holds `pyproject.toml` and `.venv`).
    public var root: URL
    public var python: URL

    public init(root: URL) {
        self.root = root.standardizedFileURL
        self.python = self.root.appending(path: ".venv/bin/python")
    }

    /// Resolution order:
    /// 1. `COMIC_ENGINE_ROOT` environment variable (manual override),
    /// 2. `CTEngineRoot` in Info.plist (debug builds point at the source tree),
    /// 3. `Contents/Resources/engine` inside the app bundle (release builds, M3+).
    public static func resolve(
        bundle: Bundle = .main,
        environment: [String: String] = ProcessInfo.processInfo.environment,
        fileManager: FileManager = .default
    ) throws(EngineError) -> EngineLocation {
        var candidates: [URL] = []
        if let path = environment[rootEnvironmentKey], !path.isEmpty {
            candidates.append(URL(filePath: path, directoryHint: .isDirectory))
        }
        if let path = bundle.object(forInfoDictionaryKey: rootInfoPlistKey) as? String,
           !path.isEmpty, !path.contains("$(") {
            candidates.append(URL(filePath: path, directoryHint: .isDirectory))
        }
        if let resources = bundle.resourceURL {
            candidates.append(resources.appending(path: "engine", directoryHint: .isDirectory))
        }

        for candidate in candidates {
            let location = EngineLocation(root: candidate)
            if fileManager.isExecutableFile(atPath: location.python.path(percentEncoded: false)) {
                return location
            }
        }
        let tried = candidates.map { $0.path(percentEncoded: false) }.joined(separator: "、")
        throw .notInstalled("未找到 .venv/bin/python（已尝试：\(tried.isEmpty ? "无" : tried)）。请在 engine/ 下运行 uv sync")
    }
}
