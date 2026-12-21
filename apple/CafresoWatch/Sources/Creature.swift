import SwiftUI

/// One coworker, drawn as a small pixel business person. This is an office,
/// so they wear a suit. The suit, tie, hair and skin come from the name, so
/// the same coworker always looks the same; what they are doing comes from
/// their mood. Drawn on a coarse grid and stepped a few times a second, like
/// an old handheld pet.
struct CreatureView: View {
    let name: String
    let mood: Mood

    @Environment(\.isLuminanceReduced) private var dimmed
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let still = dimmed || reduceMotion
        TimelineView(.periodic(from: .now, by: 0.25)) { timeline in
            Canvas(rendersAsynchronously: false) { ctx, size in
                let frame = still ? 1 : Int(timeline.date.timeIntervalSinceReferenceDate * 4)
                draw(&ctx, size, frame: frame)
            }
        }
        .accessibilityElement()
        .accessibilityLabel("\(name), \(mood.word.lowercased())")
    }

    // MARK: who they are

    /// Steady across launches, unlike Swift's own hashing.
    static func seed(_ name: String) -> Int {
        var h: UInt32 = 7
        for u in name.unicodeScalars { h = h &* 31 &+ u.value }
        return Int(h % 1_000_003)
    }

    private static let suits: [(Color, Color)] = [   // jacket, trousers
        (Color(red: 0.16, green: 0.24, blue: 0.48), Color(red: 0.11, green: 0.16, blue: 0.33)),   // navy
        (Color(red: 0.30, green: 0.31, blue: 0.36), Color(red: 0.20, green: 0.21, blue: 0.25)),   // charcoal
        (Color(red: 0.45, green: 0.15, blue: 0.22), Color(red: 0.30, green: 0.10, blue: 0.15)),   // burgundy
        (Color(red: 0.14, green: 0.38, blue: 0.30), Color(red: 0.09, green: 0.26, blue: 0.21)),   // forest
        (Color(red: 0.46, green: 0.33, blue: 0.22), Color(red: 0.31, green: 0.22, blue: 0.15)),   // brown
        (Color(red: 0.36, green: 0.22, blue: 0.50), Color(red: 0.24, green: 0.14, blue: 0.35)),   // plum
        (Color(red: 0.12, green: 0.40, blue: 0.47), Color(red: 0.08, green: 0.27, blue: 0.32)),   // teal
    ]
    private static let ties: [Color] = [
        Color(red: 0.90, green: 0.22, blue: 0.22), Color(red: 0.96, green: 0.76, blue: 0.20),
        Color(red: 0.25, green: 0.78, blue: 0.86), Color(red: 0.93, green: 0.45, blue: 0.70),
        Color(red: 0.45, green: 0.82, blue: 0.40),
    ]
    private static let skins: [Color] = [
        Color(red: 1.00, green: 0.86, blue: 0.74), Color(red: 0.95, green: 0.76, blue: 0.60),
        Color(red: 0.82, green: 0.62, blue: 0.45), Color(red: 0.62, green: 0.44, blue: 0.31),
        Color(red: 0.42, green: 0.29, blue: 0.21),
    ]
    private static let hairs: [Color] = [
        Color(red: 0.13, green: 0.10, blue: 0.09), Color(red: 0.36, green: 0.22, blue: 0.12),
        Color(red: 0.72, green: 0.52, blue: 0.22), Color(red: 0.62, green: 0.20, blue: 0.12),
        Color(red: 0.70, green: 0.70, blue: 0.74),
    ]

    private func colour(_ c: Character) -> Color? {
        let s = Self.seed(name)
        switch c {
        case "J": return Self.suits[s % Self.suits.count].0
        case "P": return Self.suits[s % Self.suits.count].1
        case "T": return Self.ties[(s / 7) % Self.ties.count]
        case "S": return Self.skins[(s / 35) % Self.skins.count]
        case "H": return Self.hairs[(s / 175) % Self.hairs.count]
        case "W": return .white
        case "E": return Color(red: 0.08, green: 0.08, blue: 0.10)                 // eye
        case "M": return Color(red: 0.45, green: 0.12, blue: 0.14)                 // mouth
        case "B": return Color(red: 0.10, green: 0.09, blue: 0.09)                 // shoes
        case "L": return Color(red: 0.62, green: 0.64, blue: 0.68)                 // laptop lid
        case "l": return Color(red: 0.86, green: 0.88, blue: 0.92)                 // laptop mark
        case "C": return .white                                                    // cup
        case "c": return Color(red: 0.45, green: 0.28, blue: 0.16)                 // coffee
        case "s": return Color.white.opacity(0.55)                                 // steam
        case "O": return .orange                                                   // needs you
        case "Y": return .yellow                                                   // sparkle
        case "D": return .cyan                                                     // sweat
        case "Z": return Color.white.opacity(0.9)                                  // sleep
        case "x": return Color.black.opacity(0.45)                                 // shadow
        default: return nil
        }
    }

    // MARK: the drawing

    /// The person standing still, 16 wide and 18 tall.
    private static let person: [String] = [
        ".....HHHHHH.....",
        "....HHHHHHHH....",
        "....HSSSSSSH....",
        "....SSSSSSSS....",
        "....SESSSSES....",
        "....SSSSSSSS....",
        "....SSSMMSSS....",
        ".....SSSSSS.....",
        "....JJWTTWJJ....",
        "...JJJWTTWJJJ...",
        "..JJJJJTTJJJJJ..",
        "..JJ.JJTTJJ.JJ..",
        "..SS.JJJJJJ.SS..",
        ".....JJJJJJ.....",
        ".....PPPPPP.....",
        ".....PP..PP.....",
        ".....PP..PP.....",
        "....BBB..BBB....",
    ]
    private static let cols = 22, rows = 24, left = 3, top = 5

    private func draw(_ ctx: inout GraphicsContext, _ size: CGSize, frame f: Int) {
        var grid = Array(repeating: Array(repeating: Character("."), count: Self.cols), count: Self.rows)
        func put(_ r: Int, _ c: Int, _ ch: Character) {
            if r >= 0, r < Self.rows, c >= 0, c < Self.cols { grid[r][c] = ch }
        }
        func stamp(_ lines: [String], row: Int, col: Int) {
            for (r, line) in lines.enumerated() {
                for (c, ch) in line.enumerated() where ch != "." { put(row + r, col + c, ch) }
            }
        }

        // The shadow stays on the floor while the person hops.
        for c in 5...16 { put(Self.top + 18, c, "x") }

        let hop = (mood == .needsYou || mood == .happy) && f % 2 == 0 ? 1 : 0
        let oy = Self.top - hop, ox = Self.left
        var body = Self.person.map { Array($0) }
        func set(_ r: Int, _ c: Int, _ ch: Character) { body[r][c] = ch }

        // Long hair for about half of them.
        if Self.seed(name) % 2 == 1 { for r in 3...7 { set(r, 3, "H"); set(r, 12, "H") } }

        // Eyes: everyone blinks; resting eyes are half shut, sleeping ones shut.
        let blink = f % 14 == 0
        if mood == .asleep || blink || (mood == .resting && f % 6 < 2) {
            set(4, 5, "S"); set(4, 10, "S"); set(5, 5, "E"); set(5, 10, "E")
        }
        if mood == .upset { set(3, 5, "H"); set(3, 10, "H") }                // worried brows

        // Mouth.
        switch mood {
        case .happy: set(5, 6, "M"); set(5, 9, "M")                          // smile
        case .needsYou: set(7, 7, "M"); set(7, 8, "M")                       // calling out
        case .upset: set(7, 6, "M"); set(7, 9, "M")                          // frown
        case .asleep: set(6, 8, "S")
        case .working, .resting: break
        }

        // Arms. Column 12-13 is the person's left arm, on our right.
        func raise(right: Bool) {
            let a = right ? [12, 13] : [2, 3], out = right ? 14 : 1
            for r in 11...12 { for c in a { set(r, c, ".") } }
            set(9, right ? 13 : 2, "J"); set(8, out, "J"); set(7, out, "J"); set(6, out, "S")
        }
        switch mood {
        case .needsYou: if f % 2 == 0 { raise(right: true) }                 // waving
        case .happy: raise(right: f % 2 == 0); if f % 4 < 2 { raise(right: f % 2 != 0) }
        default: break
        }
        stamp(body.map { String($0) }, row: oy, col: ox)

        // What they are doing.
        switch mood {
        case .working:                                                       // typing on a laptop
            stamp(["LLLLLLLL", "LLLllLLL", "LLLllLLL", "LLLLLLLL"], row: oy + 10, col: ox + 4)
            put(oy + 12, ox + 2, f % 2 == 0 ? "S" : "J"); put(oy + 11, ox + 2, f % 2 == 0 ? "J" : "S")
            put(oy + 12, ox + 13, f % 2 == 0 ? "J" : "S"); put(oy + 11, ox + 13, f % 2 == 0 ? "S" : "J")
            for i in 0..<3 where (f + i) % 3 != 0 { put(oy - 2, ox + 12 + i * 2, "Z") }   // thinking dots
        case .needsYou:
            if f % 4 != 3 { stamp(["OO", "OO", "OO", "OO", "..", "OO"], row: 1, col: 18) }
        case .happy:
            let plus = [".Y.", "YYY", ".Y."]
            if f % 2 == 0 { stamp(plus, row: 3, col: 0) } else { stamp(plus, row: 1, col: 18) }
        case .upset:
            put(oy + 3 + f % 3, ox + 13, "D")
        case .resting:                                                       // a cup of coffee
            stamp(["CcC", "CCC"], row: oy + 11, col: ox + 12)
            put(oy + 9 - f % 2, ox + 13, "s")
        case .asleep:
            let z = ["ZZZ", ".Z.", "ZZZ"]
            if f % 4 >= 1 { stamp(z, row: oy + 2, col: ox + 14) }
            if f % 4 >= 2 { stamp(z, row: oy - 3, col: ox + 16) }
        }

        // Whole pixels only, so every square is crisp.
        let px = floor(min(size.width / CGFloat(Self.cols), size.height / CGFloat(Self.rows)))
        guard px >= 1 else { return }
        let x0 = floor((size.width - px * CGFloat(Self.cols)) / 2)
        let y0 = floor((size.height - px * CGFloat(Self.rows)) / 2)
        let fade = mood == .asleep ? 0.6 : 1.0
        for r in 0..<Self.rows {
            for c in 0..<Self.cols {
                guard let col = colour(grid[r][c]) else { continue }
                let cell = CGRect(x: x0 + CGFloat(c) * px, y: y0 + CGFloat(r) * px, width: px, height: px)
                let bodyPart = "JPTSHWEMB".contains(grid[r][c])
                ctx.fill(Path(cell), with: .color(bodyPart ? col.opacity(fade) : col))
            }
        }
    }
}
