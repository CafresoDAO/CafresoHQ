import Foundation

/// Which office, and what opens its door.
public struct OfficeConnection: Codable, Equatable, Sendable {
    public enum Pass: Codable, Equatable, Sendable {
        /// An office on this computer, which needs nothing.
        case none
        /// The office's own key, typed in by the person who runs it.
        case officeKey(String)
        /// A key made for this phone alone when it was paired. `fingerprint` is
        /// the office's certificate, read from the code on its own screen.
        case paired(key: String, fingerprint: String)
        /// A pass for this phone from the Cafreso sign-in, for a hosted office.
        case hosted(pass: String)
    }

    public let address: URL
    public var name: String
    public let pass: Pass

    /// Throws a `ConnectionProblem` when the address is not one to send a key to.
    public init(address: String, name: String = "", pass: Pass) throws {
        self.address = try Self.clean(address)
        self.name = name
        self.pass = pass
    }

    /// Adds the scheme, drops the page name and trailing slashes, and turns away
    /// plain http to anywhere but this computer or the home network.
    static func clean(_ typed: String) throws -> URL {
        var text = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { throw ConnectionProblem.badAddress }
        if !text.contains("://") {
            let bare = URLComponents(string: "http://" + text)?.host ?? ""
            text = (isNearby(bare) ? "http://" : "https://") + text
        }
        guard var parts = URLComponents(string: text), let host = parts.host, !host.isEmpty,
              let scheme = parts.scheme?.lowercased(), ["http", "https"].contains(scheme),
              parts.user == nil, parts.password == nil else { throw ConnectionProblem.badAddress }
        if scheme == "http", !isNearby(host) { throw ConnectionProblem.notSecure }
        parts.scheme = scheme
        parts.query = nil
        parts.fragment = nil
        if parts.path.hasSuffix("/hq.html") { parts.path.removeLast("/hq.html".count) }
        while parts.path.hasSuffix("/") { parts.path.removeLast() }
        guard let url = parts.url else { throw ConnectionProblem.badAddress }
        return url
    }

    /// This computer, a `.local` name, or a private network address.
    static func isNearby(_ host: String) -> Bool {
        let h = host.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
        if h == "localhost" || h == "::1" || h.hasSuffix(".local") { return true }
        let parts = h.split(separator: ".", omittingEmptySubsequences: false)
        let nums = parts.compactMap { part in part.allSatisfy(\.isNumber) ? UInt8(part) : nil }
        guard parts.count == 4, nums.count == 4 else { return false }
        switch (nums[0], nums[1]) {
        case (127, _), (10, _), (192, 168), (169, 254): return true
        case (172, 16...31), (100, 64...127): return true
        default: return false
        }
    }

    /// The header that carries the pass.
    var header: (name: String, value: String)? {
        switch pass {
        case .none: return nil
        case .officeKey(let key): return key.isEmpty ? nil : ("X-API-Key", key)
        case .paired(let key, _): return ("X-Cafreso-Device", key)
        case .hosted(let pass): return ("X-Cafreso-Device", pass)
        }
    }

    var fingerprint: String? {
        if case .paired(_, let fingerprint) = pass { return fingerprint }
        return nil
    }
}

public enum ConnectionProblem: Error, Equatable, Sendable, LocalizedError {
    case badAddress, notSecure, badLink, codeRefused, cancelled, noOffice
    /// A computer answered, but not with the certificate from the code.
    case wrongComputer
    case failed(String)

    public var errorDescription: String? {
        switch self {
        case .badAddress: return "That is not an office address."
        case .notSecure: return "An office outside your home network must use https."
        case .badLink: return "That is not a CafresoHQ code."
        case .codeRefused: return "That code has expired or was already used. Show a new one on your computer."
        case .cancelled: return "Sign-in was cancelled."
        case .noOffice: return "This account has no hosted office yet."
        case .wrongComputer: return "This isn't the computer that showed the code. Show a new code and scan it."
        case .failed(let words): return words
        }
    }
}
