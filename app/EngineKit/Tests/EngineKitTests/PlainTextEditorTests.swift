import AppKit
import SwiftUI
import Testing
@testable import EngineKit

/// The translation box: what is typed reaches the model, and what the model gets from elsewhere
/// (a picked SFX rendering) is shown, also while the box has keyboard focus.
@MainActor
@Suite("Plain text editor")
struct PlainTextEditorTests {
    @Observable
    final class Model { var text = "哈啊……" }

    /// Like the inspector: the editor is bound to an observable model through @Bindable.
    struct Parent: View {
        @Bindable var model: Model
        var body: some View { PlainTextEditor(text: $model.text) }
    }

    private func host(_ model: Model) throws -> (NSWindow, NSTextView) {
        let view = NSHostingView(rootView: Parent(model: model).frame(width: 300, height: 120))
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 300, height: 120), styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = view
        view.layoutSubtreeIfNeeded()
        let textView = try #require(find(NSTextView.self, in: view))
        return (window, textView)
    }

    private func find<T: NSView>(_ type: T.Type, in view: NSView) -> T? {
        if let hit = view as? T { return hit }
        for sub in view.subviews { if let hit = find(type, in: sub) { return hit } }
        return nil
    }

    @Test func typingReachesTheModel() throws {
        let model = Model()
        let (window, textView) = try host(model)
        defer { window.close() }
        #expect(textView.string == "哈啊……")
        window.makeFirstResponder(textView)
        textView.setSelectedRange(NSRange(location: (textView.string as NSString).length, length: 0))
        textView.insertText("!!", replacementRange: NSRange(location: NSNotFound, length: 0))
        #expect(model.text == "哈啊……!!")
    }

    @Test func outsideChangesShowEvenWhileFocused() throws {
        let model = Model()
        let (window, textView) = try host(model)
        defer { window.close() }
        window.makeFirstResponder(textView)
        model.text = "呻吟……"  // e.g. an SFX rendering picked above
        window.contentView?.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        #expect(textView.string == "呻吟……")
        textView.insertText("啊", replacementRange: NSRange(location: NSNotFound, length: 0))
        #expect(model.text == "呻吟……啊", "and typing continues from there")
    }
}
