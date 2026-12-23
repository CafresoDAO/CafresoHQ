import Foundation

/// A sample office for trying the app without one. Nothing here leaves the phone,
/// and every answer says it is a sample.
public actor PracticeOffice: OfficeAPI {
    private var staff: [Coworker]
    private var log: [String: (run: RunSummary, events: [RunEvent])] = [:]
    private var order: [String] = []
    private var next = 1
    /// How long a sample job takes.
    private let pace: Duration

    private static let library: [(path: String, text: String, hoursAgo: Double)] = [
        ("Notes/launch.md", "# Launch notes\n\nA sample note. In your own office this is where your team files its work.\n\n- Write the welcome page\n- Check every link\n- Ask [[Vera]] for the sources", 2),
        ("Notes/weekly numbers.md", "# Weekly numbers\n\nA sample note.\n\n| Day | Visits |\n|---|---|\n| Monday | 120 |\n| Tuesday | 148 |", 5),
        ("Research/coffee shops.md", "# Coffee shops nearby\n\nA sample note with **three** places worth a visit.", 30),
        ("Welcome.md", "# Welcome to the Library\n\nEverything your coworkers file ends up here.", 200),
    ]

    public init(pace: Duration = .seconds(3)) {
        self.pace = pace
        staff = [
            Coworker(id: "p1", name: "Vera", role: "Researcher", mood: .needsYou, line: "Needs your yes: Publish the launch notes",
                     jobsToday: 1, asks: [Ask(id: "x1", tool: "Publish", summary: "Publish the launch notes")], unit: 1),
            Coworker(id: "p2", name: "Kip", role: "Builder", mood: .working, line: "Working on: the sign-in page",
                     jobsToday: 1, runId: "practice-0", unit: 2),
            Coworker(id: "p3", name: "Sage", role: "Editor", mood: .asleep, line: "Asleep. Nothing asked today", unit: 3),
            Coworker(id: "p4", name: "Otto", role: "Analyst", mood: .happy, line: "Finished: the weekly numbers", jobsToday: 1, unit: 4),
            Coworker(id: "p5", name: "Mina", role: "Designer", mood: .resting, line: "Resting after 1 job today", jobsToday: 1, unit: 5),
        ]
        let ago = Date(timeIntervalSinceNow: -3600)
        log["practice-0"] = (RunSummary(id: "practice-0", agentId: "p2", agentName: "Kip", prompt: "Build the sign-in page", startedAt: ago),
                             [RunEvent(n: 0, kind: .started, at: ago, prompt: "Build the sign-in page"),
                              RunEvent(n: 1, kind: .reply, at: ago, text: "I'll read the launch notes first."),
                              RunEvent(n: 2, kind: .tool, at: ago, name: "VAULT_READ", arg: "Notes/launch.md")])
        log["practice-1"] = (RunSummary(id: "practice-1", agentId: "p4", agentName: "Otto", prompt: "Add up the weekly numbers",
                                        status: .done, startedAt: ago, finishedAt: ago),
                             [RunEvent(n: 0, kind: .started, at: ago, prompt: "Add up the weekly numbers"),
                              RunEvent(n: 1, kind: .tool, at: ago, name: "VAULT_NEW", arg: "Notes/weekly numbers.md"),
                              RunEvent(n: 2, kind: .toolResult, at: ago, name: "VAULT_NEW"),
                              RunEvent(n: 3, kind: .reply, at: ago, text: "The numbers are in **Notes/weekly numbers.md**. Tuesday was the best day."),
                              RunEvent(n: 4, kind: .finished, at: ago, status: .done)])
        for (id, who, name, asked, said) in [
            ("practice-2", "p1", "Vera", "Write the launch notes", "The launch notes are ready in **Notes/launch.md**. Shall I publish them?"),
            ("practice-3", "p5", "Mina", "Pick colours for the welcome page", "I'd go with cream, coffee and one bright yellow for buttons."),
        ] {
            log[id] = (RunSummary(id: id, agentId: who, agentName: name, prompt: asked, status: .done, startedAt: ago, finishedAt: ago),
                       [RunEvent(n: 0, kind: .started, at: ago, prompt: asked), RunEvent(n: 1, kind: .reply, at: ago, text: said),
                        RunEvent(n: 2, kind: .finished, at: ago, status: .done)])
        }
        order = ["practice-3", "practice-2", "practice-1", "practice-0"]
        next = 4
    }

    public func floor() -> Floor { Floor(creatures: staff, library: .init(filedToday: 2, last: "Notes/launch.md")) }

    public func runs(limit: Int) -> [RunSummary] { order.suffix(limit).reversed().compactMap { log[$0]?.run } }

    public func run(_ id: String, after: Int) throws -> RunDetail {
        guard let entry = log[id] else { throw OfficeError.answered(status: 404, message: "There is no run with that id.") }
        return RunDetail(run: entry.run, events: entry.events.filter { $0.n > after })
    }

    public func startRun(prompt: String, agentId: String, agentName: String, continueFrom: String?) -> String {
        let id = "practice-\(next)"
        next += 1
        order.append(id)
        log[id] = (RunSummary(id: id, agentId: agentId, agentName: agentName, prompt: prompt, continues: continueFrom ?? "", startedAt: Date()),
                   [RunEvent(n: 0, kind: .started, at: Date(), prompt: prompt)])
        change(agentId) { $0.mood = .working; $0.line = "Working on: \(prompt)"; $0.runId = id; $0.jobsToday += 1 }
        let pace = self.pace
        Task { [weak self] in
            try? await Task.sleep(for: pace)
            await self?.finish(id)
        }
        return id
    }

    public func cancelRun(_ id: String) { close(id, .cancelled) }

    public func decide(approval id: String, allow: Bool) {
        guard let who = staff.first(where: { $0.asks.contains { $0.id == id } }) else { return }
        change(who.id) {
            $0.asks.removeAll { $0.id == id }
            $0.mood = allow ? .happy : .resting
            $0.line = allow ? "Finished: the launch notes" : "Resting. You said no"
        }
    }

    public func notes() -> [NoteEntry] { Self.library.map(Self.entry) }

    public func note(_ path: String) throws -> String {
        guard let hit = Self.library.first(where: { $0.path == path }) else { throw OfficeError.answered(status: 404, message: "not found") }
        return hit.text
    }

    public func searchNotes(_ query: String) -> [NoteEntry] {
        Self.library.filter { ($0.path + $0.text).localizedCaseInsensitiveContains(query) }.map(Self.entry)
    }

    private static func entry(_ n: (path: String, text: String, hoursAgo: Double)) -> NoteEntry {
        let name = n.path.split(separator: "/").last.map(String.init) ?? n.path
        return NoteEntry(path: n.path, title: name.replacingOccurrences(of: ".md", with: ""),
                         modified: Date(timeIntervalSinceNow: -n.hoursAgo * 3600), size: n.text.utf8.count)
    }

    private func change(_ id: String, _ edit: (inout Coworker) -> Void) {
        if let i = staff.firstIndex(where: { $0.id == id }) { edit(&staff[i]) }
    }

    private func finish(_ id: String) {
        guard var entry = log[id], entry.run.isRunning else { return }
        entry.events.append(RunEvent(n: entry.events.count, kind: .reply, at: Date(),
                                     text: "This is a practice office, so nothing was really done. Connect your own office in Settings and I'll do this for real."))
        log[id] = entry
        close(id, .done)
    }

    private func close(_ id: String, _ status: RunStatus) {
        guard var entry = log[id], entry.run.isRunning else { return }
        entry.run.status = status
        entry.run.finishedAt = Date()
        entry.events.append(RunEvent(n: entry.events.count, kind: .finished, at: Date(), status: status))
        log[id] = entry
        change(entry.run.agentId) {
            guard $0.runId == id else { return }
            $0.runId = ""
            $0.mood = status == .done ? .happy : .resting
            $0.line = status == .done ? "Finished: \(entry.run.prompt)" : "Resting. You stopped the job"
        }
    }
}
