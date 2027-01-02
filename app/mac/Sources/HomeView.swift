import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// The home screen: the chosen game large on top, and below it every game, or the chosen one's settings.
struct HomeView: View {
  @ObservedObject var model: AppModel
  @State private var showingDetails = false
  @State private var dropTargeted = false
  /// The cover being dragged to another place, and where its middle is on the shelf.
  @State private var dragged: (slug: String, at: CGPoint)?
  @State private var grip = CGSize.zero
  @FocusState private var keysHere: Bool
  @Environment(\.accessibilityReduceMotion) private var still

  static let margin: CGFloat = 36
  static let ground = Color(red: 0.065, green: 0.07, blue: 0.085)
  private static let gap: CGFloat = 16

  var body: some View {
    GeometryReader { geo in
      ZStack {
        Self.ground.ignoresSafeArea()
        if let game = model.focused {
          let shelf = Shelf(size: geo.size, count: model.shelf.count, all: model.games.count)
          VStack(spacing: 0) {
            stage(game, width: geo.size.width, height: model.showSettings ? max(200, geo.size.height * 0.34) : geo.size.height - shelf.height)
            if model.showSettings {
              SettingsPanel(game: game, model: model, wide: geo.size.width >= 900).transition(.opacity)
            } else {
              library(shelf).transition(.opacity)
            }
          }
        } else {
          emptyState(geo.size)
        }
        status.frame(maxHeight: .infinity, alignment: .bottom).padding(.bottom, 18)
        if dropTargeted { dropHint }
      }
      .frame(width: geo.size.width, height: geo.size.height)
    }
    .animation(still ? nil : .spring(response: 0.34, dampingFraction: 0.86), value: model.showSettings)
    .animation(.easeOut(duration: 0.18), value: model.focusedSlug)
    .animation(.easeOut(duration: 0.18), value: model.toastMessage)
    .toolbar { bar }
    .modifier(Search(model: model, shown: model.games.count > 14 && !model.showSettings))
    .toolbarBackground(.hidden, for: .windowToolbar)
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
    .sheet(isPresented: $model.showingAddGame, onDismiss: { keysHere = true }) { AddGameSheet(model: model) }
    .modifier(ErrorAlert(model: model, active: !model.showingAddGame))
    .confirmationDialog("Close \(model.focused?.displayTitle ?? "the game")?", isPresented: $model.confirmingClose, titleVisibility: .visible) {
      Button("Close Game", role: .destructive) { if let game = model.focused { model.close(game) } }
      Button("Keep Playing", role: .cancel) {}
    } message: {
      Text("You lose anything since your last save in the game.")
    }
    .onAppear { model.start(); keysHere = true }
    .onDisappear { model.stopPolling() }
    .onChange(of: model.showSettings) { keysHere = true }
    .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in model.becameActive() }
  }

  // MARK: - Parts

  /// How large the covers are and how much room the shelf takes: one row, two, or for a larger library half the window and more, with the
  /// next row looking in from below.
  private struct Shelf {
    let cover: CGFloat, columns: Int, height: CGFloat, large: Bool

    init(size: CGSize, count: Int, all: Int? = nil) {
      let all = all ?? count
      let room = size.width - 2 * HomeView.margin, wanted = min(220, max(116, size.height * 0.2))
      columns = max(3, Int((room + HomeView.gap) / (wanted + HomeView.gap)))
      let fill = (room - CGFloat(columns - 1) * HomeView.gap) / CGFloat(columns)
      cover = all >= columns ? min(fill, wanted * 1.15) : wanted
      let rows = (all + columns - 1) / columns
      large = rows > 2
      let shown = large ? 2.45 : CGFloat(rows)
      height = min(size.height - (large ? 200 : 230), shown * cover + CGFloat(min(rows, 3) - 1) * HomeView.gap + 24 + (large ? 0 : 32))
    }

    /// The place on the shelf a point is over.
    func index(at p: CGPoint, count: Int) -> Int {
      let step = cover + HomeView.gap
      let column = min(columns - 1, max(0, Int(p.x / step))), row = max(0, Int(p.y / step))
      return min(count - 1, row * columns + column)
    }

    func middle(_ i: Int) -> CGPoint {
      let step = cover + HomeView.gap
      return CGPoint(x: CGFloat(i % columns) * step + cover / 2, y: CGFloat(i / columns) * step + cover / 2)
    }
  }

  /// The chosen game: its picture, its name, Play, its mode and settings.
  private func stage(_ game: GameEntry, width: CGFloat, height: CGFloat) -> some View {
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
          if let series = game.titleParts.series { Text(series).font(.system(size: height > 600 ? 22 : height > 330 ? 18 : 15, weight: .semibold)).lineLimit(1) }
          Text(game.titleParts.name).font(.system(size: height > 600 ? 56 : height > 330 ? 42 : 32, weight: .bold)).lineLimit(height > 330 ? 2 : 1).minimumScaleFactor(0.6)
        }
        .shadow(color: .black.opacity(0.6), radius: 8)
      }
      HStack(spacing: 10) { actions(game, narrow: width < 860) }
    }
    .padding(.horizontal, Self.margin)
    .padding(.bottom, 22)
    .frame(maxWidth: .infinity, alignment: .leading)
    .frame(height: height)
    .background { HeroArt(game: game, picture: IconCache.hero(for: game)).ignoresSafeArea(edges: .top) }
    .foregroundStyle(.white)
  }

  private static let logo = Bundle.main.url(forResource: "AppIcon", withExtension: "icns").flatMap { NSImage(contentsOf: $0) }

  /// The app's name, adding a game, and what is rarely needed, beside the window's own buttons.
  @ToolbarContentBuilder private var bar: some ToolbarContent {
    if model.showSettings {   // the way out is where every Mac app has it, and the only thing there
      ToolbarItem(placement: .navigation) {
        Button { model.showSettings = false } label: { Label("Back", systemImage: "chevron.left").labelStyle(.titleAndIcon) }.help("Back to your games (Esc)")
      }
    } else if #available(macOS 26, *) {
      ToolbarItem(placement: .navigation) { name }.sharedBackgroundVisibility(.hidden)
    } else {
      ToolbarItem(placement: .navigation) { name }
    }
    if #available(macOS 26, *) { ToolbarSpacer(.flexible, placement: .primaryAction) } else { ToolbarItem(placement: .primaryAction) { Spacer() } }
    if !model.showSettings {
      ToolbarItem(placement: .primaryAction) {
        Button { model.showingAddGame = true } label: { Label("Add Game", systemImage: "plus").labelStyle(.titleAndIcon) }
          .disabled(model.adding != nil)
          .help(model.adding == nil ? "Add a game" : "One game at a time.")
      }
    }
    if let game = model.focused {
      ToolbarItem(placement: .primaryAction) {
        Menu { menu(game) } label: { Label("More", systemImage: "ellipsis") }
          .menuIndicator(.hidden)
          .help("More for \(game.displayTitle)")
      }
    }
  }

  private var name: some View {
    HStack(spacing: 8) {
      if let logo = Self.logo { Image(nsImage: logo).resizable().interpolation(.high).frame(width: 26, height: 26).accessibilityHidden(true) }
      Text("NXRemaster").font(.system(size: 15, weight: .semibold)).foregroundStyle(.white).shadow(color: .black.opacity(0.5), radius: 4)
    }
    .fixedSize()
    .padding(.leading, 4)
  }

  /// Adding a game, and short messages, over the bottom of the window.
  @ViewBuilder private var status: some View {
    VStack(spacing: 8) {
      if let message = model.toastMessage { capsule { Text(message) } }
      if let adding = model.adding {
        capsule {
          if let fraction = adding.progress { ProgressView(value: min(1, max(0, fraction))).frame(width: 180) } else { ProgressView().controlSize(.small) }
          Text(adding.text).truncationMode(.middle)
          if !adding.stopping { Button("Cancel") { model.cancelImport() }.help("Stop adding this game") }
        }
      }
    }
    .padding(.horizontal, Self.margin)
  }

  private func capsule(@ViewBuilder _ content: () -> some View) -> some View {
    HStack(spacing: 12, content: content)
      .font(.callout).lineLimit(1)
      .padding(.horizontal, 18).padding(.vertical, 10)
      .background(.regularMaterial, in: Capsule())
      .shadow(color: .black.opacity(0.4), radius: 12, y: 4)
      .transition(.opacity)
  }

  private func library(_ shelf: Shelf) -> some View {
    ScrollViewReader { scroller in
      ScrollView {
        LazyVGrid(columns: Array(repeating: GridItem(.fixed(shelf.cover), spacing: Self.gap), count: shelf.columns), alignment: .leading, spacing: Self.gap) {
          ForEach(model.shelf) { game in
            Button {
              model.focusedSlug = game.slug
              // Only a mouse event has a click count: asking a key press for it ends the app.
              if let event = NSApplication.shared.currentEvent, [.leftMouseDown, .leftMouseUp].contains(event.type), event.clickCount == 2 { if game.isRunning { model.returnToGame(game) } else { model.play(game) } }
            } label: { CoverTile(game: game, size: shelf.cover, focused: game.slug == model.focused?.slug) }
              .buttonStyle(.plain)
              .opacity(dragged?.slug == game.slug ? 0 : 1)
              .highPriorityGesture(drag(game, shelf))
              .id(game.slug)
              .contextMenu { menu(game) }
              .help(game.displayTitle)
              .accessibilityLabel(game.displayTitle)
              .accessibilityValue(game.isRunning ? "Playing now" : game.blocker ?? "")
              .accessibilityAddTraits(game.slug == model.focused?.slug ? .isSelected : [])
              .accessibilityAction(named: "Move Left") { model.place(game, by: -1) }
              .accessibilityAction(named: "Move Right") { model.place(game, by: 1) }
          }
        }
        .overlay(alignment: .topLeading) {
          if let dragged, let game = model.games.first(where: { $0.slug == dragged.slug }) {
            GameArt(game: game, size: shelf.cover).scaleEffect(1.06).shadow(color: .black.opacity(0.6), radius: 16, y: 8).position(dragged.at).allowsHitTesting(false)
          }
        }
        .coordinateSpace(.named("shelf"))
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay { if model.shelf.isEmpty { Text("No game with that name").foregroundStyle(.secondary).padding(.top, 60) } }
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

  /// Dragging a cover: the others make room as it passes them.
  private func drag(_ game: GameEntry, _ shelf: Shelf) -> some Gesture {
    DragGesture(minimumDistance: 6, coordinateSpace: .named("shelf"))
      .onChanged { move in
        guard model.search.isEmpty, let at = model.games.firstIndex(where: { $0.slug == game.slug }) else { return }
        if dragged == nil { model.focusedSlug = game.slug }
        let start = dragged == nil ? shelf.middle(at) : nil   // it stays under the pointer where it was taken
        if let start { grip = CGSize(width: start.x - move.startLocation.x, height: start.y - move.startLocation.y) }
        let middle = CGPoint(x: move.location.x + grip.width, y: move.location.y + grip.height)
        dragged = (game.slug, middle)
        let over = shelf.index(at: middle, count: model.games.count)
        if over != at { withAnimation(still ? nil : .snappy(duration: 0.22)) { model.place(game.slug, at: model.games[over].slug) } }
      }
      .onEnded { _ in
        guard let at = model.games.firstIndex(where: { $0.slug == game.slug }), dragged != nil else { return }
        withAnimation(still ? nil : .snappy(duration: 0.18)) { dragged?.at = shelf.middle(at) } completion: { dragged = nil }
      }
  }

  @ViewBuilder private func actions(_ game: GameEntry, narrow: Bool) -> some View {
    if model.isBusy && model.busySlug == game.slug {
      progress
    } else if model.isAdding(game), !game.isRunning {
      Text("This game is still being added.").frame(minHeight: 40)
    } else if let blocker = game.blocker, !game.isRunning {
      Label(blocker, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange).lineLimit(2)
      if !game.appFound {
        Button("Add Its Files…") { model.showingAddGame = true }.buttonStyle(BigButton(prominent: true)).fixedSize()
      } else {
        Button("Show Why") { showingDetails = true }
          .buttonStyle(BigButton(prominent: false))
          .fixedSize()
          .popover(isPresented: $showingDetails) {
            WhyNot(game: game, model: model) { showingDetails = false }
          }
      }
    } else {
      let mode = model.modeOption(game), tight = narrow && game.isDraft && (mode?.choices.count ?? 0) > 3   // everything there can be, in the smallest window
      if game.isRunning {
        Button { model.returnToGame(game) } label: { Text("Back to Game") }.buttonStyle(BigButton(prominent: true)).fixedSize()
        Button { model.confirmingClose = true } label: { Text("Close Game") }.buttonStyle(BigButton(prominent: false)).fixedSize()
      } else {
        Button { model.play(game) } label: { Label("Play", systemImage: "play.fill").frame(minWidth: tight ? 60 : 84) }
          .buttonStyle(BigButton(prominent: true))
          .fixedSize()
          .disabled(!model.canPlay(game))
      }
      if let mode {
        ModePicker(mode: mode, tight: tight, selected: model.value(mode, of: game), detail: { model.modeDetail($0, of: game) }) { model.set(mode, to: $0, for: game) }
          .help(game.isRunning ? "Applies next time you play." : "Resolution and frames per second.")
      }
      if game.isDraft, !(narrow && game.isRunning) {   // still in the menu
        Button { model.copyPrompt(for: game) } label: { Label("Remaster with AI", systemImage: "sparkles") }
          .buttonStyle(BigButton(prominent: false))
          .fixedSize()
          .help("Copies instructions for Claude Code, Codex or another AI that can work on this Mac.")
      }
      if !model.showSettings {
        Button("Settings") { model.openSettings() }
          .buttonStyle(BigButton(prominent: false))
          .fixedSize()
      }
    }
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
    Button("Change Picture…") { model.choosePicture(for: game) }
    Button("Edit Textures…") { model.openStudio(for: game) }
    Button("Copy AI Instructions") { model.copyPrompt(for: game) }
    Divider()
    if !model.order.isEmpty { Button("Sort Games by Last Played") { model.sortByLastPlayed() } }
    Button("Show Remaster Folder") { model.openWorkFolder(for: game) }
    if game.appFound {
      Button("Show Game in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: game.app)]) }
    }
  }

  /// No games yet: the same screen with empty places, the first of which adds one.
  @ViewBuilder private func emptyState(_ size: CGSize) -> some View {
    if !model.hasLoadedOnce || !model.setupChecked {
      VStack(spacing: 16) {
        ProgressView().controlSize(.large)
        if model.preparing { Text("Getting ready. This takes a few seconds, once.").foregroundStyle(.secondary) }
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
    } else if let setup = model.setup, !setup.ready {
      VStack(spacing: 14) {
        Text("Welcome to NXRemaster").font(.system(size: 32, weight: .bold))
        SetupSteps(setup: setup, model: model)
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
    } else {
      let shelf = Shelf(size: size, count: 100)   // two full rows
      let adding = model.adding != nil
      VStack(alignment: .leading, spacing: 0) {
        VStack(alignment: .leading, spacing: 14) {
          Spacer(minLength: 0)
          VStack(alignment: .leading, spacing: 4) {
            Text(adding ? "Adding your first game" : "Add your first game").font(.system(size: 42, weight: .bold)).lineLimit(1).minimumScaleFactor(0.6)
            Text(adding ? "It shows up here when it is ready." : "Drop a Switch game anywhere in this window, or choose its file.").font(.title3).foregroundStyle(.secondary)
          }
          Button { model.showingAddGame = true } label: { Label("Add Game", systemImage: "plus") }
            .buttonStyle(BigButton(prominent: true)).fixedSize().disabled(adding)
        }
        .padding(.bottom, 22)
        .frame(height: size.height - shelf.height)
        LazyVGrid(columns: Array(repeating: GridItem(.fixed(shelf.cover), spacing: Self.gap), count: shelf.columns), alignment: .leading, spacing: Self.gap) {
          ForEach(0..<shelf.columns * 2, id: \.self) { i in
            if i == 0 {
              Button { model.showingAddGame = true } label: { EmptySlot(size: shelf.cover, adding: adding) }
                .buttonStyle(.plain).disabled(adding).accessibilityLabel("Add Game")
            } else {
              RoundedRectangle(cornerRadius: GameArt.radius(shelf.cover)).fill(.white.opacity(0.03)).frame(height: shelf.cover).accessibilityHidden(true)
            }
          }
        }
        .padding(.top, 24)
        .frame(height: shelf.height, alignment: .top)
      }
      .padding(.horizontal, Self.margin)
      .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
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
    guard providers.count == 1 else { model.errorMessage = GameFiles.tooMany; return true }
    guard let provider = providers.first, provider.canLoadObject(ofClass: URL.self) else { return false }
    _ = provider.loadObject(ofClass: URL.self) { url, _ in
      guard let url else { return }
      Task { @MainActor in
        if let problem = GameFiles.problem([url]) { model.errorMessage = problem } else { model.importGame(source: url) }
      }
    }
    return true
  }
}

/// A search field in the toolbar once there are more games than fit on the screen.
private struct Search: ViewModifier {
  @ObservedObject var model: AppModel
  let shown: Bool

  func body(content: Content) -> some View {
    if shown { content.searchable(text: $model.search, placement: .toolbar, prompt: "Find a game") } else { content }
  }
}

/// What went wrong, with its first line as the title. Only the front one of the window and its sheet shows it.
struct ErrorAlert: ViewModifier {
  @ObservedObject var model: AppModel
  let active: Bool

  func body(content: Content) -> some View {
    content.alert(model.errorTitle, isPresented: Binding(get: { active && model.errorMessage != nil }, set: { if !$0, active { model.errorMessage = nil } })) {
      Button("OK") { model.errorMessage = nil }.keyboardShortcut(.defaultAction)
    } message: {
      Text(model.errorDetail)
    }
  }
}

/// Why a game cannot start, what to do, and the button for it.
struct WhyNot: View {
  let game: GameEntry
  @ObservedObject var model: AppModel
  let done: () -> Void

  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      Text(game.status.why.flatMap { $0.isEmpty ? nil : $0 } ?? "This game cannot start. Add it again to repair it.").fixedSize(horizontal: false, vertical: true)
      HStack {
        Button("Copy Details") { model.copyDetails(of: game); done() }
        Spacer()
        switch game.status.fix {
        case "add": Button("Add Game…") { done(); model.showingAddGame = true }.keyboardShortcut(.defaultAction).disabled(model.adding != nil)
        case "replace": Button("Show in Finder") { done(); NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: game.app)]) }.keyboardShortcut(.defaultAction)
        default: EmptyView()
        }
      }
    }
    .frame(width: 320, alignment: .leading)
    .padding(16)
  }
}

/// The place the first game goes.
struct EmptySlot: View {
  let size: CGFloat
  let adding: Bool
  @State private var hovered = false

  var body: some View {
    let shape = RoundedRectangle(cornerRadius: GameArt.radius(size))
    shape.fill(.white.opacity(hovered ? 0.1 : 0.05))
      .overlay { shape.strokeBorder(.white.opacity(hovered ? 0.6 : 0.35), style: StrokeStyle(lineWidth: 1.5, dash: [6, 5])) }
      .overlay { if adding { ProgressView() } else { Image(systemName: "plus").font(.system(size: 28, weight: .light)).foregroundStyle(.white.opacity(0.8)) } }
      .frame(width: size, height: size)
      .contentShape(shape)
      .onHover { hovered = $0 }
  }
}

/// What a new Mac still needs, and the button that gets it.
struct SetupSteps: View {
  let setup: SetupState
  @ObservedObject var model: AppModel

  var body: some View {
    VStack(spacing: 14) {
      Text("Your Mac needs these first.").foregroundStyle(.secondary)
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
      Text("Opens Terminal and asks before installing.").font(.callout).foregroundStyle(.secondary)
    }
  }
}

/// Which files can be a game.
enum GameFiles {
  static let extensions = ["nsp", "nsz", "xci", "xcz", "nup"]
  static let refusal = "That is not a game file.\n\nUse an .nsp, .xci or .nup file, or a folder with them."

  static let tooMany = "Add one thing at a time.\n\nPut a game, its update and its DLC in one folder, and drop the folder."

  /// Why these cannot be added, or nil when they can.
  static func problem(_ urls: [URL]) -> String? { urls.count > 1 ? tooMany : urls.allSatisfy(accepts) ? nil : refusal }

  static func accepts(_ url: URL) -> Bool {
    var folder: ObjCBool = false
    guard FileManager.default.fileExists(atPath: url.path, isDirectory: &folder) else { return false }
    return folder.boolValue || extensions.contains(url.pathExtension.lowercased())
  }
}

/// A picture of the game itself, fading into the window; its cover, out of focus, when there is none yet.
struct HeroArt: View {
  let game: GameEntry
  let picture: NSImage?   // given, not read here: a new picture has the old one's path, so the game alone would look unchanged

  var body: some View {
    GeometryReader { geo in
      ZStack {
        if let picture {
          Image(nsImage: picture).resizable().interpolation(.high).aspectRatio(contentMode: .fill)
            .frame(width: geo.size.width, height: geo.size.height).clipped()
        } else if let cover = IconCache.image(for: game) {
          Image(nsImage: cover).resizable().aspectRatio(contentMode: .fill)
            .frame(width: geo.size.width, height: geo.size.height).blur(radius: 50, opaque: true).clipped()
          Color.black.opacity(0.3)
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
  let tight: Bool
  let selected: String
  let detail: (String) -> String   // "4K@30"
  let choose: (String) -> Void
  @State private var hovered: String?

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
            .padding(.horizontal, tight ? 9 : 14)
            .frame(height: 34)
            .background(.white.opacity(on ? 0.24 : hovered == choice.id ? 0.1 : 0), in: Capsule())
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityLabel([choice.label, detail(choice.id).replacingOccurrences(of: "@", with: " at ")].filter { !$0.isEmpty }.joined(separator: ", "))
        .onHover { hovered = $0 ? choice.id : hovered == choice.id ? nil : hovered }
        .accessibilityAddTraits(on ? .isSelected : [])
      }
    }
    .padding(3)
    .background { Pill() }
    .fixedSize()
    .accessibilityElement(children: .contain)
    .accessibilityLabel("Mode")
  }
}

struct CoverTile: View {
  let game: GameEntry
  let size: CGFloat
  let focused: Bool
  @State private var hovered = false
  @Environment(\.accessibilityReduceMotion) private var still

  var body: some View {
    GameArt(game: game, size: size)
      .overlay(alignment: .topTrailing) {
        if game.isRunning {
          Image(systemName: "play.circle.fill").font(.system(size: 22)).foregroundStyle(.white, .green).padding(8)
        } else if game.blocker != nil {
          Image(systemName: "exclamationmark.circle.fill").font(.system(size: 22)).foregroundStyle(.white, .orange).padding(8)
        }
      }
      .brightness(hovered && !focused ? 0.05 : 0)
      .scaleEffect(hovered && !focused && !still ? 1.03 : 1)
      .animation(.easeOut(duration: 0.12), value: hovered)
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

/// What a button lies on, so it shows on bright and on black pictures alike.
struct Pill: View {
  var lit = false

  var body: some View {
    Capsule().fill(.black.opacity(0.45)).overlay { Capsule().fill(.white.opacity(lit ? 0.24 : 0.14)) }
  }
}

struct BigButton: ButtonStyle {
  let prominent: Bool

  func makeBody(configuration: Configuration) -> some View { Face(configuration: configuration, prominent: prominent) }

  private struct Face: View {
    let configuration: ButtonStyleConfiguration
    let prominent: Bool
    @Environment(\.isEnabled) private var enabled
    @State private var hovered = false

    var body: some View {
      configuration.label
        .font(.body.weight(.semibold))
        .padding(.horizontal, 18)
        .frame(height: 40)
        .foregroundStyle(prominent ? Color.black : Color.white)
        .background { if prominent { Capsule().fill(.white.opacity(hovered ? 0.88 : 1)) } else { Pill(lit: hovered) } }
        .contentShape(Capsule())
        .opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.45)
        .onHover { hovered = $0 }
    }
  }
}
