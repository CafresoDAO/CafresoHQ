import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
#if canImport(CryptoKit)
import CryptoKit
#endif

/// One way in and out for every request the package makes.
///
/// It keeps no cookies or cache, never follows a redirect (which would carry
/// the pass to another address), and, for a paired office, accepts only the
/// certificate whose fingerprint was on the office's own screen.
final class Wire: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    typealias Chunks = AsyncThrowingStream<Data, Error>

    private struct Listener {
        let head: @Sendable (Int) -> Void
        let chunks: Chunks.Continuation
    }

    private let fingerprint: String?
    private let lock = NSLock()
    private var listeners: [Int: Listener] = [:]
    private var made: URLSession?

    init(fingerprint: String? = nil) { self.fingerprint = fingerprint.map(Self.plain) }

    private static func plain(_ s: String) -> String { s.lowercased().filter(\.isHexDigit) }

    private var session: URLSession {
        lock.lock(); defer { lock.unlock() }
        if let made { return made }
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.urlCache = nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        let s = URLSession(configuration: config, delegate: self, delegateQueue: nil)
        made = s
        return s
    }

    /// The session holds its delegate until it is told to finish.
    func close() {
        let s = lock.withLock { () -> URLSession? in defer { made = nil }; return made }
        s?.finishTasksAndInvalidate()
    }

    /// The whole answer.
    func send(_ request: URLRequest) async throws -> (status: Int, body: Data) {
        let (status, chunks) = try await open(request)
        var body = Data()
        for try await chunk in chunks { body.append(chunk) }
        try Task.checkCancellation()
        return (status, body)
    }

    /// The status as soon as it is known, then the body as it arrives.
    func open(_ request: URLRequest) async throws -> (status: Int, chunks: Chunks) {
        let task = session.dataTask(with: request)
        let (heads, headIn) = AsyncThrowingStream<Int, Error>.makeStream()
        let (body, bodyIn) = Chunks.makeStream()
        // Dropping the body, or cancelling whoever reads it, hangs up.
        bodyIn.onTermination = { end in
            if case .finished(let error?) = end { headIn.finish(throwing: error) } else { headIn.finish() }
            task.cancel()
        }
        lock.withLock { listeners[task.taskIdentifier] = Listener(head: { headIn.yield($0) }, chunks: bodyIn) }
        task.resume()
        return try await withTaskCancellationHandler {
            for try await status in heads { return (status, body) }
            try Task.checkCancellation()
            throw OfficeError.unreachable
        } onCancel: { task.cancel() }
    }

    private func listener(_ task: URLSessionTask, remove: Bool = false) -> Listener? {
        lock.withLock { remove ? listeners.removeValue(forKey: task.taskIdentifier) : listeners[task.taskIdentifier] }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        listener(dataTask)?.head((response as? HTTPURLResponse)?.statusCode ?? 0)
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        listener(dataTask)?.chunks.yield(data)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        listener(task, remove: true)?.chunks.finish(throwing: error)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    #if canImport(Security) && canImport(CryptoKit)
    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        guard let fingerprint, challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust else {
            return completionHandler(.performDefaultHandling, nil)
        }
        guard let trust = challenge.protectionSpace.serverTrust,
              let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate], let leaf = chain.first else {
            return completionHandler(.cancelAuthenticationChallenge, nil)
        }
        let seen = SHA256.hash(data: SecCertificateCopyData(leaf) as Data).map { String(format: "%02x", $0) }.joined()
        if seen == fingerprint {
            completionHandler(.useCredential, URLCredential(trust: trust))
        } else {
            completionHandler(.cancelAuthenticationChallenge, nil)
        }
    }
    #endif
}
