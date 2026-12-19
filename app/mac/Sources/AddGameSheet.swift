import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// Guide sheet explaining how to scaffold and remaster a new game into `recipes/<game>/`.
struct AddGameSheet: View {
  @ObservedObject var model: AppModel
  @Environment(\.dismiss) private var dismiss

  @State private var copiedPrompt = false
  @State private var copiedCLI = false

  private static let aiPromptText =
    "Use skills/nxremaster/SKILL.md to remaster /Applications/<Game>.app (or my .nsp/.nup): run tools/nxremix.py new-game, confirm shader & binary sites, verify with captures, and validate with tools/validate_recipes.py --strict."

  private static let cliSnippetText =
    "python3 tools/nxremix.py new-game --title <TITLE_ID> --app \"/Applications/<Game>.app\" --shaders <SHADER_CACHE>"

  var body: some View {
    VStack(alignment: .leading, spacing: 16) {
      HStack(spacing: 12) {
        ZStack {
          RoundedRectangle(cornerRadius: 10)
            .fill(Color.accentColor.opacity(0.14))
            .frame(width: 40, height: 40)
          Image(systemName: "wand.and.stars")
            .font(.system(size: 18, weight: .semibold))
            .foregroundStyle(Color.accentColor)
        }
        VStack(alignment: .leading, spacing: 2) {
          Text("How to Add & Remaster a Game")
            .font(.title3.weight(.semibold))
          Text("Scaffold a new game recipe into recipes/<game>/ using nxnative and your AI CLI.")
            .font(.callout)
            .foregroundStyle(.secondary)
        }
      }

      Divider()

      VStack(alignment: .leading, spacing: 14) {
        HStack(alignment: .top, spacing: 10) {
          stepRow(
            number: 1,
            title: "Build .app with nxnative",
            subtitle: "Import a Switch .nsp, .xci, .nup, or dump folder directly — or build one yourself."
          )
          Spacer()
          Button("Import File…") {
            pickAndImport()
          }
          .buttonStyle(.borderedProminent)
          .controlSize(.small)
          .disabled(model.isBusy)
        }

        VStack(alignment: .leading, spacing: 10) {
          stepRow(
            number: 2,
            title: "Point your AI CLI / skill at it",
            subtitle: "Let your AI agent scaffold and remaster the game into recipes/<game>/:"
          )

          copyCard(
            label: "AI Prompt",
            text: Self.aiPromptText,
            monospaced: false,
            buttonTitle: "Copy AI Prompt",
            copied: copiedPrompt
          ) {
            copyToPasteboard(Self.aiPromptText)
            flashCopied($copiedPrompt)
          }
          .padding(.leading, 32)

          copyCard(
            label: "CLI Scaffold",
            text: Self.cliSnippetText,
            monospaced: true,
            buttonTitle: "Copy CLI",
            copied: copiedCLI
          ) {
            copyToPasteboard(Self.cliSnippetText)
            flashCopied($copiedCLI)
          }
          .padding(.leading, 32)
        }

        stepRow(
          number: 3,
          title: "Click Refresh (⌘R)",
          subtitle: "Your new game card and graphics controls will appear here automatically."
        )
      }

      Divider()

      HStack {
        Button("Refresh Now") {
          dismiss()
          Task { await model.refresh(silent: false) }
        }
        Spacer()
        Button("Done") { dismiss() }
          .keyboardShortcut(.defaultAction)
          .buttonStyle(.borderedProminent)
      }
    }
    .padding(20)
    .frame(width: 560)
  }

  private func stepRow(number: Int, title: String, subtitle: String) -> some View {
    HStack(alignment: .top, spacing: 10) {
      Text("\(number)")
        .font(.caption.weight(.bold))
        .foregroundStyle(Color.accentColor)
        .frame(width: 22, height: 22)
        .background(Circle().fill(Color.accentColor.opacity(0.14)))

      VStack(alignment: .leading, spacing: 2) {
        Text(title)
          .font(.callout.weight(.semibold))
        Text(subtitle)
          .font(.caption)
          .foregroundStyle(.secondary)
          .fixedSize(horizontal: false, vertical: true)
      }
    }
  }

  private func copyCard(
    label: String,
    text: String,
    monospaced: Bool,
    buttonTitle: String,
    copied: Bool,
    action: @escaping () -> Void
  ) -> some View {
    VStack(alignment: .leading, spacing: 8) {
      HStack {
        Text(label.uppercased())
          .font(.caption2.weight(.semibold))
          .foregroundStyle(.secondary)
        Spacer()
        Button(action: action) {
          Label(
            copied ? "Copied!" : buttonTitle,
            systemImage: copied ? "checkmark.circle.fill" : "doc.on.doc"
          )
          .foregroundStyle(copied ? .green : .accentColor)
        }
        .buttonStyle(.bordered)
        .controlSize(.small)
      }

      Text(text)
        .font(monospaced ? .caption.monospaced() : .callout)
        .textSelection(.enabled)
        .fixedSize(horizontal: false, vertical: true)
    }
    .padding(10)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(.quaternary.opacity(0.45), in: RoundedRectangle(cornerRadius: 8))
    .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(.separator.opacity(0.5)))
  }

  private func pickAndImport() {
    let panel = NSOpenPanel()
    panel.title = "Choose a Switch NSP, XCI, NUP, or Dump Folder"
    panel.canChooseFiles = true
    panel.canChooseDirectories = true
    panel.allowsMultipleSelection = false
    if #available(macOS 11.0, *) {
      var types: [UTType] = [.folder]
      for ext in ["nsp", "xci", "nup"] {
        if let t = UTType(filenameExtension: ext) { types.append(t) }
      }
      panel.allowedContentTypes = types
    }
    guard panel.runModal() == .OK, let url = panel.url else { return }
    dismiss()
    model.importGame(source: url)
  }

  private func copyToPasteboard(_ text: String) {
    let pb = NSPasteboard.general
    pb.clearContents()
    pb.setString(text, forType: .string)
  }

  private func flashCopied(_ flag: Binding<Bool>) {
    flag.wrappedValue = true
    Task { @MainActor in
      try? await Task.sleep(for: .seconds(2))
      flag.wrappedValue = false
    }
  }
}
