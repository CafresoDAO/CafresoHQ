import SwiftUI

/// The CafresoHQ building, drawn with the desktop's own pixel art and laid out
/// the same way: rooftop sign, the CEO floor, coworkers' rooms two to a storey,
/// then the Library and the lobby. People are where they really are: whoever
/// needs your yes has come up to the CEO floor, whoever is between jobs is at
/// the water cooler, and everyone else is at their desk.
struct Tower: View {
    @EnvironmentObject private var office: Office
    @State private var busy = false

    private var staff: [Coworker] {
        office.coworkers.filter { !$0.id.isEmpty }.sorted { ($0.unit ?? 0) < ($1.unit ?? 0) }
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
            VStack(spacing: 0) {
                Rooftop(live: !working.isEmpty, practice: office.link == .practice)
                VStack(spacing: 2) {
                    CEOFloor(asking: asking, anyoneWorking: !working.isEmpty) { who, ask, yes in
                        act { await office.decide(ask, allow: yes, for: who) }
                    }
                    ForEach(Array(floors.enumerated()), id: \.offset) { n, pair in
                        HStack(spacing: 2) {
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
                }
                .padding(.horizontal, 5)
                .background(Art.ink)
                .background(Tiles(name: "facade").padding(.horizontal, -5))
                Lobby(people: inLobby).id("lobby")
                if working.count > 1 {
                    Button(role: .destructive) { act { await office.stopAll() } } label: {
                        Label("Stop all jobs", systemImage: "stop.fill")
                    }
                    .padding(.top, 6)
                }
            }
        }
        #if DEBUG
        // For screenshots: `-debugScroll floor1`, `library` or `lobby` starts further down the building.
        .onAppear {
            if let to = UserDefaults.standard.string(forKey: "debugScroll") {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { proxy.scrollTo(to, anchor: .bottom) }
            }
        }
        #endif
        }
        .disabled(busy)
        // The gap above the roof is sky, not a black bar.
        .containerBackground(Sky.colour.gradient, for: .navigation)
    }

    private func act(_ work: @escaping () async -> Void) {
        busy = true
        Task { await work(); busy = false }
    }
}

enum Sky {
    static var colour: Color { Art.isNight ? Color(red: 0.06, green: 0.08, blue: 0.24) : Color(red: 0.33, green: 0.66, blue: 0.90) }
}

struct PracticeTag: View {
    var body: some View {
        Text("PRACTICE").font(Art.label(7)).foregroundStyle(Art.ink)
            .padding(.horizontal, 3).padding(.vertical, 1).background(Art.gold).border(Art.ink, width: 1)
    }
}

/// The dark name plate over a room, as on the desktop: who and what, and a lamp.
private struct Plate: View {
    let text: String
    var lamp: Color = Color(red: 0.54, green: 0.57, blue: 0.66)
    var blink = false
    var dim = false

    var body: some View {
        HStack(spacing: 3) {
            Text(text).font(Art.label()).foregroundStyle(Art.cream.opacity(dim ? 0.5 : 1))
                .lineLimit(1).truncationMode(.tail)
            Spacer(minLength: 0)
            TimelineView(.periodic(from: .now, by: 0.5)) { t in
                let on = !blink || Int(t.date.timeIntervalSinceReferenceDate * 2) % 2 == 0
                Rectangle().fill(lamp.opacity(on ? 1 : 0.45)).frame(width: 6, height: 6).border(Art.ink, width: 1)
            }
        }
        .padding(.horizontal, 4)
        .frame(height: 15)
        .background(Art.plate)
        .overlay(alignment: .bottom) { Rectangle().fill(Art.ink).frame(height: 2) }
    }
}

/// A room's inside: the cream wall with its skirting along the top, a floor
/// below, and the lights down when nobody is using it.
private struct Interior<Content: View>: View {
    var floor = "floor_wood"
    var height: CGFloat
    var lightsOff = false
    @ViewBuilder var content: Content

