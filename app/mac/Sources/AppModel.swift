import AppKit
import Combine
import CoreImage
import Foundation

/// Caches game icon images on the main actor so grid scrolling stays smooth.
@MainActor
enum IconCache {
  private static var cache: [String: NSImage] = [:]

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

  private static var soft: [String: NSImage] = [:]

  /// The art as a small, strongly blurred picture for the background: drawn once, so it costs nothing while moving around.
  static func backdrop(for game: GameEntry) -> NSImage? {
    if let hit = soft[game.slug] { return hit }
    guard let art = image(for: game), let cg = art.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return nil }
    let source = CIImage(cgImage: cg), scale = 256 / max(1, source.extent.width)
    let small = source.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
    let area = small.extent.insetBy(dx: 16, dy: 16)   // without the icon's rounded, see-through corners
    let blurred = small.cropped(to: area).clampedToExtent().applyingGaussianBlur(sigma: 16).cropped(to: area)
    guard let out = CIContext().createCGImage(blurred, from: area) else { return nil }
    let result = NSImage(cgImage: out, size: area.size)
    soft[game.slug] = result
    return result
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
      return "Could not find Python 3 at /opt/homebrew/bin/python3, /usr/local/bin/python3, or /usr/bin/python3."
    case .launcherScriptMissing(let path):
      return "Could not find NXRemaster launcher script at \(path)."
    case .invalidJSONPayload:
      return "Failed to encode action payload for launcher.py."
    case .processFailed(let code, let detail):
      let clean = detail.trimmingCharacters(in: .whitespacesAndNewlines)
      if clean.contains("Metal Toolchain") || (clean.contains("metallib") && clean.contains("exit status 72")) {
        return "Shader rebuild requires Xcode's Metal Toolchain.\n\nRun in Terminal:\nxcodebuild -downloadComponent MetalToolchain\n\nDetails:\n\(clean)"
      }
      return clean.isEmpty ? "launcher.py exited with status \(code)." : clean
    }
  }
}

/// Main application state and async bridge to `tools/launcher.py`.
@MainActor
final class AppModel: ObservableObject {
  /// Last played first, then by title.
  @Published private(set) var games: [GameEntry] = []
  @Published var focusedSlug: String?
  @Published var showSettings = false
  /// The settings row that keys and the controller act on.
  @Published var focusedRow = 0
  /// Choices made here that the next refresh has not confirmed yet.
  @Published private var pending: [String: [String: String]] = [:]

  @Published private(set) var isBusy = false
  @Published private(set) var busySlug: String?
  @Published private(set) var busyText: String?
  @Published private(set) var busyProgress: Double?
  @Published private(set) var hasLoadedOnce = false

  /// nil until it was checked.
  @Published private(set) var setup: SetupState?
  /// Games there is a remaster for that are not on this Mac.
  @Published private(set) var others: [String] = []

  @Published var toastMessage: String?
  @Published var errorMessage: String?
  @Published var confirmingClose = false

  let repoPath: String
  private var isRefreshing = false
  private var pollTask: Task<Void, Never>?
  private var toastTask: Task<Void, Never>?
  private var saveTask: Task<Void, Never>?

  init() {
    self.repoPath = Self.resolveRepoPath()
  }

  var focused: GameEntry? { games.first { $0.slug == focusedSlug } ?? games.first }

  // MARK: - Path & Toolchain Discovery

  nonisolated static func resolveRepoPath() -> String {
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
    guard pollTask == nil else { return }
    Task { await checkSetup() }
    pollTask = Task { [weak self] in
      while !Task.isCancelled {
        guard let self else { break }
        if !self.isBusy { await self.refresh() }
        try? await Task.sleep(for: .seconds(2))
      }
    }
  }

  func stopPolling() {
    pollTask?.cancel()
    pollTask = nil
  }

  func refresh() async {
    if isRefreshing { return }
    isRefreshing = true
    defer { isRefreshing = false }
    do {
      let data = try await Self.runLauncher(repo: repoPath, arguments: ["tools/launcher.py", "--dump-state"])
      show(try JSONDecoder().decode(DumpState.self, from: data).games)
    } catch {
      if !hasLoadedOnce { errorMessage = error.localizedDescription }   // later polls try again by themselves
    }
    hasLoadedOnce = true
  }

  func checkSetup() async {
    if ProcessInfo.processInfo.environment["NXR_SETUP"] != nil { return }   // a drawn screen, not this Mac
    guard let data = try? await Self.runLauncher(repo: repoPath, arguments: ["tools/nxremix.py", "setup", "--json"]) else { return }
    setup = try? JSONDecoder().decode(SetupState.self, from: data)
  }

  func show(setup state: SetupState) { setup = state }

  func openSetup() { Task { await perform(["op": "open_setup"], text: nil, slug: nil) } }

  func addKeys(source: URL) {
    Task { if await perform(["op": "set_keys", "source": source.path], text: nil, slug: nil) != nil { await checkSetup() } }
  }

  func show(_ list: [GameEntry]) {
    let missing = list.filter { !$0.appFound && !$0.isRunning }.map(\.displayTitle).sorted()
    if missing != others { others = missing }
    let sorted = list.filter { $0.appFound || $0.isRunning }.sorted {
      $0.lastPlayed != $1.lastPlayed ? $0.lastPlayed > $1.lastPlayed
        : $0.isEarly != $1.isEarly ? !$0.isEarly
        : $0.displayTitle.localizedCaseInsensitiveCompare($1.displayTitle) == .orderedAscending
    }
    if sorted != games { games = sorted }
    if focusedSlug == nil || !games.contains(where: { $0.slug == focusedSlug }) { focusedSlug = games.first?.slug }
    hasLoadedOnce = true
  }

