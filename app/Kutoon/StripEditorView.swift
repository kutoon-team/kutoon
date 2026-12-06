import EngineKit
import SwiftUI

/// The whole chapter as one vertically scrolling strip with editable region overlays.
///
/// Coordinates: the engine works in strip pixels; the canvas shows them at `scale`
/// points per pixel (canvas point = strip px x scale, origin at the strip's top-left).
struct StripEditorView: View {
    @Bindable var session: ReviewSession
    /// Which pixels to show under the region boxes.
    var imageMode: ImageMode = .original

    enum ImageMode: String, CaseIterable, Identifiable {
        case original, clean, translated
        var id: String { rawValue }
        var title: String {
            switch self {
            case .original: "原图"
            case .clean: "去字"
            case .translated: "译图"
            }
        }
    }
    let layout: StripLayout
    /// Filled by the 译图 preview with what it lettered (read by the inspector).
    let letterings: LetteringStore
    @Binding var tool: EditorTool
    @Binding var zoom: Double  // 1 = standard reading column
    /// Furthest point read so far, 0...1 of the strip height (for the review progress label).
    @Binding var readProgress: Double
    @FocusState private var focused: Bool
    /// ⌥ held: in 译图 the region boxes can be dragged instead of the text layer.
    @State private var optionHeld = false

    @State private var cache: StripImageCache?
    @State private var cleanCache: StripImageCache?
    @State private var translatedCache: TranslatedSliceCache?
    @State private var translatedRevision = -1

    /// The provider for the current mode, falling back to the originals when a mode has no images yet.
    private var provider: (any BandProvider)? {
        switch imageMode {
        case .original: cache
        case .clean: cleanCache ?? cache
        case .translated: translatedCache ?? cleanCache ?? cache
        }
    }

    /// Clean images are named `<slice stem>.png`; the originals and the rendered preview use the slice file name.
    private var usesCleanNames: Bool {
        guard cleanCache != nil else { return false }
        return imageMode == .clean || (imageMode == .translated && translatedCache == nil)
    }

    @AppStorage(TypesetFonts.dialogueKey) private var dialogueFont = TypesetFonts.defaultDialogue
    @AppStorage(TypesetFonts.sfxKey) private var sfxFont = TypesetFonts.defaultSfx
    @AppStorage(TypesetFonts.sfxSoftKey) private var sfxSoftFont = TypesetFonts.defaultSfxSoft
    @State private var translatedFonts: Typesetter.Fonts?

    /// Bumped whenever what the 译图 preview draws changes (document revision or a live preview).
    @State private var renderVersion = 0
    @State private var renderedKey = ""
    @State private var translatedDefaults: TypesetDefaults?

    private func refreshTranslatedCache() {
        guard imageMode == .translated, let doc = session.document, let folder = doc.clean?.folder else { return }
        let fonts = TypesetFonts.current(for: session.targetLanguage)
        if letterings.previewDefaults == session.typesetDefaults { letterings.previewDefaults = nil }
        let defaults = letterings.previewDefaults ?? session.typesetDefaults
        // Previews that the saved document now matches are done.
        for (id, style) in letterings.preview {
            let saved = doc.regions.first { $0.id == id }?.typeset ?? TypesetStyle()
            if saved == style { letterings.preview.removeValue(forKey: id) }
        }
        let regions = letterings.applyPreview(to: doc.regions)
        let key = "\(doc.revision)|\(letterings.preview.hashValue)"
        guard key != renderedKey || translatedCache == nil || fonts != translatedFonts || defaults != translatedDefaults
        else { return }
        renderedKey = key
        if let cache = translatedCache, fonts == translatedFonts, defaults == translatedDefaults {
            // Same images and fonts: only the regions changed. The bands are requested again only
            // once the cache holds the new regions (else a band could be drawn with old text).
            Task {
                await cache.update(regions: regions)
                renderVersion += 1
            }
            return
        }
        translatedRevision = doc.revision
        translatedFonts = fonts
        translatedDefaults = defaults
        translatedCache = TranslatedSliceCache(
            layout: layout, regions: regions, cleanFolder: folder, fonts: fonts, defaults: defaults,
            letterings: letterings
        )
        renderVersion += 1
    }

    private var cleanFolder: URL? {
        guard let folder = session.document?.clean?.folder else { return nil }
        return URL(filePath: layout.root, directoryHint: .isDirectory).appending(path: folder, directoryHint: .isDirectory)
    }
    @State private var drawing: CGRect?  // view coordinates, while drawing a new region
    @State private var scroll = ScrollPosition(edge: .top)
    @State private var viewport: CGRect = .zero  // visible part of the canvas, in canvas points
    @State private var currentScale: CGFloat = 1
    /// Arrow-key moves not yet sent to the engine (strip px), shown live and committed as one step.
    @State private var nudge: Nudge?
    @State private var nudgeCommit: Task<Void, Never>?

