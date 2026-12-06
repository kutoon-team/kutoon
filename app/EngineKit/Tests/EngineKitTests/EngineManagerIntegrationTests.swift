import Darwin
import Foundation
import Testing
@testable import EngineKit

/// Launches the real Python engine from `engine/.venv` (skipped if `uv sync` was not run).
@Suite("Engine process (integration)", .serialized, .enabled(if: Repo.engineInstalled, "run `uv sync` in engine/"))
@MainActor
struct EngineManagerIntegrationTests {
    private func makeManager(locate: @escaping @Sendable () throws(EngineError) -> EngineLocation = {
        EngineLocation(root: Repo.engine)
    }) -> EngineManager {
        let log = EngineLog(url: FileManager.default.temporaryDirectory.appending(path: "engine-test-\(UUID()).log"))
        return EngineManager(log: log, locate: locate)
    }

    @Test("M0 acceptance: ready within 3 seconds, token required, process gone after stop")
    func lifecycle() async throws {
        let manager = makeManager()
        let started = ContinuousClock.now
        await manager.start()
        let elapsed = ContinuousClock.now - started

        guard case .ready(let health) = manager.state else {
            Issue.record("expected ready, got \(manager.state)")
            return
        }
        #expect(elapsed < .seconds(3))
        #expect(health.apiVersion == EngineContract.apiVersion)
        let pid = try #require(manager.processIdentifier)
        #expect(health.pid == pid)

        // Same port without the token must be rejected.
        let client = try #require(manager.client)
        let (_, response) = try await URLSession.shared.data(from: client.baseURL.appending(path: "health"))
        #expect((response as? HTTPURLResponse)?.statusCode == 401)

        let forged = EngineClient(port: client.baseURL.port!, token: "wrong")
        await #expect(throws: EngineError.unauthorized) { try await forged.health() }

        manager.stopAndWait()
        #expect(manager.state == .stopped)
        #expect(kill(pid, 0) != 0, "engine process must be gone after stop")
    }

    @Test func restartLaunchesAFreshProcess() async throws {
        let manager = makeManager()
        await manager.start()
        let first = try #require(manager.processIdentifier)
        await manager.restart()
        let second = try #require(manager.processIdentifier)
        #expect(first != second)
        if case .ready = manager.state {} else { Issue.record("expected ready after restart, got \(manager.state)") }
        manager.stopAndWait()
        #expect(kill(first, 0) != 0)
        #expect(kill(second, 0) != 0)
    }

    @Test func externalKillIsReportedAsFailure() async throws {
        let manager = makeManager()
        await manager.start()
        let pid = try #require(manager.processIdentifier)
        kill(pid, SIGKILL)
        for _ in 0..<100 where manager.state != .failed(.exited(status: SIGKILL)) {
            try await Task.sleep(for: .milliseconds(50))
        }
        #expect(manager.state == .failed(.exited(status: SIGKILL)))
        #expect(manager.client == nil)
    }

    @Test func missingEnvironmentFailsCleanly() async {
        let manager = makeManager { () throws(EngineError) in throw .notInstalled("test") }
        await manager.start()
        #expect(manager.state == .failed(.notInstalled("test")))
        #expect(manager.isRunning == false)
    }
}
