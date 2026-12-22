import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Pairs this phone with an office on the same network. The office's Settings
/// page shows a code; scanning it gives the link this reads.
///
/// The link holds a one-time code and the fingerprint of the office's
/// certificate. The phone talks only to a computer showing that certificate,
/// so nothing on the Wi-Fi can stand in for the office.
public struct PairingLink: Equatable, Sendable {
    /// Where the office may be found, best first.
    public let addresses: [URL]
    public let code: String
    public let fingerprint: String
    /// The computer's name, to show before connecting.
    public let name: String

    public init(_ link: URL) throws {
        guard link.scheme?.lowercased() == "cafresohq", link.host == "pair",
              let items = URLComponents(url: link, resolvingAgainstBaseURL: false)?.queryItems else {
            throw ConnectionProblem.badLink
        }
        func first(_ key: String) -> String {
            // The office writes spaces as "+", which URLComponents leaves as it is.
            (items.first { $0.name == key }?.value ?? "").replacingOccurrences(of: "+", with: " ")
        }
        addresses = items.filter { $0.name == "a" }.prefix(4).compactMap { item in
            guard let url = try? OfficeConnection.clean(item.value ?? ""), url.scheme == "https",
                  OfficeConnection.isNearby(url.host ?? "") else { return nil }
            return url
        }
        code = first("c")
        fingerprint = first("f").lowercased()
        name = String(first("n").prefix(40))
        guard !addresses.isEmpty, (6...40).contains(code.count),
              fingerprint.count == 64, fingerprint.allSatisfy(\.isHexDigit) else { throw ConnectionProblem.badLink }
    }
}

public enum Pairing {
    /// Trades the code for this phone's own key. Ask the person first, by name
    /// (`PairingLink.name`), when the link came from outside the app's scanner.
    /// Save `connection` from the result with `ConnectionStore`.
    public static func connect(link: URL, phoneName: String) async throws -> LiveOffice {
        try await connect(PairingLink(link), phoneName: phoneName)
    }

    public static func connect(_ link: PairingLink, phoneName: String) async throws -> LiveOffice {
        struct Claim: Encodable { let code, name: String }
        struct Answer: Decodable { let key: String }
        let wire = Wire(fingerprint: link.fingerprint)
        defer { wire.close() }
        var stranger = false
        for address in link.addresses {
            var request = URLRequest(url: address.appendingPathComponent("devices/claim"), timeoutInterval: 8)
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONEncoder().encode(Claim(code: link.code, name: phoneName))
            let answer: (status: Int, body: Data)
            do { answer = try await wire.send(request) } catch {
                if Task.isCancelled { throw CancellationError() }
                // Another computer may hold one of the addresses. Try them all.
                if error as? ConnectionProblem == .wrongComputer { stranger = true }
                continue
            }
            if answer.status == 403 { throw ConnectionProblem.codeRefused }
            try LiveOffice.check(answer.status, answer.body)
            guard let key = try? JSONDecoder().decode(Answer.self, from: answer.body).key else { throw OfficeError.tooOld }
            return LiveOffice(try OfficeConnection(address: address.absoluteString, name: link.name,
                                                   pass: .paired(key: key, fingerprint: link.fingerprint)))
        }
        if stranger { throw ConnectionProblem.wrongComputer }
        throw ConnectionProblem.failed("Can't reach your computer. Check that this phone is on the same Wi-Fi.")
    }
}
