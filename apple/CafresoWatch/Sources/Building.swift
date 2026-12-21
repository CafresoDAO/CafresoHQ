import SwiftUI

/// The CafresoHQ building, top to bottom, as on the desktop: the rooftop sign,
/// your penthouse, a room for every coworker (two to a storey), the Library
/// floor, and the lobby. People are drawn where they really are: whoever needs
/// your yes has come up to the penthouse, whoever is between jobs is at the
/// water cooler, and everyone else is in their own room.
struct Tower: View {
    @EnvironmentObject private var office: Office
    @State private var busy = false

    private var staff: [Coworker] {
        office.coworkers.filter { ($0.unit ?? 1) > 0 || $0.id != "" }.sorted { ($0.unit ?? 0) < ($1.unit ?? 0) }
    }
    private var floors: [[Coworker?]] {
        var rows: [[Coworker?]] = []
        var i = 0
        while i < staff.count {
            rows.append([staff[i], i + 1 < staff.count ? staff[i + 1] : nil])
            i += 2
        }
        return rows
    }
    private var asking: [Coworker] { office.coworkers.filter { !$0.asks.isEmpty } }
    private var working: [Coworker] { office.coworkers.filter { $0.mood == .working } }
    private var inLobby: [Coworker] { office.coworkers.filter { $0.spot == .lobby || ($0.id.isEmpty && $0.asks.isEmpty) } }

    var body: some View {
        ScrollViewReader { proxy in
        ScrollView {
            VStack(spacing: Brick.gap) {
                Rooftop(live: !working.isEmpty, practice: office.link == .practice)
                Penthouse(asking: asking) { who, ask, yes in act { await office.decide(ask, allow: yes, for: who) } }
                ForEach(Array(floors.enumerated()), id: \.offset) { n, pair in
                    HStack(spacing: Brick.gap) {
                        ForEach(0..<2, id: \.self) { i in
                            if let who = pair[i] {
                                NavigationLink(value: who.key) { RoomView(who: who) }.buttonStyle(.plain)
                            } else {
                                VacantRoom(unit: staff.count + 1)
                            }
                        }
                    }
                    .id("floor\(n)")
                }
                LibraryFloor(shelf: office.library).id("library")
                Lobby(people: inLobby).id("lobby")
                if working.count > 1 {
                    Button(role: .destructive) { act { await office.stopAll() } } label: {
                        Label("Stop all jobs", systemImage: "stop.fill")
                    }
                    .padding(.top, 6)
                }
            }
            .padding(Brick.gap)
            .background(Brick.wall)
        }
        #if DEBUG
        // For screenshots: `-debugScroll library` or `-debugScroll lobby` starts further down the building.
        .onAppear {
            if let to = UserDefaults.standard.string(forKey: "debugScroll") {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { proxy.scrollTo(to, anchor: .bottom) }
            }
        }
        #endif
        }
        .disabled(busy)
        // The gap above the roof is sky, not a black bar.
        .containerBackground(Brick.sky.gradient, for: .navigation)
    }

    private func act(_ work: @escaping () async -> Void) {
        busy = true
        Task { await work(); busy = false }
    }
}

/// The building's colours and sizes. Square corners everywhere: it is pixel art.
enum Brick {
    static let gap: CGFloat = 3
    static let wall = Color(red: 0.20, green: 0.17, blue: 0.24)
    static let trim = Color(red: 0.33, green: 0.29, blue: 0.38)
    static let lit = Color(red: 0.94, green: 0.86, blue: 0.70)
    static let dark = Color(red: 0.10, green: 0.11, blue: 0.19)
    static let floor = Color(red: 0.42, green: 0.30, blue: 0.22)
    static let desk = Color(red: 0.55, green: 0.36, blue: 0.20)
    static let deskTop = Color(red: 0.70, green: 0.48, blue: 0.28)
    static func label(_ size: CGFloat = 9) -> Font { .system(size: size, weight: .heavy, design: .monospaced) }

    static var sky: Color { night ? Color(red: 0.05, green: 0.07, blue: 0.22) : Color(red: 0.36, green: 0.66, blue: 0.95) }

    static var night: Bool {
        let h = Calendar.current.component(.hour, from: Date())
        return h < 6 || h >= 19
    }
}

struct PracticeTag: View {
    var body: some View {
        Text("PRACTICE").font(Brick.label(8)).foregroundStyle(.black)
            .padding(.horizontal, 3).padding(.vertical, 1).background(Color.yellow)
    }
}

/// A window onto the sky outside: blue by day, dark with a star at night.
private struct Pane: View {
    var body: some View {
        ZStack(alignment: .topTrailing) {
            Rectangle().fill(Brick.night ? Color(red: 0.08, green: 0.10, blue: 0.28) : Color(red: 0.55, green: 0.80, blue: 0.98))
            if Brick.night { Rectangle().fill(.white).frame(width: 2, height: 2).padding(3) }
            Rectangle().fill(Brick.trim).frame(width: 2).frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .frame(width: 18, height: 16)
        .border(Brick.trim, width: 2)
    }
}

/// The name plate over a room: unit number, name, and a lamp in the mood's colour.
private struct Plate: View {
    let text: String
    let lamp: Color

