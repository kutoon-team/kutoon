import EngineKit
import SwiftUI

struct ContentView: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        // The status bar takes its own row: as a bottom safe-area inset it covered the last rows of
        // the split view's sidebar list (the sidebar ignores the inset).
        VStack(spacing: 0) {
            Group {
                if let session = app.session {
                    ReviewView(session: session)
                } else {
                    welcome
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            EngineStatusBar()
        }
        .sheet(isPresented: Binding(get: { app.showLibrary }, set: { app.showLibrary = $0 })) {
            if let library = app.library { LibraryView(library: library) }
        }
        .task(id: app.engine.client == nil) {
            // Development aid: COMIC_OPEN_CHAPTER=/abs/path opens that chapter once the engine is ready.
            guard app.session == nil, app.engine.client != nil,
                  let path = ProcessInfo.processInfo.environment["COMIC_OPEN_CHAPTER"]
            else { return }
            await app.open(path: path)
        }
    }

    private var welcome: some View {
        ContentUnavailableView {
            Label("打开一话", systemImage: "books.vertical")
        } description: {
            Text("选择存放这一话切片图片的文件夹，检测后逐个审查气泡和文字区域")
        } actions: {
            Button("选择文件夹…") { app.chooseChapter() }
                .buttonStyle(.borderedProminent)
                .disabled(app.engine.client == nil)
            Button("打开作品（多话批量）…") { app.chooseLibrary() }
                .disabled(app.engine.client == nil)
            if let last = app.lastChapterPath, FileManager.default.fileExists(atPath: last) {
                Button("继续上次：\(URL(filePath: last).lastPathComponent)") {
                    Task { await app.open(path: last) }
                }
                .disabled(app.engine.client == nil)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
