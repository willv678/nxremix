import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// The home screen: every game as a cover, and one bar with the chosen game's mode, settings and Play.
struct HomeView: View {
  @ObservedObject var model: AppModel
  @State private var showingAddGame = false
  @State private var showingDetails = false
  @State private var dropTargeted = false
  @FocusState private var keysHere: Bool

  var body: some View {
    GeometryReader { geo in
      ZStack {
        Color(nsColor: .windowBackgroundColor).ignoresSafeArea()
        VStack(spacing: 0) {
          if let game = model.focused { stage(game, compact: geo.size.width < 900) }
          status
          if model.games.isEmpty {
            emptyState.frame(maxWidth: .infinity, maxHeight: .infinity)
          } else {
            library(geo.size)
          }
        }
        if model.showSettings, let game = model.focused {
          Color.black.opacity(0.35)
            .ignoresSafeArea()
            .contentShape(Rectangle())
            .onTapGesture { model.showSettings = false }
            .transition(.opacity)
          HStack(spacing: 0) {
            Spacer(minLength: 0)
            SettingsPanel(game: game, model: model)
              .frame(width: min(400, geo.size.width - 40))
              .padding(14)
          }
          .transition(.move(edge: .trailing).combined(with: .opacity))
        }
        if dropTargeted { dropHint }
      }
      .frame(width: geo.size.width, height: geo.size.height)
    }
    .animation(.spring(response: 0.34, dampingFraction: 0.86), value: model.showSettings)
    .animation(.easeOut(duration: 0.15), value: model.focusedSlug)
    .focusable()
    .focusEffectDisabled()
    .focused($keysHere)
    .onKeyPress(.leftArrow) { model.move(.left); return .handled }
    .onKeyPress(.rightArrow) { model.move(.right); return .handled }
    .onKeyPress(.upArrow) { model.move(.up); return .handled }
    .onKeyPress(.downArrow) { model.move(.down); return .handled }
    .onKeyPress(.return) { model.move(.confirm); return .handled }
    .onKeyPress(.space) { model.move(.settings); return .handled }
    .onKeyPress(.tab) { cycleMode(); return .handled }
    .onExitCommand { model.move(.back) }
    .onDrop(of: [.fileURL], isTargeted: $dropTargeted, perform: drop)
    .sheet(isPresented: $showingAddGame) { AddGameSheet(model: model) }
    .alert("Something went wrong", isPresented: Binding(get: { model.errorMessage != nil }, set: { if !$0 { model.errorMessage = nil } })) {
      Button("OK") { model.errorMessage = nil }.keyboardShortcut(.defaultAction)
    } message: {
      Text(model.errorMessage ?? "")
    }
    .confirmationDialog("Close \(model.focused?.displayTitle ?? "the game")?", isPresented: $model.confirmingClose, titleVisibility: .visible) {
      Button("Close Game", role: .destructive) { if let game = model.focused { model.close(game) } }.keyboardShortcut(.defaultAction)
      Button("Keep Playing", role: .cancel) {}
    } message: {
      Text("Anything since your last save in the game is lost.")
    }
    .onAppear { model.start(); keysHere = true }
    .onDisappear { model.stopPolling() }
  }

  // MARK: - Parts

  private static let margin: CGFloat = 28
  private static let gap: CGFloat = 20

  /// The chosen game: its name, its mode, settings and Play.
  private func stage(_ game: GameEntry, compact: Bool) -> some View {
    HStack(alignment: .center, spacing: 24) {
      GameArt(game: game, size: compact ? 132 : 168)
      VStack(alignment: .leading, spacing: 4) {
        if game.isRunning {
          Label("Playing now", systemImage: "circle.fill").font(.callout.weight(.medium)).foregroundStyle(.green)
        } else if game.isDraft {
          Text("Not remastered yet").font(.callout).foregroundStyle(.secondary)
        } else if game.isEarly {
          Text("Early version").font(.callout).foregroundStyle(.secondary)
        }
        Text(game.displayTitle).font(.system(size: compact ? 24 : 32, weight: .bold)).lineLimit(2).minimumScaleFactor(0.7)
        HStack(spacing: 12) { actions(game) }.padding(.top, 12)
      }
      Spacer(minLength: 0)
    }
    .padding(.horizontal, Self.margin)
    .padding(.top, 14)
    .padding(.bottom, 20)
    .overlay(alignment: .bottom) { Divider() }
  }

