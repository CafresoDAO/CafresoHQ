import Foundation

// What the office answers with. Offices are updated at different times from the
// app, so every field an older or newer office might leave out has a default,
// and a value this app has never heard of is never an error.

extension KeyedDecodingContainer {
    /// The value, or `fallback` when it is missing, null or of another type.
    func value<T: Decodable>(_ key: Key, or fallback: T) -> T {
        ((try? decodeIfPresent(T.self, forKey: key)) ?? nil) ?? fallback
    }

    /// The office gives run times in milliseconds.
    func date(_ key: Key) -> Date? {
        let ms: Double = value(key, or: 0)
        return ms > 0 ? Date(timeIntervalSince1970: ms / 1000) : nil
    }
}

/// How a coworker is doing. The office decides this (wrist.py); apps only draw it.
public enum Mood: String, Codable, Sendable, CaseIterable {
    case needsYou = "needs_you", working, upset, happy, resting, asleep

    public init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
        self = Mood(rawValue: raw) ?? .resting
    }

    public var word: String {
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

/// Where someone is in the building.
public enum Spot: String, Sendable { case penthouse, room, lobby }

/// Something a coworker is waiting for a yes or no on.
public struct Ask: Codable, Identifiable, Hashable, Sendable {
    public let id: String
    public let tool: String
    public let summary: String

    public init(id: String, tool: String, summary: String) {
        self.id = id; self.tool = tool; self.summary = summary
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        tool = c.value(.tool, or: "")
        summary = c.value(.summary, or: "Wants to do something")
    }
}

public struct Coworker: Codable, Identifiable, Hashable, Sendable {
    /// Empty for the office itself, which answers for jobs that name nobody.
    public let id: String
    public let name: String
    public var role: String
    public var mood: Mood
    public var line: String
    public var jobsToday: Int
    public var runId: String
    public var asks: [Ask]
    /// Room number, 1 upward in the order they were hired. 0 is the office itself.
    public var unit: Int
    public var place: String
    public var color: String

    public init(id: String, name: String, role: String = "", mood: Mood = .asleep, line: String = "",
                jobsToday: Int = 0, runId: String = "", asks: [Ask] = [], unit: Int = 0,
                place: String = "", color: String = "") {
        self.id = id; self.name = name; self.role = role; self.mood = mood; self.line = line
        self.jobsToday = jobsToday; self.runId = runId; self.asks = asks
        self.unit = unit; self.place = place; self.color = color
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(id: c.value(.id, or: ""), name: c.value(.name, or: "Coworker"), role: c.value(.role, or: ""),
                  mood: c.value(.mood, or: .resting), line: c.value(.line, or: ""),
                  jobsToday: c.value(.jobsToday, or: 0), runId: c.value(.runId, or: ""),
                  asks: c.value(.asks, or: []), unit: c.value(.unit, or: 0),
                  place: c.value(.place, or: ""), color: c.value(.color, or: ""))
    }

    /// An older office does not say where people are, so the same rule is applied here.
    public var spot: Spot {
        Spot(rawValue: place) ?? (mood == .needsYou ? .penthouse : mood == .resting ? .lobby : .room)
    }

    /// The office itself, for jobs that name no coworker.
    public static let office = Coworker(id: "", name: "The office", role: "Jobs with no coworker named",
                                        mood: .resting, line: "Ask for anything")
}

/// GET /wrist: the whole office in one short answer.
public struct Floor: Codable, Sendable, Equatable {
    public struct Shelf: Codable, Sendable, Equatable {
        public var filedToday: Int
        public var last: String

        public init(filedToday: Int = 0, last: String = "") { self.filedToday = filedToday; self.last = last }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            self.init(filedToday: c.value(.filedToday, or: 0), last: c.value(.last, or: ""))
        }
    }

    public var creatures: [Coworker]
    public var library: Shelf

    public init(creatures: [Coworker], library: Shelf = Shelf()) {
        self.creatures = creatures; self.library = library
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        // Without this list it is not an office answering, so this one must be there.
        creatures = try c.decode([Coworker].self, forKey: .creatures)
        library = c.value(.library, or: Shelf())
    }

    /// The hired staff, by room number.
    public var staff: [Coworker] { creatures.filter { !$0.id.isEmpty }.sorted { $0.unit < $1.unit } }
    public var asking: [Coworker] { creatures.filter { !$0.asks.isEmpty } }
    public var working: [Coworker] { creatures.filter { $0.mood == .working } }
}

public enum RunStatus: String, Codable, Sendable {
    case running, done, error, cancelled, interrupted, outOfTurns = "out_of_turns"

