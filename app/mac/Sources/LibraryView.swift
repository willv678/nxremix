import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// Main NXRemaster library window: reflowing game grid with a floating material inspector.
struct LibraryView: View {
  @ObservedObject var model: AppModel
  @State private var search = ""
  @State private var showingAddGame = false
  @State private var dropTargeted = false

  private var filteredGames: [GameEntry] {
    model.games
      .filter { search.isEmpty || $0.title.localizedCaseInsensitiveContains(search) }
      .sorted { a, b in
        if a.isRunning != b.isRunning { return a.isRunning }
        return a.title.localizedCaseInsensitiveCompare(b.title) == .orderedAscending
      }
  }

  private var statusIndicatorColor: Color {
    if model.anyRunningGame != nil { return .green }
    if model.games.contains(where: { $0.hasIssues }) { return .orange }
    if !model.games.isEmpty { return .green }
    return .secondary.opacity(0.5)
  }

  private var statusSummaryText: String {
    if let running = model.anyRunningGame, let pid = running.runningPid {
      return "\(running.title) running (PID \(pid))"
    }
    if !model.hasLoadedOnce {
      return "Loading NXRemaster library…"
    }
    let count = filteredGames.count
    return "\(count) remastered game\(count == 1 ? "" : "s")"
  }

  private var compactRepoPath: String {
    let home = FileManager.default.homeDirectoryForCurrentUser.path
    if model.repoPath.hasPrefix(home) {
      return "~" + model.repoPath.dropFirst(home.count)
    }
    return model.repoPath
  }

  var body: some View {
    VStack(spacing: 0) {
      statusBar
      Divider()

      ZStack(alignment: .trailing) {
        Group {
          if filteredGames.isEmpty {
            emptyState
          } else {
            grid
          }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)

        if let game = model.selectedGame {
          GameDetail(game: game, model: model)
            .frame(maxHeight: .infinity)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(.separator.opacity(0.6)))
            .shadow(color: .black.opacity(0.18), radius: 16, x: 0, y: 4)
            .padding(10)
            .transition(.move(edge: .trailing).combined(with: .opacity))
        }
      }
      .animation(.spring(response: 0.32, dampingFraction: 0.86), value: model.selectedSlug)
    }
    .overlay {
      if dropTargeted {
        RoundedRectangle(cornerRadius: 12)
          .strokeBorder(Color.accentColor, style: StrokeStyle(lineWidth: 3, dash: [8, 6]))
          .background(Color.accentColor.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))
          .overlay {
            VStack(spacing: 8) {
              Image(systemName: "square.and.arrow.down.fill")
                .font(.system(size: 32))
                .foregroundStyle(Color.accentColor)
              Text("Drop .nsp, .xci, .nup, or dump folder to import")
                .font(.headline)
            }
          }
          .padding(12)
          .allowsHitTesting(false)
      }
    }
    .onDrop(of: [.fileURL], isTargeted: $dropTargeted) { providers in
      handleDrop(providers)
    }
    .onExitCommand { model.selectGame(nil) }
    .searchable(text: $search, placement: .toolbar, prompt: "Search games")
    .toolbar {
      ToolbarItemGroup(placement: .primaryAction) {
        Button {
          showingAddGame = true
        } label: {
          Label("Add Game", systemImage: "plus")
        }
        .help("Add & Remaster a Game")

        Button {
          Task { await model.refresh(silent: false) }
        } label: {
          Label("Refresh", systemImage: "arrow.clockwise")
        }
        .help("Refresh game state (⌘R)")
        .disabled(model.isRefreshing)
      }
    }
    .sheet(isPresented: $showingAddGame) {
      AddGameSheet(model: model)
    }
    .alert(
      "NXRemaster",
      isPresented: Binding(
        get: { model.errorMessage != nil },
        set: { if !$0 { model.errorMessage = nil } }
      )
    ) {
      Button("OK", role: .cancel) { model.errorMessage = nil }
    } message: {
      Text(model.errorMessage ?? "")
    }
    .onAppear { model.start() }
    .onDisappear { model.stopPolling() }
  }

  private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
    guard let provider = providers.first(where: { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }) else {
      return false
    }
    provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
      let url: URL?
      if let data = item as? Data {
        url = URL(dataRepresentation: data, relativeTo: nil)
      } else {
        url = item as? URL
      }
      guard let dropped = url else { return }
      let ext = dropped.pathExtension.lowercased()
      var isDir: ObjCBool = false
      let exists = FileManager.default.fileExists(atPath: dropped.path, isDirectory: &isDir)
      guard exists && (isDir.boolValue || ["nsp", "xci", "nup"].contains(ext)) else { return }
      Task { @MainActor in
        model.importGame(source: dropped)
      }
    }
    return true
  }

  // MARK: - Subviews

  private var statusBar: some View {
    HStack(spacing: 8) {
      Circle()
        .fill(statusIndicatorColor)
        .frame(width: 8, height: 8)
      Text(statusSummaryText)
        .fontWeight(.medium)
      Text("·")
        .foregroundStyle(.tertiary)
      Text(compactRepoPath)
        .foregroundStyle(.secondary)
        .lineLimit(1)
        .truncationMode(.middle)
      Spacer()
      if model.isBusy || model.isRefreshing {
        HStack(spacing: 6) {
          ProgressView().controlSize(.small)
          let label = model.busyDetail ?? model.busyLabel ?? "Refreshing…"
          Text(
            model.busyProgress.map { "\(label) (\(Int(($0 * 100).rounded()))%)" } ?? label
          )
          .foregroundStyle(.secondary)
          .lineLimit(1)
          .truncationMode(.tail)
        }
      } else if let toast = model.toastMessage {
        Label(toast, systemImage: "checkmark.circle.fill")
          .foregroundStyle(.secondary)
          .lineLimit(1)
          .transition(.opacity)
      }
    }
    .font(.callout)
    .padding(.horizontal, 20)
    .padding(.vertical, 10)
    .background(.bar)
    .animation(.easeInOut(duration: 0.2), value: model.toastMessage)
  }

  private static let cardRoom: CGFloat = GameDetail.width + 20

  private var grid: some View {
    GeometryReader { geo in
      ScrollView {
        TileFlow {
          ForEach(filteredGames) { game in
            GameTile(
              game: game,
              selected: game.slug == model.selectedSlug,
              model: model
            )
            .frame(width: TileFlow.tileWidth)
            .onTapGesture {
              model.selectGame(game.slug)
            }
          }
        }
        .padding(20)
        .padding(.trailing, model.selectedGame == nil ? 0 : Self.cardRoom)
        .frame(maxWidth: .infinity, minHeight: geo.size.height, alignment: .topLeading)
        .contentShape(Rectangle())
        .onTapGesture {
          model.selectGame(nil)
        }
      }
    }
  }

  private var emptyState: some View {
    VStack(spacing: 12) {
      if !model.hasLoadedOnce {
        ProgressView()
          .controlSize(.large)
        Text("Loading remastered games…")
          .font(.callout)
          .foregroundStyle(.secondary)
      } else {
        if let appIcon = IconCache.appIcon() {
          Image(nsImage: appIcon)
            .resizable()
            .frame(width: 64, height: 64)
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .opacity(0.85)
        } else {
          Image(systemName: "gamecontroller")
            .font(.system(size: 44))
            .foregroundStyle(.secondary)
        }
        Text(search.isEmpty ? "No remastered games found" : "No matching games")
          .font(.title3.weight(.semibold))
        Text(
          search.isEmpty
            ? "Checked \(compactRepoPath)/recipes for game recipes."
            : "Try clearing the search filter."
        )
        .multilineTextAlignment(.center)
        .foregroundStyle(.secondary)
        .frame(maxWidth: 360)
        if search.isEmpty {
          Button("Retry") {
            Task { await model.refresh(silent: false) }
          }
        }
      }
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity)
  }
}

