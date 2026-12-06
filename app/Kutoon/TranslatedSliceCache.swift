import CoreGraphics
import EngineKit
import Foundation
import Observation

/// Anything the strip editor can pull image bands from.
protocol BandProvider: Sendable {
    func band(file: String, y0: Int, y1: Int) async -> CGImage?
}

extension StripImageCache: BandProvider {}

/// What was lettered per region in the 译图 preview: the inspector shows these as the automatic values.
@MainActor
@Observable
final class LetteringStore {
    var byRegion: [String: SliceRenderer.Lettering] = [:]
    /// Lettering being adjusted in the inspector, shown at once in the 译图 preview while the
    /// edit is saved in the background (an empty style = back to automatic).
    var preview: [String: TypesetStyle] = [:]
    /// Work-wide defaults being edited (shown at once, saved after a pause).
    var previewDefaults: TypesetDefaults?

    /// The regions as the preview should draw them.
    func applyPreview(to regions: [ReviewRegion]) -> [ReviewRegion] {
        guard !preview.isEmpty else { return regions }
        return regions.map { region in
            guard let style = preview[region.id] else { return region }
            var copy = region
            copy.typeset = style.isEmpty ? nil : style
            return copy
        }
    }
}

/// The "译图" preview: renders only the requested bands (clean image + typeset translations), so an
/// edit re-renders just what is on screen. Slice images stay loaded across edits; `update` swaps
/// the regions and drops the rendered bands.
actor TranslatedSliceCache: BandProvider {
    private let layout: StripLayout
    private let cleanFolder: String
    private let renderer: SliceRenderer
    private let letterings: LetteringStore
    private var regions: [ReviewRegion]
    private var images: [String: (clean: CGImage, original: CGImage?)] = [:]
    private var imageOrder: [String] = []
    private var bands: [String: CGImage] = [:]
    private var bandOrder: [String] = []
    /// Strip y range of each cached band, to drop only the bands an edit touches.
    private var bandRanges: [String: ClosedRange<CGFloat>] = [:]

    init(
        layout: StripLayout, regions: [ReviewRegion], cleanFolder: String, fonts: Typesetter.Fonts,
        defaults: TypesetDefaults, letterings: LetteringStore
    ) {
        self.layout = layout
        self.regions = regions
        self.cleanFolder = cleanFolder
        self.renderer = SliceRenderer(fonts: fonts, defaults: defaults)
        self.letterings = letterings
    }

    /// New regions: only the cached bands near a region that changed are dropped, so an edit
    /// re-renders just the part of the page around it.
    func update(regions: [ReviewRegion]) {
        let old = Dictionary(uniqueKeysWithValues: self.regions.map { ($0.id, $0) })
        let new = Dictionary(uniqueKeysWithValues: regions.map { ($0.id, $0) })
        var dirty: [ClosedRange<CGFloat>] = []
        for id in Set(old.keys).union(new.keys) where old[id] != new[id] {
            for region in [old[id], new[id]].compactMap({ $0 }) {
                let box = region.outerBox.rect
                // Lettering can overflow, rotate or be moved: a generous margin around the region.
                let margin = max(240, box.height) + CGFloat(abs(region.typeset?.offsetY ?? 0))
                dirty.append((box.minY - margin)...(box.maxY + margin))
            }
        }
        self.regions = regions
        guard !dirty.isEmpty else { return }
        for (key, range) in bandRanges where dirty.contains(where: { $0.overlaps(range) }) {
            bands.removeValue(forKey: key)
            bandRanges.removeValue(forKey: key)
            bandOrder.removeAll { $0 == key }
        }
    }

    func band(file: String, y0: Int, y1: Int) async -> CGImage? {
        let key = "\(file)#\(y0)-\(y1)"
        if let hit = bands[key] { return hit }
        guard let slice = layout.slices.first(where: { $0.file == file }), let (clean, original) = sliceImages(slice)
        else { return nil }
        var drawn: [String: SliceRenderer.Lettering] = [:]
        // The slices before and after, for SFX that cross a seam (loaded ahead: the renderer is sync).
        var adjacent: [String: (clean: CGImage, original: CGImage?)] = [:]
        if let index = layout.slices.firstIndex(where: { $0.file == file }) {
            for other in [index - 1, index + 1] where layout.slices.indices.contains(other) {
                let part = layout.slices[other]
                if let images = sliceImages(part) { adjacent[part.file] = (images.0, images.1) }
            }
        }
        let rendered = renderer.render(
            slice: slice, layout: layout, regions: regions, clean: clean, original: original, rows: y0..<y1,
            lettering: { id, lettering in drawn[id] = lettering },
            neighbors: { part in adjacent[part.file] }
        )
        guard let image = rendered else { return nil }
        bands[key] = image
        bandRanges[key] = (CGFloat(slice.offsetY) + CGFloat(y0) * slice.scale)...(CGFloat(slice.offsetY) + CGFloat(y1) * slice.scale)
        bandOrder.append(key)
        while bandOrder.count > 24 {
            let evicted = bandOrder.removeFirst()
            bands.removeValue(forKey: evicted)
            bandRanges.removeValue(forKey: evicted)
        }
        if !drawn.isEmpty {
            let store = letterings
            await MainActor.run { store.byRegion.merge(drawn) { _, new in new } }
        }
        return image
    }

    private func sliceImages(_ slice: StripSlice) -> (CGImage, CGImage?)? {
        if let hit = images[slice.file] { return (hit.clean, hit.original) }
        let root = URL(filePath: layout.root, directoryHint: .isDirectory)
        guard let clean = CGImage.load(ChapterExporter.cleanURL(root: root, folder: cleanFolder, slice: slice)) else { return nil }
        let original = CGImage.load(root.appending(path: slice.file))
        images[slice.file] = (clean, original)
        imageOrder.append(slice.file)
        while imageOrder.count > 5 { images.removeValue(forKey: imageOrder.removeFirst()) }
        return (clean, original)
    }
}