    var body: some View {
        ZStack(alignment: .bottom) {
            Tiles(name: floor)
            Tiles(name: "wall_int", down: false).frame(height: 24 * Art.scale).frame(maxHeight: .infinity, alignment: .top)
            content
            if lightsOff || Art.isNight {
                Art.night.opacity(lightsOff ? 0.62 : 0.28).allowsHitTesting(false)
            }
        }
        .frame(height: height)
        .clipped()
    }
}

/// The note on the wall that says what its owner is doing, as on the desktop.
private struct WallNote: View {
    let text: String

    var body: some View {
        Text(text).font(.system(size: 7, weight: .semibold, design: .monospaced)).foregroundStyle(Art.ink.opacity(0.7))
            .lineLimit(2).multilineTextAlignment(.leading)
            .padding(.horizontal, 3).padding(.vertical, 2)
            .frame(maxWidth: 46, alignment: .leading)
            .background(Art.paper).border(Color(red: 0.72, green: 0.72, blue: 0.76), width: 1)
    }
}

/// Someone at their desk: they stand behind it, so the desk covers their legs.
private struct DeskSet: View {
    var desk = "desk_agent"
    let look: String?
    var mood: Mood = .resting

    var body: some View {
        VStack(spacing: -13 * Art.scale) {
            if let look { Person(look: look, mood: mood) } else { Color.clear.frame(width: 16 * Art.scale, height: 24 * Art.scale) }
            Sprite(name: desk).zIndex(1)
        }
    }
}

private struct Rooftop: View {
    let live: Bool
    let practice: Bool

    var body: some View {
        ZStack(alignment: .bottom) {
            // Antenna with its red light, and the water tank.
            HStack(alignment: .bottom) {
                VStack(spacing: 0) {
                    Rectangle().fill(Art.alert).frame(width: 4, height: 4).border(Art.ink, width: 1)
                    Rectangle().fill(Color(red: 0.42, green: 0.45, blue: 0.53)).frame(width: 3, height: 26)
                }
                .padding(.leading, 12)
                Spacer()
                Rectangle().fill(Color(red: 0.27, green: 0.35, blue: 0.48)).frame(width: 18, height: 13)
                    .border(Art.ink, width: 1.5).padding(.trailing, 10)
            }
            .padding(.bottom, 7)
            Sprite(name: "sign_hq", scale: 1).padding(.bottom, 5)
                .shadow(color: Art.isNight ? Art.gold.opacity(0.7) : .clear, radius: 5)
            // Parapet slab.
            Rectangle().fill(Color(red: 0.35, green: 0.43, blue: 0.55)).frame(height: 7).border(Art.ink, width: 1.5)
            HStack(alignment: .top) {
                if practice { PracticeTag() }
                Spacer()
                if live {
                    TimelineView(.periodic(from: .now, by: 0.6)) { t in
                        Text("● LIVE").font(Art.label(7)).foregroundStyle(Art.gold)
                            .padding(.horizontal, 3).padding(.vertical, 1.5)
                            .background(Art.ink.opacity(0.9)).border(Art.gold, width: 1)
                            .opacity(Int(t.date.timeIntervalSinceReferenceDate / 0.6) % 2 == 0 ? 1 : 0.5)
                    }
                }
            }
            .padding(.horizontal, 2)
            .frame(maxHeight: .infinity, alignment: .top)
        }
        .frame(height: 66)
        .accessibilityElement()
        .accessibilityLabel(live ? "CafresoHQ. Someone is working right now." : "CafresoHQ. Nobody is working right now.")
    }
}

