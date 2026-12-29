import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// Adding a game: drop it or choose it, then watch the steps at the bottom of the home screen.
struct AddGameSheet: View {
  @ObservedObject var model: AppModel
  @Environment(\.dismiss) private var dismiss
  @State private var targeted = false

  private var needsSetup: Bool { model.setup?.ready == false }

  var body: some View {
    VStack(alignment: .leading, spacing: 16) {
      Text("Add Game").font(.title2.weight(.bold))
      if needsSetup, let setup = model.setup {
        notice("Your Mac needs these first: \(setup.missing.map(\.name).joined(separator: ", ")).") {
          Button("Set Up…") { model.openSetup() }
          Button("Check Again") { Task { await model.checkSetup() } }
        }
      } else {
        dropArea
        if model.setup?.keys == false {
          notice("Game files are locked. Add prod.keys from your own Switch once to open them.") { Button("Choose prod.keys…", action: chooseKeys) }
        }
        if model.setup?.keys == true { Button("Choose Another prod.keys…", action: chooseKeys).buttonStyle(.link) }   // the one it has may not open a newer game
        Text("Takes 5 to 20 minutes. You can play other games meanwhile. A game without a remaster may still play, looking as it does on the Switch.")
          .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
      }
      HStack {
        Spacer()
        Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction).controlSize(.large)
      }
    }
    .padding(24)
    .frame(width: 460)
    .modifier(ErrorAlert(model: model, active: true))   // the home screen cannot show one while this is open
  }

  private var dropArea: some View {
    VStack(spacing: 10) {
      Image(systemName: "square.and.arrow.down").font(.system(size: 30)).foregroundStyle(.secondary)
      Text("Drop a game here").font(.headline)
      Button("Choose File…", action: choose).keyboardShortcut(.defaultAction).controlSize(.large).disabled(model.adding != nil)
      Text("NSP, XCI or NUP, or a folder with the game, its update and DLC").font(.caption).foregroundStyle(.secondary)
    }
    .frame(maxWidth: .infinity)
    .padding(.vertical, 24)
    .background(targeted ? Color.accentColor.opacity(0.15) : .white.opacity(0.04), in: RoundedRectangle(cornerRadius: 12))
    .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(targeted ? Color.accentColor : .white.opacity(0.2), style: StrokeStyle(lineWidth: 1.5, dash: [6, 5])) }
    .dropDestination(for: URL.self) { urls, _ in
      guard !urls.isEmpty else { return false }
      add(urls)
      return true
    } isTargeted: { targeted = $0 }
  }

  private func notice(_ text: String, @ViewBuilder buttons: () -> some View) -> some View {
    VStack(alignment: .leading, spacing: 10) {
      Label(text, systemImage: "exclamationmark.triangle.fill").symbolRenderingMode(.multicolor).fixedSize(horizontal: false, vertical: true)
      HStack { buttons() }
    }
    .padding(14)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
  }

  private func add(_ urls: [URL]) {
    if let problem = GameFiles.problem(urls) { model.errorMessage = problem; return }
    dismiss()
    model.importGame(source: urls[0])
  }

  private func chooseKeys() {
    let panel = NSOpenPanel()
    panel.message = "Choose the prod.keys file from your Switch"
    panel.showsHiddenFiles = true
    guard panel.runModal() == .OK, let url = panel.url else { return }
    model.addKeys(source: url)
  }

  private func choose() {
    let panel = NSOpenPanel()
    panel.message = "Choose a game file, or the folder it is in"
    panel.canChooseDirectories = true
    panel.allowedContentTypes = [.folder] + GameFiles.extensions.compactMap { UTType(filenameExtension: $0) }
    guard panel.runModal() == .OK, let url = panel.url else { return }
    add([url])
  }
}