  /// Adding a game, and short messages. Takes no room when there is nothing to say.
  @ViewBuilder private var status: some View {
    if model.isBusy && model.busySlug == nil {
      HStack(spacing: 12) {
        if let fraction = model.busyProgress {
          ProgressView(value: min(1, max(0, fraction))).frame(width: 180)
        } else {
          ProgressView().controlSize(.small)
        }
        Text(model.busyText ?? "Working…").lineLimit(1)
        Spacer()
      }
      .font(.callout).padding(.horizontal, Self.margin).padding(.vertical, 10)
    } else if let toast = model.toastMessage {
      Text(toast).font(.callout).foregroundStyle(.secondary).lineLimit(2)
        .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, Self.margin).padding(.vertical, 10)
    }
  }

  /// Two rows of covers in sight, never larger than their art looks good at.
  private func library(_ size: CGSize) -> some View {
    let room = size.width - 2 * Self.margin
    let wanted = min(300, max(130, (size.height - 250) / 2 - 60))
    let columns = max(3, Int((room + Self.gap) / (wanted + Self.gap)))
    let cover = min(wanted * 1.12, (room - CGFloat(columns - 1) * Self.gap) / CGFloat(columns))
    let grid = CGFloat(columns) * (cover + Self.gap) - Self.gap
    return ScrollViewReader { scroller in
      ScrollView {
        LazyVGrid(columns: Array(repeating: GridItem(.fixed(cover), spacing: Self.gap, alignment: .top), count: columns), alignment: .leading, spacing: 18) {
          ForEach(model.games) { game in
            CoverTile(game: game, size: cover, focused: game.slug == model.focused?.slug)
              .id(game.slug)
              .onTapGesture(count: 2) { model.focusedSlug = game.slug; model.play(game) }
              .simultaneousGesture(TapGesture().onEnded { model.focusedSlug = game.slug })
              .contextMenu { menu(game) }
              .accessibilityElement()
              .accessibilityLabel(game.displayTitle)
              .accessibilityAddTraits(game.slug == model.focused?.slug ? [.isButton, .isSelected] : .isButton)
              .accessibilityAction { model.focusedSlug = game.slug }
          }
          AddTile(size: cover) { showingAddGame = true }.disabled(model.isBusy)
        }
        .frame(width: grid, alignment: .leading)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, Self.margin)
        .padding(.vertical, 20)
      }
      .onAppear { model.columns = columns }
      .onChange(of: columns) { _, n in model.columns = n }
      .onChange(of: model.focusedSlug) { _, slug in withAnimation(.easeOut(duration: 0.2)) { scroller.scrollTo(slug) } }
    }
  }

  private func playBar(_ game: GameEntry) -> some View {
    HStack(spacing: 14) {
      GameArt(game: game, size: 52)
      VStack(alignment: .leading, spacing: 2) {
        Text(game.displayTitle).font(.headline).lineLimit(2)
        if game.isRunning {
          Text("Playing now").font(.callout).foregroundStyle(.green)
        } else if game.isEarly {
          Text("Early version").font(.callout).foregroundStyle(.secondary)
        }
      }
      .layoutPriority(1)
      Spacer(minLength: 12)
      actions(game)
    }
    .padding(.horizontal, Self.margin)
    .padding(.vertical, 14)
    .background(.bar)
    .overlay(alignment: .top) { Divider() }
  }

  @ViewBuilder private func actions(_ game: GameEntry) -> some View {
    if model.isBusy && model.busySlug == game.slug {
      progress
    } else if let blocker = game.blocker {
      Label(blocker, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange).lineLimit(2)
      if !game.appFound {
        Button("Add Its Files…") { showingAddGame = true }.controlSize(.large)
      } else {
        Button("Details") { showingDetails = true }
          .controlSize(.large)
          .popover(isPresented: $showingDetails) {
            Text(game.status.problems.joined(separator: "\n\n").isEmpty ? "The program that runs this game was not found." : game.status.problems.joined(separator: "\n\n"))
              .textSelection(.enabled)
              .frame(width: 340, alignment: .leading)
              .padding(16)
          }
      }
    } else {
      if game.isRunning {
        Button { model.confirmingClose = true } label: { Text("Close") }.buttonStyle(BigButton(prominent: false)).fixedSize()
      } else {
        Button { model.play(game) } label: { Label("Play", systemImage: "play.fill").frame(minWidth: 84) }
          .buttonStyle(BigButton(prominent: true))
          .fixedSize()
          .disabled(model.isBusy)
      }
      if let mode = game.modeOption {
        Picker("Mode", selection: Binding(get: { model.value(mode, of: game) }, set: { model.set(mode, to: $0, for: game) })) {
          ForEach(mode.choices) { Text($0.label).tag($0.id) }
        }
        .pickerStyle(.segmented)
        .controlSize(.large)
        .labelsHidden()
        .fixedSize()
        .help(game.isRunning ? "Applies the next time you start the game." : "Quality looks best, Performance is smoothest.")
      }
      if game.isDraft {
        Button { model.copyPrompt(for: game) } label: { Label("Remaster with AI", systemImage: "sparkles") }
          .buttonStyle(BigButton(prominent: false))
          .fixedSize()
          .help("Copies instructions for Claude Code, Codex or another AI that can work on this Mac.")
      }
      Button { model.openSettings() } label: { Image(systemName: "slider.horizontal.3") }
        .buttonStyle(BigButton(prominent: false))
        .help("Settings")
        .accessibilityLabel("Settings")
    }
  }

  private func cycleMode() {
    guard !model.showSettings, let game = model.focused, let mode = game.modeOption else { return }
    let ids = mode.choices.map(\.id), at = ids.firstIndex(of: model.value(mode, of: game)) ?? -1
    model.set(mode, to: ids[(at + 1) % ids.count], for: game)
  }

  private var progress: some View {
    VStack(alignment: .leading, spacing: 6) {
      Text(model.busyText ?? "Getting ready…").font(.callout.weight(.medium)).lineLimit(1)
      if let fraction = model.busyProgress {
        ProgressView(value: min(1, max(0, fraction)))
      } else {
        ProgressView().progressViewStyle(.linear)
      }
    }
    .frame(width: 300, alignment: .leading)
    .frame(minHeight: 44)
  }

  @ViewBuilder private func menu(_ game: GameEntry) -> some View {
    Button("Settings") { model.focusedSlug = game.slug; model.openSettings() }
    Divider()
    Button(game.isDraft ? "Copy AI Instructions to Remaster" : "Copy AI Instructions to Improve") { model.copyPrompt(for: game) }
    Button("Edit Textures…") { model.openStudio(for: game) }
    Button("Show Working Files") { model.openWorkFolder(for: game) }
    if game.appFound {
      Button("Show Game in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: game.app)]) }
    }
  }

  @ViewBuilder private var emptyState: some View {
    if !model.hasLoadedOnce {
      ProgressView().controlSize(.large)
    } else {
      VStack(spacing: 14) {
        Image(systemName: "gamecontroller").font(.system(size: 54)).foregroundStyle(.secondary)
        Text("No games yet").font(.title.weight(.semibold))
        if let setup = model.setup, !setup.ready {
          SetupSteps(setup: setup, model: model)
        } else {
          Text("Drop a game you own here, or choose its files.").foregroundStyle(.secondary)
          Button("Add Game…") { showingAddGame = true }.buttonStyle(BigButton(prominent: true))
        }
        if !model.others.isEmpty {
          Text("Remasters so far: \(model.others.joined(separator: ", ")). Other games may run too, as they are.")
            .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 560).padding(.top, 14)
        }
      }
    }
  }

  private var dropHint: some View {
    RoundedRectangle(cornerRadius: 18)
      .strokeBorder(Color.accentColor, style: StrokeStyle(lineWidth: 3, dash: [10, 7]))
      .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 18))
      .overlay { Label("Drop to add this game", systemImage: "square.and.arrow.down").font(.title2.weight(.semibold)) }
      .padding(18)
      .allowsHitTesting(false)
  }

  private func drop(_ providers: [NSItemProvider]) -> Bool {
    guard let provider = providers.first, provider.canLoadObject(ofClass: URL.self) else { return false }
    _ = provider.loadObject(ofClass: URL.self) { url, _ in
      guard let url else { return }
      Task { @MainActor in
        if GameFiles.accepts(url) { model.importGame(source: url) } else { model.errorMessage = GameFiles.refusal }
      }
    }
    return true
  }
}