  // MARK: - Moving around

  enum Move { case left, right, up, down, confirm, settings, back }

  func move(_ m: Move) {
    // A controller answers the two dialogs as well: confirm is their main button.
    if errorMessage != nil { if m == .confirm || m == .back { errorMessage = nil }; return }
    guard let game = focused else { return }
    if confirmingClose {
      if m == .confirm || m == .back { confirmingClose = false }
      if m == .confirm { close(game) }
      return
    }
    if showSettings {
      let rows = game.options.filter { !$0.advanced }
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
      }
      return
    }
    let at = games.firstIndex { $0.slug == game.slug } ?? 0
    switch m {
    case .left: focusedSlug = games[max(0, at - 1)].slug
    case .right: focusedSlug = games[min(games.count - 1, at + 1)].slug
    case .confirm: if game.isRunning { confirmingClose = true } else { play(game) }
    case .settings, .up: openSettings()
    case .down, .back: break
    }
  }

  func openSettings() {
    focusedRow = 0
    showSettings = true
  }

  // MARK: - Settings

  func value(_ option: GameOption, of game: GameEntry) -> String {
    pending[game.slug]?[option.id] ?? game.values[option.id] ?? option.choices.first?.id ?? ""
  }

  func current(_ game: GameEntry) -> [String: String] {
    game.values.merging(pending[game.slug] ?? [:]) { _, new in new }
  }

  func set(_ option: GameOption, to choice: String, for game: GameEntry) { set([option.id: choice], for: game) }

  /// Shows the choice at once and saves it a moment later, so several quick changes are one save.
  func set(_ choices: [String: String], for game: GameEntry) {
    pending[game.slug, default: [:]].merge(choices) { _, new in new }
    saveTask?.cancel()
    saveTask = Task { [weak self] in
      try? await Task.sleep(for: .milliseconds(250))
      guard !Task.isCancelled else { return }
      await self?.save()
    }
  }

  private func save() async {
    for (slug, choices) in pending {
      if await perform(["op": "set_options", "game": slug, "options": choices], text: nil, slug: nil) == nil {
        pending[slug] = nil   // show what is really saved
      } else if pending[slug] == choices {
        pending[slug] = nil
      }
    }
  }

  // MARK: - Actions

  func play(_ game: GameEntry) {
    guard !isBusy, !game.isRunning, game.blocker == nil else { return }
    if let other = games.first(where: \.isRunning) {
      errorMessage = "\(other.displayTitle) is still open. Close it first."
      return
    }
    showSettings = false
    saveTask?.cancel()
    Task {
      await save()
      await perform(["op": "start", "game": game.slug], text: "Starting \(game.displayTitle)…", slug: game.slug)
    }
  }

  func close(_ game: GameEntry) {
    Task { await perform(["op": "stop", "game": game.slug], text: "Closing \(game.displayTitle)…", slug: game.slug) }
  }

  func importGame(source: URL) {
    guard !isBusy else { return }
    Task {
      let before = Set(games.map(\.slug))
      guard await perform(["op": "import_game", "source": source.path], text: "Adding \(source.lastPathComponent)…", slug: nil) != nil else { return }
      if let new = games.first(where: { !before.contains($0.slug) }) { focusedSlug = new.slug }
    }
  }

  func openStudio(for game: GameEntry) {
    Task {
      guard let result = await perform(["op": "open_studio", "game": game.slug, "open_browser": false], text: nil, slug: nil),
            let url = result.url.flatMap(URL.init(string:)) else { return }
      NSWorkspace.shared.open(url)
    }
  }

  func openWorkFolder(for game: GameEntry) {
    Task { await perform(["op": "open_work", "game": game.slug], text: nil, slug: nil) }
  }

  @discardableResult
  private func perform(_ payload: [String: Any], text: String?, slug: String?) async -> ActionResult? {
    guard let json = try? JSONSerialization.data(withJSONObject: payload), let argument = String(data: json, encoding: .utf8) else {
      errorMessage = LauncherBridgeError.invalidJSONPayload.localizedDescription
      return nil
    }
    if text != nil {
      isBusy = true
      busyText = text
      busySlug = slug
      busyProgress = nil
    }
    defer {
      if text != nil {
        isBusy = false
        busyText = nil
        busySlug = nil
        busyProgress = nil
      }
    }
    do {
      let data = try await Self.runLauncher(repo: repoPath, arguments: ["tools/launcher.py", "--cli-action", argument]) { [weak self] message, fraction in
        guard text != nil else { return }
        self?.busyText = message
        self?.busyProgress = fraction
      }
      let result = try JSONDecoder().decode(ActionResult.self, from: data)
      guard result.ok else {
        errorMessage = result.error ?? "That did not work."
        return nil
      }
      if text != nil, let message = result.message, !message.isEmpty { toast(message) }
      await refresh()
      return result
    } catch {
      errorMessage = error.localizedDescription
      return nil
    }
  }

  private func toast(_ message: String) {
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

  private struct StatusEvent: Decodable {
    let message: String
    let fraction: Double?
  }

  nonisolated private static func runLauncher(
    repo: String,
    arguments: [String],
    onProgress: (@MainActor @Sendable (String, Double?) -> Void)? = nil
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
              onProgress(event.message, event.fraction)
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
