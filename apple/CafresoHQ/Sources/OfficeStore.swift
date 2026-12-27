import CafresoKit
import Foundation
import Observation
import UIKit

enum Link: Equatable {
    case practice          // no office set: sample coworkers, nothing is sent anywhere
    case connecting
    case waking            // a hosted office sleeps when nobody uses it, and takes a minute or two to start
    case live
    case failed(String)
}

/// The one office the app is looking at, kept fresh while the app is on screen.
@MainActor @Observable
final class OfficeStore {
    private(set) var api: any OfficeAPI
    private(set) var link: Link
    private(set) var floor = Floor(creatures: [])
    /// Changes when the app is pointed at another office, so screens start over.
    private(set) var visit = 0

    private var loop: Task<Void, Never>?
    /// One try at waking a sleeping hosted office each time the app is opened.
    private var mayWake = true

    /// The address of a real office, for showing. Empty for the practice one.
    private(set) var address = ""

    init() {
        // The keychain outlives the app. Someone who deleted the app and put it
        // back expects to start over, so the first launch forgets the old office.
        if !UserDefaults.standard.bool(forKey: "launchedBefore") {
            ConnectionStore.clear()
            UserDefaults.standard.set(true, forKey: "launchedBefore")
        }
        #if DEBUG
        // For tests: `-debugFresh YES` starts as a new phone would.
        if UserDefaults.standard.bool(forKey: "debugFresh") {
            ConnectionStore.clear()
            UserDefaults.standard.removeObject(forKey: "agreedOffice")
        }
        #endif
        var saved = ConnectionStore.load()
        #if DEBUG
        // `-officeURL http://127.0.0.1:8787` points a simulator at the office on this Mac.
        if let url = UserDefaults.standard.string(forKey: "officeURL") { saved = try? OfficeConnection(address: url, pass: .none) }
        #endif
        if let saved {
            api = LiveOffice(saved)
            address = saved.address.absoluteString
            link = .connecting
        } else {
            api = PracticeOffice()
            link = .practice
        }
    }

    var waiting: Int { floor.creatures.reduce(0) { $0 + $1.asks.count } }

    /// Everyone you can talk to: the staff, and the office itself.
    var everyone: [Coworker] {
        let office = floor.creatures.first { $0.id.isEmpty } ?? .office
        return floor.staff + [office]
    }

    func coworker(_ id: String) -> Coworker? { everyone.first { $0.id == id } }

    func start() {
        mayWake = true
        loop?.cancel()
        loop = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                try? await Task.sleep(for: .seconds(5))
            }
        }
    }

    func stop() { loop?.cancel(); loop = nil }

    /// Moves in to a real office, once it has answered. Throws, and changes
    /// nothing, when it does not.
    func connect(_ connection: OfficeConnection) async throws {
        try await enter(LiveOffice(connection))
    }

    /// Pairs with the computer whose code was scanned, then moves in.
    func pair(_ link: PairingLink) async throws {
        let office = try await Pairing.connect(link, phoneName: UIDevice.current.model)
        // The code is spent now, so the key it bought is kept before anything else can fail.
        remembered = ConnectionStore.save(office.connection)
        try await enter(office)
    }

    /// Opens Cafreso's own sign-in page and moves in to the person's hosted office.
    func signIn(window: UIWindow) async throws {
        let hosted = try await HostedSignIn(window: window).connect(phoneName: UIDevice.current.model)
        remembered = ConnectionStore.save(hosted.connection)
        // It may be asleep, so move in now and let the office screen say so while it wakes.
        move(to: hosted, address: hosted.connection.address.absoluteString, floor: Floor(creatures: []), link: .connecting)
    }

    private func enter(_ office: LiveOffice) async throws {
        let answer = try await office.floor()
        remembered = ConnectionStore.save(office.connection)
        move(to: office, address: office.connection.address.absoluteString, floor: answer, link: .live)
    }

    /// False when this phone could not keep the connection for next time.
    private(set) var remembered = true

    /// An office Cafreso runs, rather than one on the member's own computer.
    var isHosted: Bool {
        if case .hosted? = (api as? LiveOffice)?.connection.pass { return true }
        return false
    }

    /// The hosted office was deleted, so there is nothing left to sign out of.
    func forget() {
        ConnectionStore.clear()
        remembered = true
        move(to: PracticeOffice(), address: "", floor: Floor(creatures: []), link: .practice)
    }

    func disconnect() {
        // The office forgets this phone too, if it can be reached.
        if let office = api as? LiveOffice { Task { try? await office.signOut() } }
        forget()
    }

    private func move(to next: any OfficeAPI, address: String, floor: Floor, link: Link) {
        api = next
        self.address = address
        self.floor = floor
        self.link = link
        visit += 1
        start()
    }

    func refresh() async {
        let asked = visit
        do {
            let answer = try await api.floor()
            guard asked == visit else { return }   // an answer from the office we just left
            floor = answer
            if link != .practice { link = .live }
        } catch {
            guard asked == visit, !Self.wasCancelled(error) else { return }
            if mayWake, isHosted, Self.mayBeAsleep(error), let hosted = api as? LiveOffice {
                mayWake = false
                link = .waking
                do {
                    try await hosted.wake()
                    if asked == visit { await refresh() }
                } catch {
                    guard asked == visit, !Self.wasCancelled(error) else { return }
                    link = .failed(OfficeError.words(error))
                }
                return
            }
            link = .failed(OfficeError.words(error))
        }
    }

    private static func mayBeAsleep(_ error: Error) -> Bool {
        if case OfficeError.answered(let status, _) = error { return status >= 500 }
        return error as? OfficeError == .unreachable
    }

    /// Yes or no to something a coworker is waiting on. Returns a sentence when it did not get through.
    func decide(_ ask: Ask, allow: Bool) async -> String? {
        await tell { try await $0.decide(approval: ask.id, allow: allow) }
    }

    func stopAll() async -> String? {
        let jobs = floor.working.map(\.runId).filter { !$0.isEmpty }
        return await tell { api in for id in jobs { try await api.cancelRun(id) } }
    }

    private func tell(_ work: (any OfficeAPI) async throws -> Void) async -> String? {
        var trouble: String?
        do { try await work(api) } catch { trouble = OfficeError.words(error) }
        await refresh()
        return trouble
    }

    static func wasCancelled(_ error: Error) -> Bool {
        error is CancellationError || (error as? URLError)?.code == .cancelled || Task.isCancelled
    }
}
