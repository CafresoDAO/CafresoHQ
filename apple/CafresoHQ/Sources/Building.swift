import CafresoKit
import SwiftUI

/// The CafresoHQ building, drawn with the desktop's own pixel art and laid out
/// the same way: skyline, rooftop sign, the CEO floor, rooms two to a storey,
/// the Library, the lobby and the street. People are where they really are.
struct Building: View {
    let floor: Floor
    var practice = false
    let night: Bool
    let open: (Coworker) -> Void
    let openLibrary: () -> Void
    let answer: (Ask, Bool) -> Void

    static let px: CGFloat = 3

    private var storeys: [[Coworker?]] {
        let staff = floor.staff
        if staff.isEmpty { return [[nil, nil]] }
        return stride(from: 0, to: staff.count, by: 2).map { [staff[$0], $0 + 1 < staff.count ? staff[$0 + 1] : nil] }
    }
    private var between: [Coworker] { floor.creatures.filter { $0.spot == .lobby && $0.asks.isEmpty } }

    var body: some View {
        VStack(spacing: 0) {
            Rooftop(live: !practice && !floor.working.isEmpty, night: night)
            VStack(spacing: 3) {
                CEOFloor(asking: floor.asking, night: night, open: open, answer: answer)
                ForEach(Array(storeys.enumerated()), id: \.offset) { row, pair in
                    HStack(spacing: 3) {
                        ForEach(0..<2, id: \.self) { side in
                            if let who = pair[side] {
                                Button { open(who) } label: { Room(who: who, night: night) }.buttonStyle(.plain)
                            } else {
                                VacantRoom(unit: row * 2 + side + 1)
                            }
                        }
                    }
                }
                Button(action: openLibrary) { LibraryFloor(shelf: floor.library, night: night) }.buttonStyle(.plain)
            }
            .padding(.horizontal, 10).padding(.vertical, 3)
            .background {
                Tiles(name: "facade", scale: Self.px).overlay { if night { Art.night.opacity(0.45) } }
            }
            .overlay { Rectangle().strokeBorder(Art.ink, lineWidth: 2).allowsHitTesting(false) }
            Lobby(people: between, night: night, open: open)
        }
    }
}

/// The sky, the far city and the near one, behind the roof.
struct Skyline: View {
    let night: Bool

    var body: some View {
        ZStack(alignment: .bottom) {
            Sky.colour(night)
            if night { Tiles(name: "stars") }
            HStack {
                if !night { Sprite(name: "clouds", scale: 1.5).opacity(0.9) }
                Spacer()
                Sprite(name: night ? "moon" : "sun", scale: 3).padding(.trailing, 28)
            }
            .frame(maxHeight: .infinity, alignment: .top).padding(.top, 70)
            Tiles(name: night ? "skyline_far_night" : "skyline_far_day", down: false).frame(height: 120)
            Tiles(name: night ? "skyline_near_night" : "skyline_near_day", down: false).frame(height: 176).offset(y: 60)
        }
        .clipped()
        .accessibilityHidden(true)
    }
}

enum Sky {
    static func colour(_ night: Bool) -> Color {
        night ? Color(red: 0.06, green: 0.08, blue: 0.24) : Color(red: 0.33, green: 0.66, blue: 0.90)
    }
}

private let idleLamp = Color(red: 0.54, green: 0.57, blue: 0.66)

/// The dark name plate over a room: who and what, and a lamp.
private struct Plate: View {
    let text: String
    var lamp = idleLamp
    var blink = false
    var dim = false
    @Environment(\.accessibilityReduceMotion) private var still

    var body: some View {
        HStack(spacing: 6) {
            Text(text).font(Theme.pixel(9)).foregroundStyle(Art.cream.opacity(dim ? 0.55 : 1))
                .lineLimit(1).truncationMode(.tail)
            Spacer(minLength: 0)
            TimelineView(.periodic(from: .now, by: 0.5)) { t in
                let on = !blink || still || Int(t.date.timeIntervalSinceReferenceDate * 2) % 2 == 0
                Rectangle().fill(lamp.opacity(on ? 1 : 0.4)).frame(width: 9, height: 9).border(Art.ink, width: 1)
            }
        }
        .padding(.horizontal, 8).padding(.vertical, 6)
        .background(Art.plate)
        .overlay(alignment: .bottom) { Rectangle().fill(Art.ink).frame(height: 2) }
    }
}

/// A room's inside: the cream wall with its skirting, a floor below, and the
/// lights down when nobody is using it.
private struct Interior<Content: View>: View {
    var floor = "floor_wood"
    var height: CGFloat = 46 * Building.px
    var lightsOff = false
    let night: Bool
    @ViewBuilder var content: Content

    var body: some View {
        ZStack(alignment: .bottom) {
            Tiles(name: floor, scale: Building.px)
            Tiles(name: "wall_int", down: false, scale: Building.px)
                .frame(height: 24 * Building.px).frame(maxHeight: .infinity, alignment: .top)
            content
            if lightsOff || night {
                Art.night.opacity(lightsOff ? 0.6 : 0.25).allowsHitTesting(false)
            }
        }
        .frame(height: height)
        .clipped()
    }
}

