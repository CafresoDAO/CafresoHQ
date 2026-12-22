import CafresoKit
import Foundation
import Observation

/// One coworker's chat. The office keeps jobs, not chats, so a conversation is
/// that coworker's jobs in order: what you asked, the steps they took, what
/// they said. A new message continues the last job unless you start a new topic.
@MainActor @Observable
final class Conversation {
    struct Turn: Identifiable {
        var run: RunSummary
        var events: [RunEvent]
        /// The reply being written now, as far as it has got.
        var typing = ""
        /// Every step is here and no more will come.
        var complete = false
        var id: String { run.id }
        /// The listing shortens a long request, so the log's own copy is used once it is here.
        var prompt: String { events.first { $0.kind == .started && !$0.prompt.isEmpty }?.prompt ?? run.prompt }
    }

    let who: Coworker
    private let api: any OfficeAPI
    private(set) var turns: [Turn] = []
    private(set) var loaded = false
    private(set) var sending = false
    var trouble: String?
    var newTopic = false

    /// How many past jobs are opened with the chat.
    private static let history = 12

    init(who: Coworker, api: any OfficeAPI) { self.who = who; self.api = api }

    var running: Turn? { turns.last { $0.run.isRunning } }

    /// Runs while the chat is on screen, and starts over whenever a job starts or
    /// ends: it hears a running job live, and otherwise looks now and then for
    /// jobs started from the computer.
    func follow() async {
        while !Task.isCancelled {
            await list()
            for turn in turns where !turn.complete && !turn.run.isRunning { await fetch(turn.id) }
            if let id = running?.id { await listen(to: id) }
            try? await Task.sleep(for: .seconds(5))
        }
    }

    private func list() async {
        do {
            let mine = try await api.runs(limit: 200).filter { same($0.agentId, who.id) }.prefix(Self.history)
            for run in mine where !turns.contains(where: { $0.id == run.id }) { turns.append(Turn(run: run, events: [])) }
            turns.sort { ($0.run.startedAt ?? .distantPast) < ($1.run.startedAt ?? .distantPast) }
            loaded = true
            trouble = nil
        } catch { note(error) }
    }

    private func listen(to id: String) async {
        let last = turns.first { $0.id == id }?.events.last?.n ?? -1
        do {
            for try await update in api.followRun(id, after: last) {
                switch update {
                case .typing(_, let text): change(id) { $0.typing = text }
                case .event(let event): change(id) { Self.add(event, to: &$0) }
                }
            }
            // A log cut short by a crash has no last step, so the office is asked how it ended.
            if !Task.isCancelled, running?.id == id { await fetch(id) }
        } catch { note(error) }
    }

    /// The steps of one job since the last look, and how it stands.
    private func fetch(_ id: String) async {
        let last = turns.first { $0.id == id }?.events.last?.n ?? -1
        do {
            let new = try await api.run(id, after: last)
            change(id) { turn in
                new.events.forEach { Self.add($0, to: &turn) }
                turn.run = new.run
                turn.complete = !new.run.isRunning
            }
        } catch { note(error) }
    }

    private static func add(_ event: RunEvent, to turn: inout Turn) {
        guard event.n > turn.events.last?.n ?? -1 else { return }
        turn.events.append(event)
        if event.kind == .reply { turn.typing = "" }
        if event.kind == .finished {
            turn.typing = ""
            turn.run.status = event.status
            turn.complete = true
        }
    }

    private func change(_ id: String, _ edit: (inout Turn) -> Void) {
        if let i = turns.firstIndex(where: { $0.id == id }) { edit(&turns[i]) }
    }

    /// True when the office took it, so the box can be cleared.
    func send(_ text: String) async -> Bool {
        let prompt = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !prompt.isEmpty, !sending, running == nil else { return false }
        sending = true
        defer { sending = false }
        do {
            let last = newTopic ? nil : turns.last?.id
            let id = try await api.startRun(prompt: prompt, agentId: who.id, agentName: who.id.isEmpty ? "" : who.name, continueFrom: last)
            if !turns.contains(where: { $0.id == id }) {
                turns.append(Turn(run: RunSummary(id: id, agentId: who.id, agentName: who.name, prompt: prompt,
                                                  continues: last ?? "", startedAt: Date()), events: []))
            }
            newTopic = false
            trouble = nil
            return true
        } catch {
            note(error)
            return false
        }
    }

    func stop() async {
        guard let id = running?.id else { return }
        do { try await api.cancelRun(id); await fetch(id) } catch { note(error) }
    }

    private func note(_ error: Error) {
        if !OfficeStore.wasCancelled(error) { trouble = OfficeError.words(error) }
    }

    private func same(_ a: String, _ b: String) -> Bool { a.caseInsensitiveCompare(b) == .orderedSame }
}
