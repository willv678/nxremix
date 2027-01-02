import AppKit
import Combine
import Foundation
import SwiftUI

/// Caches game icon images on the main actor so grid scrolling stays smooth.
@MainActor
enum IconCache {
  private static var cache: [String: NSImage] = [:]

  /// A picture of the game running on this Mac, if there is one.
  static func hero(for game: GameEntry) -> NSImage? {
    guard let path = game.heroPath else { return nil }
    let changed = (try? FileManager.default.attributesOfItem(atPath: path)[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
    let key = "\(path)|\(changed)"
    if let hit = cache[key] { return hit }
    let image = NSImage(contentsOfFile: path)
    cache[key] = image
    return image
  }

  static func image(for game: GameEntry) -> NSImage? {
    let key = game.slug + "|" + (game.iconPath ?? "") + "|" + game.app
    if let hit = cache[key] {
      return hit
    }

    var resolved: NSImage?
    if let iconPath = game.iconPath, !iconPath.isEmpty,
       FileManager.default.fileExists(atPath: iconPath) {
      resolved = NSImage(contentsOfFile: iconPath)
    }
    if resolved == nil, game.appFound, !game.app.isEmpty,
       FileManager.default.fileExists(atPath: game.app) {
      resolved = NSWorkspace.shared.icon(forFile: game.app)
    }

    if let resolved {
      cache[key] = resolved
    }
    return resolved
  }
}

enum LauncherBridgeError: LocalizedError {
  case pythonNotFound
  case launcherScriptMissing(String)
  case invalidJSONPayload
  case processFailed(Int32, String)

  var errorDescription: String? {
    switch self {
    case .pythonNotFound:
      return "Python 3 is missing.\n\nChoose Set Up This Mac in the NXRemaster menu."
    case .launcherScriptMissing(let path):
      return "NXRemaster's files were moved or deleted.\n\nThis one is missing: \(path)"
    case .invalidJSONPayload:
      return "That did not work. Try again."
    case .processFailed(let code, let detail):
      // The tool's own progress lines are not a reason, and of a Python traceback only the last line is.
      var lines = detail.components(separatedBy: "\n").filter { !$0.hasPrefix("NXR_STATUS:") && !$0.trimmingCharacters(in: .whitespaces).isEmpty }
      if let last = lines.last, lines.contains(where: { $0.hasPrefix("Traceback") }) { lines = ["That did not work.", "", last] }
      let clean = lines.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
      if clean.contains("Metal Toolchain") || (clean.contains("metallib") && clean.contains("exit status 72")) {
        return "A part of Xcode is missing.\n\nPaste this into Terminal, then try again:\nxcodebuild -downloadComponent MetalToolchain"
      }
      return clean.isEmpty ? "That did not work (error \(code))." : clean
    }
  }
}

/// Main application state and async bridge to `tools/launcher.py`.
@MainActor
final class AppModel: ObservableObject {
  /// In the player's own order once they dragged one; until then the last played first, then by title.
  @Published private(set) var games: [GameEntry] = []
  /// The player's order, by slug; empty while there is none.
  @Published private(set) var order: [String] = UserDefaults.standard.stringArray(forKey: "gameOrder") ?? []
  /// What is typed in the search field: only games with it in their title are on the shelf.
  @Published var search = "" { didSet { if !shelf.isEmpty, !shelf.contains(where: { $0.slug == focusedSlug }) { focusedSlug = shelf[0].slug } } }
  var shelf: [GameEntry] {
    let words = search.split(separator: " ")
    return words.isEmpty ? games : games.filter { g in words.allSatisfy { g.displayTitle.localizedStandardContains($0) } }
  }
  @Published var focusedSlug: String?
  @Published var showSettings = false
  /// The settings row that keys and the controller act on; none until one of them is used.
  @Published var focusedRow = -1
  /// How many covers fit side by side: what up and down move by.
  var columns = 1
  /// Choices made here that the next refresh has not confirmed yet.
  @Published private var pending: [String: [String: String]] = [:]
  /// Games whose own mix was reset: Custom is gone at once, before the backend has answered.
  @Published private var forgotten: Set<String> = []

  /// A game being added. It takes minutes and touches no other game, so those can be played meanwhile.
  @Published private(set) var adding: Adding?
  private var importing: Task<Void, Never>?
  private var importer: Process?
  /// A game that starts or closes.
  @Published private(set) var isBusy = false
  @Published private(set) var busySlug: String?
  @Published private(set) var busyText: String?
  @Published private(set) var busyProgress: Double?
  @Published private(set) var hasLoadedOnce = false

  /// The first start, or the first after an update: what the app brought is being unpacked.
  @Published private(set) var preparing = false

  /// nil until it was checked.
  @Published private(set) var setup: SetupState?
  /// The first look at what this Mac needs is over, also when it failed.
  @Published private(set) var setupChecked = false

  @Published var toastMessage: String?
  @Published var errorMessage: String?
  @Published var confirmingClose = false
  @Published var showingAddGame = false

  /// A drawn or tested screen: nothing is read from this Mac, saved or started.
  var dry = false { didSet { if dry { order = []; setupChecked = true } } }
  /// Every game of the last look, also those that are not on this Mac now, in the order of the shelf.
  private var known: [GameEntry] = []
  private(set) var asked: [String] = []   // what a dry one would have done

  let repoPath: String
  private var refreshing: Task<Void, Never>?
  private var pollTask: Task<Void, Never>?
  private var toastTask: Task<Void, Never>?
  private var saveTask: Task<Void, Never>?
  private var saving: Task<Bool, Never>?
  /// The game the player asked to close, so its end is no surprise.
  private var closing: String?

  init() {
    self.repoPath = Self.resolveRepoPath()
  }

  var focused: GameEntry? { games.first { $0.slug == focusedSlug } ?? games.first }

  // MARK: - Path & Toolchain Discovery

  nonisolated static func resolveRepoPath() -> String {
    if Brought.archive != nil { return Brought.repo }
    let fm = FileManager.default
    var candidates: [String] = []

    if let stamped = Bundle.main.infoDictionary?["NXRemixRepoPath"] as? String, !stamped.isEmpty {
      candidates.append(stamped)
    }
    if let env = ProcessInfo.processInfo.environment["NXREMIX_REPO"], !env.isEmpty {
      candidates.append(env)
    }

    // Check ancestors if running directly from <repo>/app/mac/build/NXRemaster.app
    var cursor = Bundle.main.bundleURL.deletingLastPathComponent()
    for _ in 0..<5 {
      candidates.append(cursor.path)
      cursor = cursor.deletingLastPathComponent()
    }

    let homeFallback = fm.homeDirectoryForCurrentUser
      .appendingPathComponent("dev/nx-remix")
      .path
    candidates.append(homeFallback)

    for candidate in candidates {
      let script = URL(fileURLWithPath: candidate)
        .appendingPathComponent("tools/launcher.py")
        .path
      if fm.fileExists(atPath: script) {
        return candidate
      }
    }
    return homeFallback
  }

  nonisolated static func resolvePythonPath() -> String? {
    if Brought.archive != nil { return Brought.python }
    let fm = FileManager.default
    let candidates = [
      "/opt/homebrew/bin/python3",
      "/usr/local/bin/python3",
      "/usr/bin/python3",
    ]
    return candidates.first { fm.isExecutableFile(atPath: $0) }
  }

  // MARK: - Lifecycle & Polling

  func start() {
    guard pollTask == nil, !dry else { return }
    pollTask = Task { [weak self] in
      if Brought.isStale {
        self?.preparing = true
        let problem = await Brought.unpack()
        self?.preparing = false
        if let problem { self?.errorMessage = "NXRemaster could not be set up.\n\n\(problem)" }
      }
      Task { await self?.checkSetup() }
      while !Task.isCancelled {
        guard let self else { break }
        if !self.isBusy { await self.refresh() }
        // Each look costs half a second of one processor core, which a game being played can use better.
        try? await Task.sleep(for: .seconds(NSApplication.shared.isActive ? 2 : 15))
      }
    }
  }

  /// Coming back to the app: show at once what changed meanwhile.
  func becameActive() {
    guard pollTask != nil, !preparing else { return }
    if !isBusy { Task { await refresh() } }
    if setup?.ready == false || setup?.keys == false { Task { await checkSetup() } }   // setup runs in Terminal
  }

  func stopPolling() {
    pollTask?.cancel()
    pollTask = nil
  }

  /// `fresh`: what is shown afterwards was read after this call. A look already under way may have read the state from before a change.
  func refresh(fresh: Bool = false) async {
    while let running = refreshing {
      await running.value
      if !fresh { return }
    }
    let look = Task { await readState(); refreshing = nil }
    refreshing = look
    await look.value
  }

  private func readState() async {
    do {
      let data = try await Self.runLauncher(repo: repoPath, arguments: ["tools/launcher.py", "--dump-state"])
      show(try JSONDecoder().decode(DumpState.self, from: data).games)
    } catch {
      if !hasLoadedOnce { errorMessage = error.localizedDescription }   // later polls try again by themselves
    }
    hasLoadedOnce = true
  }

  func checkSetup() async {
    defer { setupChecked = true }
    guard let data = try? await Self.runLauncher(repo: repoPath, arguments: ["tools/nxremix.py", "setup", "--json"]) else { return }
    setup = try? JSONDecoder().decode(SetupState.self, from: data)
  }

  func show(setup state: SetupState) { setup = state }
  func show(adding state: Adding?) { adding = state }

  func openSetup() { Task { await perform(["op": "open_setup"], text: nil, slug: nil) } }

  func addKeys(source: URL) {
    Task { if await perform(["op": "set_keys", "source": source.path], text: nil, slug: nil) != nil { await checkSetup() } }
  }

  func show(_ list: [GameEntry]) {
    let place = Dictionary(order.enumerated().map { ($1, $0) }, uniquingKeysWith: { a, _ in a })
    known = list.sorted {
      if !order.isEmpty, place[$0.slug] != place[$1.slug] { return place[$0.slug] ?? -1 < place[$1.slug] ?? -1 }   // a new game comes first, where it is seen
      return $0.lastPlayed != $1.lastPlayed ? $0.lastPlayed > $1.lastPlayed
        : $0.isEarly != $1.isEarly ? !$0.isEarly
        : $0.displayTitle.localizedCaseInsensitiveCompare($1.displayTitle) == .orderedAscending
    }
    let sorted = known.filter(onShelf)
    if sorted != games { games = sorted }
    if focusedSlug == nil || !games.contains(where: { $0.slug == focusedSlug }) { focusedSlug = games.first?.slug; showSettings = false }
    hasLoadedOnce = true
  }

  private func onShelf(_ game: GameEntry) -> Bool { game.appFound || game.isRunning }

  /// Puts a game at another one's place; the ones between move up. The order is kept from then on.
  func place(_ slug: String, at other: String) {
    guard slug != other, let from = games.firstIndex(where: { $0.slug == slug }), let to = games.firstIndex(where: { $0.slug == other }) else { return }
    var list = games
    list.insert(list.remove(at: from), at: to)
    games = list
    keep(order: everyPlace(shown: list.map(\.slug)))
  }

  /// The shelf's new order with the games that are away, such as on a drive that is not connected, still at their places in it.
  private func everyPlace(shown: [String]) -> [String] {
    let here = Set(shown), new = shown.filter { !order.contains($0) }
    let before = order.isEmpty ? known.filter { onShelf($0) || $0.lastPlayed > 0 }.map(\.slug) : new + order
    var next = shown.makeIterator()
    return before.compactMap { here.contains($0) ? next.next() : $0 }
  }

  func place(_ game: GameEntry, by steps: Int) {
    guard let at = games.firstIndex(of: game), games.indices.contains(at + steps) else { return }
    place(game.slug, at: games[at + steps].slug)
  }

  func sortByLastPlayed() { keep(order: []); show(games) }

  private func keep(order new: [String]) {
    order = new
    if !dry { UserDefaults.standard.set(new, forKey: "gameOrder") }
  }

  // MARK: - Moving around

  /// A short message is the title itself; a longer one has its first line there and the rest below.
  var errorTitle: String { errorMessage?.components(separatedBy: "\n").first.flatMap { $0.count <= 90 ? $0 : nil } ?? "That did not work" }
  var errorDetail: String {
    guard let errorMessage else { return "" }
    let lines = errorMessage.components(separatedBy: "\n")
    return lines[0].count <= 90 ? lines.dropFirst().joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines) : errorMessage
  }

  enum Move { case left, right, up, down, confirm, settings, back, nextMode, previousMode }

  func move(_ m: Move) {
    // A controller answers the two dialogs as well: confirm is their main button.
    if errorMessage != nil { if m == .confirm || m == .back { errorMessage = nil }; return }
    if showingAddGame { if m == .back { showingAddGame = false }; return }   // nothing behind the sheet moves or starts
    guard let game = focused else { return }
    if confirmingClose {
      if m == .confirm || m == .back { confirmingClose = false }
      if m == .confirm { close(game) }
      return
    }
    if showSettings {
      let rows = game.options
      switch m {
      case .back, .settings: showSettings = false
      case .up: focusedRow = max(0, focusedRow - 1)
      case .down: focusedRow = min(max(0, rows.count - 1), focusedRow + 1)
      case .left, .right, .confirm:
        guard rows.indices.contains(focusedRow) else { return }
        let option = rows[focusedRow], ids = option.choices.map(\.id)
        let at = ids.firstIndex(of: value(option, of: game)) ?? 0
        let to = m == .left ? max(0, at - 1) : m == .right ? min(ids.count - 1, at + 1) : (at + 1) % ids.count
        if to != at { set(option, to: ids[to], for: game) }
      case .nextMode, .previousMode: stepMode(m, game)
      }
      return
    }
    let games = shelf
    guard let at = games.firstIndex(where: { $0.slug == game.slug }) else { return }
    switch m {
    case .left: focusedSlug = games[max(0, at - 1)].slug
    case .right: focusedSlug = games[min(games.count - 1, at + 1)].slug
    case .confirm: if game.isRunning { returnToGame(game) } else { play(game) }
    case .up: if at >= columns { focusedSlug = games[at - columns].slug }
    case .down:
      if at + columns < games.count { focusedSlug = games[at + columns].slug }
      else if at / columns < (games.count - 1) / columns { focusedSlug = games[games.count - 1].slug }   // the last row is shorter
    case .settings: openSettings()
    case .nextMode, .previousMode: stepMode(m, game)
    case .back: break
    }
  }

  /// Whether the player has a mix of their own, chosen now or kept from before.
  func hasCustom(_ game: GameEntry) -> Bool { modeOption(game)?.choices.contains { $0.id == "custom" } ?? false }

  /// The modes to choose from. Custom is there once the player has a mix of their own, until they reset.
  func modeOption(_ game: GameEntry) -> GameOption? {
    guard var mode = game.modeOption else { return nil }
    if forgotten.contains(game.slug) { mode = GameOption(id: mode.id, label: mode.label, note: "", advanced: false, choices: mode.choices.filter { $0.id != "custom" }) }
    guard value(mode, of: game) == "custom", !mode.choices.contains(where: { $0.id == "custom" }) else { return mode }
    return GameOption(id: mode.id, label: mode.label, note: "", advanced: false, choices: mode.choices + [.init(id: "custom", label: "Custom")])
  }

  /// The official mode the player's own mix started from.
  func customBase(_ game: GameEntry) -> GameMode? {
    guard let mode = game.modeOption, value(mode, of: game) == "custom" else { return nil }
    let now = game.modes?.first { $0.values.allSatisfy { game.values[$0.key] == $0.value } }   // as saved, before this change
    let base = now?.id == "custom" ? now?.base : now?.id
    return game.modes?.first { $0.id == base ?? "normal" }
  }

  /// A mode's resolution and frame rate in a few letters: "4K@30".
  func modeDetail(_ id: String, of game: GameEntry) -> String {
    let now = game.modeOption.map { value($0, of: game) } == id
    guard let values = now ? current(game) : game.modes?.first(where: { $0.id == id })?.values else { return "" }
    func label(_ key: String) -> String? { game.options.first { $0.id == key }?.choices.first { $0.id == values[key] }?.label }
    return [label("res"), label("frame_rate").map { $0.filter(\.isNumber) }].compactMap { $0 }.joined(separator: "@")
  }

  /// What a setting is when nobody changes it: the recipe's choice, as the chosen mode has it.
  func defaults(_ game: GameEntry) -> [String: String] {
    let chosen = game.modeOption.map { value($0, of: game) }
    let mode = customBase(game) ?? game.modes?.first { $0.id == chosen }
    return game.recommended.merging(mode?.values ?? [:]) { $1 }
  }

  private func stepMode(_ m: Move, _ game: GameEntry) {
    guard let mode = modeOption(game) else { return }
    let ids = mode.choices.map(\.id), now = ids.firstIndex(of: value(mode, of: game)) ?? ids.firstIndex(of: "normal") ?? 0
    set(mode, to: ids[min(ids.count - 1, max(0, now + (m == .nextMode ? 1 : -1)))], for: game)
  }

  func openSettings() {
    guard let game = focused, !game.options.isEmpty else { return }
    focusedRow = -1
    showSettings = true
  }

  // MARK: - Settings

  func value(_ option: GameOption, of game: GameEntry) -> String {
    if option.id == "mode" {   // the mode whose settings are all in place, or none after a change by hand
      let now = current(game)
      return game.modes?.first { $0.values.allSatisfy { now[$0.key] == $0.value } }?.id ?? "custom"
    }
    return storedValue(option, of: game)
  }

  private func storedValue(_ option: GameOption, of game: GameEntry) -> String {
    pending[game.slug]?[option.id] ?? game.values[option.id] ?? option.choices.first?.id ?? ""
  }

  func current(_ game: GameEntry) -> [String: String] {
    game.values.merging(pending[game.slug] ?? [:]) { _, new in new }
  }

  func set(_ option: GameOption, to choice: String, for game: GameEntry) {
    if option.id == "mode" { if let values = game.modes?.first(where: { $0.id == choice })?.values { set(values, for: game) } } else { set([option.id: choice], for: game) }
  }

  /// Every setting as the chosen mode has it, and no mix of the player's own any more.
  func reset(_ game: GameEntry) {
    let usual = defaults(game)
    forgotten.insert(game.slug)
    save(usual, for: game)
  }

  func set(_ choices: [String: String], for game: GameEntry) {
    if pending[game.slug] == nil { forgotten.remove(game.slug) }
    save(choices, for: game)
  }

  /// Shows the choice at once and saves it a moment later, so several quick changes are one save.
  private func save(_ choices: [String: String], for game: GameEntry) {
    pending[game.slug, default: [:]].merge(choices) { _, new in new }
    saveTask?.cancel()
    saveTask = Task { [weak self] in
      try? await Task.sleep(for: .milliseconds(250))
      guard !Task.isCancelled else { return }
      _ = await self?.save()
    }
  }

  /// One save after the other: two at once could leave the older choice on disk.
  private func save() async -> Bool {
    let before = saving
    let task = Task { _ = await before?.value; return await savePending() }
    saving = task
    return await task.value
  }

  private func savePending() async -> Bool {
    var saved = true
    for (slug, choices) in pending {
      if await perform(["op": "set_options", "game": slug, "options": choices, "reset": forgotten.contains(slug)], text: nil, slug: nil) == nil {
        forgotten.remove(slug)
        pending[slug] = nil   // show what is really saved
        saved = false
      } else if pending[slug] == choices {
        pending[slug] = nil
      }
    }
    return saved
  }

  // MARK: - Actions

  /// The game itself is being added again: its files change under it.
  func isAdding(_ game: GameEntry) -> Bool { adding?.game == game.slug }

  func canPlay(_ game: GameEntry) -> Bool { !isBusy && !game.isRunning && game.blocker == nil && !isAdding(game) }

  func play(_ game: GameEntry) {
    guard canPlay(game) else { return }
    if let other = games.first(where: \.isRunning) {
      errorMessage = "\(other.displayTitle) is still open. Close it first."
      return
    }
    showSettings = false
    saveTask?.cancel()
    closing = nil
    let text = "Starting \(game.displayTitle)…"
    begin(text, slug: game.slug)   // at once, so a second press does nothing while the settings are saved
    Task {
      defer { end() }
      guard await save(), let started = await perform(["op": "start", "game": game.slug], text: text, slug: game.slug) else { return }
      if let pid = started.pid { watchStart(of: game, pid: pid_t(pid)) }
    }
  }

  /// A game that ends in its first ten seconds says so; without this the screen only goes back to Play.
  private func watchStart(of game: GameEntry, pid: pid_t) {
    Task {
      for _ in 0..<20 {
        if kill(pid, 0) != 0, errno == ESRCH {
          await refresh(fresh: true)
          guard closing != game.slug, games.first(where: { $0.slug == game.slug })?.isRunning == false else { return }
          errorMessage = "\(game.displayTitle) closed right after it started.\n\nPress Play to try again. If it keeps closing, open Settings and choose Reset to Default."
          return
        }
        try? await Task.sleep(for: .milliseconds(500))
      }
    }
  }

  /// Brings the running game's window to the front.
  func returnToGame(_ game: GameEntry) {
    guard let pid = game.runningPid.map(pid_t.init),
          let app = NSWorkspace.shared.runningApplications.first(where: { $0.processIdentifier == pid || getpgid($0.processIdentifier) == pid }) else {
      toast("\(game.displayTitle) is still opening.")
      return
    }
    NSApplication.shared.yieldActivation(to: app)
    app.activate()
  }

  func close(_ game: GameEntry) {
    closing = game.slug
    Task { await perform(["op": "stop", "game": game.slug], text: "Closing \(game.displayTitle)…", slug: game.slug) }
  }

  func importGame(source: URL) {
    guard adding == nil else { toast("One at a time. Add this game when the other is done."); return }
    if dry { asked.append("import_game"); return }
    adding = Adding(text: "Adding \(source.lastPathComponent)…")
    importing = Task {
      defer { adding = nil; importer = nil }
      let before = Set(games.map(\.slug))
      do {
        let result = try await ask(["op": "import_game", "source": source.path], started: { program in
          self.importer = program
          if self.adding?.stopping == true { program.terminate() }
        }) { step in
          guard let now = self.adding, !now.stopping else { return }
          self.adding = Adding(text: step.message, progress: step.fraction, game: step.game ?? now.game)
        }
        await refresh(fresh: true)
        if result.ok {
          toast(result.message ?? "Game added.")
          if !showSettings, let new = games.first(where: { !before.contains($0.slug) }) { focusedSlug = new.slug }
        } else if adding?.stopping == true || result.cancelled == true {
          toast("Stopped. Finished steps are kept for next time.")
        } else {
          errorMessage = result.error ?? "That did not work."
        }
      } catch {
        if adding?.stopping == true { toast("Stopped. Finished steps are kept for next time.") } else { errorMessage = error.localizedDescription }
      }
    }
  }

  /// Ends what adding a game has started. launcher.py answers once all of it is gone.
  func cancelImport() {
    guard let now = adding, !now.stopping else { return }
    adding = Adding(text: "Stopping…", game: now.game, stopping: true)
    importer?.terminate()
  }

  /// The same, until it is done: before the app quits.
  func stopAdding() async {
    cancelImport()
    await importing?.value
  }

  /// What is wrong with a game, for someone who can help.
  func copyDetails(of game: GameEntry) {
    if dry { asked.append("copy_details \(game.slug)"); return }
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(game.status.details ?? game.status.problems.joined(separator: "\n"), forType: .string)
    toast("Copied.")
  }

  func openStudio(for game: GameEntry) {
    Task {
      guard let result = await perform(["op": "open_studio", "game": game.slug, "open_browser": false], text: nil, slug: nil),
            let url = result.url.flatMap(URL.init(string:)) else { return }
      NSWorkspace.shared.open(url)
    }
  }

  func copyPrompt(for game: GameEntry) {
    Task {
      guard let text = await perform(["op": "ai_prompt", "game": game.slug], text: nil, slug: nil)?.text else { return }
      NSPasteboard.general.clearContents()
      NSPasteboard.general.setString(text, forType: .string)
      toast("Copied. Paste it into your AI, such as Claude Code or Codex.")
    }
  }

  func choosePicture(for game: GameEntry) {
    let panel = NSOpenPanel()
    panel.message = "Choose a wide picture for \(game.displayTitle)"
    panel.allowedContentTypes = [.image]
    guard panel.runModal() == .OK, let url = panel.url else { return }
    Task { if await perform(["op": "set_picture", "game": game.slug, "source": url.path], text: nil, slug: nil) != nil { objectWillChange.send() } }
  }

  func openWorkFolder(for game: GameEntry) {
    Task { await perform(["op": "open_work", "game": game.slug], text: nil, slug: nil) }
  }

  @discardableResult
  private func perform(_ payload: [String: Any], text: String?, slug: String?) async -> ActionResult? {
    if dry {
      asked.append("\(payload["op"] ?? "") \(payload["game"] ?? "")")
      return ActionResult(ok: true, message: nil, error: nil, url: nil, text: nil)
    }
    let mine = text != nil && !isBusy
    if mine, let text { begin(text, slug: slug) }
    defer { if mine { end() } }
    do {
      let result = try await ask(payload) { [weak self] step in
        guard text != nil, let self, self.isBusy, self.busySlug == slug else { return }
        self.busyText = step.message
        self.busyProgress = step.fraction
      }
      guard result.ok else {
        errorMessage = result.error ?? "That did not work."
        return nil
      }
      if text != nil, let message = result.message, !message.isEmpty { toast(message) }
      await refresh(fresh: true)
      return result
    } catch {
      errorMessage = error.localizedDescription
      return nil
    }
  }

  /// One action of tools/launcher.py and its answer.
  private func ask(_ payload: [String: Any], started: (@MainActor @Sendable (Process) -> Void)? = nil, onProgress: @escaping @MainActor @Sendable (StatusEvent) -> Void) async throws -> ActionResult {
    guard let json = try? JSONSerialization.data(withJSONObject: payload), let argument = String(data: json, encoding: .utf8) else { throw LauncherBridgeError.invalidJSONPayload }
    let data = try await Self.runLauncher(repo: repoPath, arguments: ["tools/launcher.py", "--cli-action", argument], started: started, onProgress: onProgress)
    do { return try JSONDecoder().decode(ActionResult.self, from: data) } catch { throw LauncherBridgeError.invalidJSONPayload }
  }

  private func begin(_ text: String, slug: String?) {
    isBusy = true
    busyText = text
    busySlug = slug
    busyProgress = nil
  }

  private func end() {
    isBusy = false
    busyText = nil
    busySlug = nil
    busyProgress = nil
  }

  private func toast(_ message: String) {
    if !dry { AccessibilityNotification.Announcement(message).post() }
    toastTask?.cancel()
    toastMessage = message
    toastTask = Task { [weak self] in
      try? await Task.sleep(for: .seconds(4))
      guard !Task.isCancelled else { return }
      self?.toastMessage = nil
    }
  }

  // MARK: - Detached Process Runner

  private final class LinePipeAccumulator: @unchecked Sendable {
    private let lock = NSLock()
    private var buffer = Data()
    private var fullData = Data()
    private let onLine: (@Sendable (String) -> Void)?

    init(onLine: (@Sendable (String) -> Void)? = nil) {
      self.onLine = onLine
    }

    func append(_ chunk: Data) {
      guard !chunk.isEmpty else { return }
      var lines: [String] = []
      lock.lock()
      fullData.append(chunk)
      if onLine != nil {
        buffer.append(chunk)
        while let nl = buffer.firstIndex(of: 0x0a) {
          let lineData = buffer.subdata(in: buffer.startIndex..<nl)
          buffer.removeSubrange(buffer.startIndex...nl)
          if let s = String(data: lineData, encoding: .utf8) {
            lines.append(s)
          }
        }
      }
      lock.unlock()
      for line in lines {
        onLine?(line)
      }
    }

    func finish() -> Data {
      var trailing: String?
      lock.lock()
      if onLine != nil, !buffer.isEmpty {
        trailing = String(data: buffer, encoding: .utf8)
        buffer.removeAll()
      }
      let out = fullData
      lock.unlock()
      if let trailing, !trailing.isEmpty {
        onLine?(trailing)
      }
      return out
    }
  }

  nonisolated private static func runLauncher(
    repo: String,
    arguments: [String],
    started: (@MainActor @Sendable (Process) -> Void)? = nil,
    onProgress: (@MainActor @Sendable (StatusEvent) -> Void)? = nil
  ) async throws -> Data {
    guard let python = resolvePythonPath() else {
      throw LauncherBridgeError.pythonNotFound
    }
    let scriptPath = URL(fileURLWithPath: repo).appendingPathComponent("tools/launcher.py").path
    guard FileManager.default.fileExists(atPath: scriptPath) else {
      throw LauncherBridgeError.launcherScriptMissing(scriptPath)
    }

    let (status, outData, errData) = try await withCheckedThrowingContinuation {
      (continuation: CheckedContinuation<(Int32, Data, Data), Error>) in
      let proc = Process()
      proc.executableURL = URL(fileURLWithPath: python)
      proc.arguments = arguments
      proc.currentDirectoryURL = URL(fileURLWithPath: repo)

      var env = ProcessInfo.processInfo.environment
      env["PYTHONUNBUFFERED"] = "1"
      proc.environment = env

      let stdoutPipe = Pipe()
      let stderrPipe = Pipe()
      proc.standardOutput = stdoutPipe
      proc.standardError = stderrPipe

      let outAcc = LinePipeAccumulator()
      let errAcc = LinePipeAccumulator { rawLine in
        guard let onProgress else { return }
        let line = rawLine.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !line.isEmpty else { return }
        if line.hasPrefix("NXR_STATUS:") {
          let jsonText = String(line.dropFirst("NXR_STATUS:".count))
            .trimmingCharacters(in: .whitespaces)
          if let data = jsonText.data(using: .utf8),
             let event = try? JSONDecoder().decode(StatusEvent.self, from: data) {
            Task { @MainActor in
              onProgress(event)
            }
          }
        }
      }

      stdoutPipe.fileHandleForReading.readabilityHandler = { fh in
        let chunk = fh.availableData
        if chunk.isEmpty {
          fh.readabilityHandler = nil
        } else {
          outAcc.append(chunk)
        }
      }
      stderrPipe.fileHandleForReading.readabilityHandler = { fh in
        let chunk = fh.availableData
        if chunk.isEmpty {
          fh.readabilityHandler = nil
        } else {
          errAcc.append(chunk)
        }
      }

      proc.terminationHandler = { finished in
        stdoutPipe.fileHandleForReading.readabilityHandler = nil
        stderrPipe.fileHandleForReading.readabilityHandler = nil
        outAcc.append(stdoutPipe.fileHandleForReading.readDataToEndOfFile())
        errAcc.append(stderrPipe.fileHandleForReading.readDataToEndOfFile())
        let finalOut = outAcc.finish()
        let finalErr = errAcc.finish()
        continuation.resume(returning: (finished.terminationStatus, finalOut, finalErr))
      }

      do {
        try proc.run()
        if let started { Task { @MainActor in started(proc) } }
      } catch {
        stdoutPipe.fileHandleForReading.readabilityHandler = nil
        stderrPipe.fileHandleForReading.readabilityHandler = nil
        continuation.resume(throwing: error)
      }
    }

    // If stdout has a JSON object (even on non-zero exit for --cli-action errors), return it.
    let trimmedOut = String(data: outData, encoding: .utf8)?
      .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    if trimmedOut.hasPrefix("{") || trimmedOut.hasPrefix("[") {
      return Data(trimmedOut.utf8)
    }

    if status != 0 {
      let errText = String(data: errData, encoding: .utf8) ?? ""
      let detail = errText.isEmpty ? trimmedOut : errText
      throw LauncherBridgeError.processFailed(status, detail)
    }

    return outData
  }
}
