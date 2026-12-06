import AppKit
import EngineKit
import SwiftUI

/// 「作品」: every chapter of the work with its progress, and the two batch phases.
struct LibraryView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @Bindable var library: SeriesLibrary
    @AppStorage("batchExport") private var exportAfter = true

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            table
            Divider()
            footer
        }
        .frame(minWidth: 760, minHeight: 520)
        .task { await library.refresh() }
    }

    // MARK: Header

    private var header: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text(library.title).font(.title3.bold())
                Text(library.state?.seriesRoot ?? library.path)
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
            }
            Spacer()
            Button("刷新", systemImage: "arrow.clockwise") { Task { await library.refresh() } }
                .disabled(library.isRunning)
                .help("重新读取章节列表（新放进来的章节文件夹会出现在这里）")
            Button("在访达中显示", systemImage: "folder") {
                NSWorkspace.shared.activateFileViewerSelecting([URL(filePath: library.state?.seriesRoot ?? library.path)])
            }
            Button("完成") { dismiss() }.keyboardShortcut(.cancelAction)
        }
        .labelStyle(.titleAndIcon)
        .padding(12)
    }

    // MARK: Chapters

    @ViewBuilder
    private var table: some View {
        if let error = library.loadError, library.state == nil {
            ContentUnavailableView("无法读取作品", systemImage: "exclamationmark.triangle", description: Text(error))
        } else if library.state == nil {
            ProgressView("正在读取…").frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if library.chapters.isEmpty {
            ContentUnavailableView(
                "没有找到章节", systemImage: "books.vertical",
                description: Text("作品文件夹里每一话放一个子文件夹（如「第01话」），切片图片放在里面或其中的 raw 文件夹")
            )
        } else {
            Table(library.chapters, selection: $library.selection) {
                TableColumn("章节") { chapter in
                    HStack(spacing: 6) {
                        Text(chapter.title)
                        if app.session?.path == chapter.path {
                            Text("编辑中").font(.caption2).foregroundStyle(.secondary)
                        }
                    }
                }
                .width(min: 120, ideal: 160)
                TableColumn("图片") { Text("\($0.images)").monospacedDigit() }.width(44)
                TableColumn("区域") { Text($0.detected ? "\($0.regions)" : "—").monospacedDigit() }.width(44)
                TableColumn("进度") { StageBadge(chapter: $0) }.width(min: 80, ideal: 90)
                TableColumn("拟声词") { chapter in
                    if chapter.pendingSfx > 0 {
                        Text("\(chapter.pendingSfx) 待确认").foregroundStyle(.orange)
                    } else {
                        Text("")
                    }
                }
                .width(min: 70, ideal: 80)
                TableColumn("批量") { chapter in OutcomeLabel(outcome: library.outcomes[chapter.path]) }
                    .width(min: 140, ideal: 220)
            }
            .contextMenu(forSelectionType: String.self) { paths in
                if let path = paths.first, paths.count == 1 {
                    Button("打开这一话") { open(path) }
                }
            } primaryAction: { paths in
                if let path = paths.first { open(path) }
            }
        }
    }

    private func open(_ path: String) {
        dismiss()
        Task { await app.open(path: path) }
    }

    // MARK: Batch

    private var footer: some View {
        let detect = library.plan(.detect, export: false).filter { !$0.1.isEmpty }.count
        let translate = library.plan(.translate, export: exportAfter).filter { !$0.1.isEmpty }.count
        let scope = library.selection.isEmpty ? "全部章节" : "选中的 \(library.selection.count) 话"
        return VStack(alignment: .leading, spacing: 8) {
            if library.isRunning {
                HStack {
                    ProgressView(value: library.fraction)
                    Text("\(Int(library.fraction * 100))%").monospacedDigit().foregroundStyle(.secondary)
                    Button(library.cancelRequested ? "正在停止…" : "停止") { library.cancel() }
                        .disabled(library.cancelRequested)
                        .help("当前步骤做完后停止（引擎里正在跑的一步无法中途打断）")
                }
            }
            HStack(spacing: 10) {
                Text("范围：\(scope)").foregroundStyle(.secondary)
                Spacer()
                Button("① 批量检测（\(detect) 话）", systemImage: "wand.and.stars") {
                    Task { await library.run(.detect, export: false) }
                }
                .disabled(library.isRunning || detect == 0)
                .help("检测还没检测过的章节。检测完逐话打开审查（双击章节），审查完成后再批量翻译")
                Toggle("完成后导出", isOn: $exportAfter)
                    .toggleStyle(.checkbox)
                    .disabled(library.isRunning)
                    .help("去字后把译图导出到「\(ChapterExport.folderName)/<章节>/」")
                Button("② 批量翻译（\(translate) 话）", systemImage: "character.bubble") {
                    Task { await library.run(.translate, export: exportAfter) }
                }
                .buttonStyle(.borderedProminent)
                .disabled(library.isRunning || translate == 0)
                .help("对已审查的章节按顺序：识别 → 术语 → 初译 → 润色 → 去字\(exportAfter ? " → 导出" : "")。已完成的步骤跳过。人物表整部漫画共用，每话提取的人物都并入同一张表")
            }
            Text("双击章节打开审查。批量翻译只处理审查完成的章节；未通过未成年人内容检查的章节不会翻译。")
                .font(.caption).foregroundStyle(.secondary)
        }
        .labelStyle(.titleAndIcon)
        .padding(12)
    }
}

private struct StageBadge: View {
    let chapter: ChapterSummary

    var body: some View {
        let stage = chapter.stage
        Text(chapter.minorHit ? "不翻译" : stage.title)
            .font(.caption)
            .padding(.horizontal, 6)
            .padding(.vertical, 1)
            .background(tint(stage).opacity(0.18), in: Capsule())
            .foregroundStyle(tint(stage))
            .help(chapter.minorHit ? "未通过未成年人内容检查" : help(stage))
    }

    private func tint(_ stage: ChapterSummary.Stage) -> Color {
        if chapter.minorHit { return .red }
        switch stage {
        case .new: return .secondary
        case .detected: return .orange
        case .exported: return .green
        default: return .blue
        }
    }

    private func help(_ stage: ChapterSummary.Stage) -> String {
        switch stage {
        case .new: "还没检测"
        case .detected: "已检测，等你打开审查"
        default: "已完成到：\(stage.title)"
        }
    }
}

private struct OutcomeLabel: View {
    let outcome: SeriesLibrary.Outcome?

    var body: some View {
        switch outcome {
        case nil: Text("")
        case .waiting: Text("排队中").foregroundStyle(.secondary)
        case .running(let step):
            HStack(spacing: 4) {
                ProgressView().controlSize(.mini)
                Text("\(step.title)中…")
            }
        case .done: Label("完成", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
        case .skipped(let reason): Text("跳过：\(reason)").foregroundStyle(.secondary)
        case .failed(let message):
            Label(message, systemImage: "xmark.octagon.fill").foregroundStyle(.red).lineLimit(2).help(message)
        case .cancelled: Text("已停止").foregroundStyle(.secondary)
        }
    }
}
