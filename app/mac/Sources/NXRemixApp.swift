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
    .windowToolbarStyle(.unified)
    .commands { GameCommands(model: model) }
  }
}

/// The menu bar: everything the window does, with its keys.
struct GameCommands: Commands {
  @ObservedObject var model: AppModel

  var body: some Commands {
    CommandGroup(after: .appSettings) {
      Button("Set Up This Mac…") { model.openSetup() }
    }
    CommandGroup(replacing: .newItem) {
      Button("Add Game…") { model.showingAddGame = true }.keyboardShortcut("n").disabled(model.isBusy)
    }
    CommandGroup(after: .toolbar) {
      Button("Refresh") { Task { await model.refresh() } }.keyboardShortcut("r")
    }
    CommandMenu("Game") {
      if let game = model.focused {
        if game.isRunning {
          Button("Back to \(game.displayTitle)") { model.returnToGame(game) }.keyboardShortcut("p")
          Button("Close Game…") { model.confirmingClose = true }
        } else {
          Button("Play \(game.displayTitle)") { model.play(game) }.keyboardShortcut("p").disabled(model.isBusy || game.blocker != nil)
        }
        Button(model.showSettings ? "Hide Settings" : "Settings") { if model.showSettings { model.showSettings = false } else { model.openSettings() } }
          .keyboardShortcut(",")
          .disabled(game.options.isEmpty)
        if let mode = model.modeOption(game) {
          Divider()
          ForEach(Array(mode.choices.enumerated()), id: \.element.id) { i, choice in
            Toggle(choice.label, isOn: Binding(get: { model.value(mode, of: game) == choice.id }, set: { _ in model.set(mode, to: choice.id, for: game) }))
              .keyboardShortcut(KeyEquivalent(Character("\(i + 1)")))
          }
        }
      }
    }
    CommandGroup(replacing: .help) {
      Link("NXRemaster on GitHub", destination: URL(string: "https://github.com/willv678/nxremix")!)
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
    let setup = env["NXR_SETUP"].flatMap { FileManager.default.contents(atPath: $0) }.flatMap { try? JSONDecoder().decode(SetupState.self, from: $0) }
    func model(settings: Bool) -> AppModel {
      let model = AppModel()
      model.dry = true
      model.show(games)
      if let setup { model.show(setup: setup) }
      if let slug = env["NXR_GAME"] { model.focusedSlug = slug }
      model.showSettings = settings
      return model
    }
    func window(_ root: some View, _ size: CGSize) -> NSWindow {
      let view = NSHostingView(rootView: root.frame(width: size.width, height: size.height))
      view.sceneBridgingOptions = [.toolbars]
      let window = NSWindow(contentRect: CGRect(origin: .zero, size: size), styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
      window.titlebarAppearsTransparent = true
      window.titleVisibility = .hidden
      window.toolbarStyle = .unified
      window.appearance = NSAppearance(named: .darkAqua)
      window.contentView = view
      window.setContentSize(size)
      view.layoutSubtreeIfNeeded()
      RunLoop.main.run(until: Date().addingTimeInterval(0.5))
      return window
    }
    func draw(_ root: some View, _ size: CGSize, _ name: String) {
      let window = window(root, size)
      guard let view = window.contentView else { return }
      let whole = view.superview ?? view   // with the window's buttons and toolbar
      guard let rep = whole.bitmapImageRepForCachingDisplay(in: whole.bounds) else { return }
      whole.cacheDisplay(in: whole.bounds, to: rep)
      try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: folder).appendingPathComponent(name + ".png"))
    }
    if env["NXR_CLICKS"] != nil { exit(Clicks.run(model(settings: false), games: games, window: { window($0, $1) }) ? 0 : 1) }
    for (name, size) in [("small", CGSize(width: 800, height: 560)), ("normal", CGSize(width: 1180, height: 760)), ("full", CGSize(width: 1728, height: 1117))] {
      for settings in [false, true] {
        let model = model(settings: settings)
        draw(HomeView(model: model), size, name + (settings ? "-settings" : ""))
        model.stopPolling()
      }
    }
    draw(AddGameSheet(model: model(settings: false)), CGSize(width: 460, height: 400), "add")
    exit(0)
  }
}
