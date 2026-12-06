import CoreGraphics
import Foundation

/// Renders every slice of a chapter (clean image + typeset translations) and writes them out.
public struct ChapterExporter: Sendable {
    public enum Failure: Error, LocalizedError, Equatable {
        case missingClean(String)
        case renderFailed(String)
        case writeFailed(String)

        public var errorDescription: String? {
            switch self {
            case .missingClean(let f): "缺少去字图：\(f)（请先去字）"
            case .renderFailed(let f): "渲染失败：\(f)"
            case .writeFailed(let f): "写入失败：\(f)"
            }
        }
    }

    public var renderer = SliceRenderer()
    public var jpegQuality: CGFloat = 0.92
    /// The product mark under every exported page; nil when a license removes it.
    public var watermark: Watermark? = .standard

    public init(fonts: Typesetter.Fonts = .standard, defaults: TypesetDefaults = TypesetDefaults()) {
        renderer = SliceRenderer(fonts: fonts, defaults: defaults)
    }

    public static func cleanURL(root: URL, folder: String, slice: StripSlice) -> URL {
        root.appending(path: folder, directoryHint: .isDirectory)
            .appending(path: (slice.file as NSString).deletingPathExtension + ".png")
    }

    /// Renders one slice; used by both the preview and the export.
    public func render(slice: StripSlice, layout: StripLayout, regions: [ReviewRegion], cleanFolder: String) throws -> CGImage {
        let root = URL(filePath: layout.root, directoryHint: .isDirectory)
        let cleanURL = Self.cleanURL(root: root, folder: cleanFolder, slice: slice)
        guard let clean = CGImage.load(cleanURL) else { throw Failure.missingClean(slice.file) }
        let original = CGImage.load(root.appending(path: slice.file))
        guard let image = renderer.render(
            slice: slice, layout: layout, regions: regions, clean: clean, original: original,
            neighbors: Self.loader(root: root, cleanFolder: cleanFolder)
        ) else { throw Failure.renderFailed(slice.file) }
        return image
    }

    /// Loads another slice's clean and original images (for SFX that cross a seam).
    public static func loader(root: URL, cleanFolder: String) -> SliceRenderer.SliceImages {
        { part in
            guard let clean = CGImage.load(cleanURL(root: root, folder: cleanFolder, slice: part)) else { return nil }
            return (clean, CGImage.load(root.appending(path: part.file)))
        }
    }

    /// Writes `<out>/<slice stem>.jpg` for every slice; returns the written files in order.
    public func export(
        layout: StripLayout, regions: [ReviewRegion], cleanFolder: String, to out: URL,
        progress: (@Sendable (Int, Int) -> Void)? = nil
    ) throws -> [URL] {
        try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
        var written: [URL] = []
        for (i, slice) in layout.slices.enumerated() {
            var image = try render(slice: slice, layout: layout, regions: regions, cleanFolder: cleanFolder)
            if let watermark {
                guard let marked = watermark.apply(to: image) else { throw Failure.renderFailed(slice.file) }
                image = marked
            }
            let target = out.appending(path: (slice.file as NSString).deletingPathExtension + ".jpg")
            guard image.write(to: target, jpegQuality: jpegQuality) else { throw Failure.writeFailed(target.lastPathComponent) }
            written.append(target)
            progress?(i + 1, layout.slices.count)
        }
        return written
    }

    /// Zips the pages into a .cbz (a zip of images), using the system archiver.
    ///
    /// Inside the archive pages are renamed `001.jpg`, `002.jpg`… in natural order of the slice
    /// names, so readers that sort names as plain strings (1, 10, 11, 2…) keep the reading order.
    public static func makeCBZ(from folder: URL, to cbz: URL) throws {
        let fm = FileManager.default
        let pages = try fm.contentsOfDirectory(atPath: folder.path(percentEncoded: false))
            .filter { ["jpg", "jpeg", "png"].contains(($0 as NSString).pathExtension.lowercased()) }
            .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
        let staging = fm.temporaryDirectory.appending(path: "cbz-\(UUID().uuidString)", directoryHint: .isDirectory)
        let pagesDir = staging.appending(path: cbz.deletingPathExtension().lastPathComponent, directoryHint: .isDirectory)
        try fm.createDirectory(at: pagesDir, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: staging) }
        for (i, page) in pages.enumerated() {
            let name = String(format: "%03d.", i + 1) + (page as NSString).pathExtension.lowercased()
            let source = folder.appending(path: page), target = pagesDir.appending(path: name)
            do { try fm.linkItem(at: source, to: target) } catch { try fm.copyItem(at: source, to: target) }
        }
        var coordinatorError: NSError?
        var thrown: (any Error)?
        NSFileCoordinator().coordinate(readingItemAt: pagesDir, options: [.forUploading], error: &coordinatorError) { zipURL in
            do {
                if FileManager.default.fileExists(atPath: cbz.path(percentEncoded: false)) {
                    try FileManager.default.removeItem(at: cbz)
                }
                try FileManager.default.copyItem(at: zipURL, to: cbz)
            } catch {
                thrown = error
            }
        }
        if let coordinatorError { throw coordinatorError }
        if let thrown { throw thrown }
    }
}
