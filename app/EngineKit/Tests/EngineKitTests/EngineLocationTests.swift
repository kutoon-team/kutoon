import Foundation
import Testing
@testable import EngineKit

@Suite("Engine location")
struct EngineLocationTests {
    @Test func environmentOverrideWins() throws {
        let location = try EngineLocation.resolve(
            bundle: Bundle(for: Marker.self),
            environment: [EngineLocation.rootEnvironmentKey: Repo.engine.path(percentEncoded: false)],
            fileManager: StubFileManager(executable: true)
        )
        #expect(location.root == Repo.engine.standardizedFileURL)
        #expect(location.python.lastPathComponent == "python")
    }

    @Test func missingPythonIsReported() {
        #expect(throws: EngineError.self) {
            try EngineLocation.resolve(
                bundle: Bundle(for: Marker.self),
                environment: [EngineLocation.rootEnvironmentKey: "/nonexistent/engine"],
                fileManager: StubFileManager(executable: false)
            )
        }
    }
}

private final class Marker {}

private final class StubFileManager: FileManager, @unchecked Sendable {
    let executable: Bool
    init(executable: Bool) { self.executable = executable }
    override func isExecutableFile(atPath path: String) -> Bool { executable }
}

@Suite struct LineSplitterTests {
    @Test func splitsChunksIntoLinesAndKeepsThePartialOne() async {
        let (lines, sink) = AsyncStream.makeStream(of: String.self)
        let splitter = LineSplitter(sink)
        splitter.feed(Data(#"COMIC_ENGINE_HANDSHAKE {"a""#.utf8))
        splitter.feed(Data(":1}\nsecond\r\nthi".utf8))
        splitter.feed(Data("rd 中文\n".utf8))
        splitter.feed(Data("tail".utf8))
        splitter.finish()
        var got: [String] = []
        for await line in lines { got.append(line) }
        #expect(got == ["COMIC_ENGINE_HANDSHAKE {\"a\":1}", "second", "third 中文", "tail"])
    }
}
