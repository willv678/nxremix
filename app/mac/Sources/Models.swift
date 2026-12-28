import Foundation

/// What `python3 tools/launcher.py --dump-state` prints.
struct DumpState: Codable, Sendable {
  let repo: String
  let games: [GameEntry]
}

/// What `python3 tools/nxremix.py setup --json` prints: what this Mac still needs.
struct SetupState: Codable, Equatable, Sendable {
  struct Check: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let name: String
    let ok: Bool
    let why: String
    let byHand: String
    enum CodingKeys: String, CodingKey { case id, name, ok, why; case byHand = "by_hand" }
  }

  let ready: Bool
  let checks: [Check]
  let notes: [String]
  let keys: Bool
  var missing: [Check] { checks.filter { !$0.ok } }
}

/// One game on the shelf, with its settings as the recipe offers them (tools/game_settings.py).
struct GameEntry: Codable, Identifiable, Equatable, Sendable {
  let slug: String
  let title: String
  let recipeStatus: String?
  let app: String
  let appFound: Bool
  let iconPath: String?
  let runningPid: Int?
  let tagline: String
  let saveNote: String
  let lastPlayed: Double
  let options: [GameOption]
  let modes: [GameMode]?
  let values: [String: String]
  let recommended: [String: String]
  let original: [String: String]
  let status: GameStatus

  var id: String { slug }
  var isRunning: Bool { runningPid != nil }
  var isEarly: Bool { ["draft", "experimental"].contains(recipeStatus?.lowercased() ?? "") }
  /// Runs as it came: no one has made a remaster for it yet.
  var isDraft: Bool { recipeStatus?.lowercased() == "draft" && !options.contains { $0.id == "look" } }
  var isSwitch2: Bool { title.localizedCaseInsensitiveContains("Switch 2") }

  /// The modes as one setting, so keys, the controller and the settings panel treat it like any other.
  var modeOption: GameOption? {
    guard let modes, modes.count > 1 else { return nil }
    return GameOption(id: "mode", label: "Mode", note: "", advanced: false, choices: modes.map { .init(id: $0.id, label: $0.label) })
  }
  /// The settings in sight, in the order the panel shows them.
  var mainOptions: [GameOption] { (modeOption.map { [$0] } ?? []) + options.filter { !$0.advanced } }

  /// The title without the console's name.
  var displayTitle: String {
    title
      .replacingOccurrences(of: " (Switch 2)", with: "")
      .replacingOccurrences(of: " – Nintendo Switch 2 Edition", with: "")
      .trimmingCharacters(in: .whitespaces)
  }

  /// For under a cover: without a series name that would push the rest out of sight.
  var shortTitle: String { displayTitle.replacingOccurrences(of: "The Legend of Zelda: ", with: "") }

  /// What stops this game from starting, in plain words; nil when it is ready.
  var blocker: String? {
    if !appFound { return "This game is not on your Mac yet." }
    if !status.hostFound { return "A part this game needs is missing." }
    if !status.problems.isEmpty { return "This game needs attention before it can start." }
    return nil
  }

  enum CodingKeys: String, CodingKey {
    case slug, title, app, status, options, modes, values, recommended, original, tagline
    case recipeStatus = "recipe_status"
    case appFound = "app_found"
    case iconPath = "icon_path"
    case runningPid = "running_pid"
    case saveNote = "save_note"
    case lastPlayed = "last_played"
  }
}

/// Quality, Normal or Performance: one choice that sets several settings (tools/game_settings.py `modes`).
struct GameMode: Codable, Identifiable, Equatable, Sendable {
  let id: String
  let label: String
  let values: [String: String]
}

/// One setting with its choices.
struct GameOption: Codable, Identifiable, Equatable, Sendable {
  struct Choice: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let label: String
  }

  let id: String
  let label: String
  let note: String
  let advanced: Bool
  let choices: [Choice]
}

struct GameStatus: Codable, Equatable, Sendable {
  let hostFound: Bool
  let problems: [String]

  enum CodingKeys: String, CodingKey {
    case problems
    case hostFound = "host_found"
  }
}

/// What `python3 tools/launcher.py --cli-action <json>` prints.
struct ActionResult: Codable, Sendable {
  let ok: Bool
  let message: String?
  let error: String?
  let url: String?
  let text: String?
}
