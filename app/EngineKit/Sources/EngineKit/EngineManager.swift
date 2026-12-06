import Darwin
import Foundation
import Observation
import Security

/// Owns the engine process: launch, handshake, readiness, health polling and shutdown.
///
/// Launch contract (see `engine/src/kutoon_engine/cli.py`):
/// - token passed through `COMIC_ENGINE_TOKEN`, never on the command line;
/// - engine binds port 0 and reports the real port in a stdout handshake line;
/// - `--parent-pid` makes the engine exit by itself if this app dies without cleanup.
@MainActor
@Observable
public final class EngineManager {
    public enum State: Equatable, Sendable {
        case idle
        case starting
        case ready(HealthResponse)
        case failed(EngineError)
        case stopped
    }

    public struct Timeouts: Sendable {
        public var handshake: Duration = .seconds(15)
        public var ready: Duration = .seconds(120)
        public var readyPollInterval: Duration = .milliseconds(100)
        public var healthRefresh: Duration = .seconds(5)
        public var terminateGrace: TimeInterval = 2

        public init() {}
    }

    public private(set) var state: State = .idle
    /// Non-nil only while the engine is ready.
    public private(set) var client: EngineClient?

    public nonisolated let log: EngineLog
    private let locate: @Sendable () throws(EngineError) -> EngineLocation
    /// Extra environment for the engine process, read at every launch (e.g. API keys from the Keychain).
    public var extraEnvironment: @MainActor () -> [String: String] = { [:] }
    private let timeouts: Timeouts

    private var process: Process?
    private var monitorTask: Task<Void, Never>?
    /// Incremented on every launch so callbacks from a previous process are ignored.
    private var generation = 0

    public init(
        log: EngineLog = EngineLog(),
        timeouts: Timeouts = Timeouts(),
        locate: @escaping @Sendable () throws(EngineError) -> EngineLocation = { () throws(EngineError) in
            try EngineLocation.resolve()
        }
    ) {
        self.log = log
        self.timeouts = timeouts
        self.locate = locate
    }

    public var isRunning: Bool { process?.isRunning ?? false }
    public var processIdentifier: Int32? { process?.processIdentifier }

    // MARK: - Lifecycle

    public func start() async {
        if case .starting = state { return }
        if case .ready = state { return }
        stopProcess()
        generation += 1
        let current = generation
        state = .starting
        client = nil

        do {
            let ready = try await launch(generation: current)
            guard current == generation else { return }
            client = ready.client
            state = .ready(ready.health)
            startMonitoring(generation: current)
        } catch {
            guard current == generation else { return }
            stopProcess()
            state = .failed(error)
        }
    }

    public func restart() async {
        stop()
        await start()
    }

    /// Terminates the engine (SIGTERM, then SIGKILL after a grace period). Safe to call repeatedly.
    public func stop() {
        generation += 1
        stopProcess()
        client = nil
        state = .stopped
    }

    // MARK: - Launch

    private struct Ready {
        var client: EngineClient
        var health: HealthResponse
    }

    private func launch(generation: Int) async throws(EngineError) -> Ready {
        let location = try locate()
        let token = Self.makeToken()

        let process = Process()
        process.executableURL = location.python
        process.currentDirectoryURL = location.root
        process.arguments = ["-m", "kutoon_engine", "--parent-pid", String(getpid())]
        var environment = ProcessInfo.processInfo.environment
        environment["COMIC_ENGINE_TOKEN"] = token
        environment["PYTHONUNBUFFERED"] = "1"
        environment.merge(extraEnvironment()) { _, new in new }
        environment.removeValue(forKey: "PYTHONHOME")
        environment.removeValue(forKey: "PYTHONPATH")
        process.environment = environment

        let stdout = Pipe()
        let stderr = Pipe()
        process.standardOutput = stdout
        process.standardError = stderr
        process.standardInput = FileHandle.nullDevice

        let (handshakes, handshakeSink) = AsyncStream.makeStream(of: EngineHandshake.self)
        process.terminationHandler = { [weak self] finished in
            let status = finished.terminationStatus
            handshakeSink.finish()
            Task { @MainActor in self?.processExited(status: status, generation: generation) }
        }

        do {
            try process.run()
        } catch {
            throw .launchFailed(error.localizedDescription)
        }
        self.process = process
        Self.pump(stdout.fileHandleForReading, stream: "stdout", log: log, handshake: handshakeSink)
        Self.pump(stderr.fileHandleForReading, stream: "stderr", log: log, handshake: nil)

        let handshake = try await Self.firstHandshake(from: handshakes, timeout: timeouts.handshake)
        guard handshake.apiVersion == EngineContract.apiVersion else {
            throw .incompatibleAPI(engine: handshake.apiVersion, app: EngineContract.apiVersion)
        }
        let client = EngineClient(port: handshake.port, token: token)
        let health = try await waitUntilReady(client, generation: generation)
        return Ready(client: client, health: health)
    }