/// The top floor, as on the desktop: the CEO at the big desk, the corkboard,
/// the bookshelf and the arcade machine. Whoever needs a yes or no is standing
/// at the desk, and you answer them right here.
private struct CEOFloor: View {
    let asking: [Coworker]
    let anyoneWorking: Bool
    let answer: (Coworker, Ask, Bool) -> Void

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: asking.isEmpty ? "CEO · CAFRESOHQ" : "CEO · \(asking.count) WAITING FOR YOU",
                  lamp: asking.isEmpty ? Color(red: 0.54, green: 0.57, blue: 0.66) : Art.alert, blink: !asking.isEmpty)
            Interior(floor: "floor_ceo", height: 104) {
                HStack(alignment: .top) {
                    Sprite(name: Art.isNight ? "window_night" : "window_day")
                    Spacer()
                    Sprite(name: "corkboard")
                    Spacer()
                    Sprite(name: "clock")
                }
                .padding(.horizontal, 6).padding(.top, 6)
                .frame(maxHeight: .infinity, alignment: .top)
                HStack(alignment: .bottom, spacing: 0) {
                    Sprite(name: "bookshelf").padding(.leading, 4)
                    Spacer(minLength: 0)
                    DeskSet(desk: "desk_ceo", look: "cafresohq", mood: asking.isEmpty ? .resting : .working)
                    Spacer(minLength: 0)
                    if let who = asking.first {
                        NavigationLink(value: who.key) { Person(look: who.look, mood: .needsYou) }
                            .buttonStyle(.plain).padding(.trailing, 6)
                    } else {
                        Sprite(name: "arcade").padding(.trailing, 4)
                    }
                }
                .padding(.bottom, 5)
            }

            if let who = asking.first, let ask = who.asks.first {
                VStack(alignment: .leading, spacing: 3) {
                    Text("\(who.name.uppercased()) ASKS").font(Art.label()).foregroundStyle(Art.gold)
                    Text(ask.summary).font(.system(size: 13)).foregroundStyle(Art.cream)
                        .lineLimit(3).frame(maxWidth: .infinity, alignment: .leading)
                    HStack(spacing: 3) {
                        Button { answer(who, ask, false) } label: {
                            Text("NO").font(Art.label(13)).foregroundStyle(.white)
                                .frame(maxWidth: .infinity, minHeight: 34).background(Art.alert).border(Art.ink, width: 2)
                        }
                        Button { answer(who, ask, true) } label: {
                            Text("YES").font(Art.label(13)).foregroundStyle(Art.ink)
                                .frame(maxWidth: .infinity, minHeight: 34).background(Art.live).border(Art.ink, width: 2)
                        }
                    }
                    .buttonStyle(.plain)
                }
                .padding(5)
                .background(Art.plate)
            }
        }
    }
}

/// One coworker's room, furnished like the desktop's: window, wall note, plant, desk.
private struct RoomView: View {
    let who: Coworker

    private var here: Bool { who.spot == .room }
    private var note: String {
        switch who.spot {
        case .penthouse: return "up with the CEO"
        case .lobby: return "on a break"
        case .room:
            switch who.mood {
            case .working: return "working"
            case .happy: return "done!"
            case .upset: return "stuck"
            case .asleep: return "standing by"
            default: return "standing by"
            }
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: who.name.uppercased(),
                  lamp: who.mood == .working ? Art.live : who.mood == .needsYou ? Art.alert
                      : who.mood == .upset ? .orange : Color(red: 0.54, green: 0.57, blue: 0.66),
                  blink: who.mood == .working || who.mood == .needsYou)
            Interior(height: 92, lightsOff: !here || who.mood == .asleep) {
                HStack(alignment: .top) {
                    Sprite(name: Art.isNight ? "window_night" : "window_day")
                    Spacer(minLength: 2)
                    WallNote(text: note)
                }
                .padding(.horizontal, 4).padding(.top, 6)
                .frame(maxHeight: .infinity, alignment: .top)
                Sprite(name: "plant").padding(.leading, 2).padding(.bottom, 6)
                    .frame(maxWidth: .infinity, alignment: .leading)
                DeskSet(look: here ? who.look : nil, mood: who.mood).padding(.bottom, 4).padding(.leading, 14)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(who.name), \(who.mood.word.lowercased()). \(who.line)")
        .accessibilityHint("Opens \(who.name)")
    }
}

/// An empty unit beside an odd coworker. Hiring happens on the desktop for now.
private struct VacantRoom: View {
    let unit: Int

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: "UNIT \(unit) · VACANT", dim: true)
            Interior(height: 92, lightsOff: true) {
                Sprite(name: "window_night").padding(.leading, 4).padding(.top, 6)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Unit \(unit) is vacant")
    }
}

