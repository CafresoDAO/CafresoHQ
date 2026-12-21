import Foundation
import Security
import WatchKit

/// How a coworker is doing. The office decides this (wrist.py); the watch only draws it.
enum Mood: String, Codable {
    case needsYou = "needs_you", working, upset, happy, resting, asleep

    var word: String {
        switch self {
        case .needsYou: return "Needs you"
        case .working: return "Working"
        case .upset: return "Stuck"
        case .happy: return "Done"
        case .resting: return "Resting"
        case .asleep: return "Asleep"
        }
    }
}

struct Ask: Codable, Identifiable, Hashable {
    let id: String
    let tool: String
    let summary: String
}

struct Coworker: Codable, Identifiable, Hashable {
    let id: String
    let name: String
    let role: String
    let jobsToday: Int
    let runId: String
    let asks: [Ask]
    var mood: Mood
    var line: String
    /// Room number in the building, 1 upward in roster order. 0 is the office itself.
    var unit: Int? = nil
    var place: String? = nil
    var color: String? = nil

    /// Which pixel character they are: the one they have on the desktop, else one picked from their name.
    var look: String {
        if id.isEmpty { return "cafresohq" }
        if let color, Art.looks.contains(color) { return color }
        return Art.looks[Art.seed(name) % Art.looks.count]
    }

    /// Where they are right now. An older office does not say, so the same rule is applied here.
    var spot: Spot {
        if let place, let s = Spot(rawValue: place) { return s }
        return mood == .needsYou ? .penthouse : mood == .resting ? .lobby : .room
    }

    /// The office itself has no id, so the name stands in.
    var key: String { id.isEmpty ? name : id }
}

enum Spot: String { case penthouse, room, lobby }

struct Shelf: Codable, Equatable {
    let filedToday: Int
    let last: String
}

struct Wrist: Codable {
    let creatures: [Coworker]
    var library: Shelf? = nil
    let waiting: Int
    let working: Int
}

enum Link: Equatable {
    case practice          // no office set: sample coworkers, nothing is sent anywhere
    case connecting
    case live
    case failed(String)
}

/// The office key lives in the watch's keychain, never in settings or logs.
enum KeyStore {
    private static let service = "com.cafreso.hq.watch.office-key"

    static func read() -> String {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                kSecAttrService as String: service,
                                kSecReturnData as String: true]
        var out: AnyObject?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return "" }
        return String(data: d, encoding: .utf8) ?? ""
    }

    static func write(_ key: String) {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service]
        SecItemDelete(q as CFDictionary)
        guard !key.isEmpty else { return }
        var add = q
        add[kSecValueData as String] = Data(key.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
        SecItemAdd(add as CFDictionary, nil)
    }
}

@MainActor
final class Office: ObservableObject {
    @Published var coworkers: [Coworker] = []
    @Published var link: Link = .practice
    @Published var library = Shelf(filedToday: 0, last: "")
    @Published var address: String = UserDefaults.standard.string(forKey: "officeURL") ?? ""

    private var loop: Task<Void, Never>?
    private var waitingBefore = 0

    func start() {
        loop?.cancel()
        loop = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                try? await Task.sleep(nanoseconds: 5_000_000_000)
            }
        }
    }

    func stop() { loop?.cancel(); loop = nil }

    func connect(address: String, key: String?) {
        let a = address.trimmingCharacters(in: .whitespacesAndNewlines)
        self.address = a
        UserDefaults.standard.set(a, forKey: "officeURL")
        if let key { KeyStore.write(key.trimmingCharacters(in: .whitespacesAndNewlines)) }
        link = a.isEmpty ? .practice : .connecting
        coworkers = []
        start()
    }

    private var base: URL? {
        var a = address
        if a.isEmpty { return nil }
        if !a.contains("://") { a = "https://" + a }
        while a.hasSuffix("/") { a.removeLast() }
        return URL(string: a)
    }

    private func send(_ path: String, body: [String: Any]? = nil) async throws -> Data {
        guard let base, let url = URL(string: base.absoluteString + path) else { throw URLError(.badURL) }
        var req = URLRequest(url: url, timeoutInterval: 12)
        let key = KeyStore.read()
        if !key.isEmpty { req.setValue(key, forHTTPHeaderField: "X-API-Key") }
        if let body {
            req.httpMethod = "POST"
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, resp) = try await URLSession.shared.data(for: req)
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        if code == 401 || code == 403 { throw OfficeError.refused }
        if code >= 400 { throw OfficeError.answered(code) }
        return data
    }

    func refresh() async {
        guard base != nil else {
            if link != .practice || coworkers.isEmpty { coworkers = Practice.coworkers; library = Practice.library }
            link = .practice
            return
        }
        do {
            let wrist = try JSONDecoder().decode(Wrist.self, from: try await send("/wrist"))
            coworkers = wrist.creatures
            library = wrist.library ?? Shelf(filedToday: 0, last: "")
            link = .live
            if wrist.waiting > waitingBefore { WKInterfaceDevice.current().play(.notification) }
            waitingBefore = wrist.waiting
        } catch {
            link = .failed(OfficeError.words(error))
        }
    }

    /// Yes or no to something a coworker is waiting on.
    func decide(_ ask: Ask, allow: Bool, for who: Coworker) async {
        if link == .practice { Practice.decided(ask, in: &coworkers); return }
        _ = try? await send("/approvals/external/decide", body: ["id": ask.id, "decision": allow ? "allow" : "deny"])
        WKInterfaceDevice.current().play(allow ? .success : .click)
        await refresh()
    }

    /// Hand a coworker a job. Returns a sentence when it could not be handed over.
    func ask(_ who: Coworker, _ prompt: String) async -> String? {
        let p = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        if p.isEmpty { return nil }
        if link == .practice { Practice.asked(who, p, in: &coworkers); return nil }
        do {
            _ = try await send("/runs", body: ["prompt": p, "agentId": who.id, "agentName": who.name])
            WKInterfaceDevice.current().play(.start)
            await refresh()
            return nil
        } catch {
            return OfficeError.words(error)
        }
    }

    func stopAll() async {
        for who in coworkers where who.mood == .working { await stopJob(who) }
    }

    func stopJob(_ who: Coworker) async {
        if link == .practice { Practice.stopped(who, in: &coworkers); return }
        guard !who.runId.isEmpty else { return }
        _ = try? await send("/runs/\(who.runId)/cancel", body: [:])
        WKInterfaceDevice.current().play(.stop)
        await refresh()
    }
}

