import SwiftUI

struct ContentView: View {
    @EnvironmentObject private var settings: SettingsStore
    @EnvironmentObject private var engine: BackupEngine
    @State private var showingSettings = false

    var body: some View {
        NavigationStack {
            List {
                Section("Server") {
                    if settings.connection == nil {
                        Button("Set up the server") { showingSettings = true }
                    } else {
                        LabeledContent("Address", value: settings.serverURL)
                        LabeledContent("Uploads", value: settings.wifiOnly ? "Wi-Fi only" : "Wi-Fi and cellular")
                    }
                }

                Section("Library") {
                    LabeledContent("Photos and videos", value: "\(engine.libraryCount)")
                    LabeledContent("Backed up", value: "\(engine.backedUpCount)")
                    LabeledContent("Waiting", value: "\(max(engine.libraryCount - engine.backedUpCount, 0))")
                    if engine.accessStatus == .limited {
                        Text("Pix Backup can only see the photos you picked. Allow access to all photos in the Settings app to back up everything.")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }

                Section("Status") {
                    StatusRows()
                }

                Section {
                    if engine.isRunning {
                        Button("Stop", role: .destructive) { engine.cancel() }
                    } else {
                        Button("Back up now") { engine.start(.manual) }
                            .disabled(settings.connection == nil)
                    }
                }

                if let failures = engine.lastSummary?.failures, !failures.isEmpty {
                    Section("Not uploaded") {
                        ForEach(failures, id: \.self) { failure in
                            Text(failure).font(.footnote)
                        }
                    }
                }
            }
            .navigationTitle("Pix Backup")
            .toolbar {
                Button("Settings") { showingSettings = true }
            }
            .refreshable { engine.refreshCounts() }
            .sheet(isPresented: $showingSettings) {
                SettingsView()
                    .environmentObject(settings)
                    .environmentObject(engine)
            }
        }
    }
}

private struct StatusRows: View {
    @EnvironmentObject private var engine: BackupEngine

    var body: some View {
        switch engine.phase {
        case .idle:
            Text("Not started")
        case .running:
            if let progress = engine.progress {
                ProgressView(value: Double(progress.processedAssets), total: Double(max(progress.totalAssets, 1)))
                Text("\(progress.processedAssets) of \(progress.totalAssets) new items")
                if let file = progress.currentFile {
                    Text(file).font(.footnote).foregroundStyle(.secondary)
                }
            } else {
                ProgressView("Looking for new photos…")
            }
        case .finished:
            if let summary = engine.lastSummary {
                Text("Uploaded \(summary.uploaded), already on Pix \(summary.alreadyOnServer)")
            } else {
                Text("Up to date")
            }
        case .cancelled:
            Text("Stopped. It continues where it left off next time.")
        case let .failed(message):
            Text(message).foregroundStyle(.red)
        }
        if let lastRunAt = engine.lastRunAt {
            LabeledContent("Last finished", value: lastRunAt.formatted(date: .abbreviated, time: .shortened))
        }
    }
}
