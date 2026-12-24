import AppKit
import SwiftUI

/// Floating inspector card for the selected game: profiles, graphics controls, and launch actions.
struct GameDetail: View {
  let game: GameEntry
  @ObservedObject var model: AppModel

  @State private var showSaveSheet = false
  @State private var newProfileName = ""
  @State private var confirmingDelete = false
  @State private var advancedExpanded = false

  static let width: CGFloat = 390
  private static let padding: CGFloat = 16
  private static let contentWidth = width - 2 * padding

  private var visibleChoices: [ShaderChoice] {
    let base = model.showAllDevPresets ? game.devChoices : game.curatedChoices
    if base.contains(where: { $0.id == model.draftPrefs.shaders }) {
      return base
    }
    if let match = game.devChoices.first(where: { $0.id == model.draftPrefs.shaders }) {
      return base + [match]
    }
    if !model.draftPrefs.shaders.isEmpty {
      return base + [
        ShaderChoice(
          id: model.draftPrefs.shaders,
          label: model.draftPrefs.shaders,
          built: true,
          hasGrass: false
        )
      ]
    }
    return base
  }

  private var selectedChoice: ShaderChoice? {
    visibleChoices.first { $0.id == model.draftPrefs.shaders }
  }

  private var canDeleteSelectedProfile: Bool {
    !GameEntry.builtinProfiles.contains(model.selectedProfileName)
  }

  var body: some View {
    ScrollView(.vertical) {
      VStack(alignment: .leading, spacing: 14) {
        header
        actionSection
        if let pairs = game.comparisons, !pairs.isEmpty {
          BeforeAfterCard(pairs: pairs)
            .id(game.slug)
        }
        Divider()
        profileSection
        if let options = game.options {
          optionsCard(options.filter { !$0.advanced })
          playerAdvancedSection(options.filter(\.advanced))
        } else {
          graphicsCard
          advancedSection
        }
      }
      .frame(width: Self.contentWidth, alignment: .leading)
      .padding(Self.padding)
    }
    .frame(width: Self.width)
    .sheet(isPresented: $showSaveSheet) {
      saveProfileSheet
    }
    .confirmationDialog(
      "Delete profile \"\(model.selectedProfileName)\"?",
      isPresented: $confirmingDelete,
      titleVisibility: .visible
    ) {
      Button("Delete Profile", role: .destructive) {
        model.deleteProfile(name: model.selectedProfileName, for: game)
      }
      Button("Cancel", role: .cancel) {}
    } message: {
      Text("Your graphics settings will revert to another saved profile.")
    }
  }

  // MARK: - Header

  private var header: some View {
    HStack(alignment: .center, spacing: 12) {
      GameArt(game: game, size: 60)
        .shadow(color: .black.opacity(0.18), radius: 4, y: 2)

      VStack(alignment: .leading, spacing: 3) {
        Text(game.title)
          .font(.title3.weight(.semibold))
          .fixedSize(horizontal: false, vertical: true)

        if let status = game.recipeStatus, let label = game.statusLabel {
          HStack(spacing: 6) {
            Text(label)
              .font(.system(size: 10, weight: .bold))
              .padding(.horizontal, 6)
              .padding(.vertical, 2)
              .background(statusBadgeColor(status).opacity(0.16), in: Capsule())
              .foregroundStyle(statusBadgeColor(status))
            if let engine = game.engine, !engine.isEmpty, engine != "unknown" {
              Text(engine)
                .font(.caption)
                .foregroundStyle(.secondary)
            }
          }
        }

        if game.isRunning {
          HStack(spacing: 6) {
            Circle()
              .fill(Color.green)
              .frame(width: 7, height: 7)
            Text("Running")
              .font(.callout.weight(.medium))
              .foregroundStyle(.secondary)
          }
        } else {
          let subtitle = [game.versionLabel, game.appliedSummary]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
            .joined(separator: " · ")
          Text(subtitle)
            .font(.callout)
            .foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
        }
      }
      Spacer(minLength: 0)
    }
  }

