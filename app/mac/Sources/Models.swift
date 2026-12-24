import Foundation

/// Top-level JSON payload from `python3 tools/launcher.py --dump-state`.
struct DumpState: Codable, Sendable {
  let repo: String
  let games: [GameEntry]
}

/// One remixed game recipe discovered under `recipes/`.
struct GameEntry: Codable, Identifiable, Equatable, Hashable, Sendable {
  let slug: String
  let title: String
  let rawName: String
  let titleId: String?
  let engine: String?
  let recipeStatus: String?
  let app: String
  let appFound: Bool
  let iconPath: String?
  let work: String
  let runningPid: Int?
  let activeProfile: String
  let profiles: [String: GamePrefs]
  let curatedChoices: [ShaderChoice]
  let devChoices: [ShaderChoice]
  let resChoices: [String]
  let shadowChoices: [String]
  let hasClouds: Bool
  let hasGrassDist: Bool
  let hasGrass: Bool?
  let hasUpscale: Bool?
  let hasFps120: Bool?
  /// Choices of a game that is one finished app (`tools/player_app.py`); nil for a game run in the sandbox.
  let options: [GameOption]?
  let summary: String?
  let comparisons: [Comparison]?
  let status: GameStatus

  var id: String { slug }
  var isPlayerApp: Bool { options != nil }
  var isRunning: Bool { runningPid != nil }

  /// True for Nintendo Switch 2 titles / Switch 2 Editions (title IDs starting with `04`).
  var isSwitch2: Bool {
    if let tid = titleId, tid.hasPrefix("04") { return true }
    return title.localizedCaseInsensitiveContains("Switch 2")
  }

  /// Clean title for the library grid without redundant `(Switch 2)` suffix once badged.
  var displayTitle: String {
    guard isSwitch2 else { return title }
    return title
      .replacingOccurrences(of: " (Switch 2)", with: "")
      .replacingOccurrences(of: " – Nintendo Switch 2 Edition", with: "")
      .trimmingCharacters(in: .whitespaces)
  }

  var hasIssues: Bool {
    !status.problems.isEmpty || !appFound || !status.hostFound
  }

  /// Extracts a trailing version string such as "1.2.0" when `rawName` extends `title`.
  var versionLabel: String? {
    guard rawName.count > title.count,
          rawName.lowercased().hasPrefix(title.lowercased()) else {
      return nil
    }
    let suffix = String(rawName.dropFirst(title.count)).trimmingCharacters(in: .whitespaces)
    return suffix.isEmpty ? nil : suffix
  }

  /// Profiles that every player has; `Current` is a choice that has no name yet.
  static let builtinProfiles = ["Recommended", "Original Look", "Current"]

  /// What the recipe's status means for somebody who wants to play.
  var statusLabel: String? {
    switch recipeStatus?.lowercased() {
    case "verified": return "Ready"
    case "playable": return "Playable"
    case "experimental": return "Experimental"
    case "draft": return "Early Work"
    default: return nil
    }
  }

  var isEarly: Bool { ["draft", "experimental"].contains(recipeStatus?.lowercased() ?? "") }

  /// Profile names ordered with "Recommended" first, then alphabetically.
  var orderedProfileNames: [String] {
    profiles.keys.sorted { a, b in
      let order = Self.builtinProfiles
      let ia = order.firstIndex(of: a) ?? order.count, ib = order.firstIndex(of: b) ?? order.count
      if ia != ib { return ia < ib }
      return a.localizedCaseInsensitiveCompare(b) == .orderedAscending
    }
  }

  /// Concise one-line summary of the currently applied game state.
  var appliedSummary: String {
    if let summary, !summary.isEmpty { return summary }
    var parts: [String] = []
    if !status.res.isEmpty {
      parts.append(GamePrefs.displayRes(status.res))
    }
    if !status.shadows.isEmpty {
      parts.append("Shadows \(status.shadows)")
    }
    if let overrides = status.cacheOverrides, overrides > 0 {
      parts.append("\(overrides) textures")
    }
    if parts.isEmpty {
      return appFound ? "Ready to configure" : "App not found"
    }
    return parts.joined(separator: " · ")
  }

