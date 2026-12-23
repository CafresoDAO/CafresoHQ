import Foundation

/// Everything the apps ask of an office. `PracticeOffice` answers with samples;
/// a real office is reached over the network.
public protocol OfficeAPI: Sendable {
    /// GET /wrist
    func floor() async throws -> Floor
    /// GET /runs, newest first.
    func runs(limit: Int) async throws -> [RunSummary]
    /// GET /runs/<id>?after=N. Pass -1 for everything.
    func run(_ id: String, after: Int) async throws -> RunDetail
    /// POST /runs. Returns the new job's id. An empty agentId is a job for the office itself.
    func startRun(prompt: String, agentId: String, agentName: String, continueFrom: String?) async throws -> String
    /// POST /runs/<id>/cancel
    func cancelRun(_ id: String) async throws
    /// POST /approvals/external/decide
    func decide(approval id: String, allow: Bool) async throws
    /// GET /vault/list, newest first.
    func notes() async throws -> [NoteEntry]
    /// GET /vault/note
    func note(_ path: String) async throws -> String
    /// GET /vault/search
    func searchNotes(_ query: String) async throws -> [NoteEntry]
    /// GET /runs/<id>/stream?after=N: the job's steps, and its replies as they
    /// are written, until it ends. An office that cannot stream is asked again
    /// and again instead (see RunStream.swift).
    func followRun(_ id: String, after: Int) -> AsyncThrowingStream<RunUpdate, Error>
}

public enum OfficeError: Error, Equatable, Sendable {
    /// The office turned the key away.
    case refused
    case unreachable
    /// It answered, but not in a way this app understands.
    case tooOld
    /// `message` is the office's own sentence, or empty.
    case answered(status: Int, message: String)

    /// A sentence for the person holding the phone.
    public static func words(_ error: Error) -> String {
        switch error {
        case let problem as ConnectionProblem: return problem.errorDescription ?? ""
        case OfficeError.refused: return "The office refused the key."
        case OfficeError.tooOld: return "This office is too old for the app. Update it on your computer."
        case OfficeError.answered(let status, let message):
            return message.isEmpty ? "The office answered with an error (\(status))." : message
        default: return "Can't reach the office."
        }
    }
}
