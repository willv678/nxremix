import AppKit
import SwiftUI

/// `NXR_CLICKS=1` with the variables of `Snapshot`: sends clicks and keys to a window nobody sees and says what they did.
/// The model is a dry one, so nothing is saved and no game starts.
@MainActor
enum Clicks {
  static func run(_ model: AppModel, games: [GameEntry], window make: (AnyView, CGSize) -> NSWindow) -> Bool {
    if model.games.isEmpty { return empty(model, make) }
    let size = CGSize(width: 1180, height: 760), window = make(AnyView(HomeView(model: model)), size)
    var good = true
    func wait(_ s: Double = 0.45) { RunLoop.main.run(until: Date().addingTimeInterval(s)) }
    func expect(_ what: String, _ ok: Bool) { print(ok ? "ok    " : "WRONG ", what); if !ok { good = false } }
    /// Handles what was posted, as the app's own loop would, so the views see it as the current event.
    func pump() { while let e = NSApplication.shared.nextEvent(matching: [.leftMouseDown, .leftMouseUp], until: Date().addingTimeInterval(0.02), inMode: .default, dequeue: true) { window.sendEvent(e) } }
    /// A point as in the picture: from the top left of the window.
    func click(_ x: CGFloat, _ y: CGFloat, count: Int = 1) {
      let at = CGPoint(x: x, y: window.frame.height - y)
      for n in 1...count {
        for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
          if let e = NSEvent.mouseEvent(with: type, location: at, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
                                        eventNumber: 0, clickCount: n, pressure: type == .leftMouseDown ? 1 : 0) { NSApplication.shared.postEvent(e, atStart: false); pump() }
        }
      }
      wait()
    }
    func key(_ code: UInt16, _ text: String) {
      for type in [NSEvent.EventType.keyDown, .keyUp] {
        if let e = NSEvent.keyEvent(with: type, location: .zero, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
                                    characters: text, charactersIgnoringModifiers: text, isARepeat: false, keyCode: code) { window.sendEvent(e) }
      }
      wait()
    }
    let row = window.frame.height - 24 - 32 - 180 * 1.5, first = model.games[0], second = model.games[1]   // about the middle of the upper row
    let buttons: CGFloat = 355
    window.alphaValue = 0            // clicks reach only a window that is on the screen
    window.ignoresMouseEvents = true // the player's own go through it
    window.orderBack(nil)
    window.makeKey()
    wait()
    click(300, row); expect("a click on the second cover chooses it", model.focused?.slug == second.slug)
    click(120, row); expect("a click on the first cover chooses it", model.focused?.slug == first.slug)
    if let mode = model.modeOption(first) {
      click(204, buttons)
      expect("a click on the first mode chooses \(mode.choices[0].label)", model.asked.contains("set_options \(first.slug)"))
    }
    key(124, "\u{F703}"); expect("the right arrow moves on", model.focused?.slug == second.slug)
    key(123, "\u{F702}"); expect("the left arrow moves back", model.focused?.slug == first.slug)
    key(49, " "); expect("Space opens the settings", model.showSettings)
    key(53, "\u{1B}"); expect("Escape closes them", !model.showSettings)
    model.focusedSlug = first.slug; wait()
    click(466, buttons); expect("a click on Settings opens them", model.showSettings)
    let sets = model.asked.count
    click(1100, 380); expect("a click on the first switch changes it", model.asked.count > sets)
    click(456, 268); expect("a click on Done closes them", !model.showSettings)
    click(80, buttons); expect("a click on Play plays (\(model.asked.last ?? "nothing"))", model.asked.last == "start \(first.slug)")
    click(300, row, count: 2); expect("a double click on a cover plays it (\(model.asked.last ?? "nothing"))", model.asked.last == "start \(second.slug)")
    return good
  }

  /// With no games: the empty place opens Add Game.
  private static func empty(_ model: AppModel, _ make: (AnyView, CGSize) -> NSWindow) -> Bool {
    let window = make(AnyView(HomeView(model: model)), CGSize(width: 1180, height: 760))
    window.alphaValue = 0
    window.ignoresMouseEvents = true
    window.orderBack(nil)
    window.makeKey()
    RunLoop.main.run(until: Date().addingTimeInterval(0.4))
    for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
      if let e = NSEvent.mouseEvent(with: type, location: CGPoint(x: 120, y: 300), modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
                                    eventNumber: 0, clickCount: 1, pressure: 1) { window.sendEvent(e) }
    }
    print(model.showingAddGame ? "ok    " : "WRONG ", "a click on the empty place opens Add Game")
    return model.showingAddGame
  }
}
