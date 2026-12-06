import AppKit
import EngineKit
import SwiftUI

@main
struct KutoonApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

    init() {
        LegacyMigration.run()  // before anything reads settings, fonts or the engine's folders
        TypesetFonts.registerUserFonts()
    }

    var body: some Scene {
        WindowGroup("咕咚汉化") {
            ContentView()
                .environment(appDelegate.model)
                .environment(appDelegate.model.engine)
                .frame(minWidth: 960, minHeight: 600)
                .task { await appDelegate.model.engine.start() }
        }
        .commands { EditCommands(model: appDelegate.model) }

        Settings {
            SettingsView()
                .environment(appDelegate.model)
        }
    }
}

/// Undo/redo go through the review session's own stack (each step is an engine round trip).
private struct EditCommands: Commands {
    let model: AppModel

    var body: some Commands {
        CommandGroup(replacing: .undoRedo) {
            Button(model.session?.undoName.map { "撤销\($0)" } ?? "撤销") {
                Task { await model.session?.undo() }
            }
            .keyboardShortcut("z")
            .disabled(model.session?.canUndo != true)

            Button(model.session?.redoName.map { "重做\($0)" } ?? "重做") {
                Task { await model.session?.redo() }
            }
            .keyboardShortcut("z", modifiers: [.command, .shift])
            .disabled(model.session?.canRedo != true)
        }
        CommandGroup(after: .newItem) {
            Button("打开一话…") { model.chooseChapter() }
                .keyboardShortcut("o")
        }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let model = AppModel()

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }

    func applicationWillTerminate(_ notification: Notification) {
        // Async work does not run during termination; block briefly so the engine
        // releases its model memory. If we crash instead, the engine's parent
        // watchdog shuts it down on its own.
        model.engine.stopAndWait()
    }
}
