import Foundation
import GameController

/// Moves around the home screen with any controller macOS knows. Only while this app is in front.
@MainActor
final class ControllerInput {
  private weak var model: AppModel?
  private var held: Set<String> = []

  init(model: AppModel) {
    self.model = model
    NotificationCenter.default.addObserver(forName: .GCControllerDidConnect, object: nil, queue: .main) { [weak self] note in
      guard let pad = (note.object as? GCController)?.extendedGamepad else { return }
      MainActor.assumeIsolated { self?.attach(pad) }
    }
    GCController.controllers().compactMap(\.extendedGamepad).forEach(attach)
  }

  private func attach(_ pad: GCExtendedGamepad) {
    pad.valueChangedHandler = { [weak self] pad, _ in
      MainActor.assumeIsolated { self?.read(pad) }
    }
  }

  private func read(_ pad: GCExtendedGamepad) {
    let x = pad.leftThumbstick.xAxis.value, y = pad.leftThumbstick.yAxis.value
    press("left", pad.dpad.left.isPressed || x < -0.6, .left)
    press("right", pad.dpad.right.isPressed || x > 0.6, .right)
    press("up", pad.dpad.up.isPressed || y > 0.6, .up)
    press("down", pad.dpad.down.isPressed || y < -0.6, .down)
    press("a", pad.buttonA.isPressed, .confirm)
    press("b", pad.buttonB.isPressed, .back)
    press("r", pad.rightShoulder.isPressed, .nextMode)
    press("l", pad.leftShoulder.isPressed, .previousMode)
    press("y", pad.buttonY.isPressed || pad.buttonMenu.isPressed, .settings)
  }

  /// One step per press, however long it is held.
  private func press(_ name: String, _ down: Bool, _ move: AppModel.Move) {
    if !down { held.remove(name) } else if held.insert(name).inserted { model?.move(move) }
  }
}
