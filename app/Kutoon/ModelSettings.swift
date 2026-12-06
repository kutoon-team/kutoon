import Foundation

/// Which models do the translation, chosen in Settings and handed to the engine as environment
/// variables at launch (changing them restarts the engine).
enum ModelSettings {
    /// Whether the local model drafts the dialogue ("local") or the step is skipped and DeepSeek
    /// translates directly at polish time ("none": a machine without the memory for it).
    static let draftBackendKey = "draftBackend"
    static let draftHostKey = "draftHost"
    static let draftModelKey = "draftModel"
    static let polishBaseKey = "polishBase"
    /// Glossary extraction (the key keeps its old name: it used to drive polish too).
    static let extractModelKey = "polishModel"
    /// Polish only, since 2026-11-06 (plan F: the thinking model by default).
    static let polishModelKey = "polishModelF"
    /// 去字: lettering on the artwork redrawn by the generative model (FLUX.2 Klein) instead of LaMa.
    static let generativeCleanKey = "generativeClean"
    /// Sound effects: Gemini reads each one from a close-up of the picture (2026-11-07).
    static let geminiModelKey = "geminiModel"
    /// The Gemini API key, kept in the app's settings in plain text (the user's choice, 2026-11-07;
    /// the DeepSeek key stays in the Keychain).
    static let geminiKeyKey = "geminiApiKey"

    static let defaultDraftHost = "127.0.0.1:8999"
    static let defaultDraftModel = "Hy-MT2-7B-8bit"
    static let defaultPolishBase = "https://api.deepseek.com"
    static let defaultExtractModel = "deepseek-chat"
    static let defaultPolishModel = "deepseek-reasoner"
    static let defaultGeminiModel = "gemini-3.8-flash"

    /// Suggested models; whatever the endpoint lists is offered too.
    static let knownPolishModels = [
        ("deepseek-reasoner", "deepseek-reasoner（推荐：先理解再改写，更像人话，约 30–60 秒/话）"),
        ("deepseek-chat", "deepseek-chat（快，约 10 秒/话，改得更保守）"),
    ]
    static let knownExtractModels = [
        ("deepseek-chat", "deepseek-chat（推荐：快、稳定）"),
        ("deepseek-reasoner", "deepseek-reasoner（会先思考，慢 3–5 倍）"),
    ]

    private static func value(_ key: String, _ fallback: String) -> String {
        let v = UserDefaults.standard.string(forKey: key)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return v.isEmpty ? fallback : v
    }

    static var draftBackend: String { value(draftBackendKey, "local") }
    static var localDraft: Bool { draftBackend != "none" }
    static var draftHost: String { value(draftHostKey, defaultDraftHost) }
    static var draftModel: String { value(draftModelKey, defaultDraftModel) }
    static var polishBase: String { value(polishBaseKey, defaultPolishBase) }
    static var polishModel: String { value(polishModelKey, defaultPolishModel) }
    static var extractModel: String { value(extractModelKey, defaultExtractModel) }
    static var geminiModel: String { value(geminiModelKey, defaultGeminiModel) }
    static var geminiKey: String { value(geminiKeyKey, "") }
    static var generativeClean: Bool { UserDefaults.standard.object(forKey: generativeCleanKey) as? Bool ?? true }

    static var environment: [String: String] {
        [
            "COMIC_DRAFT_BACKEND": draftBackend,
            "COMIC_MLX_HOST": draftHost,
            "COMIC_MLX_MODEL": draftModel,
            "COMIC_DEEPSEEK_BASE": polishBase,
            "COMIC_DEEPSEEK_MODEL": extractModel,
            "COMIC_POLISH_MODEL": polishModel,
            "COMIC_CLEAN_GENERATIVE": generativeClean ? "1" : "0",
            "COMIC_GEMINI_MODEL": geminiModel,
        ]
    }

    /// `http://host:port/v1` for the local OpenAI-compatible server (omlx), as the engine builds it.
    static func draftBaseURL(_ host: String) -> URL? {
        var h = host.trimmingCharacters(in: .whitespacesAndNewlines)
        if h.isEmpty { h = defaultDraftHost }
        if !h.contains("://") { h = "http://" + h }
        h = h.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        if !h.hasSuffix("/v1") { h += "/v1" }
        return URL(string: h)
    }

    enum ListError: LocalizedError {
        case badURL, http(Int), unreachable(String)
        var errorDescription: String? {
            switch self {
            case .badURL: "地址格式不对"
            case .http(let code): code == 401 ? "API Key 无效（401）" : "服务返回 \(code)"
            case .unreachable(let why): "连不上：\(why)"
            }
        }
    }

    /// Model ids from an OpenAI-compatible `GET /models`.
    static func listModels(base: URL, key: String?) async throws(ListError) -> [String] {
        var request = URLRequest(url: base.appending(path: "models"), timeoutInterval: 8)
        if let key, !key.isEmpty { request.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization") }
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await URLSession.shared.data(for: request)
        } catch {
            throw .unreachable(error.localizedDescription)
        }
        if let http = response as? HTTPURLResponse, http.statusCode != 200 { throw .http(http.statusCode) }
        struct Listing: Decodable { struct Model: Decodable { let id: String }; let data: [Model] }
        guard let listing = try? JSONDecoder().decode(Listing.self, from: data) else { return [] }
        return listing.data.map(\.id).sorted()
    }
}
