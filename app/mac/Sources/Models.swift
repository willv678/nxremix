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
  let heroPath: String?
  let runningPid: Int?
  let tagline: String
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
  /// The title without the console's name.
  var displayTitle: String {
    title
      .replacingOccurrences(of: " (Switch 2)", with: "")
      .replacingOccurrences(of: " – Nintendo Switch 2 Edition", with: "")
      .trimmingCharacters(in: .whitespaces)
  }

  /// "Fire Emblem: Three Houses" is a series and a name; most titles are only a name.
  var titleParts: (series: String?, name: String) {
    guard let colon = displayTitle.range(of: ": ") else { return (nil, displayTitle) }
    return (String(displayTitle[..<colon.lowerBound]), String(displayTitle[colon.upperBound...]))
  }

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
    case heroPath = "hero_path"
    case runningPid = "running_pid"
    case lastPlayed = "last_played"
  }
}

/// Quality, Normal or Performance: one choice that sets several settings (tools/game_settings.py `modes`).
struct GameMode: Codable, Identifiable, Equatable, Sendable {
  let id: String
  let label: String
  let values: [String: String]
  let base: String?   // the mode a player's own mix started from
}

/// One setting with its choices.
struct GameOption: Codable, Identifiable, Equatable, Sendable {
  struct Choice: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let label: String
    var note: String? = nil   // one line on what it is, shown while it is chosen
  }

  let id: String
  let label: String
  let note: String
  let advanced: Bool
  var group: String? = nil   // the heading it is listed under
  let choices: [Choice]

  /// The choice that means On, for a setting that is only on or off.
  var onChoice: String? { choices.count == 2 ? choices.first { $0.label == "On" }?.id : nil }
}

struct GameStatus: Codable, Equatable, Sendable {
  let hostFound: Bool
  let problems: [String]
  /// Why the game cannot start and what to do, for the player; the button for that; and what only someone who helps needs (tools/launcher.py `why_not`).
  var why: String? = nil
  var fix: String? = nil
  var details: String? = nil

  enum CodingKeys: String, CodingKey {
    case problems, why, fix, details
    case hostFound = "host_found"
  }
}

/// A game that is being added, and how far it is.
struct Adding: Equatable {
  var text: String
  var progress: Double? = nil
  var game: String? = nil   // its slug, when it is one that can be on the shelf already
  var stopping = false
}

/// A line of progress from tools/launcher.py.
struct StatusEvent: Decodable, Sendable {
  let message: String
  let fraction: Double?
  let game: String?
}

/// What `python3 tools/launcher.py --cli-action <json>` prints.
struct ActionResult: Codable, Sendable {
  let ok: Bool
  let message: String?
  let error: String?
  let url: String?
  let text: String?
  var pid: Int? = nil   // of the game that was started
  var cancelled: Bool? = nil
}
