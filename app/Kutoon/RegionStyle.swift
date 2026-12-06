import EngineKit
import SwiftUI

extension RegionKind {
    var title: String {
        switch self {
        case .bubble: "气泡"
        case .text: "文字"
        case .sfx: "拟声词"
        }
    }

    var symbol: String {
        switch self {
        case .bubble: "bubble.left"
        case .text: "text.alignleft"
        case .sfx: "waveform"
        }
    }

    var color: Color {
        switch self {
        case .bubble: Color(red: 0.16, green: 0.47, blue: 1.0)
        case .text: Color(red: 0.0, green: 0.72, blue: 0.36)
        case .sfx: Color(red: 0.95, green: 0.35, blue: 0.1)
        }
    }

    /// Keyboard shortcut digit used by the editor (1, 2, 3).
    var digit: Character {
        switch self {
        case .bubble: "1"
        case .text: "2"
        case .sfx: "3"
        }
    }
}

/// What a drag on empty canvas does.
enum EditorTool: String, CaseIterable, Identifiable {
    case select
    case drawBubble
    case drawText
    case drawSFX
    case brush

    var id: String { rawValue }

    var kind: RegionKind? {
        switch self {
        case .select: nil
        case .drawBubble: .bubble
        case .drawText: .text
        case .drawSFX: .sfx
        case .brush: nil
        }
    }

    /// Single-key shortcut, as in drawing apps.
    var key: Character {
        switch self {
        case .select: "v"
        case .drawBubble: "b"
        case .drawText: "t"
        case .drawSFX: "s"
        case .brush: "e"
        }
    }

    /// Tooltip shown on the toolbar toggle.
    var help: String {
        switch self {
        case .select: "选择（V）：点选区域，拖动或用方向键移动（Shift 加速），拖四角调整大小，右键改类型或删除"
        case .drawBubble: "画气泡（B）：在图上拖出一个框，补上漏检的对白气泡"
        case .drawText: "画文字（T）：拖出一个框，补上漏检的旁白或气泡外文字"
        case .drawSFX: "画拟声词（S）：拖出一个框，标记漏检的拟声词"
        case .brush: "修补画笔（E）：去字后，在没擦干净或擦坏的地方涂抹——「修补」用 LaMa 重画，「还原」放回原图；[ ] 调笔刷大小"
        }
    }

    var title: String {
        switch self {
        case .select: "选择"
        case .drawBubble: "画气泡"
        case .drawText: "画文字"
        case .drawSFX: "画拟声词"
        case .brush: "修补"
        }
    }

    var symbol: String {
        switch self {
        case .select: "cursorarrow"
        case .drawBubble: "bubble.left.and.text.bubble.right"
        case .drawText: "character.textbox"
        case .drawSFX: "waveform.badge.plus"
        case .brush: "paintbrush.pointed"
        }
    }
}
