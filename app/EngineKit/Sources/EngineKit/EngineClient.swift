import Foundation

/// Typed async client for the engine's localhost HTTP API.
public struct EngineClient: Sendable {
    public let baseURL: URL
    private let token: String
    private let session: URLSession

    public init(port: Int, token: String, session: URLSession? = nil) {
        self.baseURL = URL(string: "http://127.0.0.1:\(port)")!
        self.token = token
        self.session = session ?? Self.makeSession()
    }

    /// Ephemeral, proxy-free session: engine traffic must never leave the machine or be cached.
    public static func makeSession() -> URLSession {
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        config.timeoutIntervalForRequest = 10
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        return URLSession(configuration: config)
    }

    public func health() async throws(EngineError) -> HealthResponse {
        try await get("health")
    }

    // MARK: Chapters and review

    public func chapterState(path: String) async throws(EngineError) -> ChapterState {
        try await post("chapters/state", body: ChapterRequest(path: path))
    }

    public func editRegions(path: String, baseRevision: Int, ops: [RegionOp]) async throws(EngineError) -> ChapterRegions {
        try await post("chapters/regions/edit", body: RegionEditRequest(path: path, baseRevision: baseRevision, ops: ops))
    }

    public func setReview(path: String, baseRevision: Int, complete: Bool) async throws(EngineError) -> ChapterRegions {
        try await post("chapters/review", body: ChapterReviewRequest(path: path, baseRevision: baseRevision, complete: complete))
    }

    public func glossary(path: String) async throws(EngineError) -> GlossaryState {
        try await post("series/glossary", body: ChapterRequest(path: path))
    }

    public func editGlossary(path: String, baseRevision: Int, ops: [GlossaryOp]) async throws(EngineError) -> Glossary {
        try await post("series/glossary/edit", body: GlossaryEditRequest(path: path, baseRevision: baseRevision, ops: ops))
    }

    /// The work's chapters with their progress; `path` is the work folder or any chapter in it.
    public func seriesChapters(path: String) async throws(EngineError) -> SeriesState {
        try await post("series/chapters", body: SeriesRequest(path: path))
    }

    public func workSettings(path: String) async throws(EngineError) -> WorkSettingsState {
        try await post("series/settings", body: ChapterRequest(path: path))
    }

    public func saveWorkSettings(
        path: String, baseRevision: Int, source: String, target: String
    ) async throws(EngineError) -> WorkSettingsState {
        try await post("series/settings/edit", body: WorkSettingsEditRequest(
            path: path, baseRevision: baseRevision, sourceLanguage: source, targetLanguage: target))
    }

    public func saveTypesetDefaults(
        path: String, baseRevision: Int, defaults: TypesetDefaults
    ) async throws(EngineError) -> WorkSettingsState {
        try await post("series/typeset-defaults/edit", body: TypesetDefaultsEditRequest(
            path: path, baseRevision: baseRevision, typesetDefaults: defaults))
    }

    public func convert(_ texts: [String], to target: String) async throws(EngineError) -> [String] {
        let response: ConvertResponse = try await post("text/convert", body: ConvertRequest(texts: texts, targetLanguage: target))
        return response.texts
    }

    public func convertChapter(path: String, to target: String) async throws(EngineError) -> ChapterRegions {
        try await post("chapters/convert", body: ChapterConvertRequest(path: path, targetLanguage: target))
    }

    public func seriesRules(path: String) async throws(EngineError) -> SeriesRules {
        try await post("series/rules", body: ChapterRequest(path: path))
    }

    public func saveSeriesRules(path: String, baseRevision: Int, rules: [ReplaceRule]) async throws(EngineError) -> SeriesRules {
        try await post("series/rules/edit", body: RulesEditRequest(path: path, baseRevision: baseRevision, rules: rules))
    }

    public func sfxDictionary(language: String = "ko") async throws(EngineError) -> SfxDictionaryState {
        try await post("sfx/dictionary", body: SfxDictionaryRequest(language: language))
    }

    public func editSfxDictionary(
        language: String = "ko", baseRevision: Int, ops: [SfxOp]
    ) async throws(EngineError) -> SfxDictionaryState {
        try await post("sfx/dictionary/edit", body: SfxEditRequest(language: language, baseRevision: baseRevision, ops: ops))
    }

    public func startGlossary(path: String) async throws(EngineError) -> JobStatus {
        try await post("chapters/glossary", body: ChapterRequest(path: path))
    }

    /// Drafts the chapter, or only `regionIds` (redone even if edited by hand).
    public func startDraft(path: String, regionIds: [String]? = nil) async throws(EngineError) -> JobStatus {
        try await post("chapters/draft", body: ChapterJobRequest(path: path, regionIds: regionIds))
    }

    /// Polishes the chapter, or only `regionIds` (redone even if edited by hand).
    public func startPolish(path: String, regionIds: [String]? = nil) async throws(EngineError) -> JobStatus {
        try await post("chapters/polish", body: ChapterJobRequest(path: path, regionIds: regionIds))
    }

