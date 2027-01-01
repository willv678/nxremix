import SwiftUI

/// A game's settings, in place of the shelf. A change is saved at once and used the next time the game starts.
struct SettingsPanel: View {
  let game: GameEntry
  @ObservedObject var model: AppModel
  let wide: Bool

  /// The rows under each heading, by their place in the list keys move through.
  private var groups: [(title: String, rows: Range<Int>)] {
    var out: [(title: String, rows: Range<Int>)] = []
    for (i, option) in game.options.enumerated() {
      if let last = out.last, last.title == option.group ?? "" { out[out.count - 1].rows = last.rows.lowerBound..<i + 1 } else { out.append((option.group ?? "", i..<i + 1)) }
    }
    return out
  }
  private var defaults: [String: String] { model.defaults(game) }
  /// Nothing to reset: every setting is the default, and no mix of the player's own is kept beside the modes.
  private var isDefault: Bool { !model.hasCustom(game) && defaults.allSatisfy { model.current(game)[$0.key] == $0.value } }

  var body: some View {
    ScrollViewReader { scroller in
      ScrollView {
        VStack(alignment: .leading, spacing: 16) {
          (wide ? AnyLayout(HStackLayout(alignment: .top, spacing: 16)) : AnyLayout(VStackLayout(alignment: .leading, spacing: 16))) {
            ForEach(groups, id: \.title) { group in
              VStack(alignment: .leading, spacing: 8) {
                Text(group.title).font(.headline).padding(.leading, 4).accessibilityAddTraits(.isHeader)
                card(group.rows)
              }
            }
          }
          HStack {
            if game.isRunning { Text("Changes apply next time you play.").font(.callout).foregroundStyle(.secondary) }
            Spacer()
            Button("Reset to Default") { model.reset(game) }.controlSize(.large).disabled(isDefault)
          }
        }
        .frame(maxWidth: 1200)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, HomeView.margin)
        .padding(.vertical, 20)
      }
      .scrollBounceBehavior(.basedOnSize)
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
        if let note = option.choices.first(where: { $0.id == model.value(option, of: game) })?.note, !note.isEmpty {
          Text(note).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        if let usual = defaults[option.id], usual != model.value(option, of: game), let choice = option.choices.first(where: { $0.id == usual }) {
          Text("Default: \(choice.label)").font(.caption).foregroundStyle(.secondary)
        }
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
