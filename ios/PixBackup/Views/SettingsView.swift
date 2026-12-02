import SwiftUI

struct SettingsView: View {
    @EnvironmentObject private var settings: SettingsStore
    @EnvironmentObject private var engine: BackupEngine
    @Environment(\.dismiss) private var dismiss
    @State private var serverURL = ""
    @State private var apiKey = ""
    @State private var wifiOnly = true
    @State private var testResult: String?
    @State private var testing = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("pix.example.com", text: $serverURL)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("API key", text: $apiKey)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                } header: {
                    Text("Server")
                } footer: {
                    Text("Create an API key in Pix under Account › API keys. Photos go to the Pix account that owns the key.")
                }

                Section {
                    Toggle("Upload on Wi-Fi only", isOn: $wifiOnly)
                }

                Section {
                    Button(testing ? "Testing…" : "Test connection") {
                        Task { await testConnection() }
                    }
                    .disabled(testing || draftConnection == nil)
                    if let testResult {
                        Text(testResult).font(.footnote)
                    }
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { save() }
                        .disabled(draftConnection == nil)
                }
            }
            .onAppear {
                serverURL = settings.serverURL
                apiKey = settings.apiKey
                wifiOnly = settings.wifiOnly
            }
        }
    }

    private var draftConnection: Connection? {
        let key = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let url = SettingsStore.normalizedURL(serverURL), !key.isEmpty else { return nil }
        return Connection(baseURL: url, apiKey: key, wifiOnly: false)
    }

    private func testConnection() async {
        guard let connection = draftConnection else { return }
        testing = true
        defer { testing = false }
        do {
            let user = try await PixClient(connection: connection).currentUser()
            testResult = "Connected as \(user.displayName)."
        } catch {
            testResult = error.localizedDescription
        }
    }

    private func save() {
        if settings.save(serverURL: serverURL, apiKey: apiKey, wifiOnly: wifiOnly) {
            engine.serverChanged()
        }
        dismiss()
    }
}
