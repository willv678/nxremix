import AppKit
import SwiftUI

/// Native macOS launcher for NXRemaster game remasters.
@main
struct NXRemixApp: App {
  @StateObject private var model = AppModel()

  var body: some Scene {
    WindowGroup("NXRemaster") {
      LibraryView(model: model)
        .frame(minWidth: 720, minHeight: 540)
    }
    .defaultSize(width: 920, height: 640)
    .commands {
      CommandGroup(replacing: .newItem) {}
      CommandGroup(after: .toolbar) {
        Button("Refresh Library") {
          Task { await model.refresh(silent: false) }
        }
        .keyboardShortcut("r", modifiers: .command)
      }
    }
  }
}