/// What a new Mac still needs, and the button that gets it.
struct SetupSteps: View {
  let setup: SetupState
  @ObservedObject var model: AppModel

  var body: some View {
    VStack(spacing: 14) {
      Text("A few things are needed before you can add a game.").foregroundStyle(.secondary)
      VStack(alignment: .leading, spacing: 10) {
        ForEach(setup.missing) { item in
          HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: "circle.dashed").foregroundStyle(.orange)
            VStack(alignment: .leading, spacing: 2) {
              Text(item.name).font(.headline)
              Text(item.byHand.isEmpty ? item.why : item.byHand).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
          }
        }
      }
      .frame(maxWidth: 440, alignment: .leading)
      HStack(spacing: 12) {
        Button("Set Up…") { model.openSetup() }.buttonStyle(BigButton(prominent: true))
        Button("Check Again") { Task { await model.checkSetup() } }.buttonStyle(BigButton(prominent: false))
      }
      Text("Set Up opens Terminal and asks before it installs anything.").font(.callout).foregroundStyle(.secondary)
    }
  }
}

/// Which files can be a game.
enum GameFiles {
  static let extensions = ["nsp", "nsz", "xci", "xcz", "nup"]
  static let refusal = "That is not a game file. Use an .nsp, .xci or .nup file, or a folder that holds them."