/// One game tile in the library grid: 116x116 rounded icon, status badge, and real title.
private struct GameTile: View {
  let game: GameEntry
  let selected: Bool
  @ObservedObject var model: AppModel

  var body: some View {
    VStack(spacing: 7) {
      ZStack(alignment: .bottomTrailing) {
        GameArt(game: game, size: 116)
          .overlay(
            RoundedRectangle(cornerRadius: 16)
              .strokeBorder(selected ? Color.accentColor : .clear, lineWidth: 3)
          )
          .shadow(color: .black.opacity(0.18), radius: 5, y: 2)

        GameStatusBadge(game: game)
          .offset(x: 6, y: 6)
      }

      Text(game.displayTitle)
        .font(.callout.weight(.medium))
        .multilineTextAlignment(.center)
        .lineLimit(2)
        .frame(height: 34, alignment: .top)

      if game.isRunning {
        Label("Running", systemImage: "play.fill")
          .font(.caption2.weight(.semibold))
          .padding(.horizontal, 7)
          .padding(.vertical, 2)
          .foregroundStyle(.white)
          .background(Capsule().fill(Color.green))
          .padding(.top, -4)
      }
    }
    .contentShape(Rectangle())
    .help(badgeHelpText)
    .contextMenu {
      if game.isRunning {
        Button("Stop Game") { model.stop(game: game) }
      } else {
        Button("Play") {
          model.selectGame(game.slug)
          model.play(game: game)
        }
        .disabled(!game.appFound)
      }
      Button("Apply Settings") {
        model.selectGame(game.slug)
        model.apply(game: game)
      }
      .disabled(!game.appFound)
      Divider()
      Button("Open Texture Studio") { model.openStudio(for: game) }
      Button("Show Work Folder") { model.openWorkFolder(for: game) }
      if game.appFound {
        Button("Show App in Finder") {
          NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: game.app)])
        }
      }
    }
  }

  private var badgeHelpText: String {
    if game.isRunning, let pid = game.runningPid {
      return "Running (PID \(pid))"
    }
    if !game.appFound {
      return "App not found at \(game.app)"
    }
    if !game.status.problems.isEmpty {
      return game.status.problems.joined(separator: "\n")
    }
    return game.appliedSummary
  }
}

