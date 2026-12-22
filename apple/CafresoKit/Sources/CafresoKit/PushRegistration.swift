import Foundation

/// Alerts when a coworker needs a yes, finishes, or gets stuck.
///
/// Ask for permission only when the person turns alerts on, call
/// `registerForRemoteNotifications()` at each launch while they are on, and hand
/// the address it gives to `turnOnAlerts`. An alert carries the coworker's name
/// and what kind of thing happened, never what the job was about.
extension LiveOffice {
    private struct Address: Encodable { let token: String; let owner: String; let sandbox: Bool }

    /// `sandbox` is true for a build run from Xcode, and false for TestFlight
    /// and the App Store. Returns false when this office has no way to send alerts.
    @discardableResult
    public func turnOnAlerts(deviceToken: Data, installId: String, sandbox: Bool) async throws -> Bool {
        struct Answer: Decodable { let alerts: Bool }
        let token = deviceToken.map { String(format: "%02x", $0) }.joined()
        let data = try await post("/devices/push", Address(token: token, owner: installId, sandbox: sandbox))
        return (try? JSONDecoder().decode(Answer.self, from: data))?.alerts ?? false
    }

    public func turnOffAlerts(installId: String) async throws {
        try await post("/devices/push", ["owner": installId], method: "DELETE")
    }
}

/// What a tapped alert was about.
public struct AlertMessage: Equatable, Sendable {
    public enum Kind: String, Sendable { case needsYou = "needs_you", done, stuck }
    public let kind: Kind
    /// The job to open, or empty.
    public let runId: String

    public init?(_ userInfo: [AnyHashable: Any]) {
        guard let kind = (userInfo["kind"] as? String).flatMap(Kind.init) else { return nil }
        self.kind = kind
        runId = userInfo["run"] as? String ?? ""
    }
}
