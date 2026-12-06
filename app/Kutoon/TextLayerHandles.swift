import AppKit
import EngineKit
import SwiftUI

/// 译图: the selected text as a layer. Drag inside to move it, a corner to scale it (its line breaks
/// stay as they are), a side to re-wrap it at its size (left/right: the line width; top/bottom: the
/// number of lines), the round knob above to rotate it (⇧ snaps to 15°, double-click: level).
/// The region box underneath is left alone (⌥-drag edits it instead, see StripEditorView).
///
/// Works on the drawn lettering: the frame follows the gesture at once, the page is re-rendered
/// through `onPreview`, and the release is saved as one undoable edit through `onCommit`.
struct TextLayerHandles: View {
    let lettering: SliceRenderer.Lettering
    /// The region's manual style when the gesture starts.
    let style: TypesetStyle
    let scale: CGFloat
    let onPreview: (TypesetStyle) -> Void
    let onCommit: (TypesetStyle) -> Void

    private enum Gesture: Equatable {
        case move(dx: CGFloat, dy: CGFloat)
        case scale(CGFloat)
        case stretch(dw: CGFloat, dh: CGFloat)  // screen points, both sides together
        case rotate(degrees: CGFloat)
    }

    @State private var live: Gesture?
    /// The lettering when the gesture started: the preview re-renders it during the drag, and
    /// the frame must follow the gesture from where it began, not from each new rendering.
    @State private var anchor: SliceRenderer.Lettering?
    @State private var startStyle: TypesetStyle?
    @State private var dragging = false

    private var base: SliceRenderer.Lettering { anchor ?? lettering }
    private var origin: TypesetStyle { startStyle ?? style }

    private func begin() {
        guard !dragging else { return }
        dragging = true
        anchor = lettering
        startStyle = style
        live = nil
    }

    /// Released: keep the final frame until the page shows the result.
    private func end() { dragging = false }
    private static let pad: CGFloat = 6
    private static let knob: CGFloat = 28

    // MARK: Geometry (screen points in the canvas)

    private var baseCenter: CGPoint { CGPoint(x: base.center.x * scale, y: base.center.y * scale) }
    private var baseSize: CGSize {
        CGSize(
            width: max(base.blockSize.width, base.fontSize) * scale + 2 * Self.pad,
            height: max(base.blockSize.height, base.fontSize) * scale + 2 * Self.pad
        )
    }

    private var center: CGPoint {
        if case .move(let dx, let dy) = live { return CGPoint(x: baseCenter.x + dx, y: baseCenter.y + dy) }
        return baseCenter
    }

    private var size: CGSize {
        if case .scale(let f) = live {
            return CGSize(width: (baseSize.width - 2 * Self.pad) * f + 2 * Self.pad,
                          height: (baseSize.height - 2 * Self.pad) * f + 2 * Self.pad)
        }
        if case .stretch(let dw, let dh) = live {
            let least = base.fontSize * scale + 2 * Self.pad
            return CGSize(width: max(least, baseSize.width + dw), height: max(least, baseSize.height + dh))
        }
        return baseSize
    }

    private var degrees: CGFloat {
        if case .rotate(let d) = live { return d }
        return base.rotationDegrees
    }

    /// A point of the unrotated frame (offset from the centre) turned by the current angle.
    private func turned(_ dx: CGFloat, _ dy: CGFloat) -> CGPoint {
        let a = degrees * .pi / 180
        return CGPoint(x: center.x + dx * cos(a) - dy * sin(a), y: center.y + dx * sin(a) + dy * cos(a))
    }

    private var corners: [CGPoint] {
        let w = size.width / 2, h = size.height / 2
        return [turned(-w, -h), turned(w, -h), turned(-w, h), turned(w, h)]
    }

    private var knobPoint: CGPoint { turned(0, -size.height / 2 - Self.knob) }

    /// Side handles: (point, horizontal?, sign along its axis).
    private var sides: [(CGPoint, Bool, CGFloat)] {
        let w = size.width / 2, h = size.height / 2
        return [(turned(-w, 0), true, -1), (turned(w, 0), true, 1), (turned(0, -h), false, -1), (turned(0, h), false, 1)]
    }

