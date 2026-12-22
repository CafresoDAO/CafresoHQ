import XCTest
@testable import CafresoKit

final class SignInTests: XCTestCase {
    private let print = String(repeating: "a1", count: 32)

    private func pair(_ query: String) throws -> PairingLink { try PairingLink(XCTUnwrap(URL(string: "cafresohq://pair?" + query))) }

    func testAScannedCodeIsRead() throws {
        // As phone.py's link() writes it.
        let link = try pair("a=https%3A%2F%2FStudio.local%3A8790&a=https%3A%2F%2F192.168.1.20%3A8790&c=ABCDEFGHJK&f=\(print)&n=Anthony%27s+Mac")
        XCTAssertEqual(link.addresses.map(\.absoluteString), ["https://Studio.local:8790", "https://192.168.1.20:8790"])
        XCTAssertEqual(link.code, "ABCDEFGHJK")
        XCTAssertEqual(link.name, "Anthony's Mac")
    }

    func testACodeThatPointsAwayFromHomeIsRefused() {
        for bad in ["a=https%3A%2F%2Fevil.com&c=ABCDEFGHJK&f=\(print)", "a=http%3A%2F%2F192.168.1.20%3A8790&c=ABCDEFGHJK&f=\(print)",
                    "a=https%3A%2F%2F192.168.1.20&c=ABCDEFGHJK&f=abc", "a=https%3A%2F%2F192.168.1.20&f=\(print)", ""] {
            XCTAssertThrowsError(try pair(bad), bad) { XCTAssertEqual($0 as? ConnectionProblem, .badLink) }
        }
        XCTAssertThrowsError(try PairingLink(URL(string: "https://pair?c=ABCDEFGHJK")!))
    }

    private func ticket(_ callback: String, state: String = "s1") throws -> HostedOffice.Ticket {
        try HostedOffice.ticket(from: XCTUnwrap(URL(string: callback)), state: state)
    }

    func testTheSignInPagesAnswerIsRead() throws {
        let t = try ticket("cafresohq://signed-in#state=s1&gateway=https%3A%2F%2Fhq.cafreso.com&token=v1.abc-def.99.ff")
        XCTAssertEqual(t, .init(token: "v1.abc-def.99.ff", gateway: URL(string: "https://hq.cafreso.com")!))
    }

    func testAnAnswerFromAnywhereElseIsNot() {
        for bad in ["cafresohq://signed-in#state=s2&gateway=https%3A%2F%2Fhq.cafreso.com&token=t",
                    "cafresohq://signed-in#gateway=https%3A%2F%2Fhq.cafreso.com&token=t",
                    "cafresohq://signed-in#state=s1&gateway=https%3A%2F%2Fevil.com&token=t",
                    "cafresohq://signed-in#state=s1&gateway=https%3A%2F%2Fevilcafreso.com&token=t",
                    "cafresohq://signed-in#state=s1&gateway=http%3A%2F%2Fhq.cafreso.com&token=t",
                    "cafresohq://signed-in#state=s1&gateway=https%3A%2F%2Fhq.cafreso.com&token=",
                    "cafresohq://pair#state=s1&gateway=https%3A%2F%2Fhq.cafreso.com&token=t"] {
            XCTAssertThrowsError(try ticket(bad), bad)
        }
        XCTAssertThrowsError(try ticket("cafresohq://signed-in#state=&gateway=https%3A%2F%2Fhq.cafreso.com&token=t", state: ""))
    }

    func testATappedAlertSaysWhatToOpen() {
        XCTAssertEqual(AlertMessage(["kind": "done", "run": "run_1"])?.runId, "run_1")
        XCTAssertEqual(AlertMessage(["kind": "needs_you"])?.kind, .needsYou)
        XCTAssertNil(AlertMessage(["kind": "advert"]))
    }
}

/// Against an office that is really running:
/// CAFRESO_TEST_OFFICE=http://127.0.0.1:8787 swift test --filter RealOfficeTests
final class RealOfficeTests: XCTestCase {
    func testAWholeVisit() async throws {
        guard let address = ProcessInfo.processInfo.environment["CAFRESO_TEST_OFFICE"] else { throw XCTSkip("no office given") }
        let office = try LiveOffice(address: address, key: "")
        let floor = try await office.floor()
        XCTAssertFalse(floor.creatures.isEmpty)
        let notes = try await office.notes()
        let first = try XCTUnwrap(notes.first { !$0.isBinary })
        let text = try await office.note(first.path)
        XCTAssertFalse(text.isEmpty)
        _ = try await office.searchNotes("a b+c&d")

        let id = try await office.startRun(prompt: "When is the launch?", agentId: "", agentName: "", continueFrom: nil)
        var typed: [String] = [], kinds: [RunEvent.Kind] = [], reply = ""
        for try await update in office.followRun(id, after: -1) {
            switch update {
            case .typing(_, let text): typed.append(text)
            case .event(let event):
                kinds.append(event.kind)
                if event.kind == .reply { reply = event.text }
            }
        }
        XCTAssertEqual(kinds, [.started, .reply, .finished])
        XCTAssertGreaterThan(typed.count, 1)
        for text in typed { XCTAssertTrue(reply.hasPrefix(text), text) }
        let runs = try await office.runs(limit: 5)
        XCTAssertEqual(runs.first?.id, id)

        do { _ = try await office.run("run_0000000000000000", after: -1); XCTFail("missing job") } catch {
            XCTAssertEqual(OfficeError.words(error), "There is no run with that id.")
        }
        do {
            for try await _ in office.followRun("run_0000000000000000", after: -1) {}
            XCTFail("missing job")
        } catch { XCTAssertEqual(OfficeError.words(error), "There is no run with that id.") }
        let nobody = try LiveOffice(address: "http://127.0.0.1:9", key: "")
        do { _ = try await nobody.floor(); XCTFail("nobody there") } catch { XCTAssertEqual(error as? OfficeError, .unreachable) }
    }
}
