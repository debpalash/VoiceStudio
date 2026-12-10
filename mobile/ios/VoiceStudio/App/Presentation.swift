import SwiftUI

/// Sheets and full-screen covers that carry the presenter's `AppModel` and theme.
///
/// On iPhone and iPad a presented view inherits the presenter's environment, but the
/// iPhone app running on an Apple silicon Mac did not: the first-run consent sheet,
/// which reads `@Environment(AppModel.self)`, trapped on every launch. Every
/// presentation in the app goes through these helpers, which read both values at
/// the presenter and inject them into the presented content
/// (`tests/test_ios_presentations.py` rejects a bare `.sheet` or `.fullScreenCover`).
extension View {
    func vsSheet<Presented: View>(isPresented: Binding<Bool>, onDismiss: (() -> Void)? = nil,
                                  @ViewBuilder content: @escaping () -> Presented) -> some View {
        modifier(CarriedFlagPresentation(isPresented: isPresented, onDismiss: onDismiss, fullScreen: false, presented: content))
    }

    func vsSheet<Item: Identifiable, Presented: View>(item: Binding<Item?>, onDismiss: (() -> Void)? = nil,
                                                      @ViewBuilder content: @escaping (Item) -> Presented) -> some View {
        modifier(CarriedItemPresentation(item: item, onDismiss: onDismiss, fullScreen: false, presented: content))
    }

    func vsFullScreenCover<Presented: View>(isPresented: Binding<Bool>, onDismiss: (() -> Void)? = nil,
                                            @ViewBuilder content: @escaping () -> Presented) -> some View {
        modifier(CarriedFlagPresentation(isPresented: isPresented, onDismiss: onDismiss, fullScreen: true, presented: content))
    }

    func vsFullScreenCover<Item: Identifiable, Presented: View>(item: Binding<Item?>, onDismiss: (() -> Void)? = nil,
                                                                @ViewBuilder content: @escaping (Item) -> Presented) -> some View {
        modifier(CarriedItemPresentation(item: item, onDismiss: onDismiss, fullScreen: true, presented: content))
    }
}

private struct CarriedFlagPresentation<Presented: View>: ViewModifier {
    @Environment(AppModel.self) private var model
    @Environment(\.vsTheme) private var theme
    let isPresented: Binding<Bool>
    let onDismiss: (() -> Void)?
    let fullScreen: Bool
    let presented: () -> Presented

    @ViewBuilder func body(content: Content) -> some View {
        if fullScreen {
            content.fullScreenCover(isPresented: isPresented, onDismiss: onDismiss) { carried }
        } else {
            content.sheet(isPresented: isPresented, onDismiss: onDismiss) { carried }
        }
    }

    private var carried: some View { presented().environment(model).environment(\.vsTheme, theme) }
}

private struct CarriedItemPresentation<Item: Identifiable, Presented: View>: ViewModifier {
    @Environment(AppModel.self) private var model
    @Environment(\.vsTheme) private var theme
    let item: Binding<Item?>
    let onDismiss: (() -> Void)?
    let fullScreen: Bool
    let presented: (Item) -> Presented

    @ViewBuilder func body(content: Content) -> some View {
        if fullScreen {
            content.fullScreenCover(item: item, onDismiss: onDismiss) { carried($0) }
        } else {
            content.sheet(item: item, onDismiss: onDismiss) { carried($0) }
        }
    }

    private func carried(_ value: Item) -> some View {
        presented(value).environment(model).environment(\.vsTheme, theme)
    }
}
