import EngineKit
import SwiftUI

/// Sidebar: every region in reading order, grouped by the slice image it starts in.
struct RegionListView: View {
    @Bindable var session: ReviewSession
    let layout: StripLayout?

    @State private var onlySuggestions = false
    @AppStorage("listOnlyPendingSfx") private var onlyPendingSfx = false

    var body: some View {
        let numbers = session.numbers
        VStack(spacing: 0) {
            if !session.sfxSuggestions.isEmpty {
                suggestionBar
            }
            if !session.pendingSfx.isEmpty || onlyPendingSfx {
                HStack {
                    Toggle(isOn: $onlyPendingSfx) {
                        Label("待确认拟声词 \(session.pendingSfx.count)", systemImage: "waveform.badge.magnifyingglass")
                    }
                    .toggleStyle(.switch)
                    .controlSize(.small)
                    .help("只列出还要人确认的拟声词（推测的、没有译文的、标了提醒的）；用 ↑↓ 逐个过，在右侧确认、选词表里的词或手填")
                    Spacer()
                    if onlyPendingSfx, !confirmable.isEmpty {
                        Button("全部确认") { Task { await session.confirmSfxTranslations(confirmable) } }
                            .controlSize(.small)
                            .help("这 \(confirmable.count) 个拟声词的译文都没问题：一次全部标为已确认（可 ⌘Z 撤销）；没有译文的不算")
                    }
                }
                .padding(.horizontal, 10).padding(.vertical, 6)
            }
            List(selection: $session.selection) {
                if session.regions.isEmpty {
                    Text(session.document?.detection == nil ? "还没有区域，先运行检测" : "这一话没有区域")
                        .foregroundStyle(.secondary)
                } else if groups.isEmpty, onlyPendingSfx || onlySuggestions {
                    // A filter is on and nothing matches it: say so instead of an empty list.
                    VStack(alignment: .leading, spacing: 6) {
                        Text(onlyPendingSfx ? "没有待确认的拟声词了" : "没有疑似拟声词了").foregroundStyle(.secondary)
                        Button("显示全部区域") {
                            onlyPendingSfx = false
                            onlySuggestions = false
                        }
                        .controlSize(.small)
                    }
                }
                ForEach(groups, id: \.slice) { group in
                    Section("第 \(group.slice + 1) 张 · \(group.regions.count)") {
                        ForEach(group.regions) { region in
                            RegionRow(region: region, number: numbers[region.id] ?? 0).tag(region.id)
                                .contextMenu {
                                    if pendingIds.contains(region.id), region.translation != nil {
                                        Button("确认拟声词译文") { Task { await session.confirmSfxTranslations([region.id]) } }
                                    }
                                    Button("还原框内背景（保留去字）") { Task { await session.restoreAroundText([region.id]) } }
                                        .disabled(!session.hasClean || session.isDetecting)
                                    Button("整个框还原为原图（再用智能去字）") { Task { await session.restoreBox(region.id) } }
                                        .disabled(!session.hasClean || session.isDetecting)
                                    CleanMethodMenu(session: session, region: region)
                                }
                        }
                    }
                }
            }
            .listStyle(.sidebar)
        }
        .onChange(of: session.sfxSuggestions.isEmpty) { _, empty in if empty { onlySuggestions = false } }
        // All confirmed: back to the whole list (the filter would leave it empty).
        .onChange(of: session.pendingSfx.isEmpty) { _, empty in if empty { onlyPendingSfx = false } }
        .onAppear { if session.pendingSfx.isEmpty { onlyPendingSfx = false } }
    }

    private var pendingIds: Set<String> { Set(session.pendingSfx.map(\.id)) }

    /// Pending SFX that have a translation to accept as it is.
    private var confirmable: [String] { session.pendingSfx.filter { $0.translation != nil }.map(\.id) }

    /// "Suspected SFX" filter and the bulk accept button.
    private var suggestionBar: some View {
        VStack(alignment: .leading, spacing: 6) {
            Toggle(isOn: $onlySuggestions) {
                Label("只看疑似拟声词 \(session.sfxSuggestions.count)", systemImage: "waveform.badge.exclamationmark")
            }
            .toggleStyle(.switch)
            .controlSize(.small)
            .help("只列出识别结果像拟声词的区域，逐个确认")
            Button("全部改为拟声词") {
                Task { await session.acceptSfx(session.sfxSuggestions.map(\.id)) }
            }
            .controlSize(.small)
            .help("把列表中所有疑似拟声词一次标为拟声词（可 ⌘Z 撤销）；不是的先点开选「不是拟声词」")
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RegionKind.sfx.color.opacity(0.1))
    }

    private struct Group {
        let slice: Int
        let regions: [ReviewRegion]
    }