private struct WallNote: View {
    let text: String

    var body: some View {
        Text(text).font(.system(size: 11, weight: .semibold, design: .monospaced)).foregroundStyle(Art.ink.opacity(0.8))
            .lineLimit(2)
            .padding(.horizontal, 5).padding(.vertical, 3)
            .background(Art.paper).border(Color(red: 0.72, green: 0.72, blue: 0.76), width: 1)
    }
}

/// Someone at their desk: they stand behind it, so the desk covers their legs.
private struct DeskSet: View {
    var desk = "desk_agent"
    let look: String?
    var mood: Mood = .resting

    var body: some View {
        VStack(spacing: -13 * Building.px) {
            if let look {
                Person(look: look, mood: mood, scale: Building.px)
            } else {
                Color.clear.frame(width: 16 * Building.px, height: 24 * Building.px)
            }
            Sprite(name: desk, scale: Building.px).zIndex(1)
        }
    }
}

private struct Rooftop: View {
    let live: Bool
    let night: Bool

    var body: some View {
        ZStack(alignment: .bottom) {
            HStack(alignment: .bottom) {
                VStack(spacing: 0) {
                    Rectangle().fill(Art.alert).frame(width: 6, height: 6).border(Art.ink, width: 1)
                    Rectangle().fill(Color(red: 0.42, green: 0.45, blue: 0.53)).frame(width: 4, height: 56)
                }
                .padding(.leading, 26)
                Spacer()
                Rectangle().fill(Color(red: 0.27, green: 0.35, blue: 0.48)).frame(width: 34, height: 26)
                    .border(Art.ink, width: 2).padding(.trailing, 20)
            }
            .padding(.bottom, 12)
            Sprite(name: "sign_hq", scale: 1.5).padding(.bottom, 8)
                .shadow(color: night ? Art.gold.opacity(0.7) : .clear, radius: 8)
            Rectangle().fill(Color(red: 0.35, green: 0.43, blue: 0.55)).frame(height: 12).border(Art.ink, width: 2)
        }
        .frame(height: 104, alignment: .bottom)
        .overlay(alignment: .topTrailing) {
            // Lit only while someone is really working.
            if live {
                Text("● LIVE").font(Theme.pixel(9)).foregroundStyle(Art.gold)
                    .padding(6).background(Art.ink.opacity(0.9)).border(Art.gold, width: 1.5).padding(.trailing, 14)
            }
        }
        .accessibilityElement()
        .accessibilityLabel(live ? "CafresoHQ. Someone is working right now." : "CafresoHQ. Nobody is working right now.")
    }
}

/// The top floor. Whoever needs a yes or no is standing at the big desk, and
/// you answer them right here.
private struct CEOFloor: View {
    let asking: [Coworker]
    let night: Bool
    let open: (Coworker) -> Void
    let answer: (Ask, Bool) -> Void

    private var asks: Int { asking.reduce(0) { $0 + $1.asks.count } }

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: asks == 0 ? "CEO · CAFRESOHQ" : "CEO · \(asks) WAITING FOR YOU",
                  lamp: asks == 0 ? idleLamp : Art.alert, blink: asks > 0)
            Interior(floor: "floor_ceo", height: 52 * Building.px, night: night) {
                HStack(alignment: .top) {
                    Sprite(name: night ? "window_night" : "window_day", scale: Building.px)
                    Spacer()
                    Sprite(name: "corkboard", scale: Building.px)
                    Spacer()
                    Sprite(name: "clock", scale: Building.px)
                    Spacer()
                    Sprite(name: night ? "window_night" : "window_day", scale: Building.px)
                }
                .padding(.horizontal, 14).padding(.top, 10)
                .frame(maxHeight: .infinity, alignment: .top)
                HStack(alignment: .bottom, spacing: 0) {
                    Sprite(name: "bookshelf", scale: Building.px)
                    Spacer(minLength: 0)
                    DeskSet(desk: "desk_ceo", look: "cafresohq", mood: asking.isEmpty ? .resting : .working)
                    Spacer(minLength: 0)
                    if let who = asking.first {
                        Button { open(who) } label: { Person(look: who.look, mood: .needsYou, scale: Building.px) }
                            .buttonStyle(.plain).accessibilityLabel("\(who.name) is at your desk")
                    } else {
                        Sprite(name: "arcade", scale: Building.px)
                    }
                }
                .padding(.horizontal, 10).padding(.bottom, 8)
            }
            ForEach(asking) { who in
                ForEach(who.asks) { ask in AskPanel(who: who, ask: ask, answer: answer) }
            }
        }
    }
}

