import EngineKit
import SwiftUI

/// Settings → 可选组件: models the core workflow does without, installed on request, with their
/// size and download progress. Each takes effect at once (the engine loads them on first use).
struct ComponentsSection: View {
    @Environment(AppModel.self) private var app
    @State private var components: [ComponentInfo] = []
    @State private var installing: String?
    @State private var progress: Double?
    @State private var message: String?
    @State private var stage: String?

    /// What each optional component is good for, in the user's terms.
    private static let purpose: [String: String] = [
        "ko-hand-ocr-vl": "识别时额外读一遍手绘拟声词的韩文，作为润色的参考。拟声词已由 Gemini 看图翻译时用不到；没有 Gemini Key 时建议安装。",
        "paddleocr-vl-1.6": "识别对白更准（第 1 话 75 句里对 65 句，系统自带 OCR 只对 48 句），每句约 1–2 秒。会一起安装运行它的 llama.cpp（按显卡选 CUDA 或 Vulkan 版）。",
        "flux2-klein-4b-4bit": "去字时重画压在画面上的字（拟声词、旁白、发光字），发丝、纹理更自然。未安装时改用 LaMa。建议 16GB 以上内存。",
    ]

    var body: some View {
        Section {
            let optional = components.filter { $0.optional && $0.supported }
            if optional.isEmpty {
                Text(components.isEmpty ? "正在读取…" : "这台电脑没有可安装的可选组件")
                    .font(.caption).foregroundStyle(.secondary)
            }
            ForEach(optional) { component in
                row(component)
            }
            if let message { Text(message).font(.caption).foregroundStyle(.orange) }
        } header: {
            Text("可选组件")
        } footer: {
            Text("核心功能不需要这些组件；需要时在这里安装，安装后立即生效，也可以随时删除以释放磁盘空间。")
                .font(.caption).foregroundStyle(.secondary)
        }
        .task { await reload() }
    }

    private func row(_ c: ComponentInfo) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(c.title)
                    Text("\(Self.size(c.size)) · \(c.license)").font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if installing == c.id {
                    if let progress {
                        ProgressView(value: progress).frame(width: 120)
                        Text("\(Int(progress * 100))%").font(.caption.monospacedDigit()).frame(width: 36)
                    } else {
                        ProgressView().controlSize(.small)
                    }
                } else if c.installed {
                    Label("已安装", systemImage: "checkmark.circle.fill").foregroundStyle(.green).labelStyle(.titleAndIcon)
                    Button("删除", role: .destructive) { Task { await remove(c) } }
                        .disabled(installing != nil)
                } else {
                    Button("安装") { Task { await install(c) } }
                        .disabled(installing != nil)
                }
            }
            if installing == c.id, let stage {
                Text(stage).font(.caption).foregroundStyle(.secondary)
            }
            if let purpose = Self.purpose[c.id] {
                Text(purpose).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.vertical, 2)
    }

    private static func size(_ bytes: Int) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(bytes), countStyle: .file)
    }

    private func reload() async {
        guard let client = app.engine.client else { return }
        do {
            components = try await client.models().models
            message = nil
        } catch {
            message = error.localizedDescription
        }
    }

    private func install(_ c: ComponentInfo) async {
        guard let client = app.engine.client else { return }
        installing = c.id
        progress = 0
        message = nil
        defer { installing = nil; progress = nil; stage = nil }
        do {
            let job = try await client.installModel(c.id)
            for try await status in client.jobEvents(id: job.id) {
                progress = status.total > 0 ? Double(status.done) / Double(status.total) : nil
                stage = status.stage == "runtime" ? "正在安装 llama.cpp…" : nil
                if status.state == .failed {
                    message = "「\(c.title)」安装失败：\(status.error?.message ?? "未知错误")。可以稍后重试。"
                }
            }
        } catch {
            message = "「\(c.title)」安装失败：\(error.localizedDescription)"
        }
        await reload()
    }

    private func remove(_ c: ComponentInfo) async {
        guard let client = app.engine.client else { return }
        do {
            components = try await client.removeModel(c.id).models
        } catch {
            message = error.localizedDescription
        }
    }
}