    public init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
        // Unknown means a way of ending this app has not heard of. Never "running",
        // which would have the app wait on it forever.
        self = RunStatus(rawValue: raw) ?? .done
    }
}

/// One job, as GET /runs lists it.
public struct RunSummary: Decodable, Identifiable, Hashable, Sendable {
    public let id: String
    public var agentId: String
    public var agentName: String
    public var prompt: String
    public var continues: String
    public var status: RunStatus
    public var summary: String
    public var error: String
    public var warning: String
    public var startedAt: Date?
    public var finishedAt: Date?

    public init(id: String, agentId: String, agentName: String = "", prompt: String, continues: String = "",
                status: RunStatus = .running, summary: String = "", error: String = "", warning: String = "",
                startedAt: Date? = nil, finishedAt: Date? = nil) {
        self.id = id; self.agentId = agentId; self.agentName = agentName; self.prompt = prompt
        self.continues = continues; self.status = status; self.summary = summary; self.error = error
        self.warning = warning; self.startedAt = startedAt; self.finishedAt = finishedAt
    }

    enum CodingKeys: String, CodingKey {
        case id, agentId, agentName, prompt, continues, status, summary, error, warning, startedAt, finishedAt
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(id: try c.decode(String.self, forKey: .id), agentId: c.value(.agentId, or: ""),
                  agentName: c.value(.agentName, or: ""), prompt: c.value(.prompt, or: ""),
                  continues: c.value(.continues, or: ""), status: c.value(.status, or: .done),
                  summary: c.value(.summary, or: ""), error: c.value(.error, or: ""),
                  warning: c.value(.warning, or: ""), startedAt: c.date(.startedAt), finishedAt: c.date(.finishedAt))
    }

    public var isRunning: Bool { status == .running }
}

/// One step of a job. `n` counts up from 0, so "what is new" is "after the last n".
public struct RunEvent: Decodable, Identifiable, Hashable, Sendable {
    public enum Kind: String, Sendable { case started, reply, tool, toolResult = "tool_result", finished, other }

    public let n: Int
    public var at: Date?
    public var kind: Kind
    public var text: String
    public var name: String
    public var arg: String
    public var ok: Bool
    public var prompt: String
    public var status: RunStatus
    public var error: String
    public var warning: String

    public var id: Int { n }

    public init(n: Int, kind: Kind, at: Date? = nil, text: String = "", name: String = "", arg: String = "",
                ok: Bool = true, prompt: String = "", status: RunStatus = .done, error: String = "", warning: String = "") {
        self.n = n; self.at = at; self.kind = kind; self.text = text; self.name = name; self.arg = arg
        self.ok = ok; self.prompt = prompt; self.status = status; self.error = error; self.warning = warning
    }

    enum CodingKeys: String, CodingKey { case n, at, type, text, name, arg, ok, prompt, status, error, warning }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(n: try c.decode(Int.self, forKey: .n), kind: Kind(rawValue: c.value(.type, or: "")) ?? .other,
                  at: c.date(.at), text: c.value(.text, or: ""), name: c.value(.name, or: ""),
                  arg: c.value(.arg, or: ""), ok: c.value(.ok, or: true), prompt: c.value(.prompt, or: ""),
                  status: c.value(.status, or: .done), error: c.value(.error, or: ""), warning: c.value(.warning, or: ""))
    }
}

/// GET /runs/<id>?after=N
public struct RunDetail: Decodable, Sendable {
    public var run: RunSummary
    public var events: [RunEvent]
    public init(run: RunSummary, events: [RunEvent]) { self.run = run; self.events = events }
}

/// A file in the Library, from the listing or from a search.
public struct NoteEntry: Decodable, Identifiable, Hashable, Sendable {
    public let path: String
    public var title: String
    public var modified: Date?
    public var size: Int
    /// True for a file that cannot be read as text, such as a deck or a picture.
    public var isBinary: Bool
    /// The matching lines. Search results only.
    public var snippet: String

    public var id: String { path }
    public var folder: String { path.contains("/") ? String(path[..<path.lastIndex(of: "/")!]) : "" }

    public init(path: String, title: String, modified: Date? = nil, size: Int = 0, isBinary: Bool = false, snippet: String = "") {
        self.path = path; self.title = title; self.modified = modified
        self.size = size; self.isBinary = isBinary; self.snippet = snippet
    }

    enum CodingKeys: String, CodingKey { case path, title, mtime, size, isBinary, snippet }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let path = try c.decode(String.self, forKey: .path)
        self.init(path: path, title: c.value(.title, or: path), modified: c.date(.mtime), size: c.value(.size, or: 0),
                  isBinary: c.value(.isBinary, or: false), snippet: c.value(.snippet, or: ""))
    }
}