    // MARK: View

    var body: some View {
        ZStack(alignment: .topLeading) {
            // The frame: drag inside to move.
            Rectangle()
                .strokeBorder(Color.accentColor, style: StrokeStyle(lineWidth: 1.5, dash: [5, 3]))
                .background(Color.accentColor.opacity(0.06))
                .contentShape(Rectangle())
                .frame(width: size.width, height: size.height)
                .rotationEffect(.degrees(degrees))
                .position(center)
                .gesture(moveGesture)
                .pointerStyle(.grabIdle)
                .help("拖动移动文字（不改识别框）；方向键微调，⇧ 每次 10")

            // Rotation knob on a short stem.
            Path { path in
                path.move(to: turned(0, -size.height / 2))
                path.addLine(to: knobPoint)
            }
            .stroke(Color.accentColor, lineWidth: 1.5)
            .allowsHitTesting(false)
            Circle()
                .fill(.white)
                .overlay(Circle().strokeBorder(Color.accentColor, lineWidth: 2))
                .frame(width: 14, height: 14)
                .contentShape(Circle().inset(by: -6))
                .position(knobPoint)
                .gesture(rotateGesture)
                .onTapGesture(count: 2) { commit { $0.rotation = 0 } }
                .help("拖动旋转（按住 ⇧ 每 15° 一档）；双击摆正")

            ForEach(sides.indices, id: \.self) { i in
                let (point, horizontal, sign) = sides[i]
                Capsule()
                    .fill(.white)
                    .overlay(Capsule().strokeBorder(Color.accentColor, lineWidth: 2))
                    .frame(width: horizontal ? 8 : 18, height: horizontal ? 18 : 8)
                    .rotationEffect(.degrees(degrees))
                    .contentShape(Rectangle().inset(by: -6))
                    .position(point)
                    .gesture(stretchGesture(horizontal: horizontal, sign: sign))
                    .help(horizontal
                        ? "左右拖动改变每行宽度，按新宽度重新换行（字号不变）"
                        : "上下拖动改变行数，重新分行（字号不变）")
            }

            ForEach(corners.indices, id: \.self) { i in
                Rectangle()
                    .fill(.white)
                    .overlay(Rectangle().strokeBorder(Color.accentColor, lineWidth: 2))
                    .frame(width: 11, height: 11)
                    .contentShape(Rectangle().inset(by: -5))
                    .position(corners[i])
                    .gesture(scaleGesture)
                    .help("拖动按比例缩放文字（分行保持不变）；[ ] 也能调字号")
            }
        }
        .coordinateSpace(.named(Self.space))
        // The page caught up (a new rendering after the release): drop the gesture's frame.
        .onChange(of: lettering) { _, _ in
            if !dragging {
                live = nil
                anchor = nil
                startStyle = nil
            }
        }
    }

    static let space = "textLayer"

    // MARK: Gestures

    private var moveGesture: some SwiftUI.Gesture {
        DragGesture(minimumDistance: 1, coordinateSpace: .named(Self.space))
            .onChanged { value in
                begin()
                live = .move(dx: value.translation.width, dy: value.translation.height)
                onPreview(moved(by: value.translation))
            }
            .onEnded { value in
                let next = moved(by: value.translation)
                end()
                onCommit(next)
            }
    }

    private func moved(by t: CGSize) -> TypesetStyle {
        var next = origin
        next.offsetX = ((origin.offsetX ?? 0) + Double(t.width / scale)).rounded()
        next.offsetY = ((origin.offsetY ?? 0) + Double(t.height / scale)).rounded()
        return next
    }

    private var scaleGesture: some SwiftUI.Gesture {
        DragGesture(minimumDistance: 1, coordinateSpace: .named(Self.space))
            .onChanged { value in
                begin()
                let f = factor(from: value.startLocation, to: value.location)
                live = .scale(f)
                onPreview(scaled(by: f))
            }
            .onEnded { value in
                let next = scaled(by: factor(from: value.startLocation, to: value.location))
                end()
                onCommit(next)
            }
    }

