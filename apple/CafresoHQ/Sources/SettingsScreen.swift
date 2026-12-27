import CafresoKit
import SwiftUI

struct SettingsScreen: View {
    @Environment(OfficeStore.self) private var office
    @AppStorage("appearance") private var appearance = Appearance.system
    @State private var connecting = false
    @State private var leaving = false
    @State private var trouble: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    LabeledContent("Connection", value: state)
                    if !office.address.isEmpty {
                        LabeledContent("Address", value: office.address)
                        Button("Disconnect", role: .destructive) { leaving = true }.foregroundStyle(Theme.alert)
                    } else {
                        Button("Connect your office") { connecting = true }.foregroundStyle(Theme.accent)
                    }
                } header: { Text("Your office") } footer: { Text(footer) }
                .listRowBackground(Theme.paper)
                if office.isHosted {
                    Section {
                        Button("Delete my account", role: .destructive, action: deleteAccount).foregroundStyle(Theme.alert)
                    } footer: {
                        Text(trouble ?? "Opens the Cafreso page where you delete your hosted office, its files and its saved copies.")
                    }
                    .listRowBackground(Theme.paper)
                }
                Section("Look") {
                    Picker("Appearance", selection: $appearance) {
                        ForEach(Appearance.allCases) { Text($0.word).tag($0) }
                    }
                }
                .listRowBackground(Theme.paper)
                Section("About") {
                    LabeledContent("Version", value: version)
                    LabeledContent("Help", value: Support.email).textSelection(.enabled)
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

    private func deleteAccount() {
        guard let window = UIWindow.front else { return }
        Task {
            do { if try await HostedSignIn(window: window).deleteAccount() { office.forget() } } catch { trouble = OfficeError.words(error) }
        }
    }

    private var state: String {
        switch office.link {
        case .practice: return "Practice"
        case .connecting: return "Connecting"
        case .waking: return "Waking up"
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

private extension UIWindow {
    /// The window on screen, for the system's sign-in sheet to open over.
    static var front: UIWindow? {
        UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first { $0.activationState == .foregroundActive }?.keyWindow
    }
}

/// Point the app at an office: a code, a Cafreso sign-in, or an address. Nothing is saved until the office answers.
struct ConnectScreen: View {
    @Environment(OfficeStore.self) private var office
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var key = ""
    @State private var scanning = false
    @State private var busy = false
    @State private var trouble: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Button { scanning = true } label: { Label("Scan the code", systemImage: "qrcode.viewfinder").frame(maxWidth: .infinity) }
                        .buttonStyle(PixelButton())
                        .listRowBackground(Color.clear).listRowInsets(EdgeInsets())
                } footer: {
                    Text("On your computer, open CafresoHQ, then Settings, Account, Phones, and choose Show code.")
                }
                .disabled(busy)
                Section {
                    Button(action: signIn) { Text("Sign in to your hosted office") }.foregroundStyle(Theme.accent)
                } footer: {
                    Text("If Cafreso runs your office for you, sign in on Cafreso's own page.")
                }
                .listRowBackground(Theme.paper)
                .disabled(busy)
                Section {
                    TextField("Address", text: $address, prompt: Text("192.168.1.20:8787"))
                        .textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
                    SecureField("Office key", text: $key)
                } header: { Text("Or type the address") } footer: {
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
        .sheet(isPresented: $scanning) {
            ScanScreen { url in
                scanning = false
                run { try await office.pair(PairingLink(url)) }
            }
        }
    }

    private func connect() {
        let secret = key.trimmingCharacters(in: .whitespacesAndNewlines)
        run { try await office.connect(OfficeConnection(address: address, pass: secret.isEmpty ? .none : .officeKey(secret))) }
    }

    private func signIn() {
        guard let window = UIWindow.front else { return }
        run { try await office.signIn(window: window) }
    }

    private func run(_ work: @escaping () async throws -> Void) {
        busy = true
        trouble = nil
        Task {
            defer { busy = false }
            do {
                try await work()
                dismiss()
            } catch ConnectionProblem.cancelled {
                // They closed the sign-in themselves, so there is nothing to explain.
            } catch { trouble = OfficeError.words(error) }
        }
    }
}