  enum CodingKeys: String, CodingKey {
    case slug, title, app, work, profiles, status, engine, options, summary, comparisons
    case rawName = "raw_name"
    case titleId = "title_id"
    case recipeStatus = "recipe_status"
    case appFound = "app_found"
    case iconPath = "icon_path"
    case runningPid = "running_pid"
    case activeProfile = "active_profile"
    case curatedChoices = "curated_choices"
    case devChoices = "dev_choices"
    case resChoices = "res_choices"
    case shadowChoices = "shadow_choices"
    case hasClouds = "has_clouds"
    case hasGrassDist = "has_grass_dist"
    case hasGrass = "has_grass"
    case hasUpscale = "has_upscale"
    case hasFps120 = "has_fps120"
  }
}

/// Pictures of one place before and after, kept in the game's work folder.
struct Comparison: Codable, Equatable, Hashable, Sendable {
  let title: String
  let before: String
  let after: String
}

/// One setting a recipe offers, with its values, as `settings.json` lists it.
struct GameOption: Codable, Identifiable, Equatable, Hashable, Sendable {
  struct Choice: Codable, Identifiable, Equatable, Hashable, Sendable {
    let id: String
    let label: String
  }

  let id: String
  let label: String
  let note: String
  let advanced: Bool
  let choices: [Choice]
}

/// Shader preset choice for either the curated list or all developer presets.
struct ShaderChoice: Codable, Identifiable, Equatable, Hashable, Sendable {
  let id: String
  let label: String
  let built: Bool
  let hasGrass: Bool

  /// Removes redundant bracketed unbuilt notices so the UI can show a clean badge instead.
  var cleanLabel: String {
    label
      .replacingOccurrences(of: " [unbuilt — needs Metal Toolchain]", with: "")
      .replacingOccurrences(of: " [unbuilt]", with: "")
      .trimmingCharacters(in: .whitespaces)
  }

  enum CodingKeys: String, CodingKey {
    case id, label, built
    case hasGrass = "has_grass"
  }
}

/// Editable launcher preferences for a game profile.
struct GamePrefs: Codable, Equatable, Hashable, Sendable {
  var shaders: String
  var res: String
  var shadows: String
  var clouds: Bool
  var grassDist: Bool
  var upscale: Bool
  var fps: Bool
  var audio: Bool
  var grass: Bool
  var frameGen: String
  /// Values of `GameEntry.options` by option id; empty for a game run in the sandbox.
  var options: [String: String] = [:]

  static let `default` = GamePrefs(
    shaders: "stock",
    res: "1080p",
    shadows: "1024",
    clouds: false,
    grassDist: true,
    upscale: true,
    fps: false,
    audio: true,
    grass: false,
    frameGen: "off"
  )

  /// Dictionary representation matching the `--cli-action` `want` payload.
  var cliDictionary: [String: Any] {
    [
      "shaders": shaders,
      "res": res,
      "shadows": shadows,
      "clouds": clouds,
      "grass_dist": grassDist,
      "upscale": upscale,
      "fps": fps,
      "audio": audio,
      "grass": grass,
      "frame_gen": frameGen,
      "options": options,
    ]
  }

  static func displayRes(_ raw: String) -> String {
    raw.lowercased() == "4k" ? "4K" : raw
  }

  enum CodingKeys: String, CodingKey {
    case shaders, res, shadows, clouds, upscale, fps, audio, grass, options
    case grassDist = "grass_dist"
    case frameGen = "frame_gen"
  }