/// A coworker's question, with the two answers.
private struct AskPanel: View {
    let who: Coworker
    let ask: Ask
    let answer: (Ask, Bool) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("\(who.name.uppercased()) ASKS").font(Theme.pixel(9)).foregroundStyle(Art.gold)
            Text(ask.summary).font(.callout).foregroundStyle(Art.cream)
                .frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 8) {
                Button { answer(ask, false) } label: { Text("No").frame(maxWidth: .infinity) }
                    .buttonStyle(PixelButton(fill: Art.alert, text: .white))
                Button { answer(ask, true) } label: { Text("Yes").frame(maxWidth: .infinity) }
                    .buttonStyle(PixelButton(fill: Art.live, text: Art.ink))
            }
        }
        .padding(10)
        .background(Art.plate)
        .overlay(alignment: .top) { Rectangle().fill(Art.ink).frame(height: 2) }
    }
}

private struct Room: View {
    let who: Coworker
    let night: Bool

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
            case .asleep: return "asleep"
            default: return "standing by"
            }
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: who.name.uppercased(),
                  lamp: who.mood == .working ? Art.live : who.mood == .needsYou ? Art.alert : who.mood == .upset ? .orange : idleLamp,
                  blink: who.mood == .working || who.mood == .needsYou)
            Interior(lightsOff: !here || who.mood == .asleep, night: night) {
                Sprite(name: night ? "window_night" : "window_day", scale: Building.px)
                    .padding(.leading, 7).padding(.top, 9)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                Sprite(name: "plant", scale: Building.px).padding(.leading, 5).padding(.bottom, 9)
                    .frame(maxWidth: .infinity, alignment: .leading)
                DeskSet(look: here ? who.look : nil, mood: who.mood).padding(.bottom, 7).padding(.leading, 20)
            }
            // Over the dark, so it can be read when the lights are down.
            .overlay(alignment: .topTrailing) {
                WallNote(text: note).padding(.leading, 64).padding(.trailing, 6).padding(.top, 6)
            }
        }
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(who.name), \(who.mood.word.lowercased()). \(who.line)")
        .accessibilityHint("Opens your chat with \(who.name)")
    }
}

/// An unhired unit. Hiring happens on the computer, so this is not a button.
private struct VacantRoom: View {
    let unit: Int

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: "\(unit) · VACANT", dim: true)
            Interior(lightsOff: true, night: false) {
                Sprite(name: "window_night", scale: Building.px).padding(.leading, 7).padding(.top, 9)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Unit \(unit) is vacant")
    }
}

private struct LibraryFloor: View {
    let shelf: Floor.Shelf
    let night: Bool

    var body: some View {
        VStack(spacing: 0) {
            Plate(text: shelf.filedToday == 0 ? "LIBRARY" : "LIBRARY · \(shelf.filedToday) FILED TODAY",
                  lamp: shelf.filedToday == 0 ? idleLamp : Art.live)
            Interior(height: 40 * Building.px, night: night) {
                if !shelf.last.isEmpty {
                    WallNote(text: "NEW: \(shelf.last)").padding(.top, 9).padding(.horizontal, 10)
                        .frame(maxHeight: .infinity, alignment: .top)
                }
                HStack(alignment: .bottom, spacing: 6) {
                    Sprite(name: "bookshelf", scale: Building.px)
                    Sprite(name: "bookshelf", scale: Building.px)
                    Sprite(name: "cabinet", scale: Building.px)
                    Spacer(minLength: 0)
                    Sprite(name: "bookshelf", scale: Building.px)
                    Sprite(name: "plant", scale: Building.px)
                }
                .padding(.horizontal, 10).padding(.bottom, 8)
            }
        }
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(shelf.filedToday == 0 ? "Library. Nothing filed today."
                            : "Library. \(shelf.filedToday) filed today. Newest: \(shelf.last)")
        .accessibilityHint("Opens the Library")
    }
}

/// The ground floor and the pavement, with whoever is between jobs by the water cooler.
private struct Lobby: View {
    let people: [Coworker]
    let night: Bool
    let open: (Coworker) -> Void

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .bottom, spacing: 8) {
                Sprite(name: "cooler", scale: Building.px)
                ForEach(people.prefix(2), id: \.id) { who in
                    Button { open(who) } label: {
                        HStack(alignment: .bottom, spacing: -6) {
                            Person(look: who.look, mood: who.mood, scale: Building.px)
                            Sprite(name: "mug", scale: Building.px).padding(.bottom, 24)
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("\(who.name) is on a break")
                }
                Spacer(minLength: 0)
                Sprite(name: "doors", scale: Building.px)
                Sprite(name: "meetdoor", scale: Building.px)
            }
            .padding(.horizontal, 14)
            .frame(height: 96, alignment: .bottom)
            .background { Tiles(name: "facade", scale: Building.px) }
            .overlay { if night { Art.night.opacity(0.4).allowsHitTesting(false) } }
            .overlay { Rectangle().strokeBorder(Art.ink, lineWidth: 2).allowsHitTesting(false) }
            Tiles(name: "sidewalk", down: false).frame(height: 32)
        }
    }
}