    var body: some View {
        HStack(spacing: 3) {
            Text(text).font(Brick.label()).foregroundStyle(.white).lineLimit(1).minimumScaleFactor(0.7)
            Spacer(minLength: 0)
            Rectangle().fill(lamp).frame(width: 5, height: 5)
        }
        .padding(.horizontal, 3)
        .frame(height: 13)
        .background(Brick.trim)
    }
}

private struct Rooftop: View {
    let live: Bool
    let practice: Bool

    var body: some View {
        VStack(spacing: 0) {
            Rectangle().fill(Brick.trim).frame(width: 2, height: 10)                  // antenna
            HStack(spacing: 5) {
                Text("CAFRESOHQ").font(Brick.label(13)).foregroundStyle(Color(red: 1.0, green: 0.82, blue: 0.30))
                    .padding(.horizontal, 5).padding(.vertical, 2)
                    .background(Color.black).border(Color(red: 1.0, green: 0.82, blue: 0.30), width: 1.5)
                VStack(alignment: .leading, spacing: 1) {
                    HStack(spacing: 2) {
                        Rectangle().fill(live ? Color.red : Color.red.opacity(0.22)).frame(width: 6, height: 6)
                        Text("LIVE").font(Brick.label(8)).foregroundStyle(live ? .white : .white.opacity(0.35))
                    }
                    if practice { PracticeTag() }
                }
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 2).padding(.bottom, 4)
        .accessibilityElement()
        .accessibilityLabel(live ? "CafresoHQ. Someone is working right now." : "CafresoHQ. Nobody is working right now.")
    }
}

/// Your office at the top. Whoever needs a yes or no is standing at your desk,
/// and you answer them right here.
private struct Penthouse: View {
    let asking: [Coworker]
    let answer: (Coworker, Ask, Bool) -> Void

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: asking.isEmpty ? "PENTHOUSE · YOU" : "PENTHOUSE · \(asking.count) WAITING",
                  lamp: asking.isEmpty ? .gray : .orange)
            ZStack(alignment: .bottom) {
                Brick.lit
                HStack(alignment: .top) { Pane(); Spacer(); Pane() }.padding(6).frame(maxHeight: .infinity, alignment: .top)
                Rectangle().fill(Brick.floor).frame(height: 8)
                HStack(alignment: .bottom, spacing: 0) {
                    // Your desk, with a gold name plate.
                    VStack(spacing: 0) {
                        Text("YOU").font(Brick.label(7)).foregroundStyle(.black)
                            .padding(.horizontal, 3).background(Color(red: 1.0, green: 0.82, blue: 0.30))
                        Rectangle().fill(Brick.deskTop).frame(width: 46, height: 4)
                        Rectangle().fill(Brick.desk).frame(width: 42, height: 14)
                    }
                    .padding(.leading, 8).padding(.bottom, 4)
                    Spacer(minLength: 0)
                    ForEach(asking.prefix(2), id: \.key) { who in
                        NavigationLink(value: who.key) {
                            CreatureView(name: who.name, mood: .needsYou).frame(width: 44, height: 48)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.trailing, 4)
            }
            .frame(height: 70)

            if let who = asking.first, let ask = who.asks.first {
                VStack(alignment: .leading, spacing: 3) {
                    Text("\(who.name.uppercased()) ASKS").font(Brick.label(8)).foregroundStyle(.orange)
                    Text(ask.summary).font(.system(size: 13)).lineLimit(3).frame(maxWidth: .infinity, alignment: .leading)
                    HStack(spacing: Brick.gap) {
                        Button { answer(who, ask, false) } label: {
                            Text("NO").font(Brick.label(13)).frame(maxWidth: .infinity, minHeight: 34)
                                .background(Color(red: 0.75, green: 0.20, blue: 0.20))
                        }
                        Button { answer(who, ask, true) } label: {
                            Text("YES").font(Brick.label(13)).frame(maxWidth: .infinity, minHeight: 34)
                                .background(Color(red: 0.18, green: 0.62, blue: 0.30))
                        }
                    }
                    .buttonStyle(.plain)
                }
                .padding(5)
                .background(Color.black)
            }
        }
        .border(asking.isEmpty ? Brick.trim : Color.orange, width: 1.5)
    }
}

/// One coworker's room. If they are elsewhere in the building, the room says where.
private struct RoomView: View {
    let who: Coworker

