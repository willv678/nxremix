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
    func pump() { while let e = NSApplication.shared.nextEvent(matching: [.leftMouseDown, .leftMouseUp, .leftMouseDragged], until: Date().addingTimeInterval(0.02), inMode: .default, dequeue: true) { window.sendEvent(e) } }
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
    func drag(from a: CGPoint, to b: CGPoint) {
      for i in 0...12 {
        let t = min(1, CGFloat(i) / 10), at = CGPoint(x: a.x + (b.x - a.x) * t, y: window.frame.height - (a.y + (b.y - a.y) * t))
        if let e = NSEvent.mouseEvent(with: i == 0 ? .leftMouseDown : i == 12 ? .leftMouseUp : .leftMouseDragged, location: at, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
                                      windowNumber: window.windowNumber, context: nil, eventNumber: 0, clickCount: 1, pressure: i == 12 ? 0 : 1) { NSApplication.shared.postEvent(e, atStart: false); pump() }
        wait(0.03)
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
    model.showingAddGame = true; model.move(.confirm); expect("a controller starts nothing behind Add Game", !model.isBusy); model.move(.back); expect("and its B closes that", !model.showingAddGame); wait()
    model.focusedSlug = first.slug; wait()
    click(model.hasCustom(first) ? 574 : 490, buttons); expect("a click on Settings opens them", model.showSettings)
    let sets = model.asked.count
    let place = first.options.filter { $0.group != first.options[0].group }.firstIndex { $0.onChoice != nil } ?? 0   // rows above it on the right
    click(1100, 380 + 53 * CGFloat(place)); expect("a click on the first switch changes it", model.asked.count > sets)
    click(118, 26); expect("a click on Back closes them", !model.showSettings)
    click(80, buttons); expect("a click on Play plays (\(model.asked.last ?? "nothing"))", model.asked.last == "start \(first.slug)")
    click(300, row, count: 2); expect("a double click on a cover plays it (\(model.asked.last ?? "nothing"))", model.asked.last == "start \(second.slug)")
    if let modes = first.modes, let option = first.options.first(where: { o in o.choices.count > 1 && modes[0].values[o.id] != nil }) {
      let other = option.choices.first { c in !modes.contains { $0.values[option.id] == c.id } } ?? option.choices[0]
      model.set(option, to: other.id, for: first)
      expect("a change to what a mode decides makes Custom", model.hasCustom(first))
      model.reset(first)
      expect("Reset to Default takes Custom away", !model.hasCustom(first) && model.modeOption(first).map { model.value($0, of: first) } != "custom")
      RunLoop.main.run(until: Date().addingTimeInterval(0.6))   // the save that follows
    }
    let starts = model.asked.filter { $0 == "start \(first.slug)" }.count
    model.play(first); model.play(first); wait()
    expect("Play pressed twice starts the game once", model.asked.filter { $0 == "start \(first.slug)" }.count == starts + 1)
    let was = model.games.map(\.slug), asked = model.asked.count
    drag(from: CGPoint(x: 120, y: row), to: CGPoint(x: 490, y: row))
    expect("dragging the first cover to the third place puts it there", model.games.map(\.slug) == [was[1], was[2], was[0]] + was[3...])
    expect("and starts nothing", model.asked.count == asked)
    click(300, row); expect("covers can be chosen after it", model.focused?.slug == was[2])
    drag(from: CGPoint(x: 490, y: row), to: CGPoint(x: 100, y: row + 10)); expect("dragging it back restores the order", model.games.map(\.slug) == was)
    model.sortByLastPlayed(); expect("sorting by last played forgets the order", model.order.isEmpty)
    let shelf = model.games, names = shelf.map(\.slug), away = shelf[1]
    model.place(names[0], at: names[2]); model.place(names[0], at: names[1]);   // an order of the player's own, the same as before
    model.show(shelf.filter { $0.slug != away.slug })   // its drive is unplugged
    model.place(names[2], at: names[0])
    model.show(shelf); expect("a game that was away is back at its place", model.games.map(\.slug) == [names[2], names[1], names[0]] + names[3...])
    model.sortByLastPlayed(); model.focusedSlug = first.slug; wait()
    model.show(adding: Adding(text: "Step 3 of 8: reading the graphics…", progress: 0.3)); wait()
    let before = model.asked.count
    click(80, buttons); expect("another game can be played while one is added", model.asked.count == before + 1 && model.asked.last == "start \(first.slug)")
    let quitting = Quitting(); quitting.model = model
    var questions = 0, windows = 0
    quitting.showWindow = { windows += 1 }
    quitting.ask = { questions += 1; return false }
    expect("quitting asks first, and Keep Adding stays", quitting.applicationShouldTerminate(.shared) == .terminateCancel && questions == 1 && model.adding?.stopping == false)
    click(window.frame.width / 2 + 218, window.frame.height - 36); expect("a click on Cancel stops it", model.adding?.stopping == true)
    model.show(adding: Adding(text: "", game: first.slug)); model.play(first); wait()
    expect("a game that is being added again cannot be played", !model.canPlay(first) && model.canPlay(second) && model.asked.count == before + 1)
    model.show(adding: nil); expect("with nothing being added the app quits at once", quitting.applicationShouldTerminate(.shared) == .terminateNow && questions == 1)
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
