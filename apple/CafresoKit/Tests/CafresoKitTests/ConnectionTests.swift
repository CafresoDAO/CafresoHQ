import XCTest
@testable import CafresoKit

final class ConnectionTests: XCTestCase {
    private func clean(_ s: String) throws -> String { try OfficeConnection.clean(s).absoluteString }

    func testAddressesAreTidied() throws {
        XCTAssertEqual(try clean(" hq.cafreso.com/u/abc/hq.html "), "https://hq.cafreso.com/u/abc")
        XCTAssertEqual(try clean("192.168.1.20:8787/"), "http://192.168.1.20:8787")
        XCTAssertEqual(try clean("http://localhost:8787/hq.html?x=1#y"), "http://localhost:8787")
        XCTAssertEqual(try clean("studio.local:8787"), "http://studio.local:8787")
    }

    func testAKeyIsNeverSentInTheClearOutsideTheHomeNetwork() {
        for bad in ["http://hq.cafreso.com", "http://8.8.8.8:8787", "http://172.32.0.1", "http://10.0.0.1.evil.com",
                    "http://192.168.1.evil.com", "http://localhost.evil.com"] {
            XCTAssertThrowsError(try clean(bad), bad) { XCTAssertEqual($0 as? ConnectionProblem, .notSecure) }
        }
    }

    func testNotAnAddress() {
        for bad in ["", "ftp://office", "https://user:pw@office.com", "file:///etc/passwd", "http://"] {
            XCTAssertThrowsError(try clean(bad), bad) { XCTAssertEqual($0 as? ConnectionProblem, .badAddress) }
        }
    }

    func testEachPassGoesInItsOwnHeader() throws {
        let key = try OfficeConnection(address: "https://a.com", pass: .officeKey("k")).header
        XCTAssertEqual(key?.name, "X-API-Key")
        let paired = try OfficeConnection(address: "https://a.com", pass: .paired(key: "p", fingerprint: "AB")).header
        XCTAssertEqual(paired?.name, "X-Cafreso-Device")
        XCTAssertNil(try OfficeConnection(address: "http://localhost", pass: .none).header)
    }

    func testAConnectionSurvivesBeingSaved() throws {
        let c = try OfficeConnection(address: "https://a.com/u/x", name: "Mine", pass: .paired(key: "p", fingerprint: "AB"))
        XCTAssertEqual(try JSONDecoder().decode(OfficeConnection.self, from: JSONEncoder().encode(c)), c)
    }

    func testPathsAndSearchesAreSentExactly() throws {
        let office = LiveOffice(try OfficeConnection(address: "https://a.com/u/x", pass: .none))
        XCTAssertEqual(try office.request("/vault/note", ["path": "Notes/a+b & c?.md"]).url?.absoluteString,
                       "https://a.com/u/x/vault/note?path=Notes/a%2Bb%20%26%20c%3F.md")
        XCTAssertEqual(LiveOffice.segment("../x"), "%2E%2E%2Fx")
    }
}

final class StreamTests: XCTestCase {
    func testMessagesSplitAnywhereComeOutWhole() {
        let whole = Data(": hi\n\nid: 1\ndata: {\"a\":\"é\"}\n\ndata: x\r\ndata: y\r\n\r\n".utf8)
        for size in 1...whole.count {
            var events = ServerEvents(), out: [String] = []
            var at = 0
            while at < whole.count {
                out += events.add(whole[at..<min(at + size, whole.count)]).map { String(decoding: $0, as: UTF8.self) }
                at += size
            }
            XCTAssertEqual(out, ["{\"a\":\"é\"}", "x\ny"], "in pieces of \(size)")
        }
    }

    func testADroppedLineIsPickedUpWhereItStopped() async throws {
        actor Asked { var at: [Int] = []; func add(_ n: Int) -> Int { at.append(n); return at.count } }
        let asked = Asked()
        let stream = RunFollower.follow(after: -1) { last, tell in
            if await asked.add(last) == 1 {
                tell(Data(#"{"n":0,"type":"started","prompt":"p"}"#.utf8))
                tell(Data(#"{"type":"typing","turn":1,"text":"He"}"#.utf8))
                throw OfficeError.unreachable
            }
            tell(Data(#"{"type":"typing","turn":1,"text":"Hello","reset":true}"#.utf8))
            tell(Data(#"{"n":0,"type":"started","prompt":"p"}"#.utf8))
            tell(Data(#"{"n":1,"type":"reply","text":"Hello"}"#.utf8))
            tell(Data(#"{"n":2,"type":"finished","status":"done"}"#.utf8))
            return .ended
        } poll: { _ in throw OfficeError.unreachable }
        var steps: [Int] = [], typed: [String] = []
        for try await update in stream {
            switch update {
            case .event(let e): steps.append(e.n)
            case .typing(_, let text): typed.append(text)
            }
        }
        let at = await asked.at
        XCTAssertEqual(at, [-1, 0])
        XCTAssertEqual(steps, [0, 1, 2])
        XCTAssertEqual(typed, ["He", "Hello"])
    }

    func testARefusalEndsIt() async {
        let stream = RunFollower.follow(after: -1) { _, _ in throw OfficeError.refused } poll: { _ in throw OfficeError.refused }
        do {
            for try await _ in stream {}
            XCTFail("should have thrown")
        } catch { XCTAssertEqual(error as? OfficeError, .refused) }
    }

    func testAnOfficeThatCannotStreamIsPolled() async throws {
        let office = PracticeOffice(pace: .milliseconds(10))
        let id = await office.startRun(prompt: "p", agentId: "p1", agentName: "Vera", continueFrom: nil)
        var last: RunEvent?
        for try await update in office.followRun(id, after: -1) { if case .event(let e) = update { last = e } }
        XCTAssertEqual(last?.kind, .finished)
    }

    func testAnotherComputerAtTheAddressEndsTheWait() async {
        var asked = 0
        do {
            for try await _ in RunFollower.follow(after: -1, stream: nil, poll: { _ in asked += 1; throw ConnectionProblem.wrongComputer }) {}
            XCTFail("it kept talking to a stranger")
        } catch { XCTAssertEqual(error as? ConnectionProblem, .wrongComputer) }
        XCTAssertEqual(asked, 1)
    }
}
