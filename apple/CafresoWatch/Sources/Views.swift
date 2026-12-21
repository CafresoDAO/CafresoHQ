import SwiftUI

extension Mood {
    var tint: Color {
        switch self {
        case .needsYou: return .orange
        case .working: return .cyan
        case .upset: return .red
        case .happy: return .green
        case .resting: return .gray
        case .asleep: return .indigo
        }
    }
}

struct RootView: View {
    @EnvironmentObject private var office: Office
    @State private var settings = false
    @State private var path: [String] = []
    @State private var gallery = UserDefaults.standard.bool(forKey: "debugGallery")

    var body: some View {
        NavigationStack(path: $path) {
            Group {
                if office.coworkers.isEmpty {
                    EmptyOffice(settings: $settings)
                } else {
                    Tower()
                }
            }
            .navigationDestination(for: String.self) { key in CoworkerDetail(key: key) }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button { settings = true } label: { Image(systemName: "gearshape") }
                        .accessibilityLabel("Office settings")
                }
            }
            .sheet(isPresented: $settings) { SettingsView() }
            #if DEBUG
            .sheet(isPresented: $gallery) { MoodGallery() }
            #endif
        }
        #if DEBUG
        // For screenshots: `-debugOpen Vera` opens that coworker, `-debugSettings YES` the settings.
        .onChange(of: office.coworkers.isEmpty) { _, empty in
            if !empty, path.isEmpty, let name = UserDefaults.standard.string(forKey: "debugOpen"),
               let who = office.coworkers.first(where: { $0.name == name }) { path = [who.key] }
            if UserDefaults.standard.bool(forKey: "debugSettings") { settings = true }
            // `-debugDo allow`, `-debugDo stop:Kip` or `-debugDo "ask:Kip:Check the links"` presses that button once.
            if !empty, let todo = UserDefaults.standard.string(forKey: "debugDo") {
                let parts = todo.split(separator: ":", maxSplits: 2).map(String.init)
                Task {
                    if parts[0] == "allow", let who = office.coworkers.first(where: { !$0.asks.isEmpty }) {
                        await office.decide(who.asks[0], allow: true, for: who)
                    } else if parts.count > 1, let who = office.coworkers.first(where: { $0.name == parts[1] }) {
                        if parts[0] == "stop" { await office.stopJob(who) }
                        if parts[0] == "ask", parts.count > 2 { _ = await office.ask(who, parts[2]) }
                    }
                }
            }
        }
        #endif
    }
}

private struct EmptyOffice: View {
    @EnvironmentObject private var office: Office
    @Binding var settings: Bool

    var body: some View {
        VStack(spacing: 8) {
            switch office.link {
            case .failed(let why):
                Image(systemName: "wifi.slash").font(.title2).foregroundStyle(.orange)
                Text(why).font(.footnote).multilineTextAlignment(.center)
                Button("Office settings") { settings = true }
            default:
                ProgressView()
                Text("Finding your office").font(.footnote).foregroundStyle(.secondary)
            }
        }
        .padding()
    }
}

private struct CoworkerDetail: View {
    @EnvironmentObject private var office: Office
    let key: String
    @State private var prompt = ""
    @State private var trouble: String?
    @State private var busy = false

    private var who: Coworker? { office.coworkers.first { $0.key == key } }

    var body: some View {
        if let who {
            List {
                Section {
                    HStack(spacing: 8) {
                        Person(look: who.look, mood: who.mood == .working ? .resting : who.mood).padding(.top, 8)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(who.mood.word).font(.headline).foregroundStyle(who.mood.tint)
                            if !who.role.isEmpty { Text(who.role).font(.caption2).foregroundStyle(.secondary) }
                        }
                    }
                    Text(who.line).font(.footnote)
                }
                ForEach(who.asks) { ask in
                    Section("Waiting for you") {
                        Text(ask.summary).font(.footnote)
                        Button { act { await office.decide(ask, allow: true, for: who) } } label: {
                            Label("Yes, go ahead", systemImage: "checkmark")
                        }
                        .tint(.green)
                        Button(role: .destructive) { act { await office.decide(ask, allow: false, for: who) } } label: {
                            Label("No", systemImage: "xmark")
                        }
                    }
                }
                if who.mood == .working {
                    Section {
                        Button(role: .destructive) { act { await office.stopJob(who) } } label: {
                            Label("Stop this job", systemImage: "stop.fill")
                        }
                    }
                }
                if !who.id.isEmpty {
                    Section("Orders") {
                        ForEach(Order.quick, id: \.title) { order in
                            Button { act { trouble = await office.ask(who, order.prompt) } } label: {
                                Label(order.title, systemImage: order.icon)
                            }
                        }
                        TextField("Say a new job", text: $prompt)
                            .onSubmit {
                                let p = prompt
                                prompt = ""
                                act { trouble = await office.ask(who, p) }
                            }
                        if let trouble { Text(trouble).font(.caption2).foregroundStyle(.orange) }
                    }
                }
                Section {
                    Text(who.jobsToday == 1 ? "1 job today" : "\(who.jobsToday) jobs today")
                        .font(.caption2).foregroundStyle(.secondary)
                }
            }
            .disabled(busy)
            .navigationTitle(who.name)
        } else {
            Text("This coworker is no longer in the office.").font(.footnote).padding()
        }
    }

    private func act(_ work: @escaping () async -> Void) {
        busy = true
        Task { await work(); busy = false }
    }
}

struct SettingsView: View {
    @EnvironmentObject private var office: Office
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var key = ""

    var body: some View {
        List {
            Section("Your office") {
                TextField("Address", text: $address)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                SecureField("Office key, if it has one", text: $key)
            }
            Section {
                Button("Connect") {
                    office.connect(address: address, key: key.isEmpty ? nil : key)
                    dismiss()
                }
                .disabled(address.trimmingCharacters(in: .whitespaces).isEmpty)
                if !office.address.isEmpty {
                    Button("Disconnect", role: .destructive) {
                        office.connect(address: "", key: "")
                        dismiss()
                    }
                }
            } footer: {
                switch office.link {
                case .practice: Text("Practice: these coworkers are samples. Nothing is sent anywhere.")
                case .connecting: Text("Connecting.")
                case .live: Text("Connected to \(office.address).")
                case .failed(let why): Text(why)
                }
            }
        }
        .onAppear { address = office.address }
    }
}

#if DEBUG
/// Every mood on one screen, for checking the drawings: launch with `-debugGallery YES`.
private struct MoodGallery: View {
    private let all: [(String, Mood)] = [("rose", .needsYou), ("teal", .working), ("sun", .happy),
                                         ("leaf", .upset), ("sky", .resting), ("mint", .asleep)]
    var body: some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 2), count: 3), spacing: 6) {
            ForEach(all, id: \.0) { who in
                VStack(spacing: 2) {
                    Person(look: who.0, mood: who.1).padding(.top, 10)
                    Text(who.1.word).font(.system(size: 9))
                }
            }
        }
        .padding(.top, 8)
        .background(Art.cream.opacity(0.25))
    }
}
#endif

/// One-tap orders, so the common asks need no talking.
struct Order {
    let title: String, icon: String, prompt: String
    static let quick = [
        Order(title: "Report in", icon: "text.bubble",
              prompt: "Give me a short report: what you finished today, what is in progress, and anything you need from me."),
        Order(title: "Carry on", icon: "arrow.forward.circle",
              prompt: "Carry on with the most useful next step of your current work, then tell me what you did."),
    ]
}
