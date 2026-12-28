import SwiftUI

/// A game's settings, in place of the shelf. A change is saved at once and used the next time the game starts.
struct SettingsPanel: View {
  let game: GameEntry
  @ObservedObject var model: AppModel
  let wide: Bool

  private var half: Int { wide ? (game.options.count + 1) / 2 : game.options.count }
  private var isRecommended: Bool { game.recommended.allSatisfy { model.current(game)[$0.key] == $0.value } }

  var body: some View {
    ScrollViewReader { scroller in
      ScrollView {
        VStack(alignment: .leading, spacing: 16) {
          HStack(alignment: .top, spacing: 16) {
            card(0..<half)
            if half < game.options.count { card(half..<game.options.count) }
          }
          HStack {
            Text(game.isRunning ? "Changes apply the next time you start the game." : game.saveNote)
              .font(.callout).foregroundStyle(.secondary)
            Spacer()
            if let base = model.customBase(game) {
              Button("Back to \(base.label)") { model.set(base.values, for: game) }
            } else if game.modeOption == nil {
              Button("Use Recommended") { model.set(game.recommended, for: game) }.disabled(isRecommended)
            }
          }
        }
        .padding(.horizontal, HomeView.margin)
        .padding(.vertical, 20)
      }
      .onChange(of: model.focusedRow) { _, i in withAnimation { scroller.scrollTo(i, anchor: .center) } }
    }
  }

  private func card(_ range: Range<Int>) -> some View {
    VStack(spacing: 0) {
      ForEach(range, id: \.self) { i in
        if i > range.lowerBound { Divider().padding(.leading, 16) }
        row(game.options[i]).background(i == model.focusedRow ? Color.white.opacity(0.1) : .clear).id(i)
      }
    }
    .background(Color.white.opacity(0.06))
    .clipShape(RoundedRectangle(cornerRadius: 12))
    .frame(maxWidth: .infinity)
  }

  private func row(_ option: GameOption) -> some View {
    HStack(spacing: 16) {
      VStack(alignment: .leading, spacing: 2) {
        Text(option.label)
        if !option.note.isEmpty { Text(option.note).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
      }
      Spacer(minLength: 0)
      control(option)
    }
    .padding(.horizontal, 16)
    .padding(.vertical, 8)
    .frame(minHeight: 52)
  }

  @ViewBuilder private func control(_ option: GameOption) -> some View {
    if let on = option.onChoice, let off = option.choices.first(where: { $0.id != on })?.id {
      Toggle(option.label, isOn: Binding(get: { model.value(option, of: game) == on }, set: { model.set(option, to: $0 ? on : off, for: game) }))
        .toggleStyle(.switch).labelsHidden()
    } else {
      Picker(option.label, selection: Binding(get: { model.value(option, of: game) }, set: { model.set(option, to: $0, for: game) })) {
        ForEach(option.choices) { Text($0.label).tag($0.id) }
      }
      .pickerStyle(.menu).labelsHidden().fixedSize()
    }
  }
}
