import CafresoKit
import SwiftUI

struct SettingsScreen: View {
    @Environment(OfficeStore.self) private var office
    @AppStorage("appearance") private var appearance = Appearance.system
    @State private var connecting = false
    @State private var leaving = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    LabeledContent("Connection", value: state)
                    if !office.address.isEmpty {
                        LabeledContent("Address", value: office.address)
                        Button("Disconnect", role: .destructive) { leaving = true }
                    } else {
                        Button("Connect your office") { connecting = true }.foregroundStyle(Theme.accent)
                    }
                } header: { Text("Your office") } footer: { Text(footer) }
                .listRowBackground(Theme.paper)
                Section("Look") {
                    Picker("Appearance", selection: $appearance) {
                        ForEach(Appearance.allCases) { Text($0.word).tag($0) }
                    }
                }
                .listRowBackground(Theme.paper)
                Section("About") {
                    LabeledContent("Version", value: version)
                }
                .listRowBackground(Theme.paper)
            }
            .scrollContentBackground(.hidden)
            .page()
            .foregroundStyle(Theme.ink)
            .navigationTitle("Settings")
            .sheet(isPresented: $connecting) { ConnectScreen() }
            .confirmationDialog("Disconnect this phone?", isPresented: $leaving, titleVisibility: .visible) {
                Button("Disconnect", role: .destructive) { office.disconnect() }
            } message: { Text("Your office keeps running. You can connect again any time.") }
        }
    }

    private var state: String {
        switch office.link {
        case .practice: return "Practice"
        case .connecting: return "Connecting"
        case .live: return "Connected"
        case .failed: return "Not answering"
        }
    }

    private var footer: String {
        switch office.link {
        case .practice: return "These coworkers and notes are samples. Nothing leaves this phone."
        case .failed(let why): return why
        default: return office.remembered ? "" : "This phone couldn't save the connection, so you'll need to connect again next time."
        }
    }

    private var version: String {
        let info = Bundle.main.infoDictionary
        return "\(info?["CFBundleShortVersionString"] as? String ?? "") (\(info?["CFBundleVersion"] as? String ?? ""))"
    }
}

/// Point the app at an office by address. Nothing is saved until the office answers.
struct ConnectScreen: View {
    @Environment(OfficeStore.self) private var office
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var key = ""
    @State private var busy = false
    @State private var trouble: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Address", text: $address, prompt: Text("192.168.1.20:8787"))
                        .textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
                    SecureField("Office key", text: $key)
                } footer: {
                    Text("Use the address of the computer your office runs on, on the same Wi-Fi. The key is the one your office was started with.")
                }
                .listRowBackground(Theme.paper)
                if let trouble { Notice(text: trouble).listRowBackground(Color.clear).listRowInsets(EdgeInsets()) }
                Section {
                    Button(action: connect) {
                        Group { if busy { ProgressView().tint(Theme.coffee) } else { Text("Connect") } }.frame(maxWidth: .infinity)
                    }
                    .buttonStyle(PixelButton())
                    .disabled(busy || address.trimmingCharacters(in: .whitespaces).isEmpty)
                    .listRowBackground(Color.clear).listRowInsets(EdgeInsets())
                }
            }
            .scrollContentBackground(.hidden)
            .page()
            .foregroundStyle(Theme.ink)
            .navigationTitle("Connect your office")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
        .interactiveDismissDisabled(busy)
    }

    private func connect() {
        busy = true
        trouble = nil
        Task {
            defer { busy = false }
            do {
                let secret = key.trimmingCharacters(in: .whitespacesAndNewlines)
                try await office.connect(OfficeConnection(address: address, pass: secret.isEmpty ? .none : .officeKey(secret)))
                dismiss()
            } catch { trouble = OfficeError.words(error) }
        }
    }
}
