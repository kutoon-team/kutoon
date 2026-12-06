import Foundation

public enum EngineError: Error, Equatable, Sendable {
    /// No usable Python environment was found for the engine.
    case notInstalled(String)
    case launchFailed(String)
    case handshakeTimeout
    case notReadyInTime
    case incompatibleAPI(engine: Int, app: Int)
    case exited(status: Int32)
    case unauthorized
    case http(status: Int, code: String?, message: String?)
    case transport(String)
    case decoding(String)
}

extension EngineError {
    /// The edit was based on an outdated revision: reload and retry.
    public var isConflict: Bool {
        if case .http(409, "conflict", _) = self { return true }
        return false
    }
}

extension EngineError: LocalizedError {
    public var errorDescription: String? {
        switch self {
        case .notInstalled(let detail):
            "找不到引擎环境：\(detail)"
        case .launchFailed(let detail):
            "引擎启动失败：\(detail)"
        case .handshakeTimeout:
            "引擎没有在规定时间内完成启动握手"
        case .notReadyInTime:
            "引擎模型预热超时"
        case .incompatibleAPI(let engine, let app):
            "引擎接口版本不匹配（引擎 v\(engine)，App 需要 v\(app)）"
        case .exited(let status):
            "引擎进程意外退出（退出码 \(status)）"
        case .unauthorized:
            "引擎拒绝了请求（令牌无效）"
        case .http(let status, let code, let message):
            "引擎返回错误 \(status)\(code.map { " [\($0)]" } ?? "")：\(message ?? "未知错误")"
        case .transport(let detail):
            "无法连接引擎：\(detail)"
        case .decoding(let detail):
            "无法解析引擎响应：\(detail)"
        }
    }
}