    private var groups: [Group] {
        guard let layout else { return [] }
        let starts = layout.slices.map(\.offsetY)
        var buckets: [Int: [ReviewRegion]] = [:]
        let pending = Set(session.pendingSfx.map(\.id))
        for region in session.regions
        where (!onlySuggestions || (region.sfxHint && region.kind != .sfx)) && (!onlyPendingSfx || pending.contains(region.id)) {
            let y = Int(region.outerBox.y0)
            let slice = (starts.lastIndex { $0 <= y }) ?? 0
            buckets[slice, default: []].append(region)
        }
        return buckets.keys.sorted().map { Group(slice: $0, regions: buckets[$0] ?? []) }
    }
}

private struct RegionRow: View {
    let region: ReviewRegion
    let number: Int

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: region.kind.symbol)
                .foregroundStyle(region.kind.color)
                .frame(width: 18)
                .help("类型：\(region.kind.title)")
            Text("#\(number)").monospacedDigit()
            if let shown = region.displayText {
                Text(shown.replacingOccurrences(of: "\n", with: " "))
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .help((region.sourceText ?? region.sfxReading ?? "") + "\n→ " + shown)
            } else if let text = region.sourceText, region.kind != .sfx {
                Text(text.replacingOccurrences(of: "\n", with: " "))
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .help(text)
            } else {
                Text(region.kind.title).foregroundStyle(.secondary)
            }
            Spacer()
            if region.sfxGuessed, region.translation != nil {
                Image(systemName: "questionmark.circle.fill")
                    .foregroundStyle(.orange)
                    .help("拟声词为推测，请对照画面确认")
            } else if region.sfxHint, region.kind != .sfx {
                Image(systemName: "waveform.badge.exclamationmark")
                    .foregroundStyle(RegionKind.sfx.color)
                    .help("疑似拟声词，待确认")
            }
            if region.cleanMethod == "glow" {
                Image(systemName: "sparkles")
                    .foregroundStyle(.pink)
                    .help("这个框按颜色去发光字")
            }
            if region.cleanMethod == "nano_banana" {
                Image(systemName: "wand.and.stars")
                    .foregroundStyle(.purple)
                    .help("这个框用 Nano Banana 去字")
            }
            if region.origin == .manual {
                Text("手动").font(.caption).foregroundStyle(.secondary)
                    .help("这个区域是手动画的")
            } else if let score = region.score, score < 0.4 {
                // Only flag the doubtful ones; high scores are noise in a reading-order list.
                Text(score, format: .percent.precision(.fractionLength(0)))
                    .font(.caption)
                    .monospacedDigit()
                    .foregroundStyle(.orange)
                    .help("置信度较低，可能是误检")
            }
        }
        .accessibilityElement(children: .combine)
    }
}

/// Which erase model a region uses: the usual one (every region by default, SFX included), or Nano
/// Banana for lettering it smears. Before the first 去字 the choice is only remembered.
struct CleanMethodMenu: View {
    let session: ReviewSession
    let region: ReviewRegion

    var body: some View {
        Divider()
        let cleaned = session.hasClean
        if region.cleanMethod == "glow" {
            if cleaned {
                Button("重新按颜色去发光字", systemImage: "sparkles") {
                    Task { await session.cleanRegions([region.id], method: "glow") }
                }
                .disabled(session.isDetecting)
            }
            Button(cleaned ? "改回默认去字" : "去字时改回默认方式", systemImage: "arrow.uturn.backward") {
                Task { await session.cleanRegions([region.id], method: "auto") }
            }
            .disabled(session.isDetecting)
        } else         if region.cleanMethod == "nano_banana" {
            if cleaned {
                Button("重新用 Nano Banana 去字", systemImage: "wand.and.stars") {
                    Task { await session.cleanRegions([region.id], method: "nano_banana") }
                }
                .disabled(session.isDetecting)
            }
            Button(cleaned ? "改回默认去字" : "去字时改回默认方式", systemImage: "arrow.uturn.backward") {
                Task { await session.cleanRegions([region.id], method: "auto") }
            }
            .disabled(session.isDetecting)
        } else {
            if cleaned {
                Button("用默认方式重新去字（这个框）", systemImage: "eraser") {
                    Task { await session.cleanRegions([region.id], method: "auto") }
                }
                .disabled(session.isDetecting)
                .help("从原图重新去掉这个框里的字（自动选择填色 / LaMa / 生成式重画），比智能去字更适合压在复杂画面上的粗笔画拟声词")
            }
            Button(cleaned ? "按颜色去发光字（这个框）" : "去字时按颜色去发光字（这个框）", systemImage: "sparkles") {
                Task { await session.cleanRegions([region.id], method: "glow") }
            }
            .disabled(session.isDetecting)
            .help("彩色带光晕的拟声词（粉色、紫色等发光字）：按字的颜色找出笔画和光晕，只补这些地方，头发、轮廓线等画面保留")
            Button(cleaned ? "用 Nano Banana 去字（这个框）" : "去字时用 Nano Banana（这个框）", systemImage: "wand.and.stars") {
                Task { await session.cleanRegions([region.id], method: "nano_banana") }
            }
            .disabled(session.isDetecting)
            .help("默认所有框（包括拟声词）都用原来的方式去字；只有这样设定过的框改用 Nano Banana")
        }
    }
}
