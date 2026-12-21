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
                    HQFloor()
                }
            }
            .navigationTitle("HQ")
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

/// The whole office on one screen: what needs you first, then everyone at once.
private struct HQFloor: View {
    @EnvironmentObject private var office: Office
    @State private var busy = false

    private var waiting: [(Coworker, Ask)] { office.coworkers.flatMap { who in who.asks.map { (who, $0) } } }
    private var working: [Coworker] { office.coworkers.filter { $0.mood == .working } }

    var body: some View {
        ScrollView {
            VStack(spacing: 6) {
                HStack(spacing: 4) {
                    Text(summary).font(.caption2).foregroundStyle(.secondary)
                    if office.link == .practice { PracticeTag() }
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 4)

                // Anything waiting on the boss is answered right here, without opening anyone.
                ForEach(waiting, id: \.1.id) { who, ask in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(spacing: 6) {
                            CreatureView(name: who.name, mood: who.mood).frame(width: 44, height: 48)
                            VStack(alignment: .leading, spacing: 0) {
                                Text("\(who.name) asks").font(.caption2).foregroundStyle(.orange)
                                Text(ask.summary).font(.footnote).lineLimit(3)
                            }
                        }
                        HStack(spacing: 6) {
                            Button { act { await office.decide(ask, allow: false, for: who) } } label: {
                                Image(systemName: "xmark").frame(maxWidth: .infinity)
                            }
                            .tint(.red).accessibilityLabel("No")
                            Button { act { await office.decide(ask, allow: true, for: who) } } label: {
                                Image(systemName: "checkmark").frame(maxWidth: .infinity)
                            }
                            .tint(.green).accessibilityLabel("Yes, go ahead")
                        }
                        .buttonStyle(.borderedProminent)
                    }
                    .padding(8)
                    .background(.orange.opacity(0.16), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                }

                LazyVGrid(columns: [GridItem(.flexible(), spacing: 6), GridItem(.flexible(), spacing: 6)], spacing: 6) {
                    ForEach(office.coworkers, id: \.key) { who in
                        NavigationLink(value: who.key) { Desk(who: who) }.buttonStyle(.plain)
                    }
                }

                if working.count > 1 {
                    Button(role: .destructive) { act { await office.stopAll() } } label: {
                        Label("Stop all jobs", systemImage: "stop.fill")
                    }
                }
            }
            .padding(.horizontal, 2)
        }
        .disabled(busy)
    }

    private var summary: String {
        var parts: [String] = []
        if !waiting.isEmpty { parts.append("\(waiting.count) need\(waiting.count == 1 ? "s" : "") you") }
        if !working.isEmpty { parts.append("\(working.count) working") }
        return parts.isEmpty ? "All quiet" : parts.joined(separator: " · ")
    }

    private func act(_ work: @escaping () async -> Void) {
        busy = true
        Task { await work(); busy = false }
    }
}

private struct PracticeTag: View {
    var body: some View {
        Text("practice").font(.system(size: 10, weight: .semibold))
            .padding(.horizontal, 5).padding(.vertical, 1)
            .background(.white.opacity(0.18), in: Capsule())
    }
}

/// One coworker at their desk. Tap to give orders.
private struct Desk: View {
    let who: Coworker

    var body: some View {
        VStack(spacing: 1) {
            CreatureView(name: who.name, mood: who.mood).frame(height: 62)
            Text(who.name).font(.system(size: 14, weight: .semibold)).lineLimit(1)
            Text(who.mood.word).font(.system(size: 11)).foregroundStyle(who.mood.tint)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 6)
        .background(who.mood.tint.opacity(0.14), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous)
            .strokeBorder(who.mood == .needsYou ? Color.orange : .clear, lineWidth: 1.5))
        .accessibilityElement(children: .combine)
        .accessibilityHint("Opens \(who.name)")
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
                        CreatureView(name: who.name, mood: who.mood).frame(width: 66, height: 72)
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
    private let all: [(String, Mood)] = [("Vera", .needsYou), ("Kip", .working), ("Sage", .happy),
                                         ("Otto", .upset), ("Mina", .resting), ("Jules", .asleep)]
    var body: some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 2), count: 3), spacing: 2) {
            ForEach(all, id: \.0) { who in
                VStack(spacing: 0) {
                    CreatureView(name: who.0, mood: who.1).frame(height: 78)
                    Text(who.1.word).font(.system(size: 9))
                }
            }
        }
        .ignoresSafeArea(edges: .top)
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