    private func waitUntilReady(_ client: EngineClient, generation: Int) async throws(EngineError) -> HealthResponse {
        let deadline = ContinuousClock.now + timeouts.ready
        while true {
            guard generation == self.generation else { throw .exited(status: -1) }
            if process?.isRunning != true { throw .exited(status: process?.terminationStatus ?? -1) }
            let health = try await client.health()
            if health.status == .ready { return health }
            if ContinuousClock.now >= deadline { throw .notReadyInTime }
            try? await Task.sleep(for: timeouts.readyPollInterval)
        }
    }

    private static func firstHandshake(
        from stream: AsyncStream<EngineHandshake>,
        timeout: Duration
    ) async throws(EngineError) -> EngineHandshake {
        let result = await withTaskGroup(of: EngineHandshake?.self) { group in
            group.addTask {
                for await handshake in stream { return handshake }
                return nil  // stdout closed: the process died before handshaking
            }
            group.addTask {
                try? await Task.sleep(for: timeout)
                return nil
            }
            let first = await group.next() ?? nil
            group.cancelAll()
            return first
        }
        guard let result else { throw .handshakeTimeout }
        return result
    }

    /// Reads a pipe line by line, logging every line and forwarding the first handshake line
    /// (stdout only). Uses `readabilityHandler` + `availableData`: `FileHandle.bytes.lines` buffers a
    /// pipe in large chunks, so log lines only reached the file in bursts or at exit, which hid
    /// what a running engine was doing (2026-11-06).
    private nonisolated static func pump(
        _ handle: FileHandle,
        stream: String,
        log: EngineLog,
        handshake: AsyncStream<EngineHandshake>.Continuation?
    ) {
        let (lines, sink) = AsyncStream.makeStream(of: String.self)
        let splitter = LineSplitter(sink)
        handle.readabilityHandler = { h in
            let data = h.availableData
            if data.isEmpty {
                h.readabilityHandler = nil
                splitter.finish()
            } else {
                splitter.feed(data)
            }
        }
        Task.detached(priority: .utility) {
            var sentHandshake = false
            for await line in lines {
                if !sentHandshake, let handshake, let parsed = EngineHandshake.parse(line) {
                    sentHandshake = true
                    handshake.yield(parsed)
                }
                await log.append(line, stream: stream)
            }
        }
    }

    // MARK: - Monitoring and exit

    private func startMonitoring(generation: Int) {
        monitorTask?.cancel()
        monitorTask = Task { [weak self, interval = timeouts.healthRefresh] in
            while !Task.isCancelled {
                try? await Task.sleep(for: interval)
                guard let self, !Task.isCancelled, generation == self.generation, let client = self.client else { return }
                do throws(EngineError) {
                    let health = try await client.health()
                    guard generation == self.generation else { return }
                    self.state = .ready(health)
                } catch {
                    guard generation == self.generation else { return }
                    // A dead process is reported by `processExited`; anything else is a live failure.
                    if self.process?.isRunning == true { self.state = .failed(error) }
                }
            }
        }
    }

    private func processExited(status: Int32, generation: Int) {
        guard generation == self.generation else { return }
        monitorTask?.cancel()
        monitorTask = nil
        process = nil
        client = nil
        state = .failed(.exited(status: status))
    }

    private func stopProcess() {
        monitorTask?.cancel()
        monitorTask = nil
        guard let process else { return }
        self.process = nil
        guard process.isRunning else { return }
        process.terminate()  // SIGTERM: uvicorn shuts down gracefully
        let pid = process.processIdentifier
        let grace = timeouts.terminateGrace
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + grace) {
            if kill(pid, 0) == 0 { kill(pid, SIGKILL) }
        }
    }

    /// Synchronous variant for `applicationWillTerminate`, where async work never runs.
    public func stopAndWait() {
        guard let process else { stop(); return }
        let pid = process.processIdentifier
        stop()
        let deadline = Date.now.addingTimeInterval(timeouts.terminateGrace)
        while kill(pid, 0) == 0, Date.now < deadline { usleep(20_000) }
        if kill(pid, 0) == 0 { kill(pid, SIGKILL) }
    }

    // MARK: - Helpers

    nonisolated static func makeToken() -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        let status = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        precondition(status == errSecSuccess, "SecRandomCopyBytes failed: \(status)")
        return Data(bytes).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }
}

/// Splits pipe data into lines (UTF-8, `\n`), keeping a partial last line until it completes.
final class LineSplitter: @unchecked Sendable {
    private let sink: AsyncStream<String>.Continuation
    private var buffer = Data()
    private let lock = NSLock()

    init(_ sink: AsyncStream<String>.Continuation) {
        self.sink = sink
    }

    func feed(_ data: Data) {
        lock.lock()
        defer { lock.unlock() }
        buffer.append(data)
        while let newline = buffer.firstIndex(of: 0x0A) {
            let line = buffer[buffer.startIndex..<newline]
            buffer.removeSubrange(buffer.startIndex...newline)
            sink.yield(String(decoding: line, as: UTF8.self).trimmingCharacters(in: CharacterSet(charactersIn: "\r")))
        }
    }

    func finish() {
        lock.lock()
        defer { lock.unlock() }
        if !buffer.isEmpty { sink.yield(String(decoding: buffer, as: UTF8.self)) }
        buffer.removeAll()
        sink.finish()
    }
}
