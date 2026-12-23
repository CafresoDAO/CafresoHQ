import XCTest
@testable import CafresoKit

final class ModelsTests: XCTestCase {
    private func read<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try JSONDecoder().decode(type, from: Data(json.utf8))
    }

    func testAnOlderOfficeStillReads() throws {
        let f = try read(Floor.self, #"{"creatures":[{"id":"a1","name":"Vera","mood":"needs_you"}]}"#)
        XCTAssertEqual(f.creatures[0].spot, .penthouse)
        XCTAssertEqual(f.library.filedToday, 0)
    }

    func testAMoodFromANewerOfficeDoesNotLoseTheFloor() throws {
        let f = try read(Floor.self, #"{"creatures":[{"id":"a1","name":"Vera","mood":"dancing","unit":null}]}"#)
        XCTAssertEqual(f.creatures[0].mood, .resting)
    }

    func testSomethingThatIsNotAnOfficeIsRefused() {
        XCTAssertThrowsError(try read(Floor.self, #"{"hello":1}"#))
    }

    func testARunningJobHasNoEnd() throws {
        let r = try read(RunSummary.self, #"{"id":"run_1","status":"running","startedAt":1797966141281,"finishedAt":null}"#)
        XCTAssertTrue(r.isRunning)
        XCTAssertNil(r.finishedAt)
        XCTAssertEqual(try XCTUnwrap(r.startedAt).timeIntervalSince1970, 1797966141.281, accuracy: 0.01)
    }

    func testAnEndingThisAppDoesNotKnowIsStillAnEnding() throws {
        XCTAssertFalse(try read(RunSummary.self, #"{"id":"run_1","status":"evaporated"}"#).isRunning)
    }

    func testAnUnknownStepIsKeptNotFatal() throws {
        let d = try read(RunDetail.self, #"{"run":{"id":"r","status":"done"},"events":[{"n":0,"type":"started","prompt":"Hi"},{"n":1,"type":"sparkle"}]}"#)
        XCTAssertEqual(d.events.map(\.kind), [.started, .other])
    }

    func testANoteKnowsItsFolder() throws {
        let n = try read(NoteEntry.self, #"{"path":"Notes/deep/launch.md","title":"launch","mtime":1797966141281,"size":12,"isBinary":false}"#)
        XCTAssertEqual(n.folder, "Notes/deep")
        XCTAssertEqual(NoteEntry(path: "a.md", title: "a").folder, "")
    }
}

final class TranscriptTests: XCTestCase {
    func testActionsAndReasoningAreNotSpoken() {
        XCTAssertEqual(Transcript.spoken("<think>hmm</think>I'll look.\n[VAULT_READ: Notes/a.md]"), "I'll look.")
        XCTAssertEqual(Transcript.spoken("secret</think>Hello"), "Hello")
        XCTAssertEqual(Transcript.spoken("Filing.\n[VAULT_NEW: a.md]\n# A\nbody\n[/VAULT_NEW]\nDone."), "Filing.\n\nDone.")
    }

    func testOrdinaryBracketsStay() {
        XCTAssertEqual(Transcript.spoken("See [the docs](https://a.b) and [1]"), "See [the docs](https://a.b) and [1]")
    }
}

final class PracticeOfficeTests: XCTestCase {
    func testAJobRunsAndFinishes() async throws {
        let office = PracticeOffice(pace: .milliseconds(10))
        let id = await office.startRun(prompt: "Hello", agentId: "p3", agentName: "Sage", continueFrom: nil)
        var detail = try await office.run(id, after: -1)
        for _ in 0..<200 where detail.run.isRunning {
            try await Task.sleep(for: .milliseconds(10))
            detail = try await office.run(id, after: -1)
        }
        XCTAssertEqual(detail.events.map(\.kind), [.started, .reply, .finished])
        let sage = await office.floor().creatures.first { $0.id == "p3" }
        XCTAssertEqual(sage?.mood, .happy)
    }

    func testAnAnswerClearsTheAsk() async {
        let office = PracticeOffice()
        await office.decide(approval: "x1", allow: true)
        let floor = await office.floor()
        XCTAssertTrue(floor.asking.isEmpty)
    }
}