    private func factor(from start: CGPoint, to point: CGPoint) -> CGFloat {
        let d0 = hypot(start.x - baseCenter.x, start.y - baseCenter.y)
        let d1 = hypot(point.x - baseCenter.x, point.y - baseCenter.y)
        guard d0 > 2 else { return 1 }
        let f = d1 / d0
        let size = base.fontSize
        return min(600 / size, max(4 / size, f))
    }

    private func scaled(by f: CGFloat) -> TypesetStyle {
        var next = origin
        next.size = Double(base.fontSize * f).rounded()
        // The lines as drawn now stay: scaling must not re-wrap the text.
        if next.lines == nil, !base.lines.isEmpty { next.lines = base.lines }
        next.width = nil
        return next
    }

    /// A side dragged: both sides move together (the text stays centred), measured along the
    /// frame's own axis when it is turned.
    private func stretchGesture(horizontal: Bool, sign: CGFloat) -> some SwiftUI.Gesture {
        DragGesture(minimumDistance: 1, coordinateSpace: .named(Self.space))
            .onChanged { value in
                begin()
                let d = 2 * along(value.translation, horizontal: horizontal) * sign
                live = horizontal ? .stretch(dw: d, dh: 0) : .stretch(dw: 0, dh: d)
                onPreview(stretched(horizontal: horizontal, by: d))
            }
            .onEnded { value in
                let next = stretched(horizontal: horizontal, by: 2 * along(value.translation, horizontal: horizontal) * sign)
                end()
                onCommit(next)
            }
    }

    private func along(_ t: CGSize, horizontal: Bool) -> CGFloat {
        let a = degrees * .pi / 180
        return horizontal ? t.width * cos(a) + t.height * sin(a) : -t.width * sin(a) + t.height * cos(a)
    }

    /// The text re-wrapped at its size: to the new line width, or into as many lines as the new
    /// height holds (each about as wide as the text divided among them).
    private func stretched(horizontal: Bool, by d: CGFloat) -> TypesetStyle {
        var next = origin
        let size = base.fontSize
        next.size = Double(size).rounded()
        next.lines = nil
        if horizontal {
            let width = max(size, base.blockSize.width + d / scale)
            next.width = Double(width).rounded()
        } else {
            let lineHeight = size * base.lineSpacing
            let count = max(1, Int(((base.blockSize.height + d / scale) / max(lineHeight, 1)).rounded()))
            let total = Typesetter.textWidth(base.text.replacingOccurrences(of: "\n", with: ""), fontName: base.fontName, size: size)
            next.width = Double(max(size, total / CGFloat(count) + size * 0.6)).rounded()
        }
        return next
    }

    private var rotateGesture: some SwiftUI.Gesture {
        DragGesture(minimumDistance: 1, coordinateSpace: .named(Self.space))
            .onChanged { value in
                begin()
                let d = angle(from: value.startLocation, to: value.location)
                live = .rotate(degrees: d)
                onPreview(rotated(to: d))
            }
            .onEnded { value in
                let next = rotated(to: angle(from: value.startLocation, to: value.location))
                end()
                onCommit(next)
            }
    }

    private func angle(from start: CGPoint, to point: CGPoint) -> CGFloat {
        let a0 = atan2(start.y - baseCenter.y, start.x - baseCenter.x)
        let a1 = atan2(point.y - baseCenter.y, point.x - baseCenter.x)
        var d = base.rotationDegrees + (a1 - a0) * 180 / .pi
        while d > 180 { d -= 360 }
        while d < -180 { d += 360 }
        if NSEvent.modifierFlags.contains(.shift) { d = (d / 15).rounded() * 15 }
        return d
    }

    private func rotated(to degrees: CGFloat) -> TypesetStyle {
        var next = origin
        next.rotation = Double(degrees).rounded()
        return next
    }

    private func commit(_ change: (inout TypesetStyle) -> Void) {
        var next = style
        change(&next)
        onCommit(next)
    }
}