    private var here: Bool { who.spot == .room }
    private var lightsOn: Bool { here && who.mood != .asleep }

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: "\(who.unit ?? 0) \(who.name.uppercased())", lamp: who.mood.tint)
            ZStack(alignment: .bottom) {
                lightsOn ? Brick.lit : Brick.dark
                Pane().padding(4).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                Rectangle().fill(Brick.floor.opacity(lightsOn ? 1 : 0.45)).frame(height: 7)
                if here {
                    CreatureView(name: who.name, mood: who.mood).frame(height: 66).padding(.bottom, 1)
                } else {
                    VStack(spacing: 2) {
                        Text(who.spot == .penthouse ? "▲ AT YOUR DESK" : "▼ IN THE LOBBY")
                            .font(Brick.label(7)).foregroundStyle(.white.opacity(0.75))
                        Rectangle().fill(Brick.deskTop.opacity(0.6)).frame(width: 34, height: 3)
                        Rectangle().fill(Brick.desk.opacity(0.6)).frame(width: 30, height: 10)
                    }
                    .padding(.bottom, 5)
                }
            }
            .frame(height: 70)
        }
        .border(who.mood == .needsYou ? Color.orange : Brick.trim, width: 1.5)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Room \(who.unit ?? 0), \(who.name), \(who.mood.word.lowercased()). \(who.line)")
        .accessibilityHint("Opens \(who.name)")
    }
}

/// An empty unit beside an odd coworker. Hiring happens on the desktop for now.
private struct VacantRoom: View {
    let unit: Int

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: "\(unit) VACANT", lamp: .clear)
            ZStack {
                Brick.dark
                Pane().padding(4).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                Text("TO LET").font(Brick.label(8)).foregroundStyle(.white.opacity(0.4))
            }
            .frame(height: 70)
        }
        .border(Brick.trim, width: 1.5)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Room \(unit) is vacant")
    }
}

/// The Library floor: shelves, and what the team filed today.
private struct LibraryFloor: View {
    let shelf: Shelf
    private static let spines: [Color] = [.red, .orange, .yellow, .green, .cyan, .blue, .purple, .pink, .brown, .mint]

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: shelf.filedToday == 0 ? "LIBRARY" : "LIBRARY · \(shelf.filedToday) FILED TODAY",
                  lamp: shelf.filedToday == 0 ? .gray : .green)
            VStack(spacing: 2) {
                ForEach(0..<2, id: \.self) { row in
                    HStack(alignment: .bottom, spacing: 1) {
                        ForEach(0..<26, id: \.self) { i in
                            let n = (i * 7 + row * 13) % 10
                            Rectangle().fill(Self.spines[n].opacity(0.85)).frame(width: n % 3 == 0 ? 4 : 5, height: CGFloat(9 + n % 4))
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .clipped()
                    Rectangle().fill(Brick.desk).frame(height: 2)
                }
                if !shelf.last.isEmpty {
                    Text("NEW: \(shelf.last)").font(Brick.label(8)).foregroundStyle(.black.opacity(0.75))
                        .lineLimit(1).truncationMode(.middle).frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .padding(4)
            .background(Brick.lit)
        }
        .border(Brick.trim, width: 1.5)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(shelf.filedToday == 0 ? "Library. Nothing filed today."
                            : "Library. \(shelf.filedToday) filed today. Newest: \(shelf.last)")
    }
}

/// The ground floor: the front doors and the water cooler, with whoever is between jobs.
private struct Lobby: View {
    let people: [Coworker]

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: people.isEmpty ? "LOBBY" : "LOBBY · \(people.count) ON A BREAK", lamp: people.isEmpty ? .gray : .cyan)
            ZStack(alignment: .bottom) {
                Brick.lit
                Rectangle().fill(Color(red: 0.62, green: 0.62, blue: 0.66)).frame(height: 7)       // stone floor
                HStack(alignment: .bottom, spacing: 2) {
                    // Water cooler.
                    VStack(spacing: 0) {
                        Rectangle().fill(Color(red: 0.45, green: 0.75, blue: 0.98)).frame(width: 10, height: 12)
                        Rectangle().fill(.white).frame(width: 12, height: 18)
                    }
                    .padding(.leading, 6).padding(.bottom, 6)
                    ForEach(people.prefix(2), id: \.key) { who in
                        NavigationLink(value: who.key) {
                            VStack(spacing: 0) {
                                CreatureView(name: who.name, mood: who.mood).frame(width: 44, height: 48)
                            }
                        }
                        .buttonStyle(.plain)
                    }
                    Spacer(minLength: 0)
                    // Front doors.
                    HStack(spacing: 2) {
                        ForEach(0..<2, id: \.self) { _ in
                            Rectangle().fill(Color(red: 0.55, green: 0.80, blue: 0.98).opacity(Brick.night ? 0.35 : 0.9))
                                .frame(width: 13, height: 36).border(Brick.trim, width: 2)
                        }
                    }
                    .padding(.trailing, 8).padding(.bottom, 6)
                }
            }
            .frame(height: 62)
            Rectangle().fill(Color(red: 0.16, green: 0.16, blue: 0.18)).frame(height: 8)            // street
        }
        .border(Brick.trim, width: 1.5)
    }
}
