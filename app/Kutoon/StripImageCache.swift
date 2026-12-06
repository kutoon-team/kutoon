import CoreGraphics
import Foundation
import ImageIO

/// Decodes slice images on demand and hands out horizontal bands of them.
///
/// Webtoon slices can be 1000 x 18000 px (about 70 MB decoded), so only the
/// few most recently used slices stay decoded; bands are `CGImage.cropping`
/// views that share the decoded slice's memory.
actor StripImageCache {
    private let root: URL
    private let capacity: Int
    private var decoded: [String: CGImage] = [:]
    private var recency: [String] = []

    init(root: URL, capacity: Int = 3) {
        self.root = root
        self.capacity = max(1, capacity)
    }

    /// Rows `[y0, y1)` of a slice, in that slice's native pixels.
    func band(file: String, y0: Int, y1: Int) -> CGImage? {
        guard let image = slice(file) else { return nil }
        let rect = CGRect(x: 0, y: y0, width: image.width, height: max(1, min(image.height, y1) - y0))
        return image.cropping(to: rect)
    }

    private func slice(_ file: String) -> CGImage? {
        if let image = decoded[file] {
            touch(file)
            return image
        }
        let url = root.appending(path: file)
        let options = [kCGImageSourceShouldCache: false] as CFDictionary
        guard let source = CGImageSourceCreateWithURL(url as CFURL, options),
              let image = CGImageSourceCreateImageAtIndex(
                  source, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary
              )
        else { return nil }
        decoded[file] = image
        touch(file)
        while recency.count > capacity {
            decoded.removeValue(forKey: recency.removeFirst())
        }
        return image
    }

    private func touch(_ file: String) {
        recency.removeAll { $0 == file }
        recency.append(file)
    }
}