/// The Library floor: shelves and cabinets, and what the team filed today.
private struct LibraryFloor: View {
    let shelf: Shelf

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: shelf.filedToday == 0 ? "LIBRARY" : "LIBRARY · \(shelf.filedToday) FILED TODAY",
                  lamp: shelf.filedToday == 0 ? Color(red: 0.54, green: 0.57, blue: 0.66) : Art.live)
            Interior(height: 78) {
                if !shelf.last.isEmpty {
                    Text("NEW: \(shelf.last)").font(.system(size: 7, weight: .semibold, design: .monospaced))
                        .foregroundStyle(Art.ink.opacity(0.75)).lineLimit(1).truncationMode(.middle)
                        .padding(.horizontal, 3).padding(.vertical, 2).background(Art.paper)
                        .border(Color(red: 0.72, green: 0.72, blue: 0.76), width: 1)
                        .padding(.top, 7).padding(.horizontal, 6)
                        .frame(maxHeight: .infinity, alignment: .top)
                }
                HStack(alignment: .bottom, spacing: 3) {
                    Sprite(name: "bookshelf"); Sprite(name: "bookshelf"); Sprite(name: "cabinet")
                    Spacer(minLength: 0)
                    Sprite(name: "bookshelf"); Sprite(name: "plant")
                }
                .padding(.horizontal, 4).padding(.bottom, 5)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(shelf.filedToday == 0 ? "Library. Nothing filed today."
                            : "Library. \(shelf.filedToday) filed today. Newest: \(shelf.last)")
    }
}

/// The ground floor, as on the desktop: brick front, striped awning over the
/// doors, the meeting room door and the water cooler, with whoever is between
/// jobs. Then the pavement.
private struct Lobby: View {
    let people: [Coworker]

    var body: some View {
        VStack(spacing: 0) {
            ZStack(alignment: .bottom) {
                Tiles(name: "facade")
                HStack(alignment: .bottom, spacing: 3) {
                    Sprite(name: "cooler").padding(.leading, 9)
                    ForEach(people.prefix(2), id: \.key) { who in
                        NavigationLink(value: who.key) {
                            HStack(alignment: .bottom, spacing: -4) {
                                Person(look: who.look, mood: who.mood)
                                Sprite(name: "mug").padding(.bottom, 16)
                            }
                        }
                        .buttonStyle(.plain)
                    }
                    Spacer(minLength: 0)
                    VStack(spacing: 2) {
                        // Awning, red and cream stripes.
                        HStack(spacing: 0) {
                            ForEach(0..<8, id: \.self) { i in
                                Rectangle().fill(i % 2 == 0 ? Art.alert : Color(red: 0.96, green: 0.93, blue: 0.85)).frame(width: 7, height: 7)
                            }
                        }
                        .border(Art.ink, width: 1)
                        Sprite(name: "doors")
                    }
                    Sprite(name: "meetdoor").padding(.trailing, 9)
                }
            }
            .frame(height: 70)
            .overlay(alignment: .top) { Rectangle().fill(Art.ink).frame(height: 2) }
            Tiles(name: "sidewalk", down: false).frame(height: 16 * Art.scale * 0.5).clipped()
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(people.isEmpty ? "Lobby" : "Lobby. \(people.count) on a break.")
    }
}
