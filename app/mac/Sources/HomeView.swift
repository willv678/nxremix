import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// The home screen: a shelf of covers, the chosen game's art behind it, and one Play button.
struct HomeView: View {
  @ObservedObject var model: AppModel
  @State private var showingAddGame = false
  @State private var showingDetails = false
  @State private var dropTargeted = false
  @FocusState private var keysHere: Bool

  var body: some View {
    GeometryReader { geo in
      let cover = min(440, max(150, geo.size.height * 0.34))
      ZStack {
        Backdrop(game: model.focused)
        VStack(alignment: .leading, spacing: 0) {
          topBar
          Spacer(minLength: 12)
          if model.games.isEmpty {
            emptyState.frame(maxWidth: .infinity)
            Spacer(minLength: 12)
          } else {
            if let game = model.focused {
              hero(game, title: min(64, max(34, geo.size.height * 0.052))).padding(.horizontal, 44)
            }
            shelf(cover: cover)
          }
          footer
        }
        if model.showSettings, let game = model.focused {
          Color.black.opacity(0.25)
            .contentShape(Rectangle())
            .onTapGesture { model.showSettings = false }
            .transition(.opacity)
          HStack(spacing: 0) {
            Spacer(minLength: 0)
            SettingsPanel(game: game, model: model)
              .frame(width: min(420, geo.size.width - 40))
              .padding(14)
          }
          .transition(.move(edge: .trailing).combined(with: .opacity))
        }
        if dropTargeted { dropHint }
      }
      .frame(width: geo.size.width, height: geo.size.height)
    }
    .animation(.spring(response: 0.34, dampingFraction: 0.86), value: model.showSettings)
    .animation(.easeInOut(duration: 0.25), value: model.focusedSlug)
    .focusable()
    .focusEffectDisabled()
    .focused($keysHere)
    .onKeyPress(.leftArrow) { model.move(.left); return .handled }
    .onKeyPress(.rightArrow) { model.move(.right); return .handled }
    .onKeyPress(.upArrow) { model.move(.up); return .handled }
    .onKeyPress(.downArrow) { model.move(.down); return .handled }
    .onKeyPress(.return) { model.move(.confirm); return .handled }
    .onKeyPress(.space) { model.move(.settings); return .handled }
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

  private var topBar: some View {
    HStack {
      Text("NXRemaster").font(.headline).foregroundStyle(.secondary)
      Spacer()
      Button { showingAddGame = true } label: { Label("Add Game", systemImage: "plus") }
        .buttonStyle(.bordered)
        .controlSize(.large)
        .disabled(model.isBusy)
    }
    .padding(.horizontal, 44)
    .padding(.top, 18)
  }

  private func hero(_ game: GameEntry, title: CGFloat) -> some View {
    VStack(alignment: .leading, spacing: 10) {
      if game.isRunning {
        Label("Playing now", systemImage: "circle.fill").font(.callout.weight(.medium)).foregroundStyle(.green)
      } else if game.isEarly {
        Label("Early version", systemImage: "hammer.fill").font(.callout.weight(.medium)).foregroundStyle(.secondary)
      }
      Text(game.displayTitle)
        .font(.system(size: title, weight: .bold, design: .rounded))
        .lineLimit(2)
        .minimumScaleFactor(0.6)
      Text(game.tagline)
        .font(.system(size: max(15, title * 0.42)))
        .foregroundStyle(.secondary)
        .lineLimit(2)
      actions(game).padding(.top, 8)
    }
    .frame(maxWidth: 1100, alignment: .leading)
  }

  @ViewBuilder private func actions(_ game: GameEntry) -> some View {
    if model.isBusy && model.busySlug == game.slug {
      progress
    } else if let blocker = game.blocker {
      HStack(spacing: 14) {
        Label(blocker, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange)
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
      }
      .frame(minHeight: 44)
    } else {
      HStack(spacing: 12) {
        if game.isRunning {
          Button { model.confirmingClose = true } label: { Label("Close Game", systemImage: "xmark").frame(minWidth: 130) }
            .buttonStyle(BigButton(prominent: false))
        } else {
          Button { model.play(game) } label: { Label("Play", systemImage: "play.fill").frame(minWidth: 130) }
            .buttonStyle(BigButton(prominent: true))
            .disabled(model.isBusy)
        }
        Button { model.openSettings() } label: { Label("Settings", systemImage: "slider.horizontal.3") }
          .buttonStyle(BigButton(prominent: false))
      }
    }
  }

  private var progress: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(model.busyText ?? "Getting ready…").font(.callout.weight(.medium))
      if let fraction = model.busyProgress {
        ProgressView(value: min(1, max(0, fraction)))
      } else {
        ProgressView().progressViewStyle(.linear)
      }
    }
    .frame(width: 340, alignment: .leading)
    .frame(minHeight: 44)
  }

  private func shelf(cover: CGFloat) -> some View {
    ScrollViewReader { scroller in
      ScrollView(.horizontal, showsIndicators: false) {
        HStack(alignment: .center, spacing: 18) {
          ForEach(model.games) { game in
            CoverTile(game: game, size: cover, focused: game.slug == model.focused?.slug)
              .id(game.slug)
              .onTapGesture(count: 2) { model.focusedSlug = game.slug; model.play(game) }
              .simultaneousGesture(TapGesture().onEnded { model.focusedSlug = game.slug })
              .contextMenu { menu(game) }
              .accessibilityElement()
              .accessibilityLabel(game.displayTitle)
              .accessibilityAddTraits(.isButton)
              .accessibilityAction { model.focusedSlug = game.slug }
          }
        }
        .padding(.horizontal, 44)
        .padding(.vertical, 26)
      }
      .onChange(of: model.focusedSlug) { _, slug in
        withAnimation(.easeInOut(duration: 0.25)) { scroller.scrollTo(slug, anchor: .center) }
      }
      // A game that was just started moves to the front of the shelf: follow it there.
      .onChange(of: model.games.map(\.slug)) { _, _ in
        guard let slug = model.focused?.slug else { return }
        DispatchQueue.main.async { withAnimation(.easeInOut(duration: 0.25)) { scroller.scrollTo(slug, anchor: .center) } }
      }
    }
  }

  @ViewBuilder private func menu(_ game: GameEntry) -> some View {
    Button("Settings") { model.focusedSlug = game.slug; model.openSettings() }
    Divider()
    Button("Edit Textures…") { model.openStudio(for: game) }
    Button("Show Working Files") { model.openWorkFolder(for: game) }
    if game.appFound {
      Button("Show Game in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: game.app)]) }
    }
  }

  private var footer: some View {
    HStack(spacing: 18) {
      if model.isBusy && model.busySlug == nil {
        if let fraction = model.busyProgress {
          ProgressView(value: min(1, max(0, fraction))).frame(width: 160)
        } else {
          ProgressView().controlSize(.small)
        }
        Text(model.busyText ?? "Working…").lineLimit(1)
      } else if let toast = model.toastMessage {
        Text(toast).lineLimit(1)
      }
      Spacer()
      if !model.games.isEmpty {
        hint("arrow.left.arrow.right", "Choose")
        hint("return", model.focused?.isRunning == true ? "Close" : "Play")
        hint("space", "Settings")
      }
    }
    .font(.callout)
    .foregroundStyle(.secondary)
    .frame(height: 24)
    .padding(.horizontal, 44)
    .padding(.bottom, 16)
  }

  private func hint(_ symbol: String, _ text: String) -> some View {
    HStack(spacing: 5) { Image(systemName: symbol); Text(text) }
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

/// The chosen game's art, large and out of focus.
struct Backdrop: View {
  let game: GameEntry?

  var body: some View {
    ZStack {
      Color(nsColor: .windowBackgroundColor)
      if let game, let image = IconCache.backdrop(for: game) {
        GeometryReader { geo in
          Image(nsImage: image)
            .resizable()
            .interpolation(.high)
            .aspectRatio(contentMode: .fill)
            .frame(width: geo.size.width, height: geo.size.height)
            .clipped()
        }
        .id(game.slug)
        .transition(.opacity)
        .saturation(1.4)
      }
      LinearGradient(
        colors: [Color(nsColor: .windowBackgroundColor).opacity(0.35), Color(nsColor: .windowBackgroundColor).opacity(0.82)],
        startPoint: .top, endPoint: .bottom)
    }
    .ignoresSafeArea()
  }
}

struct CoverTile: View {
  let game: GameEntry
  let size: CGFloat
  let focused: Bool

  var body: some View {
    GameArt(game: game, size: size)
      .overlay {
        RoundedRectangle(cornerRadius: size * 0.09).strokeBorder(focused ? Color.accentColor : .clear, lineWidth: 5)
      }
      .overlay(alignment: .topTrailing) {
        if game.isRunning {
          Image(systemName: "play.circle.fill").font(.system(size: 26)).foregroundStyle(.white, .green).padding(10)
        } else if game.blocker != nil {
          Image(systemName: "exclamationmark.circle.fill").font(.system(size: 26)).foregroundStyle(.white, .orange).padding(10)
        }
      }
      .shadow(color: .black.opacity(focused ? 0.45 : 0.2), radius: focused ? 20 : 8, y: focused ? 10 : 4)
      .scaleEffect(focused ? 1 : 0.86)
      .opacity(focused ? 1 : 0.8)
      .contentShape(Rectangle())
  }
}

struct GameArt: View {
  let game: GameEntry
  let size: CGFloat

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
    .clipShape(RoundedRectangle(cornerRadius: size * 0.09))
  }
}

struct BigButton: ButtonStyle {
  let prominent: Bool
  @Environment(\.isEnabled) private var enabled

  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .font(.title3.weight(.semibold))
      .padding(.horizontal, 20)
      .frame(height: 44)
      .foregroundStyle(prominent ? Color.white : Color.primary)
      .background(prominent ? AnyShapeStyle(Color.accentColor) : AnyShapeStyle(.regularMaterial), in: Capsule())
      .opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.45)
  }
}
