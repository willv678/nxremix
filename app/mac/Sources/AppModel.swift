import AppKit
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

  static func appIcon() -> NSImage? {
    NSImage(named: "AppIcon") ?? NSApp.applicationIconImage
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
  @Published private(set) var games: [GameEntry] = []
  @Published var selectedSlug: String?
  @Published var draftPrefs: GamePrefs = .default
  @Published var selectedProfileName: String = "Recommended"
  @Published var showAllDevPresets: Bool = false

  @Published private(set) var isRefreshing: Bool = false
  @Published private(set) var isBusy: Bool = false
  @Published private(set) var busyLabel: String?
  @Published private(set) var busyDetail: String?
  @Published private(set) var busyProgress: Double?
  @Published private(set) var hasLoadedOnce: Bool = false

  @Published var toastMessage: String?
  @Published var errorMessage: String?

  private static let lastGameKey = "lastGame"
  let repoPath: String
  private var pollTask: Task<Void, Never>?
  private var toastTask: Task<Void, Never>?

  init() {
    self.repoPath = Self.resolveRepoPath()
  }

  var selectedGame: GameEntry? {
    guard let slug = selectedSlug else { return nil }
    return games.first { $0.slug == slug }
  }

  var anyRunningGame: GameEntry? {
    games.first { $0.isRunning }
  }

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
    Task { await refresh(silent: false) }
    pollTask = Task { [weak self] in
      while !Task.isCancelled {
        try? await Task.sleep(for: .seconds(2))
        guard !Task.isCancelled, let self else { break }
        if !self.isBusy && !self.isRefreshing {
          await self.refresh(silent: true)
        }
      }
    }
  }

  func stopPolling() {
    pollTask?.cancel()
    pollTask = nil
  }

  // MARK: - Selection & Draft Sync

  func selectGame(_ slug: String?) {
    selectedSlug = slug
    guard let slug, let game = games.first(where: { $0.slug == slug }) else { return }
    UserDefaults.standard.set(slug, forKey: Self.lastGameKey)
    syncDraft(from: game)
  }

  func syncDraft(from game: GameEntry) {
    let profileName = game.profiles[game.activeProfile] != nil
      ? game.activeProfile
      : (game.orderedProfileNames.first ?? "Recommended")
    selectedProfileName = profileName
    draftPrefs = game.profiles[profileName] ?? .default
    ensurePresetVisibility(for: game)
  }

  private func ensurePresetVisibility(for game: GameEntry) {
    let inCurated = game.curatedChoices.contains { $0.id == draftPrefs.shaders }
    let inDev = game.devChoices.contains { $0.id == draftPrefs.shaders }
    if !inCurated && inDev {
      showAllDevPresets = true
    }
  }

  func hasUnsavedChanges(for game: GameEntry) -> Bool {
    guard let stored = game.profiles[selectedProfileName] else { return true }
    return draftPrefs != stored
  }

  func needsApply(for game: GameEntry) -> Bool {
    if game.isPlayerApp { return false }  // its choices take effect at the next start, with nothing to build
    if hasUnsavedChanges(for: game) { return true }
    if !game.status.cloneMade { return true }
    if game.status.shaders != draftPrefs.shaders { return true }
    if game.status.res.caseInsensitiveCompare(draftPrefs.res) != .orderedSame { return true }
    if game.status.shadows != draftPrefs.shadows { return true }
    return false
  }

  // MARK: - Bridge Operations

  func refresh(silent: Bool) async {
    if isRefreshing { return }
    if !silent { isRefreshing = true }
    defer { if !silent { isRefreshing = false } }

    do {
      let data = try await Self.runLauncher(
        repo: repoPath,
        arguments: ["tools/launcher.py", "--dump-state"]
      )
      let state = try JSONDecoder().decode(DumpState.self, from: data)
      let previous = selectedGame
      games = state.games

      if !hasLoadedOnce {
        hasLoadedOnce = true
        let last = UserDefaults.standard.string(forKey: Self.lastGameKey)
        if selectedSlug == nil, let first = games.first(where: { $0.slug == last }) ?? games.first {
          selectGame(first.slug)
        }
      } else if let current = selectedSlug,
                let updated = games.first(where: { $0.slug == current }) {
        // Keep user's in-progress form edits intact during silent 2s polls;
        // only clamp profile name if that profile no longer exists.
        // The game's own settings window can change its choices too: follow it unless there are unsaved edits here.
        if updated.profiles[selectedProfileName] == nil
            || (updated.isPlayerApp && previous.map { draftPrefs == $0.profiles[selectedProfileName] && $0 != updated } == true) {
          syncDraft(from: updated)
        }
      } else if selectedSlug != nil {
        selectedSlug = games.first?.slug
        if let g = selectedGame { syncDraft(from: g) }
      }
    } catch {
      if !silent {
        errorMessage = error.localizedDescription
      }
    }
  }

  func play(game: GameEntry) {
    Task {
      await performAction(
        busyText: "Launching \(game.title)…",
        payload: [
          "op": "play",
          "game": game.slug,
          "profile": selectedProfileName,
          "want": draftPrefs.cliDictionary,
        ],
        resyncDraft: true
      )
    }
  }

  func apply(game: GameEntry) {
    Task {
      await performAction(
        busyText: "Applying settings…",
        payload: [
          "op": "apply",
          "game": game.slug,
          "profile": selectedProfileName,
          "want": draftPrefs.cliDictionary,
        ],
        resyncDraft: true
      )
    }
  }

  func stop(game: GameEntry) {
    Task {
      await performAction(
        busyText: "Stopping \(game.title)…",
        payload: [
          "op": "stop",
          "game": game.slug,
        ],
        resyncDraft: false
      )
    }
  }

  func buildHost(for game: GameEntry, appPoolMB: Int = 6144) {
    Task {
      await performAction(
        busyText: "Rebuilding \(appPoolMB) MiB host for \(game.title)…",
        payload: [
          "op": "build_host",
          "game": game.slug,
          "app_pool_mb": appPoolMB,
        ],
        resyncDraft: false
      )
    }
  }

  func importGame(source: URL, name: String? = nil) {
    Task {
      var payload: [String: Any] = [
        "op": "import_game",
        "source": source.path,
      ]
      if let name, !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        payload["name"] = name.trimmingCharacters(in: .whitespacesAndNewlines)
      }
      await performAction(
        busyText: "Importing \(source.lastPathComponent) via nxnative…",
        payload: payload,
        resyncDraft: true
      )
    }
  }

  func selectProfile(_ name: String, for game: GameEntry) {
    selectedProfileName = name
    if let prefs = game.profiles[name] {
      draftPrefs = prefs
      ensurePresetVisibility(for: game)
    }
    Task {
      await performAction(
        busyText: nil,
        payload: [
          "op": "set_profile",
          "game": game.slug,
          "name": name,
        ],
        resyncDraft: true
      )
    }
  }

  func saveProfile(name: String, for game: GameEntry) {
    let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return }
    Task {
      let result = await performAction(
        busyText: "Saving profile…",
        payload: [
          "op": "save_profile",
          "game": game.slug,
          "name": trimmed,
          "want": draftPrefs.cliDictionary,
        ],
        resyncDraft: true
      )
      if result?.ok == true {
        selectedProfileName = trimmed
      }
    }
  }

  func deleteProfile(name: String, for game: GameEntry) {
    Task {
      await performAction(
        busyText: "Deleting profile…",
        payload: [
          "op": "delete_profile",
          "game": game.slug,
          "name": name,
        ],
        resyncDraft: true
      )
    }
  }

  func openStudio(for game: GameEntry) {
    Task {
      let result = await performAction(
        busyText: "Opening Texture Studio…",
        payload: [
          "op": "open_studio",
          "game": game.slug,
          "open_browser": false,
        ],
        resyncDraft: false
      )
      guard let result, result.ok else { return }
      let rawURL = (result.url?.isEmpty == false ? result.url! : nil)
        ?? "http://127.0.0.1:8765/#game=\(game.slug)"
      if let targetURL = URL(string: rawURL) {
        NSWorkspace.shared.open(targetURL)
      }
    }
  }

  func openWorkFolder(for game: GameEntry) {
    Task {
      await performAction(
        busyText: nil,
        payload: [
          "op": "open_work",
          "game": game.slug,
        ],
        resyncDraft: false
      )
    }
  }

  // MARK: - Action Execution

  @discardableResult
  private func performAction(
    busyText: String?,
    payload: [String: Any],
    resyncDraft: Bool
  ) async -> ActionResult? {
    guard let jsonData = try? JSONSerialization.data(withJSONObject: payload),
          let jsonString = String(data: jsonData, encoding: .utf8) else {
      errorMessage = LauncherBridgeError.invalidJSONPayload.localizedDescription
      return nil
    }

    isBusy = true
    busyLabel = busyText
    busyDetail = nil
    busyProgress = nil
    defer {
      isBusy = false
      busyLabel = nil
      busyDetail = nil
      busyProgress = nil
    }

    do {
      let data = try await Self.runLauncher(
        repo: repoPath,
        arguments: ["tools/launcher.py", "--cli-action", jsonString]
      ) { [weak self] message, fraction in
        self?.busyDetail = message
        self?.busyProgress = fraction
      }
      let result = try JSONDecoder().decode(ActionResult.self, from: data)
      if result.ok {
        if let msg = result.message, !msg.isEmpty {
          showToast(msg)
        }
        await refresh(silent: true)
        if resyncDraft, let game = selectedGame {
          syncDraft(from: game)
        }
        return result
      } else {
        errorMessage = result.error ?? "Action failed."
        return nil
      }
    } catch {
      errorMessage = error.localizedDescription
      return nil
    }
  }

  private func showToast(_ message: String) {
    toastTask?.cancel()
    toastMessage = message
    toastTask = Task { [weak self] in
      try? await Task.sleep(for: .seconds(3.5))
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
