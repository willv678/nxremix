import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// The home screen: the chosen game large on top, and below it every game, or the chosen one's settings.
struct HomeView: View {
  @ObservedObject var model: AppModel
  @State private var showingAddGame = false
  @State private var showingDetails = false
  @State private var dropTargeted = false
  @FocusState private var keysHere: Bool

  static let margin: CGFloat = 36
  static let ground = Color(red: 0.065, green: 0.07, blue: 0.085)
  private static let gap: CGFloat = 16

  var body: some View {
    GeometryReader { geo in
      ZStack {
        Self.ground.ignoresSafeArea()
        if let game = model.focused {
          let shelf = Shelf(size: geo.size, count: model.games.count)
          VStack(spacing: 0) {
            stage(game, height: model.showSettings ? max(200, geo.size.height * 0.34) : geo.size.height - shelf.height)
            if model.showSettings {
              SettingsPanel(game: game, model: model, wide: geo.size.width >= 900).transition(.opacity)
            } else {
              library(shelf).transition(.opacity)
            }
          }
        } else {
          emptyState.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        topBar.frame(maxHeight: .infinity, alignment: .top)
        status.frame(maxHeight: .infinity, alignment: .bottom).padding(.bottom, 18)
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

  /// How large the covers are and how much room two rows of them take (one, when all fit in it).
  private struct Shelf {
    let cover: CGFloat, columns: Int, height: CGFloat

    init(size: CGSize, count: Int) {
      let room = size.width - 2 * HomeView.margin, wanted = min(220, max(116, size.height * 0.2))
      columns = max(3, Int((room + HomeView.gap) / (wanted + HomeView.gap)))
      let fill = (room - CGFloat(columns - 1) * HomeView.gap) / CGFloat(columns)
      cover = count >= columns ? min(fill, wanted * 1.15) : wanted
      let rows = CGFloat(min(2, (count + columns - 1) / columns))
      height = min(size.height - 230, rows * cover + (rows - 1) * HomeView.gap + 24 + 32)
    }
  }

  /// The chosen game: its picture, its name, Play, its mode and settings.
  private func stage(_ game: GameEntry, height: CGFloat) -> some View {
    VStack(alignment: .leading, spacing: 14) {
      Spacer(minLength: 0)
      VStack(alignment: .leading, spacing: 4) {
        if game.isRunning {
          Label("Playing now", systemImage: "circle.fill").font(.callout.weight(.medium)).foregroundStyle(.green)
        } else if game.isDraft {
          Text("Not remastered yet").font(.callout.weight(.medium)).foregroundStyle(.white.opacity(0.75))
        } else if game.isEarly {
          Text("Early version").font(.callout.weight(.medium)).foregroundStyle(.white.opacity(0.75))
        }
        VStack(alignment: .leading, spacing: 0) {
          if let series = game.titleParts.series { Text(series).font(.system(size: height > 330 ? 18 : 15, weight: .semibold)) }
          Text(game.titleParts.name).font(.system(size: height > 330 ? 42 : 32, weight: .bold)).lineLimit(2)
        }
        .shadow(color: .black.opacity(0.6), radius: 8)
      }
      HStack(spacing: 10) { actions(game) }
    }
    .padding(.horizontal, Self.margin)
    .padding(.bottom, 22)
    .frame(maxWidth: .infinity, alignment: .leading)
    .frame(height: height)
    .background { HeroArt(game: game).ignoresSafeArea(edges: .top) }
    .foregroundStyle(.white)
  }

  private static let logo = Bundle.main.url(forResource: "AppIcon", withExtension: "icns").flatMap { NSImage(contentsOf: $0) }

  /// The app's name, adding a game, and what is rarely needed.
  private var topBar: some View {
    HStack(spacing: 8) {
      if let logo = Self.logo { Image(nsImage: logo).resizable().interpolation(.high).frame(width: 28, height: 28).accessibilityHidden(true) }
      Text("NXRemaster").font(.system(size: 15, weight: .semibold)).shadow(color: .black.opacity(0.5), radius: 4)
      Spacer()
      Button { showingAddGame = true } label: { Label("Add Game", systemImage: "plus") }
        .buttonStyle(BarButton())
        .disabled(model.isBusy)
      Menu {
        if let game = model.focused {
          menu(game)
          Divider()
        }
        Button("Set Up This Mac…") { model.openSetup() }
        Button("Refresh") { Task { await model.refresh() } }
      } label: { Image(systemName: "ellipsis").frame(width: 30, height: 30).contentShape(Circle()) }
        .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
        .background(.black.opacity(0.45), in: Circle())
        .fixedSize()
        .accessibilityLabel("More")
    }
    .foregroundStyle(.white)
    .padding(.horizontal, Self.margin)
    .padding(.top, 8)
  }

  /// Adding a game, and short messages, over the bottom of the window.
  @ViewBuilder private var status: some View {
    let adding = model.isBusy && model.busySlug == nil
    if adding || model.toastMessage != nil {
      HStack(spacing: 12) {
        if adding {
          if let fraction = model.busyProgress { ProgressView(value: min(1, max(0, fraction))).frame(width: 180) } else { ProgressView().controlSize(.small) }
        }
        Text(adding ? model.busyText ?? "Working…" : model.toastMessage ?? "").font(.callout)
      }
      .padding(.horizontal, 18).padding(.vertical, 10)
      .background(.regularMaterial, in: Capsule())
      .shadow(color: .black.opacity(0.4), radius: 12, y: 4)
      .transition(.opacity)
    }
  }

  private func library(_ shelf: Shelf) -> some View {
    ScrollViewReader { scroller in
      ScrollView {
        LazyVGrid(columns: Array(repeating: GridItem(.fixed(shelf.cover), spacing: Self.gap), count: shelf.columns), alignment: .leading, spacing: Self.gap) {
          ForEach(model.games) { game in
            CoverTile(game: game, size: shelf.cover, focused: game.slug == model.focused?.slug)
              .id(game.slug)
              .onTapGesture(count: 2) { model.focusedSlug = game.slug; model.play(game) }
              .simultaneousGesture(TapGesture().onEnded { model.focusedSlug = game.slug })
              .contextMenu { menu(game) }
              .help(game.displayTitle)
              .accessibilityElement()
              .accessibilityLabel(game.displayTitle)
              .accessibilityAddTraits(game.slug == model.focused?.slug ? [.isButton, .isSelected] : .isButton)
              .accessibilityAction { model.focusedSlug = game.slug }
          }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, Self.margin)
        .padding(.top, 24)
        .padding(.bottom, 32)
      }
      .scrollBounceBehavior(.basedOnSize)
      .onAppear { model.columns = shelf.columns }
      .onChange(of: shelf.columns) { _, n in model.columns = n }
      .onChange(of: model.focusedSlug) { _, slug in withAnimation(.easeOut(duration: 0.2)) { scroller.scrollTo(slug) } }
    }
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
      if let mode = model.modeOption(game) {
        ModePicker(mode: mode, selected: model.value(mode, of: game), detail: { model.modeDetail($0, of: game) }) { model.set(mode, to: $0, for: game) }
          .help(game.isRunning ? "Applies the next time you start the game." : "Quality looks best, Performance is smoothest.")
      }
      if game.isDraft {
        Button { model.copyPrompt(for: game) } label: { Label("Remaster with AI", systemImage: "sparkles") }
          .buttonStyle(BigButton(prominent: false))
          .fixedSize()
          .help("Copies instructions for Claude Code, Codex or another AI that can work on this Mac.")
      }
      Button { if model.showSettings { model.showSettings = false } else { model.openSettings() } } label: { Text(model.showSettings ? "Done" : "Settings") }
        .buttonStyle(BigButton(prominent: false))
        .fixedSize()
    }
  }

  private func cycleMode() {
    guard !model.showSettings, let game = model.focused, let mode = model.modeOption(game) else { return }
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
    Button(game.isDraft ? "Copy AI Instructions to Remaster" : "Copy AI Instructions to Improve") { model.copyPrompt(for: game) }
    Button("Edit Textures…") { model.openStudio(for: game) }
    Button("Change Picture…") { model.choosePicture(for: game) }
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

/// A picture of the game itself, fading into the window; its cover, out of focus, when there is none yet.
struct HeroArt: View {
  let game: GameEntry

  var body: some View {
    GeometryReader { geo in
      ZStack {
        if let picture = IconCache.hero(for: game) {
          Image(nsImage: picture).resizable().interpolation(.high).aspectRatio(contentMode: .fill)
            .frame(width: geo.size.width, height: geo.size.height).clipped()
        } else if let cover = IconCache.image(for: game) {
          Image(nsImage: cover).resizable().aspectRatio(contentMode: .fill)
            .frame(width: geo.size.width, height: geo.size.height).blur(radius: 50, opaque: true).clipped()
        }
        LinearGradient(stops: [.init(color: .black.opacity(0.35), location: 0), .init(color: .clear, location: 0.3), .init(color: .clear, location: 0.45), .init(color: HomeView.ground, location: 1)],
                       startPoint: .top, endPoint: .bottom)
        LinearGradient(colors: [HomeView.ground.opacity(0.7), .clear], startPoint: .leading, endPoint: UnitPoint(x: 0.6, y: 0.5))
      }
    }
    .id(game.slug)
    .transition(.opacity)
  }
}

/// Quality, Normal, Performance.
struct ModePicker: View {
  let mode: GameOption
  let selected: String
  let detail: (String) -> String   // "4K@30"
  let choose: (String) -> Void

  var body: some View {
    HStack(spacing: 2) {
      ForEach(mode.choices) { choice in
        let on = choice.id == selected
        Button { choose(choice.id) } label: {
          VStack(spacing: 0) {
            Text(choice.label).font(.system(size: 13, weight: on ? .semibold : .regular)).foregroundStyle(.white.opacity(on ? 1 : 0.8))
            let small = detail(choice.id)
            if !small.isEmpty { Text(small).font(.system(size: 10)).monospacedDigit().foregroundStyle(.white.opacity(on ? 0.8 : 0.6)) }
          }
            .padding(.horizontal, 14)
            .frame(height: 34)
            .background(.white.opacity(on ? 0.22 : 0), in: Capsule())
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
      }
    }
    .padding(3)
    .background(.black.opacity(0.45), in: Capsule())
    .fixedSize()
  }
}

struct CoverTile: View {
  let game: GameEntry
  let size: CGFloat
  let focused: Bool
  @State private var hovered = false

  var body: some View {
    GameArt(game: game, size: size)
      .overlay(alignment: .topTrailing) {
        if game.isRunning {
          Image(systemName: "play.circle.fill").font(.system(size: 22)).foregroundStyle(.white, .green).padding(8)
        } else if game.blocker != nil {
          Image(systemName: "exclamationmark.circle.fill").font(.system(size: 22)).foregroundStyle(.white, .orange).padding(8)
        }
      }
      .brightness(hovered && !focused ? 0.06 : 0)
      .overlay { RoundedRectangle(cornerRadius: GameArt.radius(size) + 5).strokeBorder(.white.opacity(focused ? 1 : 0), lineWidth: 2).padding(-5) }
      .contentShape(Rectangle())
      .onHover { hovered = $0 }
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

struct BarButton: ButtonStyle {
  @Environment(\.isEnabled) private var enabled

  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .font(.callout.weight(.medium))
      .padding(.horizontal, 12)
      .frame(height: 30)
      .background(.black.opacity(0.45), in: Capsule())
      .opacity(enabled ? (configuration.isPressed ? 0.7 : 1) : 0.45)
  }
}

struct BigButton: ButtonStyle {
  let prominent: Bool
  @Environment(\.isEnabled) private var enabled

  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .font(.body.weight(.semibold))
      .padding(.horizontal, 18)
      .frame(height: 40)
      .foregroundStyle(prominent ? Color.black : Color.white)
      .background(prominent ? Color.white : Color.black.opacity(0.45), in: Capsule())
      .opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.45)
  }
}
