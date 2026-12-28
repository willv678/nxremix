import AppKit
import SwiftUI

/// A game's settings. A change is saved at once and used the next time the game starts.
struct SettingsPanel: View {
  let game: GameEntry
  @ObservedObject var model: AppModel
  @State private var showAdvanced = false

  private var main: [GameOption] { game.mainOptions }
  private var advanced: [GameOption] { game.options.filter(\.advanced) }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      HStack {
        Text(game.displayTitle).font(.title3.weight(.semibold)).lineLimit(2)
        Spacer()
        Button { model.showSettings = false } label: { Image(systemName: "xmark").font(.body.weight(.semibold)).frame(width: 28, height: 28) }
          .buttonStyle(.plain)
          .background(.quaternary, in: Circle())
          .accessibilityLabel("Close settings")
      }
      .padding([.horizontal, .top], 20)
      .padding(.bottom, 12)

      ScrollViewReader { scroller in
        ScrollView {
          VStack(alignment: .leading, spacing: 6) {
            if game.modeOption == nil {
              HStack(spacing: 8) {
                preset("Recommended", game.recommended)
                preset("Original", game.original)
              }
              .padding(.horizontal, 10)
              .padding(.bottom, 8)
            }
            if game.isRunning {
              Label("Changes apply the next time you start the game.", systemImage: "info.circle")
                .font(.callout).foregroundStyle(.secondary).padding(.horizontal, 10)
            }
            ForEach(Array(main.enumerated()), id: \.element.id) { i, option in
              row(option)
                .background(i == model.focusedRow ? AnyShapeStyle(.quaternary.opacity(0.6)) : AnyShapeStyle(.clear), in: RoundedRectangle(cornerRadius: 10))
                .id(i)
            }
            if !advanced.isEmpty {
              DisclosureGroup("Advanced", isExpanded: $showAdvanced) {
                ForEach(advanced) { row($0).padding(.horizontal, -10) }
              }
              .padding(10)
            }
            Text(game.saveNote).font(.callout).foregroundStyle(.secondary).padding(10)
          }
          .padding(.horizontal, 10)
          .padding(.bottom, 14)
        }
        .onChange(of: model.focusedRow) { _, i in withAnimation { scroller.scrollTo(i, anchor: .center) } }
      }
    }
    .background(.thickMaterial, in: RoundedRectangle(cornerRadius: 18))
    .overlay(RoundedRectangle(cornerRadius: 18).strokeBorder(.separator.opacity(0.5)))
    .shadow(color: .black.opacity(0.3), radius: 24, y: 8)
  }

  private func preset(_ name: String, _ choices: [String: String]) -> some View {
    let on = choices.allSatisfy { model.current(game)[$0.key] == $0.value }
    return Button { model.set(choices, for: game) } label: {
      Label(name, systemImage: on ? "checkmark.circle.fill" : "circle").frame(maxWidth: .infinity)
    }
    .controlSize(.large)
    .buttonStyle(.bordered)
    .tint(on ? .accentColor : nil)
  }

  private func row(_ option: GameOption) -> some View {
    let selection = Binding(get: { model.value(option, of: game) }, set: { model.set(option, to: $0, for: game) })
    let picker = Picker(option.label, selection: selection) {
      ForEach(option.choices) { Text(label(option, $0)).tag($0.id) }
    }
    .labelsHidden()
    // Short lists are buttons side by side; long ones, or long words, are a menu
    let wide = option.choices.count > 3 || option.choices.map(\.label.count).reduce(0, +) > 34
    return VStack(alignment: .leading, spacing: 6) {
      HStack {
        Text(option.label).font(.body.weight(.medium))
        Spacer()
        if wide { picker.pickerStyle(.menu).fixedSize() }
      }
      if !wide { picker.pickerStyle(.segmented).controlSize(.large) }
      if !option.note.isEmpty {
        Text(option.note).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
      }
    }
    .padding(10)
  }

  /// Marks the resolution that fits this screen.
  private func label(_ option: GameOption, _ choice: GameOption.Choice) -> String {
    guard let screen = NSScreen.main, option.label == "Resolution" else { return choice.label }
    let lines = choice.label == "4K" ? 2160 : Int(choice.label.replacingOccurrences(of: "p", with: "")) ?? 0
    return lines == Int(screen.frame.height * screen.backingScaleFactor) ? "\(choice.label) · your screen" : choice.label
  }
}