  private func statusBadgeColor(_ status: String) -> Color {
    switch status.lowercased() {
    case "verified": return .green
    case "playable": return .blue
    case "experimental": return .orange
    default: return .secondary
    }
  }

  // MARK: - Actions

  private var actionSection: some View {
    VStack(alignment: .leading, spacing: 8) {
      HStack(spacing: 8) {
        Button {
          model.play(game: game)
        } label: {
          Label(
            model.needsApply(for: game) ? "Apply & Play" : "Play",
            systemImage: "play.fill"
          )
          .frame(maxWidth: .infinity)
        }
        .buttonStyle(.borderedProminent)
        .controlSize(.large)
        .disabled(!game.appFound || model.isBusy || game.isRunning)

        if game.isRunning {
          Button {
            model.stop(game: game)
          } label: {
            Label("Stop", systemImage: "stop.fill")
          }
          .buttonStyle(.borderedProminent)
          .tint(.red)
          .controlSize(.large)
          .disabled(model.isBusy)
        }
      }

      if !game.isPlayerApp {
        HStack(spacing: 6) {
          Button("Apply") {
            model.apply(game: game)
          }
          .disabled(!game.appFound || model.isBusy || !model.needsApply(for: game))

          Spacer(minLength: 0)

          Button {
            model.openStudio(for: game)
          } label: {
            Label("Studio", systemImage: "paintbrush.pointed")
          }
          .disabled(model.isBusy)

          Button {
            model.openWorkFolder(for: game)
          } label: {
            Label("Work", systemImage: "folder")
          }
          .help("Open work folder in Finder")
          .disabled(model.isBusy)
        }
        .controlSize(.small)
      }

      if model.isBusy {
        VStack(alignment: .leading, spacing: 5) {
          HStack(spacing: 6) {
            ProgressView().controlSize(.small)
            Text(model.busyDetail ?? model.busyLabel ?? "Working…")
              .font(.caption.weight(.medium))
              .foregroundStyle(.primary)
              .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            if let fraction = model.busyProgress {
              Text("\(Int((fraction * 100).rounded()))%")
                .font(.caption.monospacedDigit())
                .foregroundStyle(.secondary)
            }
          }
          if let fraction = model.busyProgress {
            ProgressView(value: fraction)
              .progressViewStyle(.linear)
          }
        }
        .padding(9)
        .background(.background.opacity(0.55), in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(.separator.opacity(0.5)))
      }

      if !game.appFound {
        Label("Game app not found at \(game.app)", systemImage: "exclamationmark.triangle.fill")
          .font(.caption)
          .foregroundStyle(.orange)
          .fixedSize(horizontal: false, vertical: true)
      }
    }
  }

  // MARK: - Saved Profile

  private var profileSection: some View {
    VStack(alignment: .leading, spacing: 6) {
      HStack(spacing: 8) {
        Text("Saved Profile")
          .font(.subheadline.weight(.medium))
          .foregroundStyle(.secondary)
        if model.hasUnsavedChanges(for: game) {
          Text("Modified")
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .foregroundStyle(.orange)
            .background(Capsule().fill(Color.orange.opacity(0.14)))
        }
        Spacer()
      }

      HStack(spacing: 6) {
        Picker(
          "Saved Profile",
          selection: Binding(
            get: { model.selectedProfileName },
            set: { model.selectProfile($0, for: game) }
          )
        ) {
          ForEach(game.orderedProfileNames, id: \.self) { name in
            Text(name).tag(name)
          }
        }
        .labelsHidden()
        .disabled(model.isBusy)

        Button {
          confirmingDelete = true
        } label: {
          Image(systemName: "trash")
        }
        .help(
          canDeleteSelectedProfile
            ? "Delete profile \"\(model.selectedProfileName)\""
            : "Built-in profiles cannot be deleted"
        )
        .disabled(!canDeleteSelectedProfile || model.isBusy)

        Spacer(minLength: 0)

        Button("Save As…") {
          newProfileName = GameEntry.builtinProfiles.contains(model.selectedProfileName)
            ? "Custom"
            : model.selectedProfileName
          showSaveSheet = true
        }
        .disabled(model.isBusy)
      }
    }
  }

