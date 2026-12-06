import CoreText
import Foundation

/// A lettering look for one SFX: a face plus how hand-drawn it looks. Gemini suggests one per SFX
/// from the original lettering (`ReviewRegion.sfxStyle`); a person can pick another in 排字.
/// The ids are shared with the engine's prompt (`kutoon_engine.llm.gemini.ART_STYLES`).
public struct ArtStyle: Identifiable, Sendable, Equatable {
    public let id: String
    public let title: String
    public let detail: String
    public let font: String
    public let jitter: Double

    public static let catalog: [ArtStyle] = [
        ArtStyle(id: "sign-pen", title: "签字笔手写", detail: "悠哉字体 + 手绘感：喘息、低语、半透明大字（最接近参考汉化）",
                 font: "Yozai-Medium", jitter: 0.5),
        ArtStyle(id: "marker", title: "马克笔手写", detail: "翩翩体 + 手绘感：轻快的手写拟声词", font: "HanziPenSC-W5", jitter: 0.6),
        ArtStyle(id: "marker-thin", title: "细马克笔", detail: "翩翩体 细 + 手绘感：轻声、细碎的声音", font: "HanziPenSC-W3", jitter: 0.5),
        ArtStyle(id: "soft-hand", title: "圆润小赖", detail: "小赖字体：柔和、可爱", font: "Xiaolai", jitter: 0.4),
        ArtStyle(id: "round", title: "圆润手写", detail: "手札体：可爱、轻快", font: "HannotateSC-W7", jitter: 0.4),
        ArtStyle(id: "clumsy", title: "稚拙手写", detail: "寒蝉手拙体：笨拙、颤抖、孩子气", font: "ChillZhuo", jitter: 0.4),
        ArtStyle(id: "pen", title: "钢笔潦草", detail: "龙藏体 + 手绘感：慌乱、颤抖", font: "LongCang-Regular", jitter: 0.5),
        ArtStyle(id: "brush", title: "毛笔重击", detail: "楷体 特粗：撞击、打斗", font: "STKaitiSC-Black", jitter: 0.3),
        ArtStyle(id: "brush-run", title: "毛笔行书", detail: "志莽行书 + 手绘感：挥动、疾风", font: "ZhiMangXing-Regular", jitter: 0.4),
        ArtStyle(id: "brush-kai", title: "毛笔楷书", detail: "马善政楷书：沉重、古风", font: "MaShanZheng-Regular", jitter: 0.3),
        ArtStyle(id: "weibei", title: "魏碑", detail: "魏碑 粗：爆炸、巨响", font: "WeibeiSC-Bold", jitter: 0.2),
        ArtStyle(id: "xingkai", title: "行楷", detail: "行楷 粗：流动、飘动", font: "STXingkaiSC-Bold", jitter: 0.3),
        ArtStyle(id: "cursive", title: "草书飘逸", detail: "流江毛草：风声、气息", font: "LiuJianMaoCao-Regular", jitter: 0.2),
        ArtStyle(id: "print", title: "印刷体", detail: "苹方 中粗，不加手绘感", font: "PingFangSC-Semibold", jitter: 0),
    ]

    /// The style with this id whose font is available here.
    public static func named(_ id: String?) -> ArtStyle? {
        guard let id, let style = catalog.first(where: { $0.id == id }), style.isAvailable else { return nil }
        return style
    }

    public var isAvailable: Bool {
        CTFontCopyPostScriptName(CTFontCreateWithName(font as CFString, 12, nil)) as String == font
    }
}
