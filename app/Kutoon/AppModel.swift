import AppKit
import EngineKit
import Observation

/// App-wide state: the engine process and the chapter being reviewed.
@MainActor
@Observable
final class AppModel {
    private static let lastChapterKey = "lastChapterPath"

    let engine = EngineManager()
    private(set) var session: ReviewSession?
    /// The work (series) shown in 「作品」; kept while a batch runs with the panel closed.
    private(set) var library: SeriesLibrary?
    var showLibrary = false

    init() {
        // Secrets reach the engine as environment variables of its process, read fresh at each launch.
        engine.extraEnvironment = {
            ModelSettings.environment.merging(
                [
                    "COMIC_DEEPSEEK_API_KEY": Keychain.read(Keychain.deepSeekAccount) ?? "",
                    "COMIC_GEMINI_API_KEY": ModelSettings.geminiKey,
                ]
            ) { _, secret in secret }
        }
    }

    /// Restarts the engine (e.g. after a settings change) and reopens the current chapter on the new connection.
    func restartEngine() async {
        let path = session?.path
        await engine.restart()
        if let path { await open(path: path) }
    }

    var lastChapterPath: String? {
        get { UserDefaults.standard.string(forKey: Self.lastChapterKey) }
        set { UserDefaults.standard.set(newValue, forKey: Self.lastChapterKey) }
    }

    func chooseChapter() {
        let panel = NSOpenPanel()
        panel.title = "选择一话的文件夹"
        panel.message = "选择存放这一话切片图片的文件夹"
        panel.prompt = "打开"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        if let last = lastChapterPath {
            panel.directoryURL = URL(filePath: last).deletingLastPathComponent()
        }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        Task { await open(path: url.path(percentEncoded: false)) }
    }

    func open(path: String) async {
        guard let client = engine.client else { return }
        let session = ReviewSession(path: path, client: client)
        self.session = session
        lastChapterPath = path
        await session.load()
    }

    /// Shows 「作品」 for the work containing `path` (a work folder or a chapter in it).
    func openLibrary(path: String) {
        guard let client = engine.client else { return }
        let root = library?.state?.seriesRoot
        let sameWork = root.map { path == $0 || path.hasPrefix($0 + "/") } ?? false
        if library == nil || !sameWork, library?.isRunning != true {
            let library = SeriesLibrary(path: path, client: client)
            library.defaultLanguages = {
                let defaults = UserDefaults.standard
                return (defaults.string(forKey: LanguageDefaults.sourceKey) ?? "ko",
                        defaults.string(forKey: LanguageDefaults.targetKey) ?? "zh-Hans")
            }
            library.chapterChanged = { [weak self] changed in
                // The open editor would otherwise keep showing (and saving over) the old state.
                if let session = self?.session, session.path == changed { await session.load() }
            }
            self.library = library
        }
        showLibrary = true
    }

    func chooseLibrary() {
        let panel = NSOpenPanel()
        panel.title = "选择作品文件夹"
        panel.message = "选择一部漫画的文件夹（里面每一话一个子文件夹）"
        panel.prompt = "打开"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        if let last = lastChapterPath {
            panel.directoryURL = URL(filePath: last).deletingLastPathComponent().deletingLastPathComponent()
        }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        openLibrary(path: url.path(percentEncoded: false))
    }

    func closeChapter() {
        session = nil
    }
}
