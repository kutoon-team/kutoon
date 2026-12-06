import Foundation

/// Appends engine stdout/stderr to `~/Library/Logs/Kutoon/engine.log`.
public actor EngineLog {
    public static let defaultURL = FileManager.default
        .homeDirectoryForCurrentUser
        .appending(path: "Library/Logs/Kutoon/engine.log")

    /// Rotate once the log grows past this size so it never fills the disk.
    private static let maxBytes: UInt64 = 5 * 1024 * 1024

    public nonisolated let url: URL
    private var handle: FileHandle?

    public init(url: URL = EngineLog.defaultURL) {
        self.url = url
    }

    public func append(_ line: String, stream: String) {
        guard let handle = openHandle() else { return }
        let stamp = Date.now.formatted(.iso8601)
        handle.write(Data("\(stamp) [\(stream)] \(line)\n".utf8))
    }

    private func openHandle() -> FileHandle? {
        if let handle { return handle }
        let fm = FileManager.default
        try? fm.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        if let size = (try? fm.attributesOfItem(atPath: url.path(percentEncoded: false)))?[.size] as? UInt64,
           size > Self.maxBytes {
            let old = url.appendingPathExtension("1")
            try? fm.removeItem(at: old)
            try? fm.moveItem(at: url, to: old)
        }
        if !fm.fileExists(atPath: url.path(percentEncoded: false)) {
            fm.createFile(atPath: url.path(percentEncoded: false), contents: nil)
        }
        handle = try? FileHandle(forWritingTo: url)
        _ = try? handle?.seekToEnd()
        return handle
    }
}
