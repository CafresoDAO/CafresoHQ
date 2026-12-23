import Foundation

/// What a screen following a job hears.
public enum RunUpdate: Equatable, Sendable {
    /// A step that really happened and is in the job's log.
    case event(RunEvent)
    /// The reply being written now: everything so far, replacing the last one.
    /// The finished reply follows as an `.event`.
    case typing(turn: Int, text: String)
}

extension OfficeAPI {
    /// For an office that cannot stream: ask again every second or so.
    public func followRun(_ id: String, after: Int) -> AsyncThrowingStream<RunUpdate, Error> {
        RunFollower.follow(after: after, stream: nil) { try await self.run(id, after: $0) }
    }
}

enum RunFollower {
    enum End { case ended, notOffered }
    typealias Tell = (Data) -> Void

    private struct Live: Decodable { let type: String; let turn: Int?; let text: String?; let reset: Bool? }

    /// Trouble worth trying again: no answer, or an office that is restarting.
    private static func passes(_ error: OfficeError) -> Bool {
        if case .answered(let status, _) = error { return status >= 500 }
        return error == .unreachable
    }

    /// Follows a job to its end. A dropped line is picked up from the last step
    /// heard, so nothing is missed or told twice. It gives up when the office
    /// refuses, or after half a minute of not reaching it.
    static func follow(after: Int, stream: ((_ last: Int, _ tell: Tell) async throws -> End)?,
                       poll: @escaping (Int) async throws -> RunDetail) -> AsyncThrowingStream<RunUpdate, Error> {
        AsyncThrowingStream { out in
            let work = Task {
                var last = after, failures = 0, finished = false, streaming = stream != nil
                var turn = 0, draft = ""

                func hear(_ event: RunEvent) {
                    guard event.n > last, !finished else { return }
                    last = event.n
                    if event.kind == .reply { draft = "" }
                    out.yield(.event(event))
                    if event.kind == .finished { finished = true }
                }

                while !finished {
                    let before = last
                    var heard = false
                    do {
                        if streaming, let stream {
                            let end = try await stream(last) { data in
                                heard = true
                                if let event = try? JSONDecoder().decode(RunEvent.self, from: data) { return hear(event) }
                                guard let live = try? JSONDecoder().decode(Live.self, from: data), live.type == "typing" else { return }
                                let t = live.turn ?? 0
                                if t != turn || live.reset == true { turn = t; draft = "" }
                                draft += live.text ?? ""
                                out.yield(.typing(turn: t, text: draft))
                            }
                            if case .notOffered = end { streaming = false; continue }
                        } else {
                            let detail = try await poll(last)
                            detail.events.forEach(hear)
                            // A log cut short by a crash has no last line, but the office knows it ended.
                            if !detail.run.isRunning { finished = true }
                            heard = true
                        }
                        if finished { break }
                    } catch let error as OfficeError where !passes(error) {
                        return out.finish(throwing: error)
                    } catch let problem as ConnectionProblem {
                        return out.finish(throwing: problem)
                    } catch {
                        if Task.isCancelled { return out.finish() }
                    }
                    failures = heard || last > before ? 0 : failures + 1
                    if failures > 6 { return out.finish(throwing: OfficeError.unreachable) }
                    let wait = min(8, 1 << min(failures, 3))
                    do { try await Task.sleep(for: .seconds(wait)) } catch { return out.finish() }
                }
                out.finish()
            }
            out.onTermination = { _ in work.cancel() }
        }
    }
}

/// Splits a `text/event-stream` body into the data of each message. Bytes are
/// held until a whole line is in, so a letter split across packets survives.
struct ServerEvents {
    private var buffer = Data()
    private var message = Data()

    mutating func add(_ chunk: Data) -> [Data] {
        buffer.append(chunk)
        var out: [Data] = []
        while let end = buffer.firstIndex(of: 0x0A) {
            var line = buffer[buffer.startIndex..<end]
            buffer = Data(buffer[buffer.index(after: end)...])
            if line.last == 0x0D { line.removeLast() }
            if line.isEmpty {
                if !message.isEmpty { out.append(message); message = Data() }
            } else if line.starts(with: Data("data:".utf8)) {
                var data = line.dropFirst(5)
                if data.first == 0x20 { data = data.dropFirst() }
                if !message.isEmpty { message.append(0x0A) }
                message.append(data)
            }
        }
        return out
    }
}