  static func accepts(_ url: URL) -> Bool {
    var folder: ObjCBool = false
    guard FileManager.default.fileExists(atPath: url.path, isDirectory: &folder) else { return false }
    return folder.boolValue || extensions.contains(url.pathExtension.lowercased())
  }
}

struct CoverTile: View {
  let game: GameEntry
  let size: CGFloat
  let focused: Bool
  @State private var hovered = false

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      GameArt(game: game, size: size)
        .overlay(alignment: .topTrailing) {
          if game.isRunning {
            Image(systemName: "play.circle.fill").font(.system(size: 24)).foregroundStyle(.white, .green).padding(8)
          } else if game.blocker != nil {
            Image(systemName: "exclamationmark.circle.fill").font(.system(size: 24)).foregroundStyle(.white, .orange).padding(8)
          }
        }
        .brightness(hovered && !focused ? 0.05 : 0)
        .padding(4)
        .overlay { RoundedRectangle(cornerRadius: GameArt.radius(size) + 4).strokeBorder(focused ? Color.accentColor : .clear, lineWidth: 2.5) }
        .padding(-4)
      Text(game.shortTitle)
        .font(.callout.weight(focused ? .semibold : .regular))
        .foregroundStyle(focused ? .primary : .secondary)
        .lineLimit(1)
    }
    .frame(width: size, alignment: .leading)
    .contentShape(Rectangle())
    .onHover { hovered = $0 }
  }
}

struct AddTile: View {
  let size: CGFloat
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      VStack(spacing: 8) {
        Image(systemName: "plus").font(.title2)
        Text("Add Game").font(.callout)
      }
      .foregroundStyle(.secondary)
      .frame(width: size, height: size)
      .overlay { RoundedRectangle(cornerRadius: GameArt.radius(size)).strokeBorder(.quaternary, style: StrokeStyle(lineWidth: 1.5, dash: [6, 5])) }
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
  }
}

struct GameArt: View {
  let game: GameEntry
  let size: CGFloat
  static func radius(_ size: CGFloat) -> CGFloat { min(12, size * 0.14) }

  var body: some View {
    Group {
      if let image = IconCache.image(for: game) {
        Image(nsImage: image).resizable().interpolation(.high)
      } else {
        ZStack {
          Rectangle().fill(.quaternary)
          Text(game.displayTitle).font(.headline).multilineTextAlignment(.center).padding()
        }
      }
    }
    .frame(width: size, height: size)
    .clipShape(RoundedRectangle(cornerRadius: Self.radius(size)))
  }
}

struct BigButton: ButtonStyle {
  let prominent: Bool
  @Environment(\.isEnabled) private var enabled

  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .font(.title3.weight(.semibold))
      .padding(.horizontal, 16)
      .frame(height: 40)
      .foregroundStyle(prominent ? Color.white : Color.primary)
      .background(prominent ? AnyShapeStyle(Color.accentColor) : AnyShapeStyle(.regularMaterial), in: Capsule())
      .opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.45)
  }
}
