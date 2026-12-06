import AppKit
import SwiftUI

/// A multi-line text field that always shows its binding's current value, even while it has
/// keyboard focus. SwiftUI's TextEditor keeps its own copy while focused and writes it back when
/// rebuilt, so text put into it from elsewhere (an SFX rendering picked above) was lost.
/// Input-method composition (Chinese, Korean) is never interrupted.
public struct PlainTextEditor: NSViewRepresentable {
    @Binding var text: String
    var font: NSFont
    /// The value when the parent built this view. Reading it here makes the parent depend on the
    /// value (SwiftUI observation tracks reads): when the model changes, the parent re-renders and
    /// `updateNSView` pushes the new text in. A binding alone is not a read, so nothing updated.
    private let current: String

    public init(text: Binding<String>, font: NSFont = .systemFont(ofSize: 16, weight: .medium)) {
        _text = text
        self.font = font
        current = text.wrappedValue
    }

    public func makeCoordinator() -> Coordinator { Coordinator(text: $text) }

    public func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSTextView.scrollableTextView()
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        guard let view = scroll.documentView as? NSTextView else { return scroll }
        view.delegate = context.coordinator
        view.font = font
        view.isRichText = false
        view.allowsUndo = true
        view.drawsBackground = false
        view.textContainerInset = NSSize(width: 2, height: 4)
        view.isAutomaticQuoteSubstitutionEnabled = false
        view.isAutomaticDashSubstitutionEnabled = false
        view.isAutomaticTextReplacementEnabled = false
        view.string = text
        return scroll
    }

    public func updateNSView(_ scroll: NSScrollView, context: Context) {
        context.coordinator.text = $text
        guard let view = scroll.documentView as? NSTextView else { return }
        if view.font != font { view.font = font }
        // Push outside changes in, unless the user is composing with an input method.
        guard view.string != current, !view.hasMarkedText() else { return }
        let caretAtEnd = view.selectedRange().location >= (view.string as NSString).length
        view.string = current
        if caretAtEnd { view.setSelectedRange(NSRange(location: (current as NSString).length, length: 0)) }
    }

    public final class Coordinator: NSObject, NSTextViewDelegate {
        var text: Binding<String>
        init(text: Binding<String>) { self.text = text }

        public func textDidChange(_ notification: Notification) {
            guard let view = notification.object as? NSTextView else { return }
            if text.wrappedValue != view.string { text.wrappedValue = view.string }
        }
    }
}