    struct Nudge: Equatable {
        var id: String
        var dx: Double
        var dy: Double
    }

    /// Idle time after the last arrow key before the accumulated move is saved (one undo step).
    private static let nudgeSettle: Duration = .milliseconds(400)

    private static let bandHeight = 1500  // strip px per lazily loaded image band
    private static let maxColumnWidth: CGFloat = 760
    private static let margin: CGFloat = 12

    var body: some View {
        GeometryReader { geo in
            // "Fit" means a phone-like reading column, not the whole window: webtoons are
            // drawn for narrow screens and huge glyphs make boxes harder to judge.
            // Zoom widens the column up to the window width (vertical scrolling only keeps
            // the coordinate math simple and matches how webtoons are read).
            let column = min(geo.size.width - 24, Self.maxColumnWidth * zoom)
            let scale = max(0.05, column / CGFloat(layout.width))
            ScrollView(.vertical) {
                canvas(scale: scale)
                    .frame(width: CGFloat(layout.width) * scale, height: CGFloat(layout.height) * scale)
                    .padding(Self.margin)
                    .frame(maxWidth: .infinity)  // centered column
            }
            .scrollPosition($scroll)
            .onScrollGeometryChange(for: CGRect.self) { $0.visibleRect } action: { _, rect in
                viewport = rect
                currentScale = scale
                let total = CGFloat(layout.height) * scale
                if total > 0 { readProgress = max(readProgress, min(1, (rect.maxY - Self.margin) / total)) }
            }
            .background(Color(nsColor: .underPageBackgroundColor))
            .onChange(of: session.selection) { _, id in
                // Bring the selected region to the middle of the viewport unless it is already fully visible.
                guard let id, let region = session.regions.first(where: { $0.id == id }) else { return }
                let box = region.outerBox.rect.scaled(by: scale).offsetBy(dx: 0, dy: Self.margin)
                guard box.minY < viewport.minY || box.maxY > viewport.maxY else { return }
                withAnimation(.easeInOut(duration: 0.25)) {
                    scroll.scrollTo(y: max(0, box.midY - viewport.height / 2))
                }
            }
        }
        .focusable()
        .focused($focused)
        .focusEffectDisabled()
        .safeAreaInset(edge: .top, spacing: 0) {
            if tool == .brush { brushBar }
        }
        .onChange(of: tool) { _, new in if new != .brush { pendingStrokes = [] } }
        .onAppear {
            cache = StripImageCache(root: URL(filePath: layout.root, directoryHint: .isDirectory))
            cleanCache = cleanFolder.map { StripImageCache(root: $0) }
            focused = true
        }
        .onKeyPress(action: handleKey)
        .onModifierKeysChanged { _, keys in optionHeld = keys.contains(.option) }
        .onChange(of: session.document?.clean) { _, _ in
            cleanCache = cleanFolder.map { StripImageCache(root: $0) }  // new clean images: drop old bands
            translatedCache = nil
            // The bands reload on a new version only: without it the 去字 view kept showing the
            // old pixels until the image mode was switched (a brush touch-up, a re-erase, an undo).
            renderVersion += 1
            refreshTranslatedCache()
        }
        .onChange(of: session.document?.revision) { _, _ in refreshTranslatedCache() }
        .onChange(of: imageMode) { _, _ in refreshTranslatedCache() }
        .onChange(of: dialogueFont) { _, _ in refreshTranslatedCache() }
        .onChange(of: sfxFont) { _, _ in refreshTranslatedCache() }
        .onChange(of: sfxSoftFont) { _, _ in refreshTranslatedCache() }
        .onChange(of: FontDownloader.shared.installed) { _, _ in  // new fonts: same names, new glyphs
            translatedCache = nil
            refreshTranslatedCache()
        }
        .onChange(of: session.targetLanguage) { _, _ in refreshTranslatedCache() }
        .onChange(of: letterings.preview) { _, _ in refreshTranslatedCache() }
        .onChange(of: letterings.previewDefaults) { _, _ in refreshTranslatedCache() }
        .onChange(of: session.typesetDefaults) { _, _ in refreshTranslatedCache() }
        .onAppear { refreshTranslatedCache() }
        .onChange(of: session.selection) { _, _ in
            // Switching regions saves a pending arrow-key move right away.
            if nudge != nil { Task { await commitNudge() } }
            if typesetPending != nil { flushTypeset() }
        }
        .onDisappear {
            Task { await commitNudge() }
            flushTypeset()
        }
    }

