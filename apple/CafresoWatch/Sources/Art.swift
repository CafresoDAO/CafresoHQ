import SwiftUI
import UIKit

/// The CafresoHQ pixel art: the very files the desktop office is drawn with
/// (assets/px, made by scripts/gen_pixel_hq.py). Every sprite is drawn at a
/// whole number of points per pixel and never smoothed.
enum Art {
    /// Points per art pixel. The desktop uses 2 as well.
    static let scale: CGFloat = 2
    static let ink = Color(red: 0.102, green: 0.110, blue: 0.173)       // #1a1c2c
    static let plate = Color(red: 0.157, green: 0.188, blue: 0.314)     // #283050
    static let paper = Color(red: 1.0, green: 0.996, blue: 0.973)       // #fffef8
    static let gold = Color(red: 0.973, green: 0.784, blue: 0.251)      // #f8c840
    static let cream = Color(red: 0.941, green: 0.925, blue: 0.847)     // #f0ecd8
    static let live = Color(red: 0.345, green: 0.847, blue: 0.345)      // #58d858
    static let alert = Color(red: 0.847, green: 0.282, blue: 0.282)     // #d84848
    static let night = Color(red: 0.078, green: 0.094, blue: 0.212)     // rgb(20, 24, 54)
    static func label(_ size: CGFloat = 8) -> Font { .system(size: size, weight: .heavy, design: .monospaced) }

    /// The characters a coworker can be, as on the desktop.
    static let looks = ["rose", "teal", "sun", "leaf", "sky", "mint", "blush", "lavender"]

    /// Steady across launches, unlike Swift's own hashing.
    static func seed(_ name: String) -> Int {
        var h: UInt32 = 7
        for u in name.unicodeScalars { h = h &* 31 &+ u.value }
        return Int(h % 1_000_003)
    }

    private static var cache: [String: UIImage] = [:]

    static func image(_ name: String) -> UIImage? {
        if let hit = cache[name] { return hit }
        guard let img = UIImage(contentsOfFile: Bundle.main.bundlePath + "/px/\(name).png") else { return nil }
        cache[name] = img
        return img
    }

    /// One pose cut from a character sheet. The sheet is seven 16 by 24 poses:
    /// back, front, front blinking, two walking, stretching, stuck.
    static func pose(_ look: String, _ index: Int) -> UIImage? {
        let key = "char_\(look)#\(index)"
        if let hit = cache[key] { return hit }
        guard let sheet = image("char_\(look)")?.cgImage,
              let cut = sheet.cropping(to: CGRect(x: index * 16, y: 0, width: 16, height: 24)) else { return nil }
        let img = UIImage(cgImage: cut)
        cache[key] = img
        return img
    }

    static var isNight: Bool {
        let h = Calendar.current.component(.hour, from: Date())
        return h < 6 || h >= 19
    }
}

/// One prop from the art pack, at its own size.
struct Sprite: View {
    let name: String
    var scale: CGFloat = Art.scale

    var body: some View {
        if let img = Art.image(name) {
            Image(uiImage: img).interpolation(.none).resizable()
                .frame(width: img.size.width * scale, height: img.size.height * scale)
                .accessibilityHidden(true)
        }
    }
}

/// A wall or floor made by repeating one tile.
struct Tiles: View {
    let name: String
    var down = true
    var scale: CGFloat = Art.scale

    var body: some View {
        Canvas { ctx, size in
            guard let img = Art.image(name) else { return }
            let tile = ctx.resolve(Image(uiImage: img).interpolation(.none))
            let w = img.size.width * scale, h = img.size.height * scale
            var y: CGFloat = 0
            repeat {
                var x: CGFloat = 0
                while x < size.width {
                    ctx.draw(tile, in: CGRect(x: x, y: y, width: w, height: h))
                    x += w
                }
                y += h
            } while down && y < size.height
        }
        .accessibilityHidden(true)
    }
}

/// A coworker, in the pose their mood calls for, as the desktop poses them:
/// back to you at the monitor while working, facing you when idle, arms up
/// when a job is done, head down and sweating when stuck.
struct Person: View {
    let look: String
    let mood: Mood
    var scale: CGFloat = Art.scale

    @Environment(\.isLuminanceReduced) private var dimmed
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let still = dimmed || reduceMotion
        TimelineView(.periodic(from: .now, by: 0.3)) { timeline in
            let f = still ? 1 : Int(timeline.date.timeIntervalSinceReferenceDate / 0.3)
            ZStack(alignment: .top) {
                if let img = Art.pose(look, pose(f)) {
                    Image(uiImage: img).interpolation(.none).resizable()
                        .frame(width: 16 * scale, height: 24 * scale)
                }
                badge(f).offset(y: -5 * scale)
            }
        }
        .accessibilityHidden(true)
    }

    private func pose(_ f: Int) -> Int {
        let blink = f % 12 == 0
        switch mood {
        case .working: return 0
        case .happy: return f % 4 < 2 ? 5 : 1
        case .upset: return 6
        case .asleep: return 2
        case .needsYou, .resting: return blink ? 2 : 1
        }
    }

    @ViewBuilder private func badge(_ f: Int) -> some View {
        switch mood {
        case .needsYou:
            Text("!").font(Art.label(5 * scale)).foregroundStyle(.white)
                .padding(.horizontal, 1.5 * scale).background(Art.alert).border(Art.ink, width: 1)
                .opacity(f % 2 == 0 ? 1 : 0.45)
        case .asleep:
            Text(f % 4 < 2 ? "z" : "zZ").font(Art.label(4.5 * scale)).foregroundStyle(.white)
                .shadow(color: Art.ink, radius: 0, x: 1, y: 1).shadow(color: Art.ink, radius: 0, x: -1, y: -1)
                .offset(x: 6 * scale)
        default:
            EmptyView()
        }
    }
}
