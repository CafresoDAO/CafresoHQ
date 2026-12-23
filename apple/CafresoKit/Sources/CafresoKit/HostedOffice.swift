import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// A hosted office, reached through the Cafreso sign-in.
///
/// The person signs in on Cafreso's own page, in the system's sign-in sheet.
/// The app never sees what they sign in with. The page hands back a ticket that
/// lasts half an hour, which is traded at once for a pass that opens this one
/// office to this one phone, with the same short reach as a paired phone.
public enum HostedOffice {
    public static let page = URL(string: "https://ai.cafreso.com/hq/phone")!
    public static let scheme = "cafresohq"

    enum Errand: String { case signIn = "connect", delete }

    static func pageURL(_ errand: Errand, state: String) -> URL {
        var parts = URLComponents(url: page, resolvingAgainstBaseURL: false)!
        parts.queryItems = [URLQueryItem(name: "do", value: errand.rawValue), URLQueryItem(name: "state", value: state)]
        return parts.url!
    }

    struct Ticket: Equatable { let token: String; let gateway: URL }

    /// Reads `cafresohq://signed-in#state=…&gateway=…&token=…`.
    static func ticket(from callback: URL, state: String) throws -> Ticket {
        var parts = URLComponents()
        parts.percentEncodedQuery = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.percentEncodedFragment
        func value(_ key: String) -> String { parts.queryItems?.first { $0.name == key }?.value ?? "" }
        guard callback.scheme?.lowercased() == scheme, callback.host == "signed-in", !state.isEmpty, value("state") == state else {
            throw ConnectionProblem.failed("That sign-in did not come from this app. Try again.")
        }
        guard let gateway = URL(string: value("gateway")), gateway.scheme == "https",
              let host = gateway.host?.lowercased(), host.hasSuffix(".cafreso.com"),
              gateway.user == nil, !value("token").isEmpty else {
            throw ConnectionProblem.failed("The sign-in page gave an answer this app does not understand.")
        }
        return Ticket(token: value("token"), gateway: gateway)
    }

    static func connect(_ ticket: Ticket, phoneName: String) async throws -> LiveOffice {
        struct Ask: Encodable { let token, name: String }
        struct Answer: Decodable { let pass: String; let office: String }
        let (status, body) = try await post(ticket.gateway, "fleet/phone", Ask(token: ticket.token, name: phoneName))
        if status == 404 { throw ConnectionProblem.noOffice }
        try LiveOffice.check(status, body)
        guard let answer = try? JSONDecoder().decode(Answer.self, from: body) else { throw OfficeError.tooOld }
        let connection = try OfficeConnection(address: answer.office, name: "Hosted office", pass: .hosted(pass: answer.pass))
        guard connection.address.host == ticket.gateway.host, connection.address.scheme == "https" else { throw OfficeError.tooOld }
        return LiveOffice(connection)
    }

    static func post(_ gateway: URL, _ path: String, _ body: some Encodable) async throws -> (Int, Data) {
        var request = URLRequest(url: gateway.appendingPathComponent(path), timeoutInterval: 30)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(body)
        let wire = Wire()
        defer { wire.close() }
        do { return try await wire.send(request) } catch {
            if Task.isCancelled { throw CancellationError() }
            throw OfficeError.unreachable
        }
    }
}

extension LiveOffice {
    private var hosted: (pass: String, gateway: URL)? {
        guard case .hosted(let pass) = connection.pass,
              var parts = URLComponents(url: connection.address, resolvingAgainstBaseURL: false) else { return nil }
        parts.path = ""
        return parts.url.map { (pass, $0) }
    }

    /// Hosted offices sleep when nobody uses them. Call this when one can't be
    /// reached; it returns when the office is up, which can take a minute or
    /// two, and does nothing for an office on a computer.
    public func wake() async throws {
        struct Ask: Encodable { let token: String }
        guard let hosted else { return }
        for _ in 0..<40 {
            let (status, body) = try await HostedOffice.post(hosted.gateway, "fleet/wake", Ask(token: hosted.pass))
            if status == 200 { return }
            if status != 202 { try LiveOffice.check(status, body) }
            try await Task.sleep(for: .seconds(4))
        }
        throw OfficeError.unreachable
    }

    /// Ends this phone's pass or key where it was made, so it is worthless even
    /// if somebody kept a copy. Clear `ConnectionStore` whether or not this works.
    public func signOut() async throws {
        struct Ask: Encodable { let pass: String }
        switch connection.pass {
        case .paired: try await post("/devices/me", [String: String](), method: "DELETE")
        case .hosted:
            guard let hosted else { return }
            let (status, body) = try await HostedOffice.post(hosted.gateway, "fleet/phone/remove", Ask(pass: hosted.pass))
            try LiveOffice.check(status, body)
        case .none, .officeKey: return
        }
    }
}

#if canImport(AuthenticationServices) && !os(watchOS)
import AuthenticationServices

@MainActor
public final class HostedSignIn: NSObject, ASWebAuthenticationPresentationContextProviding {
    private let window: ASPresentationAnchor
    private var sheet: ASWebAuthenticationSession?

    public init(window: ASPresentationAnchor) { self.window = window }

    /// Opens the Cafreso sign-in and returns the person's hosted office. Save
    /// `connection` from the result with `ConnectionStore`.
    public func connect(phoneName: String) async throws -> LiveOffice {
        let state = UUID().uuidString
        let callback = try await open(.signIn, state: state)
        return try await HostedOffice.connect(HostedOffice.ticket(from: callback, state: state), phoneName: phoneName)
    }

    /// Opens the page where the person deletes their hosted office. True when
    /// they went through with it, false when they changed their mind.
    public func deleteAccount() async throws -> Bool {
        let state = UUID().uuidString
        do {
            let callback = try await open(.delete, state: state)
            return callback.host == "deleted" && callback.fragment == "state=" + state
        } catch ConnectionProblem.cancelled { return false }
    }

    private func open(_ errand: HostedOffice.Errand, state: String) async throws -> URL {
        defer { sheet = nil }
        return try await withCheckedThrowingContinuation { done in
            let sheet = ASWebAuthenticationSession(url: HostedOffice.pageURL(errand, state: state),
                                                   callbackURLScheme: HostedOffice.scheme) { url, error in
                if let url { return done.resume(returning: url) }
                let cancelled = (error as? ASWebAuthenticationSessionError)?.code == .canceledLogin
                done.resume(throwing: cancelled ? ConnectionProblem.cancelled : .failed("The sign-in page could not be opened."))
            }
            sheet.presentationContextProvider = self
            self.sheet = sheet
            if !sheet.start() { sheet.cancel() }
        }
    }

    public nonisolated func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        MainActor.assumeIsolated { window }
    }
}
#endif