    public func startClean(path: String) async throws(EngineError) -> JobStatus {
        try await post("chapters/clean", body: ChapterRequest(path: path))
    }

    public func startCleanPatch(
        path: String, mode: BrushMode, strokes: [BrushStroke], color: String? = nil, translucent: Bool? = nil
    ) async throws(EngineError) -> JobStatus {
        try await post(
            "chapters/clean/patch",
            body: CleanPatchRequest(
                path: path, mode: mode, strokes: strokes, color: color, translucent: translucent
            )
        )
    }

    /// The original back in the regions' boxes except their letters (undoable like a touch-up).
    public func startCleanRestore(path: String, regionIds: [String]) async throws(EngineError) -> JobStatus {
        try await post("chapters/clean/restore", body: ChapterJobRequest(path: path, regionIds: regionIds))
    }

    /// Re-erase these regions with `method` ("nano_banana" or "auto"), remembered per region.
    public func startCleanRegions(path: String, regionIds: [String], method: String) async throws(EngineError) -> JobStatus {
        try await post("chapters/clean/regions", body: CleanRegionsRequest(path: path, regionIds: regionIds, method: method))
    }

    /// Asks Gemini how translated SFX are drawn (arrangement, closest art style); translations stay.
    /// nil ids: every SFX where that is not known yet.
    public func startSfxLook(path: String, regionIds: [String]? = nil) async throws(EngineError) -> JobStatus {
        try await post("chapters/sfx/look", body: ChapterJobRequest(path: path, regionIds: regionIds))
    }

    public func undoCleanPatch(path: String) async throws(EngineError) -> ChapterRegions {
        try await post("chapters/clean/undo", body: ChapterRequest(path: path))
    }

    public func startOCR(path: String) async throws(EngineError) -> JobStatus {
        try await post("chapters/ocr", body: ChapterRequest(path: path))
    }

    /// `restoreDeleted`: forget the auto boxes the user deleted, so detection may bring them back.
    public func startDetection(path: String, restoreDeleted: Bool = false) async throws(EngineError) -> JobStatus {
        try await post("chapters/detect", body: DetectRequest(path: path, restoreDeleted: restoreDeleted))
    }

    public func hardware() async throws(EngineError) -> HardwareState {
        try await get("system/hardware")
    }

    public func models() async throws(EngineError) -> ModelsState {
        try await get("models")
    }

    /// Downloads and verifies an optional component; progress comes through `jobEvents`.
    public func installModel(_ id: String) async throws(EngineError) -> JobStatus {
        try await post("models/install", body: ModelRequest(id: id))
    }

    public func removeModel(_ id: String) async throws(EngineError) -> ModelsState {
        try await post("models/remove", body: ModelRequest(id: id))
    }

    public func job(id: String) async throws(EngineError) -> JobStatus {
        try await get("jobs/\(id)")
    }

    /// Server-sent job updates; the stream finishes after the final state.
    public func jobEvents(id: String) -> AsyncThrowingStream<JobStatus, any Error> {
        var events = URLRequest(url: baseURL.appending(path: "jobs/\(id)/events"))
        events.timeoutInterval = 60  // the engine sends a keep-alive every few seconds; a job may be silent for minutes
        let request = authorized(events, accept: "text/event-stream")
        let session = session
        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (bytes, response) = try await session.bytes(for: request)
                    if let http = response as? HTTPURLResponse, http.statusCode != 200 {
                        throw EngineError.http(status: http.statusCode, code: nil, message: nil)
                    }
                    for try await line in bytes.lines where line.hasPrefix("data: ") {
                        let status = try JSONDecoder().decode(JobStatus.self, from: Data(line.dropFirst(6).utf8))
                        continuation.yield(status)
                        if status.state.isFinished { break }
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    // MARK: Transport

    func get<Response: Decodable>(_ path: String) async throws(EngineError) -> Response {
        try await send(authorized(URLRequest(url: baseURL.appending(path: path))))
    }

    func post<Body: Encodable, Response: Decodable>(_ path: String, body: Body) async throws(EngineError) -> Response {
        var request = authorized(URLRequest(url: baseURL.appending(path: path)))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        do {
            request.httpBody = try JSONEncoder().encode(body)
        } catch {
            throw .decoding("请求编码失败：\(error)")
        }
        return try await send(request)
    }

    private func authorized(_ request: URLRequest, accept: String = "application/json") -> URLRequest {
        var request = request
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue(accept, forHTTPHeaderField: "Accept")
        return request
    }

    private func send<Response: Decodable>(_ request: URLRequest) async throws(EngineError) -> Response {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw .transport(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else {
            throw .transport("非 HTTP 响应")
        }
        guard (200..<300).contains(http.statusCode) else {
            if http.statusCode == 401 { throw .unauthorized }
            let body = try? JSONDecoder().decode(ErrorResponse.self, from: data)
            throw .http(status: http.statusCode, code: body?.error.code, message: body?.error.message)
        }
        do {
            return try JSONDecoder().decode(Response.self, from: data)
        } catch {
            throw .decoding(String(describing: error))
        }
    }
}
