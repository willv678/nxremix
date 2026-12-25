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
      Text("Choose a game you own: an .nsp, .xci or .nup file, or a folder with the game, its update and its add-ons.")
        .foregroundStyle(.secondary)
      VStack(alignment: .leading, spacing: 12) {
        step(1, "The game is unpacked and checked.")
        step(2, "It is rebuilt to run on your Mac. A small game takes a few minutes, a big one about 20, longer on a slower Mac.")
        step(3, "It appears on your shelf, ready to play. If a remaster for it exists, that is used.")
      }
      if let setup = model.setup, !setup.ready {
        VStack(alignment: .leading, spacing: 8) {
          Label("This Mac still needs: \(setup.missing.map(\.name).joined(separator: ", ")).", systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange)
          HStack { Button("Set Up…") { model.openSetup() }; Button("Check Again") { Task { await model.checkSetup() } } }
        }
      } else if model.setup?.keys == false {
        VStack(alignment: .leading, spacing: 8) {
          Text(".nsp and .xci files are locked. They need the key file (prod.keys) from your own Switch, once.").fixedSize(horizontal: false, vertical: true)
          Button("Choose Key File…", action: chooseKeys)
        }
      }
      Text("Your files stay on this Mac and are not changed.").font(.callout).foregroundStyle(.secondary)
      HStack {
        Spacer()
        Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
        Button("Choose Files…", action: choose).keyboardShortcut(.defaultAction).disabled(model.isBusy || model.setup?.ready == false)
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

  private func chooseKeys() {
    let panel = NSOpenPanel()
    panel.message = "Choose the prod.keys file from your Switch"
    panel.showsHiddenFiles = true
    guard panel.runModal() == .OK, let url = panel.url else { return }
    model.addKeys(source: url)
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