/// Renders the game's `.icns` artwork with a tasteful Nintendo Switch 2 Edition red frame/header when applicable.
struct GameArt: View {
  let game: GameEntry
  let size: CGFloat

  private static let switch2Red = Color(red: 0.902, green: 0.0, blue: 0.071) // #E60012

  var body: some View {
    let radius = size * 0.14
    let isLarge = size >= 72
    Group {
      if let image = IconCache.image(for: game) {
        Image(nsImage: image)
          .resizable()
          .interpolation(.high)
      } else {
        ZStack {
          RoundedRectangle(cornerRadius: radius)
            .fill(.quaternary)
          Image(systemName: "gamecontroller")
            .font(.system(size: size * 0.3))
            .foregroundStyle(.tertiary)
        }
      }
    }
    .frame(width: size, height: size)
    .overlay(alignment: .top) {
      if game.isSwitch2 && isLarge {
        ZStack {
          Rectangle().fill(Self.switch2Red.opacity(0.95))
          Text("SWITCH 2")
            .font(.system(size: max(8, size * 0.072), weight: .heavy, design: .rounded))
            .tracking(0.8)
            .foregroundStyle(.white)
        }
        .frame(height: max(13, size * 0.125))
      }
    }
    .clipShape(RoundedRectangle(cornerRadius: radius))
    .overlay {
      if game.isSwitch2 {
        RoundedRectangle(cornerRadius: radius)
          .strokeBorder(Self.switch2Red, lineWidth: isLarge ? 2.5 : 1.5)
      }
    }
  }
}

/// Crisp SF Symbol status badge overlaid on the bottom-trailing corner of a game tile.
struct GameStatusBadge: View {
  let game: GameEntry

  private var appearance: (symbol: String, color: Color) {
    if game.isRunning {
      return ("play.circle.fill", .green)
    }
    if !game.appFound {
      return ("questionmark.circle.fill", .secondary)
    }
    if game.hasIssues {
      return ("exclamationmark.circle.fill", .orange)
    }
    return ("checkmark.circle.fill", .green)
  }

  var body: some View {
    let look = appearance
    Image(systemName: look.symbol)
      .font(.system(size: 16, weight: .semibold))
      .foregroundStyle(.white, look.color)
      .background(Circle().fill(.background).padding(-2))
  }
}

/// Reflowing fixed-width tile layout so SwiftUI smoothly animates tiles around the inspector card.
struct TileFlow: Layout {
  static let tileWidth: CGFloat = 136
  var spacing: CGFloat = 20
  var rowSpacing: CGFloat = 22

  private func columns(for width: CGFloat) -> Int {
    max(1, Int((width + spacing) / (Self.tileWidth + spacing)))
  }

  private func rowHeights(_ subviews: Subviews, columns: Int) -> [CGFloat] {
    stride(from: 0, to: subviews.count, by: columns).map { start in
      subviews[start..<min(start + columns, subviews.count)]
        .map { $0.sizeThatFits(ProposedViewSize(width: Self.tileWidth, height: nil)).height }
        .max() ?? 0
    }
  }

  func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
    let width = proposal.width ?? 800
    let heights = rowHeights(subviews, columns: columns(for: width))
    let total = heights.reduce(0, +) + rowSpacing * CGFloat(max(0, heights.count - 1))
    return CGSize(width: width, height: total)
  }

  func placeSubviews(
    in bounds: CGRect,
    proposal: ProposedViewSize,
    subviews: Subviews,
    cache: inout ()
  ) {
    let cols = columns(for: bounds.width)
    let heights = rowHeights(subviews, columns: cols)
    var y = bounds.minY
    for (row, height) in heights.enumerated() {
      for col in 0..<cols {
        let i = row * cols + col
        guard i < subviews.count else { break }
        subviews[i].place(
          at: CGPoint(x: bounds.minX + CGFloat(col) * (Self.tileWidth + spacing), y: y),
          anchor: .topLeading,
          proposal: ProposedViewSize(width: Self.tileWidth, height: nil)
        )
      }
      y += height + rowSpacing
    }
  }
}