  init(
    shaders: String,
    res: String,
    shadows: String,
    clouds: Bool,
    grassDist: Bool,
    upscale: Bool,
    fps: Bool,
    audio: Bool,
    grass: Bool,
    frameGen: String = "off"
  ) {
    self.shaders = shaders
    self.res = res
    self.shadows = shadows
    self.clouds = clouds
    self.grassDist = grassDist
    self.upscale = upscale
    self.fps = fps
    self.audio = audio
    self.grass = grass
    self.frameGen = frameGen
  }

  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    shaders = try c.decodeIfPresent(String.self, forKey: .shaders) ?? "stock"
    res = try c.decodeIfPresent(String.self, forKey: .res) ?? "1080p"
    shadows = try c.decodeIfPresent(String.self, forKey: .shadows) ?? "1024"
    clouds = try c.decodeIfPresent(Bool.self, forKey: .clouds) ?? false
    grassDist = try c.decodeIfPresent(Bool.self, forKey: .grassDist) ?? true
    upscale = try c.decodeIfPresent(Bool.self, forKey: .upscale) ?? true
    fps = try c.decodeIfPresent(Bool.self, forKey: .fps) ?? false
    audio = try c.decodeIfPresent(Bool.self, forKey: .audio) ?? true
    grass = try c.decodeIfPresent(Bool.self, forKey: .grass) ?? false
    frameGen = try c.decodeIfPresent(String.self, forKey: .frameGen) ?? "off"
    options = try c.decodeIfPresent([String: String].self, forKey: .options) ?? [:]
  }
}

/// Applied build/patch state reported by `nxremix.py` for a game.
struct GameStatus: Codable, Equatable, Hashable, Sendable {
  let res: String
  let shadows: String
  let cloudsText: String?
  let grassDist: String?
  let shaders: String?
  let shadersBuilt: Int?
  let cacheOverrides: Int?
  let hostFound: Bool
  let cloneMade: Bool
  let problems: [String]

  enum CodingKeys: String, CodingKey {
    case res, shadows, clouds, shaders, problems
    case grassDist = "grass_dist"
    case shadersBuilt = "shaders_built"
    case cacheOverrides = "cache_overrides"
    case hostFound = "host_found"
    case cloneMade = "clone_made"
  }

  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    res = try c.decodeIfPresent(String.self, forKey: .res) ?? ""
    shadows = try c.decodeIfPresent(String.self, forKey: .shadows) ?? ""
    grassDist = try c.decodeIfPresent(String.self, forKey: .grassDist)
    shaders = try c.decodeIfPresent(String.self, forKey: .shaders)
    shadersBuilt = try c.decodeIfPresent(Int.self, forKey: .shadersBuilt)
    cacheOverrides = try c.decodeIfPresent(Int.self, forKey: .cacheOverrides)
    hostFound = try c.decodeIfPresent(Bool.self, forKey: .hostFound) ?? false
    cloneMade = try c.decodeIfPresent(Bool.self, forKey: .cloneMade) ?? false
    problems = try c.decodeIfPresent([String].self, forKey: .problems) ?? []

    if let intVal = try? c.decodeIfPresent(Int.self, forKey: .clouds) {
      cloudsText = "\(intVal)px"
    } else if let boolVal = try? c.decodeIfPresent(Bool.self, forKey: .clouds) {
      cloudsText = boolVal ? "On" : "Off"
    } else if let strVal = try? c.decodeIfPresent(String.self, forKey: .clouds) {
      cloudsText = strVal
    } else {
      cloudsText = nil
    }
  }

  func encode(to encoder: Encoder) throws {
    var c = encoder.container(keyedBy: CodingKeys.self)
    try c.encode(res, forKey: .res)
    try c.encode(shadows, forKey: .shadows)
    try c.encodeIfPresent(cloudsText, forKey: .clouds)
    try c.encodeIfPresent(grassDist, forKey: .grassDist)
    try c.encodeIfPresent(shaders, forKey: .shaders)
    try c.encodeIfPresent(shadersBuilt, forKey: .shadersBuilt)
    try c.encodeIfPresent(cacheOverrides, forKey: .cacheOverrides)
    try c.encode(hostFound, forKey: .hostFound)
    try c.encode(cloneMade, forKey: .cloneMade)
    try c.encode(problems, forKey: .problems)
  }
}

/// JSON response from `python3 tools/launcher.py --cli-action <json>`.
struct ActionResult: Codable, Sendable {
  let ok: Bool
  let message: String?
  let error: String?
  let runningPid: Int?
  let url: String?

  enum CodingKeys: String, CodingKey {
    case ok, message, error, url
    case runningPid = "running_pid"
  }
}
