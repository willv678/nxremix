import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// Adding a game: choose its files, then watch the steps at the bottom of the home screen.
struct AddGameSheet: View {
  @ObservedObject var model: AppModel
  @Environment(\.dismiss) private var dismiss

  var body: some View {
    VStack(alignment: .leading, spacing: 18) {
      Text("Add a game").font(.title.weight(.bold))
      Text("Choose a game you own, as an .nsp, .xci or .nup file, or a folder with the game, its update and its add-ons.")
        .foregroundStyle(.secondary)
      VStack(alignment: .leading, spacing: 12) {
        step(1, "The game is unpacked and checked.")
        step(2, "It is rebuilt to run on your Mac. This can take 10 to 30 minutes.")
        step(3, "It appears on your shelf, ready to play. If a remaster for it exists, that is used.")
      }
      Text("Your files stay on this Mac and are not changed.").font(.callout).foregroundStyle(.secondary)
      HStack {
        Spacer()
        Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
        Button("Choose Files…", action: choose).keyboardShortcut(.defaultAction).disabled(model.isBusy)
      }
      .controlSize(.large)
    }
    .padding(26)
    .frame(width: 480)
  }

  private func step(_ number: Int, _ text: String) -> some View {
    HStack(alignment: .firstTextBaseline, spacing: 12) {
      Text("\(number)").font(.headline).foregroundStyle(Color.accentColor)
      Text(text).fixedSize(horizontal: false, vertical: true)
    }
  }

  private func choose() {
    let panel = NSOpenPanel()
    panel.message = "Choose a game file, or the folder that holds it"
    panel.canChooseDirectories = true
    panel.allowedContentTypes = [.folder] + GameFiles.extensions.compactMap { UTType(filenameExtension: $0) }
    guard panel.runModal() == .OK, let url = panel.url else { return }
    dismiss()
    model.importGame(source: url)
  }
}