enum OfficeError: Error {
    case refused
    case answered(Int)

    static func words(_ e: Error) -> String {
        switch e {
        case OfficeError.refused: return "The office refused the key."
        case OfficeError.answered(let code): return "The office answered with an error (\(code))."
        case is DecodingError: return "This office is too old for the watch. Update it."
        default: return "Can't reach the office."
        }
    }
}

/// Sample coworkers for trying the app with no office. Nothing here leaves the watch.
enum Practice {
    static let library = Shelf(filedToday: 3, last: "Notes/launch.md")

    static let coworkers: [Coworker] = [
        Coworker(id: "p1", name: "Vera", role: "Researcher", jobsToday: 2, runId: "",
                 asks: [Ask(id: "x1", tool: "Publish", summary: "Publish the launch notes")],
                 mood: .needsYou, line: "Needs your yes: Publish the launch notes", unit: 1),
        Coworker(id: "p2", name: "Kip", role: "Builder", jobsToday: 1, runId: "r2", asks: [],
                 mood: .working, line: "Working on: the sign-in page", unit: 2),
        Coworker(id: "p3", name: "Sage", role: "Editor", jobsToday: 0, runId: "", asks: [],
                 mood: .asleep, line: "Asleep. Nothing asked today", unit: 3),
        Coworker(id: "p4", name: "Otto", role: "Analyst", jobsToday: 3, runId: "", asks: [],
                 mood: .happy, line: "Finished: the weekly numbers", unit: 4),
        Coworker(id: "p5", name: "Mina", role: "Designer", jobsToday: 1, runId: "", asks: [],
                 mood: .resting, line: "Resting after 1 job today", unit: 5),
    ]

    private static func change(_ who: String, in list: inout [Coworker], _ f: (Coworker) -> Coworker) {
        if let i = list.firstIndex(where: { $0.id == who }) { list[i] = f(list[i]) }
    }

    static func decided(_ ask: Ask, in list: inout [Coworker]) {
        guard let owner = list.first(where: { $0.asks.contains(ask) }) else { return }
        change(owner.id, in: &list) {
            Coworker(id: $0.id, name: $0.name, role: $0.role, jobsToday: $0.jobsToday, runId: "", asks: [],
                     mood: .happy, line: "Finished: \(ask.summary)", unit: $0.unit)
        }
    }

    static func asked(_ who: Coworker, _ prompt: String, in list: inout [Coworker]) {
        change(who.id, in: &list) {
            Coworker(id: $0.id, name: $0.name, role: $0.role, jobsToday: $0.jobsToday + 1, runId: "practice",
                     asks: $0.asks, mood: .working, line: "Working on: \(prompt)", unit: $0.unit)
        }
    }

    static func stopped(_ who: Coworker, in list: inout [Coworker]) {
        change(who.id, in: &list) {
            Coworker(id: $0.id, name: $0.name, role: $0.role, jobsToday: $0.jobsToday, runId: "", asks: $0.asks,
                     mood: .resting, line: "Resting after \($0.jobsToday) job\($0.jobsToday == 1 ? "" : "s") today", unit: $0.unit)
        }
    }
}