    // MARK: Canvas

    @ViewBuilder
    private func canvas(scale: CGFloat) -> some View {
        ZStack(alignment: .topLeading) {
            // Manual virtualization: every band's position is known, so render only the
            // bands near the viewport, placed in the same coordinates as the overlays.
            ForEach(visibleBands(scale: scale)) { band in
                StripBandView(
                    band: band,
                    cache: provider,
                    fileName: usesCleanNames ? { ($0 as NSString).deletingPathExtension + ".png" } : { $0 },
                    // A new version re-requests the image; the old one stays up until it arrives.
                    version: "\(imageMode.rawValue)-\(renderVersion)-\(usesCleanNames)"
                )
                .id(band.id)
                    .frame(width: CGFloat(layout.width) * scale, height: CGFloat(band.stripHeight) * scale)
                    .offset(y: CGFloat(band.stripY) * scale)
            }
            // Empty-canvas interaction: deselect, or draw a new region with a draw tool.
            Color.clear
                .contentShape(Rectangle())
                .gesture(drawGesture(scale: scale))
                .onTapGesture { session.selection = nil }

            ForEach(Array(session.regions.enumerated()), id: \.element.id) { index, region in
                RegionOverlay(
                    region: displayed(region),
                    number: index + 1,
                    scale: scale,
                    selected: region.id == session.selection,
                    interactive: tool == .select,
                    // 译图: the boxes only select; ⌥ held lets them be dragged (re-lays the text out).
                    boxesEditable: !textLayerMode || optionHeld,
                    onSelect: { session.selection = region.id; focused = true },
                    onCommit: { bubble, text in Task { await commitBoxes(region, bubble: bubble, text: text) } }
                )
                // In the translated preview the boxes would hide the result: keep only the selection visible.
                .opacity(imageMode == .translated && region.id != session.selection ? 0.15 : 1)
                .contextMenu {
                    ForEach(RegionKind.allCases, id: \.self) { kind in
                        Button("改为\(kind.title)", systemImage: kind.symbol) {
                            Task { await session.setKind(region.id, kind) }
                        }
                        .disabled(region.kind == kind)
                    }
                    Divider()
                    Button("还原框内背景（保留去字）", systemImage: "arrow.uturn.backward.square") {
                        Task { await session.restoreAroundText([region.id]) }
                    }
                    .disabled(!session.hasClean || session.isDetecting)
                    Button("整个框还原为原图（再用智能去字）", systemImage: "photo") {
                        Task { await session.restoreBox(region.id) }
                    }
                    .disabled(!session.hasClean || session.isDetecting)
                    CleanMethodMenu(session: session, region: region)
                    Divider()
                    Button("删除", systemImage: "trash", role: .destructive) {
                        Task { await session.delete(region.id) }
                    }
                }
            }

            if textLayerMode, !optionHeld, let id = session.selection, let lettering = letterings.byRegion[id],
               let region = session.regions.first(where: { $0.id == id }) {
                TextLayerHandles(
                    lettering: lettering,
                    style: typesetPending?.id == id ? typesetPending!.style : (region.typeset ?? TypesetStyle()),
                    scale: scale,
                    onPreview: { letterings.preview[id] = $0 },
                    onCommit: { style in
                        typesetCommit?.cancel()
                        typesetPending = nil
                        letterings.preview[id] = style
                        Task { await session.setTypeset(id, style) }
                    }
                )
                .id(id)
                // Above every region box, the selected one included (it is raised to zIndex 1):
                // otherwise the box under the knob or the corners takes the click.
                .zIndex(10)
            }

            if tool == .brush {
                brushLayer(scale: scale)
            }

            if let drawing {
                Rectangle()
                    .strokeBorder(style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
                    .foregroundStyle(tool.kind?.color ?? .accentColor)
                    .background((tool.kind?.color ?? .accentColor).opacity(0.12))
                    .frame(width: drawing.width, height: drawing.height)
                    .offset(x: drawing.minX, y: drawing.minY)
                    .allowsHitTesting(false)
            }
        }
    }

    // MARK: Brush (touch-ups of the clean images)

    @AppStorage("brushMode") private var brushModeRaw = BrushMode.inpaint.rawValue
    @AppStorage("brushRadius") private var brushRadius = 18.0
    /// 画笔 mode: the colour painted, `#RRGGBB`.
    @AppStorage("brushPaintColor") private var brushPaintHex = "#FFFFFF"
    @State private var stroke: [CGPoint] = []  // strip pixels, while painting
    /// Painted but not applied yet: shown on the image until 开始修补 (or cleared).
    @State private var pendingStrokes: [BrushStroke] = []

    private var brushMode: BrushMode { BrushMode(rawValue: brushModeRaw) ?? .inpaint }
    private var brushColor: Color {
        switch brushMode {
        case .inpaint: .pink
        case .restore: .green
        case .paint: Color(cgColor: TypesetStyle.color(brushPaintHex) ?? CGColor(gray: 1, alpha: 1))
        case .smart: .orange
        }
    }

    private var paintColorBinding: Binding<Color> {
        Binding(
            get: { Color(cgColor: TypesetStyle.color(brushPaintHex) ?? CGColor(gray: 1, alpha: 1)) },
            set: { color in
                if let cg = NSColor(color).usingColorSpace(.sRGB)?.cgColor { brushPaintHex = TypesetStyle.hex(cg) }
            }
        )
    }

    @ViewBuilder
    private func brushLayer(scale: CGFloat) -> some View {
        Color.clear
            .contentShape(Rectangle())
            .gesture(
                DragGesture(minimumDistance: 0)
                    .onChanged { value in
                        guard !session.isDetecting else { return }
                        let p = CGPoint(x: value.location.x / scale, y: value.location.y / scale)
                        if let last = stroke.last, hypot(last.x - p.x, last.y - p.y) < brushRadius * 0.25 { return }
                        stroke.append(p)
                    }
                    .onEnded { _ in
                        if !stroke.isEmpty { pendingStrokes.append(BrushStroke(points: stroke, radius: brushRadius)) }
                        stroke = []
                    }
            )
        // Everything painted so far, plus the stroke in progress.
        ForEach(Array(pendingStrokes.enumerated()), id: \.offset) { _, painted in
            strokePath(painted.points.map { CGPoint(x: $0[0], y: $0[1]) }, radius: painted.radius, scale: scale)
        }
        if !stroke.isEmpty {
            strokePath(stroke, radius: brushRadius, scale: scale)
        }
    }

    private func strokePath(_ points: [CGPoint], radius: Double, scale: CGFloat) -> some View {
        Path { path in
            if points.count == 1, let p = points.first {
                path.addEllipse(in: CGRect(x: (p.x - radius) * scale, y: (p.y - radius) * scale,
                                           width: radius * 2 * scale, height: radius * 2 * scale))
            } else {
                path.addLines(points.map { CGPoint(x: $0.x * scale, y: $0.y * scale) })
            }
        }
        .stroke(brushColor.opacity(brushMode == .paint ? 0.85 : 0.45), style: StrokeStyle(lineWidth: max(2, radius * 2 * scale), lineCap: .round, lineJoin: .round))
        .allowsHitTesting(false)
    }

    private func startPatch() {
        guard !pendingStrokes.isEmpty, !session.isDetecting else { return }
        let strokes = pendingStrokes, mode = brushMode
        let color = mode == .paint ? brushPaintHex : nil
        Task {
            await session.patchClean(mode, strokes, color: color, translucent: nil)
            if session.lastError == nil { pendingStrokes = [] }  // keep them to retry after an error
        }
    }

    /// Mode, size, apply and undo for the brush, shown above the strip while the brush is active.
    var brushBar: some View {
        HStack(spacing: 10) {
            Picker("模式", selection: $brushModeRaw) {
                Text("修补").tag(BrushMode.inpaint.rawValue)
                Text("还原").tag(BrushMode.restore.rawValue)
                Text("画笔").tag(BrushMode.paint.rawValue)
                Text("智能去字").tag(BrushMode.smart.rawValue)
            }
            .pickerStyle(.segmented)
            .fixedSize()
            .help("修补：涂抹处用 LaMa 重画（残字、脏点）· 还原：涂抹处放回原图（误擦的画面）· 画笔：涂抹处直接填上所选颜色 · 智能去字：在字上涂一遍，用 Nano Banana 去掉涂抹处的字（约 10 秒，需要 Gemini Key），只有涂到的地方会改动；结果没通过检查时图片不改，会提示原因")
            if brushMode == .smart {
                Label("Nano Banana", systemImage: "wand.and.stars")
                    .labelStyle(.titleAndIcon)
                    .foregroundStyle(.purple)
                    .font(.caption)
                    .help("智能去字由 Nano Banana 完成：涂抹区域以外不会改动；残留或新写出文字时会自动重试一次，仍不通过则不改图并提示")
            }
            if brushMode == .paint {
                ColorPicker("颜色", selection: paintColorBinding, supportsOpacity: false)
                    .fixedSize()
                    .help("画笔颜色；颜色面板里的吸管可以直接吸取画面上的颜色")
            }
            Text("笔刷").foregroundStyle(.secondary)
            Slider(value: $brushRadius, in: 3...150).frame(width: 120)
            Text("\(Int(brushRadius * 2))").monospacedDigit().frame(width: 32, alignment: .leading)
            Divider().frame(height: 18)
            Button(
                brushMode == .paint ? "画上去" : brushMode == .smart ? "去掉涂到的字" : "开始修补",
                systemImage: brushMode == .paint ? "paintbrush.fill" : "wand.and.rays"
            ) { startPatch() }
                .buttonStyle(.borderedProminent)
                .disabled(pendingStrokes.isEmpty || session.isDetecting)
                .help("按当前模式处理涂抹过的地方")
            Button("撤销一笔", systemImage: "arrow.uturn.left") { _ = pendingStrokes.popLast() }
                .disabled(pendingStrokes.isEmpty)
                .help("去掉最后涂的一笔（还没修补的）")
            Button("清除涂抹") { pendingStrokes = [] }
                .disabled(pendingStrokes.isEmpty)
                .help("去掉所有还没修补的涂抹")
            Divider().frame(height: 18)
            Button("还原框内背景", systemImage: "arrow.uturn.backward.square") {
                if let id = session.selection { Task { await session.restoreAroundText([id]) } }
            }
            .disabled(session.selection == nil || !session.hasClean || session.isDetecting)
            .help("选中的文字或拟声词：框内除了字以外的地方全部放回原图，字的位置保持去字后的样子（可撤销）")
            Button("撤销修补", systemImage: "arrow.uturn.backward") { Task { await session.undoCleanPatch() } }
                .disabled((session.document?.clean?.undoable ?? 0) == 0 || session.isDetecting)
                .help("撤销最近一次已执行的修补（还可撤销 \(session.document?.clean?.undoable ?? 0) 次）")
            Spacer()
            Text(pendingStrokes.isEmpty
                ? (imageMode == .original ? "切到「去字」或「译图」能看到修补效果" : "在图上涂抹要处理的地方 · [ ] 调大小")
                : "已涂 \(pendingStrokes.count) 笔，确认后点「开始修补」")
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(.horizontal, 12).padding(.vertical, 6)
        .background(.bar)
    }

    private func drawGesture(scale: CGFloat) -> some Gesture {
        DragGesture(minimumDistance: 4)
            .onChanged { value in
                guard tool.kind != nil else { return }
                drawing = CGRect(from: value.startLocation, to: value.location)
            }
            .onEnded { value in
                defer { drawing = nil }
                guard let kind = tool.kind else { return }
                let rect = CGRect(from: value.startLocation, to: value.location)
                guard rect.width > 6, rect.height > 6 else { return }
                let box = Box(rect.scaled(by: 1 / scale))
                Task { await session.create(kind: kind, box: box) }
                tool = .select
            }
    }

    // MARK: Keyboard

    private func handleKey(_ press: KeyPress) -> KeyPress.Result {
        if press.key == .escape {
            if tool != .select { tool = .select } else { session.selection = nil }
            return .handled
        }
        if press.key == .space {
            // Read like a reader app: Space pages down, Shift-Space pages up.
            let page = max(100, viewport.height * 0.85) * (press.modifiers.contains(.shift) ? -1 : 1)
            withAnimation(.easeOut(duration: 0.2)) { scroll.scrollTo(y: max(0, viewport.minY + page)) }
            return .handled
        }
        if tool == .brush, press.characters == "[" || press.characters == "]" {
            brushRadius = min(150, max(3, brushRadius * (press.characters == "]" ? 1.2 : 1 / 1.2)))
            return .handled
        }
        if let next = EditorTool.allCases.first(where: { String($0.key) == press.characters }) {
            tool = next
            return .handled
        }
        guard let id = session.selection else { return .ignored }
        // 译图: arrows move the lettering (not the region box), [ and ] change the size.
        if imageMode == .translated, translatedCache != nil {
            if let (dx, dy) = arrowStep(press) {
                adjustTypeset(id) { style in
                    style.offsetX = (style.offsetX ?? 0) + dx
                    style.offsetY = (style.offsetY ?? 0) + dy
                }
                return .handled
            }
            if press.characters == "[" || press.characters == "]" {
                let step: Double = press.characters == "]" ? 2 : -2
                let automatic = Double(letterings.byRegion[id]?.fontSize ?? 40)
                let drawnLines = letterings.byRegion[id]?.lines ?? []
                adjustTypeset(id) { style in
                    style.size = min(240, max(8, (style.size ?? automatic) + step))
                    if style.lines == nil, !drawnLines.isEmpty { style.lines = drawnLines }  // no re-wrap
                }
                return .handled
            }
        }
        if let (dx, dy) = arrowStep(press) {
            nudgeSelection(id, dx: dx, dy: dy)
            return .handled
        }
        if press.key == .delete || press.key == .deleteForward {
            cancelNudge()
            Task { await session.delete(id) }
            return .handled
        }
        if let kind = RegionKind.allCases.first(where: { String($0.digit) == press.characters }) {
            Task {
                await commitNudge()
                await session.setKind(id, kind)
            }
            return .handled
        }
        return .ignored
    }

    // MARK: Lettering adjustments (译图)

    /// 译图 with the select tool: the selected text is edited as a layer (TextLayerHandles).
    private var textLayerMode: Bool { imageMode == .translated && translatedCache != nil && tool == .select }

    /// A box changed by hand. In 译图 (⌥-drag) the text is laid out afresh in the new box: the
    /// fixed lines and the hand-set size go, the rest of the manual style stays.
    private func commitBoxes(_ region: ReviewRegion, bubble: Box?, text: Box?) async {
        await session.setBoxes(region.id, bubble: bubble, text: text)
        guard textLayerMode, var style = region.typeset, style.lines != nil || style.size != nil else { return }
        style.lines = nil
        style.size = nil
        letterings.preview[region.id] = style
        await session.setTypeset(region.id, style.isEmpty ? nil : style)
    }

    @State private var typesetPending: (id: String, style: TypesetStyle)?
    @State private var typesetCommit: Task<Void, Never>?

    /// Accumulates key presses on the region's lettering and saves them as one edit after a pause.
    private func adjustTypeset(_ id: String, _ change: (inout TypesetStyle) -> Void) {
        if let pending = typesetPending, pending.id != id { flushTypeset() }
        var style = typesetPending?.id == id ? typesetPending!.style
            : (session.regions.first { $0.id == id }?.typeset ?? TypesetStyle())
        change(&style)
        typesetPending = (id, style)
        letterings.preview[id] = style  // shown at once; saved after the pause
        typesetCommit?.cancel()
        typesetCommit = Task {
            try? await Task.sleep(for: Self.nudgeSettle)
            guard !Task.isCancelled else { return }
            flushTypeset()
        }
    }

    private func flushTypeset() {
        typesetCommit?.cancel()
        typesetCommit = nil
        guard let pending = typesetPending else { return }
        typesetPending = nil
        Task { await session.setTypeset(pending.id, pending.style) }
    }

    // MARK: Arrow-key nudging

    /// One screen point per press (Shift: ten), converted to strip pixels.
    private func arrowStep(_ press: KeyPress) -> (Double, Double)? {
        let step = (press.modifiers.contains(.shift) ? 10 : 1) / Double(max(currentScale, 0.01))
        switch press.key {
        case .leftArrow: return (-step, 0)
        case .rightArrow: return (step, 0)
        case .upArrow: return (0, -step)
        case .downArrow: return (0, step)
        default: return nil
        }
    }

    private func nudgeSelection(_ id: String, dx: Double, dy: Double) {
        guard let region = session.regions.first(where: { $0.id == id }) else { return }
        if let pending = nudge, pending.id != id {
            Task { await commitNudge() }
        }
        var next = nudge?.id == id ? nudge! : Nudge(id: id, dx: 0, dy: 0)
        // Keep the whole region (bubble and text box together) inside the strip.
        let bounds = [region.bubbleBox, region.textBox].compactMap { $0 }
        let minX = bounds.map(\.x0).min() ?? 0, maxX = bounds.map(\.x1).max() ?? 0
        let minY = bounds.map(\.y0).min() ?? 0, maxY = bounds.map(\.y1).max() ?? 0
        next.dx = min(max(next.dx + dx, -minX), Double(layout.width) - maxX)
        next.dy = min(max(next.dy + dy, -minY), Double(layout.height) - maxY)
        nudge = next

        nudgeCommit?.cancel()
        nudgeCommit = Task {
            try? await Task.sleep(for: Self.nudgeSettle)
            guard !Task.isCancelled else { return }
            await commitNudge()
        }
    }

    /// Sends the accumulated arrow-key move as a single undoable edit.
    private func commitNudge() async {
        nudgeCommit?.cancel()
        nudgeCommit = nil
        guard let pending = nudge else { return }
        guard pending.dx != 0 || pending.dy != 0,
              let region = session.regions.first(where: { $0.id == pending.id })
        else {
            nudge = nil
            return
        }
        await session.setBoxes(
            pending.id,
            bubble: region.bubbleBox?.offsetBy(dx: pending.dx, dy: pending.dy),
            text: region.textBox?.offsetBy(dx: pending.dx, dy: pending.dy),
            name: "移动区域"
        )
        // Keep showing the preview until the engine's answer is in, then drop it (no flicker).
        if nudge == pending { nudge = nil }
    }

    private func cancelNudge() {
        nudgeCommit?.cancel()
        nudgeCommit = nil
        nudge = nil
    }

    /// The region as drawn: with any pending arrow-key move applied.
    private func displayed(_ region: ReviewRegion) -> ReviewRegion {
        guard let pending = nudge, pending.id == region.id else { return region }
        var moved = region
        moved.bubbleBox = region.bubbleBox?.offsetBy(dx: pending.dx, dy: pending.dy)
        moved.textBox = region.textBox?.offsetBy(dx: pending.dx, dy: pending.dy)
        return moved
    }

    // MARK: Bands

    struct Band: Identifiable, Equatable {
        var id: String { "\(file)#\(nativeY0)" }
        let stripY: Int
        let file: String
        let nativeY0: Int
        let nativeY1: Int
        let stripHeight: Int
    }

    /// Bands intersecting the viewport, plus one screen of look-ahead above and below.
    private func visibleBands(scale: CGFloat) -> [Band] {
        let top = (viewport.minY - Self.margin - viewport.height) / scale
        let bottom = (viewport.maxY - Self.margin + viewport.height) / scale
        return bands.filter { CGFloat($0.stripY + $0.stripHeight) >= top && CGFloat($0.stripY) <= bottom }
    }

    /// Each slice cut into ~1500 strip-px bands so only what is on screen gets decoded and drawn.
    private var bands: [Band] {
        layout.slices.flatMap { slice -> [Band] in
            stride(from: 0, to: slice.stripHeight, by: Self.bandHeight).map { y in
                let h = min(Self.bandHeight, slice.stripHeight - y)
                return Band(
                    stripY: slice.offsetY + y,
                    file: slice.file,
                    nativeY0: Int((Double(y) / slice.scale).rounded()),
                    nativeY1: Int((Double(y + h) / slice.scale).rounded()),
                    stripHeight: h
                )
            }
        }
    }
}

/// One lazily decoded band of a slice.
private struct StripBandView: View {
    let band: StripEditorView.Band
    let cache: (any BandProvider)?
    var fileName: (String) -> String = { $0 }
    var version = ""
    @State private var image: CGImage?

    var body: some View {
        ZStack {
            if let image {
                Image(decorative: image, scale: 1).resizable().interpolation(.medium)
            } else {
                Rectangle().fill(.quaternary)
            }
        }
        .task(id: "\(band.id)|\(version)") {
            guard let cache else { return }
            if let next = await cache.band(file: fileName(band.file), y0: band.nativeY0, y1: band.nativeY1) {
                image = next  // keep showing the previous image until this one is ready
            }
        }
        .onDisappear { image = nil }
    }
}

/// A region drawn over the strip. When selected, its boxes get move/resize handles.
private struct RegionOverlay: View {
    let region: ReviewRegion
    let number: Int
    let scale: CGFloat
    let selected: Bool
    let interactive: Bool
    /// The boxes can be moved and resized (otherwise they only select the region).
    var boxesEditable = true
    let onSelect: () -> Void
    let onCommit: (_ bubble: Box?, _ text: Box?) -> Void

    var body: some View {
        let color = region.kind.color
        ZStack(alignment: .topLeading) {
            if let bubble = region.bubbleBox, region.kind == .bubble {
                EditableBox(
                    rect: bubble.rect.scaled(by: scale), color: color, lineWidth: selected ? 3 : 2,
                    fill: 0.06, editable: selected && interactive && boxesEditable,
                    onSelect: onSelect, onCommit: { onCommit(Box($0.scaled(by: 1 / scale)), nil) }
                )
            }
            if let text = region.textBox {
                let textColor = region.kind == .bubble ? RegionKind.text.color : color
                EditableBox(
                    rect: text.rect.scaled(by: scale), color: textColor, lineWidth: selected ? 2 : 1.5,
                    fill: region.kind == .bubble ? 0 : 0.06,
                    editable: selected && interactive && boxesEditable,
                    onSelect: onSelect, onCommit: { onCommit(nil, Box($0.scaled(by: 1 / scale))) }
                )
            }
            badge(color: color)
                .help(badgeHelp)
                .offset(x: region.outerBox.rect.minX * scale, y: region.outerBox.rect.minY * scale - 20)
                .onTapGesture(perform: onSelect)
        }
        .allowsHitTesting(interactive)
        .zIndex(selected ? 1 : 0)
    }

    private var badgeHelp: String {
        var parts = ["第 \(number) 个区域", region.kind.title]
        if region.origin == .manual {
            parts.append("手动添加")
        } else if let score = region.score {
            parts.append("置信度 \(Int((score * 100).rounded()))%")
        }
        return parts.joined(separator: " · ") + "\n单击选中，右键改类型或删除"
    }

    private func badge(color: Color) -> some View {
        HStack(spacing: 3) {
            if region.origin == .manual {
                Image(systemName: "hand.draw").font(.system(size: 9, weight: .bold))
            }
            Text("\(number)").font(.system(size: 11, weight: .semibold)).monospacedDigit()
        }
        .padding(.horizontal, 5)
        .frame(height: 18)
        .foregroundStyle(.white)
        .background(color, in: RoundedRectangle(cornerRadius: 4))
        .accessibilityLabel("区域 \(number)，\(region.kind.title)\(region.origin == .manual ? "，手动添加" : "")")
    }
}

/// A rectangle that can be selected, moved by its body and resized by its corners.
private struct EditableBox: View {
    let rect: CGRect
    let color: Color
    let lineWidth: CGFloat
    let fill: Double
    let editable: Bool
    let onSelect: () -> Void
    let onCommit: (CGRect) -> Void

    @GestureState private var live: CGRect?

    private enum Handle: CaseIterable { case topLeft, topRight, bottomLeft, bottomRight }

    var body: some View {
        let shown = live ?? rect
        ZStack(alignment: .topLeading) {
            Rectangle()
                .strokeBorder(color, lineWidth: lineWidth)
                .background(color.opacity(editable ? 0.12 : fill))
                .contentShape(Rectangle())
                .frame(width: shown.width, height: shown.height)
                .offset(x: shown.minX, y: shown.minY)
                .onTapGesture(perform: onSelect)
                .gesture(editable ? moveGesture : nil)

            if editable {
                ForEach(Handle.allCases, id: \.self) { handle in
                    Circle()
                        .fill(.white)
                        .overlay(Circle().strokeBorder(color, lineWidth: 2))
                        .frame(width: 12, height: 12)
                        .offset(x: corner(handle, of: shown).x - 6, y: corner(handle, of: shown).y - 6)
                        .gesture(resizeGesture(handle))
                        .pointerStyle(.frameResize(position: position(handle)))
                        .help("拖动调整框的大小")
                }
            }
        }
    }

    private var moveGesture: some Gesture {
        DragGesture(minimumDistance: 2)
            .updating($live) { value, state, _ in
                state = rect.offsetBy(dx: value.translation.width, dy: value.translation.height)
            }
            .onEnded { value in onCommit(rect.offsetBy(dx: value.translation.width, dy: value.translation.height)) }
    }

    private func resizeGesture(_ handle: Handle) -> some Gesture {
        DragGesture(minimumDistance: 1)
            .updating($live) { value, state, _ in state = resized(handle, to: value.location) }
            .onEnded { value in onCommit(resized(handle, to: value.location)) }
    }

    private func resized(_ handle: Handle, to point: CGPoint) -> CGRect {
        let opposite: CGPoint = switch handle {
        case .topLeft: CGPoint(x: rect.maxX, y: rect.maxY)
        case .topRight: CGPoint(x: rect.minX, y: rect.maxY)
        case .bottomLeft: CGPoint(x: rect.maxX, y: rect.minY)
        case .bottomRight: CGPoint(x: rect.minX, y: rect.minY)
        }
        return CGRect(from: opposite, to: point)
    }

    private func corner(_ handle: Handle, of r: CGRect) -> CGPoint {
        switch handle {
        case .topLeft: CGPoint(x: r.minX, y: r.minY)
        case .topRight: CGPoint(x: r.maxX, y: r.minY)
        case .bottomLeft: CGPoint(x: r.minX, y: r.maxY)
        case .bottomRight: CGPoint(x: r.maxX, y: r.maxY)
        }
    }

    private func position(_ handle: Handle) -> FrameResizePosition {
        switch handle {
        case .topLeft: .topLeading
        case .topRight: .topTrailing
        case .bottomLeft: .bottomLeading
        case .bottomRight: .bottomTrailing
        }
    }
}

extension Box {
    func offsetBy(dx: Double, dy: Double) -> Box {
        Box(x0: x0 + dx, y0: y0 + dy, x1: x1 + dx, y1: y1 + dy)
    }
}

extension CGRect {
    init(from a: CGPoint, to b: CGPoint) {
        self.init(x: min(a.x, b.x), y: min(a.y, b.y), width: abs(a.x - b.x), height: abs(a.y - b.y))
    }

    func scaled(by s: CGFloat) -> CGRect {
        CGRect(x: minX * s, y: minY * s, width: width * s, height: height * s)
    }
}
