import AppKit
import SwiftUI

/// Two pictures of the same place, one over the other, with a divider to drag.
struct BeforeAfterSlider: View {
  let pair: Comparison
  @State private var split: CGFloat = 0.5

  var body: some View {
    GeometryReader { geo in
      let x = geo.size.width * split
      ZStack(alignment: .topLeading) {
        picture(pair.after, geo.size)
        picture(pair.before, geo.size)
          .mask(alignment: .leading) { Rectangle().frame(width: x) }
        Rectangle()
          .fill(.white)
          .frame(width: 2, height: geo.size.height)
          .shadow(radius: 2)
          .offset(x: x - 1)
        Image(systemName: "arrow.left.and.right")
          .font(.system(size: 11, weight: .bold))
          .foregroundStyle(.black)
          .frame(width: 28, height: 28)
          .background(Circle().fill(.white).shadow(radius: 3))
          .offset(x: x - 14, y: geo.size.height / 2 - 14)
        HStack {
          tag("Original").opacity(split > 0.2 ? 1 : 0)
          Spacer()
          tag("Remastered").opacity(split < 0.75 ? 1 : 0)
        }
        .padding(8)
      }
      .contentShape(Rectangle())
      .gesture(
        DragGesture(minimumDistance: 0).onChanged {
          split = min(max($0.location.x / max(geo.size.width, 1), 0), 1)
        }
      )
    }
    .aspectRatio(PictureCache.aspect(pair.after), contentMode: .fit)
    .clipShape(RoundedRectangle(cornerRadius: 10))
    .accessibilityElement()
    .accessibilityLabel("Before and after: \(pair.title)")
    .accessibilityValue("\(Int(split * 100)) percent original")
    .accessibilityAdjustableAction { direction in
      switch direction {
      case .increment: split = min(split + 0.1, 1)
      case .decrement: split = max(split - 0.1, 0)
      @unknown default: break
      }
    }
  }

  @ViewBuilder
  private func picture(_ path: String, _ size: CGSize) -> some View {
    if let image = PictureCache.image(path) {
      Image(nsImage: image)
        .resizable()
        .interpolation(.high)
        .frame(width: size.width, height: size.height)
    } else {
      Rectangle().fill(.quaternary).frame(width: size.width, height: size.height)
    }
  }

  private func tag(_ text: String) -> some View {
    Text(text)
      .font(.caption2.weight(.semibold))
      .foregroundStyle(.white)
      .padding(.horizontal, 7)
      .padding(.vertical, 3)
      .background(Capsule().fill(.black.opacity(0.55)))
  }
}

/// The slider in the game's card, with a picker when there are several places and a button for the large view.
struct BeforeAfterCard: View {
  let pairs: [Comparison]
  @State private var index = 0
  @State private var enlarged = false

  var body: some View {
    let pair = pairs[min(index, pairs.count - 1)]
    VStack(alignment: .leading, spacing: 6) {
      BeforeAfterSlider(pair: pair)
      HStack(spacing: 8) {
        BeforeAfterPicker(pairs: pairs, index: $index)
        Spacer(minLength: 0)
        Button {
          enlarged = true
        } label: {
          Label("Enlarge", systemImage: "arrow.up.left.and.arrow.down.right")
        }
        .controlSize(.small)
      }
    }
    .sheet(isPresented: $enlarged) {
      VStack(spacing: 12) {
        BeforeAfterSlider(pair: pair)
        HStack {
          BeforeAfterPicker(pairs: pairs, index: $index)
          Spacer()
          Button("Done") { enlarged = false }
            .keyboardShortcut(.cancelAction)
        }
      }
      .padding(16)
      .frame(width: Self.largeWidth)
    }
  }

  private static var largeWidth: CGFloat {
    min((NSScreen.main?.visibleFrame.width ?? 1440) * 0.85, 1600)
  }
}

private struct BeforeAfterPicker: View {
  let pairs: [Comparison]
  @Binding var index: Int

  var body: some View {
    if pairs.count > 1 {
      Picker("Place", selection: $index) {
        ForEach(pairs.indices, id: \.self) { Text(pairs[$0].title).tag($0) }
      }
      .labelsHidden()
      .fixedSize()
    } else {
      Text(pairs[0].title)
        .font(.caption)
        .foregroundStyle(.secondary)
    }
  }
}

/// Keeps the few pictures on screen decoded, so dragging stays smooth.
@MainActor
enum PictureCache {
  private static var cache: [String: NSImage] = [:]

  static func image(_ path: String) -> NSImage? {
    let date = (try? FileManager.default.attributesOfItem(atPath: path)[.modificationDate] as? Date) ?? .distantPast
    let key = "\(path)|\(date.timeIntervalSince1970)"
    if let hit = cache[key] { return hit }
    guard let image = NSImage(contentsOfFile: path) else { return nil }
    if cache.count >= 8 { cache.removeAll() }
    cache[key] = image
    return image
  }

  static func aspect(_ path: String) -> CGFloat {
    guard let size = image(path)?.size, size.width > 0, size.height > 0 else { return 16 / 9 }
    return size.width / size.height
  }
}
