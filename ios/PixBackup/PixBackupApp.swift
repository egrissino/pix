import SwiftUI

@main
@MainActor
struct PixBackupApp: App {
    @StateObject private var settings: SettingsStore
    @StateObject private var engine: BackupEngine
    @Environment(\.scenePhase) private var scenePhase

    init() {
        let settings = SettingsStore()
        let engine = BackupEngine(settings: settings)
        _settings = StateObject(wrappedValue: settings)
        _engine = StateObject(wrappedValue: engine)
        BackgroundBackup.register(engine: engine)
    }

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(settings)
                .environmentObject(engine)
        }
        .onChange(of: scenePhase) { phase in
            switch phase {
            case .active:
                engine.refreshCounts()
                if settings.connection != nil {
                    engine.start(.appOpened)
                }
            case .background:
                BackgroundBackup.schedule()
            default:
                break
            }
        }
    }
}
