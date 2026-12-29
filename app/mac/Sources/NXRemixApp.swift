import AppKit
import SwiftUI

/// NXRemaster: pick a game, press Play.
@main
struct NXRemixApp: App {
  @NSApplicationDelegateAdaptor private var quitting: Quitting
  @Environment(\.openWindow) private var openWindow
  @StateObject private var model = AppModel()
  @State private var controller: ControllerInput?

  init() { Snapshot.runIfAsked() }

  var body: some Scene {
    Window("NXRemaster", id: "home") {
      HomeView(model: model)
        .frame(minWidth: 800, minHeight: 560)
        .preferredColorScheme(.dark)
        .onAppear {
          if controller == nil { controller = ControllerInput(model: model) }
          quitting.model = model
          quitting.showWindow = { openWindow(id: "home") }
        }
    }
    .defaultSize(width: 1180, height: 760)
    .windowStyle(.hiddenTitleBar)
    .windowToolbarStyle(.unified)
    .commands { GameCommands(model: model) }
  }
}

/// Asks before the app quits while a game is being added, and stops that first.
@MainActor
final class Quitting: NSObject, NSApplicationDelegate {
  weak var model: AppModel?
  var showWindow = {}
  var ask = {
    let alert = NSAlert()
    alert.messageText = "Stop adding the game?"
    alert.informativeText = "Finished steps are kept. Add the game again later to go on."
    alert.addButton(withTitle: "Keep Adding")
    alert.addButton(withTitle: "Quit").hasDestructiveAction = true
    return alert.runModal() == .alertSecondButtonReturn
  }

  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

  func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    guard let model, let adding = model.adding else { return .terminateNow }
    if !adding.stopping, !ask() {
      if !sender.windows.contains(where: { $0.canBecomeMain && ($0.isVisible || $0.isMiniaturized) }) { showWindow() }   // it was the window's close button
      return .terminateCancel
    }
    Task { await model.stopAdding(); sender.reply(toApplicationShouldTerminate: true) }
    return .terminateLater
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
      Button("Add Game…") { model.showingAddGame = true }.keyboardShortcut("n").disabled(model.adding != nil)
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
          Button("Play \(game.displayTitle)") { model.play(game) }.keyboardShortcut("p").disabled(!model.canPlay(game))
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
    guard env.keys.contains(where: { ["NXR_SNAPSHOT", "NXR_STATE", "NXR_CLICKS"].contains($0) }) else { return }
    guard let folder = env["NXR_SNAPSHOT"], let state = env["NXR_STATE"],
          let data = FileManager.default.contents(atPath: state),
          let games = try? JSONDecoder().decode(DumpState.self, from: data).games else {
      print("NXR_SNAPSHOT (a folder) and NXR_STATE (a file from launcher.py --dump-state) are both needed.")
      exit(2)   // never the real app on the screen
    }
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
    let adding = model(settings: false)
    adding.show(adding: Adding(text: "Step 6 of 8: rebuilding the graphics…", progress: 0.7))
    draw(HomeView(model: adding), CGSize(width: 800, height: 560), "adding")
    if let game = games.first(where: { $0.status.why?.isEmpty == false }) { draw(WhyNot(game: game, model: model(settings: false)) {}, CGSize(width: 352, height: 150), "why") }
    draw(AddGameSheet(model: model(settings: false)), CGSize(width: 460, height: 400), "add")
    exit(0)
  }
}
