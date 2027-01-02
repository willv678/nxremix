import Foundation

/// What a downloaded app brings along: its tools, its own Python and the recipes, in one archive (tools/bundle_mac.py). It is unpacked
/// on the first start and after each update. An app built from a checkout has none and uses that checkout.
enum Brought {
  static let archive = Bundle.main.url(forResource: "payload.tar", withExtension: "xz")
  static let place = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("NXRemaster")
  static var python: String { place.appendingPathComponent("python/bin/python3").path }
  static var repo: String { place.appendingPathComponent("nx-remix").path }

  /// Another version than the one in the app is there, or none.
  static var isStale: Bool {
    guard archive != nil, let id = Bundle.main.url(forResource: "payload", withExtension: "id").flatMap({ try? String(contentsOf: $0, encoding: .utf8) }) else { return false }
    struct Info: Decodable { let id: String }
    let there = (try? Data(contentsOf: place.appendingPathComponent("bundle.json"))).flatMap { try? JSONDecoder().decode(Info.self, from: $0) }
    return there?.id != id.trimmingCharacters(in: .whitespacesAndNewlines)
  }

  /// Takes some seconds. Nil when it worked, else what went wrong.
  static func unpack() async -> String? {
    guard let archive else { return nil }
    return await Task.detached {
      let fm = FileManager.default
      let parts = place.deletingLastPathComponent().appendingPathComponent("NXRemaster.new"), new = parts.appendingPathComponent("NXRemaster")
      do {
        try? fm.removeItem(at: parts)
        try fm.createDirectory(at: parts, withIntermediateDirectories: true)
        try run("/usr/bin/tar", ["-xJf", archive.path, "-C", parts.path])
        try run(new.appendingPathComponent("python/bin/python3").path, [new.appendingPathComponent("nx-remix/tools/unpack.py").path, new.path, place.path])
        try? fm.removeItem(at: parts)
        return nil
      } catch { try? fm.removeItem(at: parts); return error.localizedDescription }
    }.value
  }

  private static func run(_ tool: String, _ arguments: [String]) throws {
    let p = Process(), said = Pipe()
    p.executableURL = URL(fileURLWithPath: tool); p.arguments = arguments; p.standardOutput = FileHandle.nullDevice; p.standardError = said
    try p.run()
    let text = String(decoding: said.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
    p.waitUntilExit()
    if p.terminationStatus != 0 {
      let last = text.split(separator: "\n").last.map(String.init) ?? "error \(p.terminationStatus)"
      throw NSError(domain: "NXRemaster", code: 1, userInfo: [NSLocalizedDescriptionKey: last])
    }
  }
}
