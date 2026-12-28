import AppKit
import SwiftUI

/// NXRemaster: pick a game, press Play.
@main
struct NXRemixApp: App {
  @StateObject private var model = AppModel()
  @State private var controller: ControllerInput?

  init() { Snapshot.runIfAsked() }

  var body: some Scene {
    Window("NXRemaster", id: "home") {
      HomeView(model: model)
        .frame(minWidth: 800, minHeight: 560)
        .preferredColorScheme(.dark)
        .onAppear { if controller == nil { controller = ControllerInput(model: model) } }
    }
    .defaultSize(width: 1180, height: 760)
    .windowStyle(.hiddenTitleBar)
    .commands {
      CommandGroup(after: .toolbar) {
        Button("Refresh") { Task { await model.refresh() } }.keyboardShortcut("r", modifiers: .command)
      }
    }
  }
}

/// `NXR_SNAPSHOT=<folder> NXR_STATE=<dump-state json>` draws the screens to PNG files and quits: to check the layout without opening a window.
@MainActor
enum Snapshot {
  static func runIfAsked() {
    let env = ProcessInfo.processInfo.environment
    guard let folder = env["NXR_SNAPSHOT"], let state = env["NXR_STATE"],
          let data = FileManager.default.contents(atPath: state),
          let games = try? JSONDecoder().decode(DumpState.self, from: data).games else { return }
    NSApplication.shared.setActivationPolicy(.prohibited)
    for (name, size) in [("small", CGSize(width: 800, height: 560)), ("normal", CGSize(width: 1180, height: 760)), ("full", CGSize(width: 2560, height: 1440))] {
      for dark in [true] {
        for settings in [false, true] {
          let model = AppModel()
          model.show(games)
          if let f = env["NXR_SETUP"], let d = FileManager.default.contents(atPath: f), let s = try? JSONDecoder().decode(SetupState.self, from: d) { model.show(setup: s) }
          if let slug = env["NXR_GAME"] { model.focusedSlug = slug }
          model.showSettings = settings
          let view = NSHostingView(rootView: HomeView(model: model).frame(width: size.width, height: size.height))
          let window = NSWindow(contentRect: CGRect(origin: .zero, size: size), styleMask: .borderless, backing: .buffered, defer: false)
          window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
          window.contentView = view
          view.layoutSubtreeIfNeeded()
          RunLoop.main.run(until: Date().addingTimeInterval(0.4))
          guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { continue }
          view.cacheDisplay(in: view.bounds, to: rep)
          let file = "\(name)-\(dark ? "dark" : "light")\(settings ? "-settings" : "").png"
          try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: folder).appendingPathComponent(file))
          model.stopPolling()
        }
      }
    }
    exit(0)
  }
}
