import EngineKit
import Foundation

/// Export of one chapter into the comic folder: `<漫画目录>/译图/<章节>/<切片>.jpg` (JPG only; the
/// user does not want CBZ, 2026-11-05). Re-exporting replaces that chapter's previous output.
/// Shared by the editor's 导出 button and batch runs so both write exactly the same files.
struct ChapterExport: Sendable {
    static let folderName = "译图"

    let layout: StripLayout
    let regions: [ReviewRegion]
    let cleanFolder: String
    let fonts: Typesetter.Fonts
    let defaults: TypesetDefaults
    /// `<漫画目录>/译图/<章节>`.
    let output: URL

    /// "第01话" rather than "raw" for the usual <series>/<chapter>/raw layout.
    static func chapterTitle(path: String) -> String {
        let url = URL(filePath: path)
        let name = url.lastPathComponent
        guard ["raw", "raws", "ref"].contains(name.lowercased()) else { return name }
        return url.deletingLastPathComponent().lastPathComponent
    }

    /// The series (comic) folder: the known root, else the folder above the chapter.
    static func seriesFolder(chapterPath: String, root: String?) -> URL {
        if let root { return URL(filePath: root, directoryHint: .isDirectory) }
        let chapter = URL(filePath: chapterPath)
        let dir = ["raw", "raws", "ref"].contains(chapter.lastPathComponent.lowercased())
            ? chapter.deletingLastPathComponent() : chapter
        return dir.deletingLastPathComponent()
    }

    /// Captures what the export needs from a loaded, cleaned chapter (nil before cleaning).
    @MainActor
    init?(session: ReviewSession, seriesRoot: String?) {
        guard let layout = session.layout, let doc = session.document, let folder = doc.clean?.folder else { return nil }
        self.layout = layout
        regions = doc.regions
        cleanFolder = folder
        fonts = TypesetFonts.current(for: session.targetLanguage)
        defaults = session.typesetDefaults
        let base = Self.seriesFolder(chapterPath: session.path, root: seriesRoot)
            .appending(path: Self.folderName, directoryHint: .isDirectory)
        let title = Self.chapterTitle(path: session.path)
        // The folder is named in the reader's language (1_1화 → 第1话, user 2026-11-07).
        output = base.appending(path: ExportNaming.name(title, target: session.targetLanguage), directoryHint: .isDirectory)
        legacy = base.appending(path: title, directoryHint: .isDirectory)
    }

    /// Where earlier versions wrote this chapter (its untranslated folder name): removed on export.
    let legacy: URL

    /// `译图/<translated chapter name>` for a chapter folder, as `init` names it.
    static func exportName(path: String, target: String) -> String {
        ExportNaming.name(chapterTitle(path: path), target: target)
    }

    /// Writes the pages (slow: run off the main actor). Returns the number of files.
    @discardableResult
    func run(progress: @escaping @Sendable (Int, Int) -> Void) throws -> Int {
        let fm = FileManager.default
        // Only this chapter's own previous output is removed (stale pages from an older layout).
        if fm.fileExists(atPath: output.path(percentEncoded: false)) { try fm.removeItem(at: output) }
        let files = try ChapterExporter(fonts: fonts, defaults: defaults)
            .export(layout: layout, regions: regions, cleanFolder: cleanFolder, to: output, progress: progress)
        // Older versions: a CBZ, and the folder under the untranslated chapter name.
        try? fm.removeItem(at: legacy.deletingLastPathComponent().appending(path: legacy.lastPathComponent + ".cbz"))
        if legacy != output { try? fm.removeItem(at: legacy) }
        return files.count
    }
}
