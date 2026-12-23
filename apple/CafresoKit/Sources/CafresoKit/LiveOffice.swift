import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// A real office, on this network or hosted, reached over HTTP.
public final class LiveOffice: OfficeAPI {
    public let connection: OfficeConnection
    private let wire: Wire

    public init(_ connection: OfficeConnection) {
        self.connection = connection
        wire = Wire(fingerprint: connection.fingerprint)
    }

    /// An address and an office key, as typed on the Connect screen.
    public convenience init(address: String, key: String) throws {
        let key = key.trimmingCharacters(in: .whitespacesAndNewlines)
        self.init(try OfficeConnection(address: address, pass: key.isEmpty ? .none : .officeKey(key)))
    }

    deinit { wire.close() }

    public func floor() async throws -> Floor { try await get("/wrist") }

    public func runs(limit: Int) async throws -> [RunSummary] {
        struct Answer: Decodable { let runs: [RunSummary] }
        let answer: Answer = try await get("/runs", ["limit": String(limit)])
        return answer.runs
    }

    public func run(_ id: String, after: Int) async throws -> RunDetail {
        try await get("/runs/" + Self.segment(id), ["after": String(after)])
    }

    public func startRun(prompt: String, agentId: String, agentName: String, continueFrom: String?) async throws -> String {
        struct Job: Encodable { let prompt, agentId, agentName: String; let continueFrom: String? }
        struct Answer: Decodable { let id: String }
        let answer: Answer = try decode(await post("/runs", Job(prompt: prompt, agentId: agentId, agentName: agentName,
                                                               continueFrom: continueFrom)))
        return answer.id
    }

    public func cancelRun(_ id: String) async throws {
        _ = try await post("/runs/" + Self.segment(id) + "/cancel", [String: String]())
    }

    public func decide(approval id: String, allow: Bool) async throws {
        _ = try await post("/approvals/external/decide", ["id": id, "decision": allow ? "allow" : "deny"])
    }

    public func notes() async throws -> [NoteEntry] {
        struct Answer: Decodable { let files: [NoteEntry] }
        let answer: Answer = try await get("/vault/list")
        return answer.files
    }

    public func note(_ path: String) async throws -> String {
        String(decoding: try await send(request("/vault/note", ["path": path])), as: UTF8.self)
    }

    public func searchNotes(_ query: String) async throws -> [NoteEntry] {
        struct Answer: Decodable { let hits: [NoteEntry] }
        if query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return [] }
        let answer: Answer = try await get("/vault/search", ["q": query, "limit": "50"])
        return answer.hits
    }

    public func followRun(_ id: String, after: Int) -> AsyncThrowingStream<RunUpdate, Error> {
        RunFollower.follow(after: after) { last, tell in
            var request = try self.request("/runs/" + Self.segment(id) + "/stream", ["after": String(last)])
            // The office sends a heartbeat every 15 seconds, so a minute of nothing is a dead line.
            request.timeoutInterval = 60
            request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
            let (status, chunks) = try await self.reach { try await self.wire.open(request) }
            if status == 404 { return .notOffered }       // an older office, or no such job: polling tells which
            if status != 200 { try Self.check(status, Data()) }
            var lines = ServerEvents()
            for try await chunk in chunks {
                for data in lines.add(chunk) { tell(data) }
            }
            return .ended
        } poll: { last in
            try await self.run(id, after: last)
        }
    }

    // MARK: - Requests

    static func segment(_ id: String) -> String {
        id.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: "-_"))) ?? ""
    }

    func request(_ path: String, _ query: [String: String] = [:]) throws -> URLRequest {
        guard var parts = URLComponents(url: connection.address, resolvingAgainstBaseURL: false) else {
            throw ConnectionProblem.badAddress
        }
        parts.percentEncodedPath += path
        if !query.isEmpty {
            // URLComponents leaves "+" alone, and the office reads it as a space.
            let safe = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "-._~/"))
            parts.percentEncodedQuery = query.sorted { $0.key < $1.key }
                .map { $0.key + "=" + ($0.value.addingPercentEncoding(withAllowedCharacters: safe) ?? "") }
                .joined(separator: "&")
        }
        guard let url = parts.url else { throw ConnectionProblem.badAddress }
        var request = URLRequest(url: url, timeoutInterval: 20)
        if let header = connection.header { request.setValue(header.value, forHTTPHeaderField: header.name) }
        return request
    }

    private func get<T: Decodable>(_ path: String, _ query: [String: String] = [:]) async throws -> T {
        try decode(await send(request(path, query)))
    }

    @discardableResult
    func post(_ path: String, _ body: some Encodable, method: String = "POST") async throws -> Data {
        var request = try request(path)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(body)
        return try await send(request)
    }

    private func decode<T: Decodable>(_ data: Data) throws -> T {
        do { return try JSONDecoder().decode(T.self, from: data) } catch { throw OfficeError.tooOld }
    }

    private func send(_ request: URLRequest) async throws -> Data {
        let (status, body) = try await reach { try await self.wire.send(request) }
        try Self.check(status, body)
        return body
    }

    /// Any trouble on the line is "unreachable", except being cancelled
    /// and finding another computer at the address.
    private func reach<T>(_ work: () async throws -> T) async throws -> T {
        do { return try await work() } catch {
            if Task.isCancelled { throw CancellationError() }
            if let problem = error as? ConnectionProblem { throw problem }
            throw OfficeError.unreachable
        }
    }

    static func check(_ status: Int, _ body: Data) throws {
        struct Problem: Decodable { let error: String }
        switch status {
        case 200..<300: return
        case 401, 403: throw OfficeError.refused
        default:
            let words = (try? JSONDecoder().decode(Problem.self, from: body))?.error ?? ""
            throw OfficeError.answered(status: status, message: words)
        }
    }
}
