import AppKit
import EngineKit
import SwiftUI

/// Bottom bar showing engine state, memory use and recovery actions.
struct EngineStatusBar: View {
    @Environment(EngineManager.self) private var engine

    var body: some View {
        HStack(spacing: 8) {
            indicator
                .help("本地引擎状态：绿色 = 就绪，红色 = 出错，转圈 = 启动中")
            Text(title)
                .lineLimit(1)
                .truncationMode(.tail)
                .help(title)
            Spacer(minLength: 8)
            if let detail {
                Text(detail).foregroundStyle(.secondary).monospacedDigit()
            }
            Button("日志", systemImage: "doc.text.magnifyingglass") {
                NSWorkspace.shared.activateFileViewerSelecting([engine.log.url])
            }
            .labelStyle(.iconOnly)
            .help("在访达中显示引擎日志")
            if canRestart {
                Button("重启引擎") { Task { await engine.restart() } }
                    .help("重新启动本地引擎进程")
            }
        }
        .font(.callout)
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .background(.bar)
        .overlay(alignment: .top) { Divider() }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("引擎状态：\(title)")
    }

    @ViewBuilder
    private var indicator: some View {
        switch engine.state {
        case .starting:
            ProgressView().controlSize(.small)
        default:
            Circle()
                .fill(indicatorColor)
                .frame(width: 8, height: 8)
                .accessibilityHidden(true)
        }
    }

    private var indicatorColor: Color {
        switch engine.state {
        case .ready: .green
        case .failed: .red
        case .idle, .starting, .stopped: .secondary
        }
    }

    private var title: String {
        switch engine.state {
        case .idle: "引擎未启动"
        case .starting: "引擎启动中…"
        case .ready(let health): "引擎就绪 · v\(health.version)"
        case .failed(let error): error.localizedDescription
        case .stopped: "引擎已停止"
        }
    }

    private var detail: String? {
        guard case .ready(let health) = engine.state else { return nil }
        let rss = ByteCountFormatter.string(fromByteCount: health.memory.rssBytes, countStyle: .memory)
        let loaded = health.models.filter { $0.state == .ready }.count
        return "内存 \(rss) · 模型 \(loaded)/\(health.models.count)"
    }

    private var canRestart: Bool {
        switch engine.state {
        case .failed, .stopped, .idle: true
        case .starting, .ready: false
        }
    }
}