  // MARK: - Options of a finished app

  private func optionsCard(_ options: [GameOption]) -> some View {
    VStack(alignment: .leading, spacing: 12) {
      Text("Graphics & Display")
        .font(.headline)
      ForEach(options) { optionPicker($0) }
    }
    .padding(12)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(.background.opacity(0.45), in: RoundedRectangle(cornerRadius: 10))
    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(.separator.opacity(0.45)))
  }

  private func optionPicker(_ option: GameOption) -> some View {
    VStack(alignment: .leading, spacing: 5) {
      Text(option.label)
        .font(.caption.weight(.medium))
        .foregroundStyle(.secondary)
      Picker(
        option.label,
        selection: Binding(
          get: { model.draftPrefs.options[option.id] ?? option.choices.first?.id ?? "" },
          set: { model.draftPrefs.options[option.id] = $0 }
        )
      ) {
        ForEach(option.choices) { Text($0.label).tag($0.id) }
      }
      .labelsHidden()
      .pickerStyle(.segmented)
      .disabled(model.isBusy || game.isRunning)
      if !option.note.isEmpty {
        Text(option.note)
          .font(.caption)
          .foregroundStyle(.secondary)
          .fixedSize(horizontal: false, vertical: true)
      }
    }
  }

  private func playerAdvancedSection(_ options: [GameOption]) -> some View {
    VStack(alignment: .leading, spacing: 10) {
      if !options.isEmpty {
        DisclosureGroup("Advanced", isExpanded: $advancedExpanded) {
          VStack(alignment: .leading, spacing: 10) {
            ForEach(options) { optionPicker($0) }
          }
          .padding(.top, 4)
        }
        .font(.subheadline.weight(.medium))
      }
      ForEach(game.status.problems, id: \.self) { problem in
        Label(problem, systemImage: "exclamationmark.triangle.fill")
          .font(.caption)
          .foregroundStyle(.orange)
          .fixedSize(horizontal: false, vertical: true)
      }
      Label("Plays with your own save.", systemImage: "checkmark.shield")
        .font(.caption)
        .foregroundStyle(.secondary)
    }
  }

  // MARK: - Graphics & Customization Card

  private var graphicsCard: some View {
    VStack(alignment: .leading, spacing: 12) {
      Text("Graphics & Customization")
        .font(.headline)

      // Mode Picker (only show when this recipe offers multiple shader presets)
      if visibleChoices.count > 1 {
        VStack(alignment: .leading, spacing: 5) {
          Text("Mode")
            .font(.caption.weight(.medium))
            .foregroundStyle(.secondary)
          Picker("Mode", selection: $model.draftPrefs.shaders) {
            ForEach(visibleChoices) { choice in
              Text(choice.cleanLabel).tag(choice.id)
            }
          }
          .labelsHidden()
          .id("\(game.slug)-\(model.showAllDevPresets)-\(visibleChoices.count)")
          .frame(maxWidth: .infinity, alignment: .leading)
          .onChange(of: model.draftPrefs.shaders) { oldID, newID in
            guard let choice = visibleChoices.first(where: { $0.id == newID }) else { return }
            if !choice.hasGrass {
              model.draftPrefs.grass = false
            } else if oldID != newID,
                      let stored = game.profiles[model.selectedProfileName],
                      stored.shaders != newID {
              model.draftPrefs.grass = true
            }
          }

          if let choice = selectedChoice {
            if !choice.built {
              Label(
                "Shader library not built yet — compiles on Apply",
                systemImage: "hammer.fill"
              )
              .font(.caption)
              .foregroundStyle(.orange)
              .fixedSize(horizontal: false, vertical: true)
            } else if choice.hasGrass {
              Label("Includes shell grass shader set", systemImage: "leaf")
                .font(.caption)
                .foregroundStyle(.secondary)
            }
          }
        }
      }

      // Resolution Picker
      if game.resChoices.count > 1 {
        VStack(alignment: .leading, spacing: 5) {
          Text("Resolution")
            .font(.caption.weight(.medium))
            .foregroundStyle(.secondary)
          Picker("Resolution", selection: $model.draftPrefs.res) {
            ForEach(game.resChoices, id: \.self) { res in
              Text(GamePrefs.displayRes(res)).tag(res)
            }
          }
          .labelsHidden()
          .pickerStyle(.segmented)
        }
      }

      // Shadows Picker
      if game.shadowChoices.count > 1 {
        VStack(alignment: .leading, spacing: 5) {
          Text("Shadows")
            .font(.caption.weight(.medium))
            .foregroundStyle(.secondary)
          Picker("Shadows", selection: $model.draftPrefs.shadows) {
            ForEach(game.shadowChoices, id: \.self) { shadow in
              Text(shadow).tag(shadow)
            }
          }
          .labelsHidden()
          .pickerStyle(.segmented)
        }
      }

      // Frame Rate Picker: only for games whose recipe keeps the right speed at 120 (raw 120 Hz doubles fixed-step games)
      if game.hasFps120 ?? false {
        VStack(alignment: .leading, spacing: 5) {
          Text("Frame Rate")
            .font(.caption.weight(.medium))
            .foregroundStyle(.secondary)
          Picker("Frame Rate", selection: $model.draftPrefs.frameGen) {
            Text("60 fps").tag("off")
            Text("120 fps").tag("native120")
          }
          .labelsHidden()
          .pickerStyle(.segmented)
        }
      }

      let hasMainToggles =
        game.hasClouds ||
        game.hasGrassDist ||
        (game.hasUpscale ?? true) ||
        (game.hasGrass ?? false) ||
        (selectedChoice?.hasGrass ?? false)

      if hasMainToggles {
        if visibleChoices.count > 1 || game.resChoices.count > 1 || game.shadowChoices.count > 1 {
          Divider()
        }

        // Per-game enhancement switches only
        VStack(alignment: .leading, spacing: 8) {
          if game.hasClouds {
            prefToggle("HD Clouds (2048px)", isOn: $model.draftPrefs.clouds)
          }
          if game.hasGrassDist {
            prefToggle("Extended Grass Distance", isOn: $model.draftPrefs.grassDist)
          }
          if game.hasUpscale ?? true {
            prefToggle("MetalFX Upscale", isOn: $model.draftPrefs.upscale)
          }
          if (game.hasGrass ?? false) || (selectedChoice?.hasGrass ?? false) {
            prefToggle(
              "Experimental Shell Grass",
              isOn: $model.draftPrefs.grass,
              disabled: !(selectedChoice?.hasGrass ?? false)
            )
          }
        }
      }
    }
    .padding(12)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(.background.opacity(0.45), in: RoundedRectangle(cornerRadius: 10))
    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(.separator.opacity(0.45)))
  }

  private func prefToggle(
    _ title: String,
    isOn: Binding<Bool>,
    disabled: Bool = false
  ) -> some View {
    HStack {
      Text(title).font(.callout)
      Spacer()
      Toggle(title, isOn: isOn)
        .labelsHidden()
        .toggleStyle(.switch)
        .controlSize(.small)
    }
    .disabled(disabled)
    .opacity(disabled ? 0.55 : 1.0)
  }

  // MARK: - Advanced

  private var advancedSection: some View {
    DisclosureGroup("Advanced", isExpanded: $advancedExpanded) {
      VStack(alignment: .leading, spacing: 10) {
        VStack(alignment: .leading, spacing: 6) {
          Toggle("Metal FPS & GPU HUD", isOn: $model.draftPrefs.fps)
            .toggleStyle(.switch)
            .controlSize(.small)
          Toggle(
            "Mute audio",
            isOn: Binding(
              get: { !model.draftPrefs.audio },
              set: { model.draftPrefs.audio = !$0 }
            )
          )
          .toggleStyle(.switch)
          .controlSize(.small)
        }
        .padding(.top, 4)

        Divider()

        if game.hasGrassDist && game.resChoices.contains("1152p") {
          VStack(alignment: .leading, spacing: 4) {
            Toggle(
              "1152p Foliage Clarity (2048×1152)",
              isOn: Binding(
                get: { model.draftPrefs.res == "1152p" },
                set: { model.draftPrefs.res = $0 ? "1152p" : "1080p" }
              )
            )
            .toggleStyle(.switch)
            .controlSize(.small)

            Text("A/B internal scale vs 1080p (36% fewer pixels than 1440p) with MetalFX upscale.")
              .font(.caption)
              .foregroundStyle(.secondary)
          }
          .padding(.top, 4)

          Divider()
        }

        if game.devChoices.count > game.curatedChoices.count {
          VStack(alignment: .leading, spacing: 4) {
            Toggle(
              "Show all dev presets (\(game.devChoices.count))",
              isOn: $model.showAllDevPresets
            )
            .toggleStyle(.switch)
            .controlSize(.small)

            if model.showAllDevPresets {
              Text("Showing all \(game.devChoices.count) dev presets in Mode menu above.")
                .font(.caption)
                .foregroundStyle(.secondary)
            }
          }
          .padding(.top, (game.hasGrassDist && game.resChoices.contains("1152p")) ? 0 : 4)

          Divider()
        }

        VStack(alignment: .leading, spacing: 5) {
          statusRow("Applied Shader", value: game.status.shaders ?? "Stock")
          if let built = game.status.shadersBuilt {
            statusRow("Shaders Built", value: "\(built)")
          }
          if let overrides = game.status.cacheOverrides {
            statusRow("Texture Overrides", value: "\(overrides)")
          }
          if let clouds = game.status.cloudsText {
            statusRow("Clouds", value: clouds)
          }
          if let grassDist = game.status.grassDist {
            statusRow("Grass Distance", value: grassDist)
          }
          statusRow("Host Binary", value: game.status.hostFound ? "Found" : "Missing")
          statusRow("Sandbox Clone", value: game.status.cloneMade ? "Ready" : "Will create on apply")
        }

        if game.hasUpscale ?? true {
          HStack {
            Text("High-Memory Host (6 GiB)")
              .font(.caption)
              .foregroundStyle(.secondary)
            Spacer()
            Button("Rebuild 6 GiB Host") {
              model.buildHost(for: game, appPoolMB: 6144)
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(model.isBusy)
          }
          .padding(.top, 2)
        }

        if !game.status.problems.isEmpty {
          VStack(alignment: .leading, spacing: 4) {
            Label("Problems", systemImage: "exclamationmark.triangle.fill")
              .font(.caption.weight(.semibold))
              .foregroundStyle(.orange)
            ForEach(game.status.problems, id: \.self) { problem in
              Text("• \(problem)")
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            }
          }
          .padding(8)
          .frame(maxWidth: .infinity, alignment: .leading)
          .background(Color.orange.opacity(0.10), in: RoundedRectangle(cornerRadius: 8))
        }
      }
      .padding(.top, 4)
    }
    .font(.subheadline.weight(.medium))
  }

  private func statusRow(_ label: String, value: String) -> some View {
    HStack {
      Text(label)
        .font(.caption)
        .foregroundStyle(.secondary)
      Spacer()
      Text(value)
        .font(.caption.monospacedDigit())
        .foregroundStyle(.primary)
    }
  }

  // MARK: - Save Profile Sheet

  private var saveProfileSheet: some View {
    VStack(alignment: .leading, spacing: 14) {
      Text("Save Profile")
        .font(.title3.weight(.semibold))
      Text("Save your current graphics settings for \(game.title).")
        .font(.callout)
        .foregroundStyle(.secondary)

      TextField("Profile name", text: $newProfileName)
        .textFieldStyle(.roundedBorder)
        .onSubmit { commitSaveProfile() }

      HStack {
        Spacer()
        Button("Cancel") { showSaveSheet = false }
          .keyboardShortcut(.cancelAction)
        Button("Save") { commitSaveProfile() }
          .keyboardShortcut(.defaultAction)
          .disabled(newProfileName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
      }
    }
    .padding(20)
    .frame(width: 340)
  }

  private func commitSaveProfile() {
    let trimmed = newProfileName.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return }
    showSaveSheet = false
    model.saveProfile(name: trimmed, for: game)
  }
}
