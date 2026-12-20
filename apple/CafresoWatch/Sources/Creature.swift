import SwiftUI

/// One coworker, drawn as a small creature. Its colour comes from its name, so
/// the same coworker always looks the same; how it moves comes from its mood.
struct CreatureView: View {
    let name: String
    let mood: Mood

    @Environment(\.isLuminanceReduced) private var dimmed
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let still = dimmed || reduceMotion
        TimelineView(.animation(minimumInterval: 1.0 / 24.0, paused: still)) { timeline in
            Canvas { ctx, size in
                draw(&ctx, size, t: still ? 0.9 : timeline.date.timeIntervalSinceReferenceDate)
            }
        }
        .accessibilityElement()
        .accessibilityLabel("\(name), \(mood.word.lowercased())")
    }

    /// Steady across launches, unlike Swift's own hashing.
    static func hue(for name: String) -> Double {
        var h: UInt32 = 7
        for u in name.unicodeScalars { h = h &* 31 &+ u.value }
        // Spread by the golden ratio, so names that hash close together still look different.
        return (Double(h % 10_007) * 0.6180339887).truncatingRemainder(dividingBy: 1)
    }

    private var body1: Color { Color(hue: Self.hue(for: name), saturation: mood == .upset ? 0.25 : 0.62, brightness: mood == .asleep ? 0.62 : 0.92) }
    private var body2: Color { Color(hue: Self.hue(for: name), saturation: mood == .upset ? 0.30 : 0.75, brightness: mood == .asleep ? 0.42 : 0.66) }

    private func draw(_ ctx: inout GraphicsContext, _ size: CGSize, t: Double) {
        let u = min(size.width, size.height)
        let cx = size.width / 2
        let floor = size.height * 0.88

        // How this mood moves: lift off the floor, squash, and a sideways shake.
        var lift = 0.0, squash = 0.0, shake = 0.0
        switch mood {
        case .needsYou:
            let j = abs(sin(t * 4.2)); lift = j * 0.13; squash = (1 - j) * 0.07
        case .working:
            lift = abs(sin(t * 7)) * 0.025; squash = sin(t * 7) * 0.012
        case .happy:
            let j = abs(sin(t * 3)); lift = j * 0.07; squash = (1 - j) * 0.04
        case .upset:
            shake = sin(t * 13) * 0.008; squash = 0.05 + sin(t * 1.2) * 0.01
        case .resting:
            squash = sin(t * 1.6) * 0.02
        case .asleep:
            squash = 0.06 + sin(t * 0.9) * 0.03
        }

        let w = u * 0.64 * (1 + squash * 0.6)
        let h = u * 0.56 * (1 - squash)
        let x = cx + shake * u
        let bottom = floor - lift * u
        let rect = CGRect(x: x - w / 2, y: bottom - h, width: w, height: h)

        // Shadow shrinks as the creature leaves the floor.
        let sw = u * 0.5 * (1 - lift * 2.2)
        ctx.fill(Path(ellipseIn: CGRect(x: cx - sw / 2, y: floor - u * 0.025, width: sw, height: u * 0.06)),
                 with: .color(.black.opacity(0.45)))

        // Ears, feet, body.
        for side in [-1.0, 1.0] {
            let ear = CGRect(x: x + side * w * 0.30 - u * 0.07, y: rect.minY - u * 0.05, width: u * 0.14, height: u * 0.16)
            ctx.fill(Path(ellipseIn: ear), with: .color(body2))
            let foot = CGRect(x: x + side * w * 0.24 - u * 0.07, y: bottom - u * 0.045, width: u * 0.14, height: u * 0.07)
            ctx.fill(Path(ellipseIn: foot), with: .color(body2))
        }
        let shape = Path(roundedRect: rect, cornerRadius: h * 0.47, style: .continuous)
        ctx.fill(shape, with: .linearGradient(Gradient(colors: [body1, body2]),
                                              startPoint: CGPoint(x: x, y: rect.minY), endPoint: CGPoint(x: x, y: rect.maxY)))
        // Belly highlight.
        ctx.fill(Path(ellipseIn: CGRect(x: x - w * 0.22, y: rect.minY + h * 0.52, width: w * 0.44, height: h * 0.36)),
                 with: .color(.white.opacity(0.16)))

        // Eyes. Everyone blinks now and then; some moods keep them shut or half shut.
        let blink = t.truncatingRemainder(dividingBy: 3.7) < 0.14
        var open = 1.0
        if mood == .asleep { open = 0 } else if mood == .resting { open = 0.45 } else if blink { open = 0.08 }
        let eyeY = rect.minY + h * 0.40
        let eyeR = u * 0.055
        let look = mood == .working ? u * 0.012 : 0
        for side in [-1.0, 1.0] {
            let ex = x + side * w * 0.20
            if open < 0.1 {
                var lid = Path()
                lid.move(to: CGPoint(x: ex - eyeR, y: eyeY))
                lid.addQuadCurve(to: CGPoint(x: ex + eyeR, y: eyeY), control: CGPoint(x: ex, y: eyeY + eyeR * 0.9))
                ctx.stroke(lid, with: .color(.black.opacity(0.8)), style: StrokeStyle(lineWidth: u * 0.018, lineCap: .round))
            } else {
                let eh = eyeR * 2 * open
                ctx.fill(Path(ellipseIn: CGRect(x: ex - eyeR, y: eyeY - eh / 2, width: eyeR * 2, height: eh)), with: .color(.white))
                let pr = eyeR * 0.55
                ctx.fill(Path(ellipseIn: CGRect(x: ex - pr, y: eyeY - min(pr, eh / 2) + look, width: pr * 2, height: min(pr * 2, eh))),
                         with: .color(.black))
                if mood == .upset {
                    var brow = Path()
                    brow.move(to: CGPoint(x: ex - side * eyeR * 1.2, y: eyeY - eyeR * 1.9))
                    brow.addLine(to: CGPoint(x: ex + side * eyeR * 0.9, y: eyeY - eyeR * 1.3))
                    ctx.stroke(brow, with: .color(.black.opacity(0.75)), style: StrokeStyle(lineWidth: u * 0.02, lineCap: .round))
                }
            }
        }

        // Mouth.
        let my = rect.minY + h * 0.66
        let mw = w * 0.13
        var mouth = Path()
        switch mood {
        case .happy:
            mouth.move(to: CGPoint(x: x - mw, y: my - u * 0.01))
            mouth.addQuadCurve(to: CGPoint(x: x + mw, y: my - u * 0.01), control: CGPoint(x: x, y: my + u * 0.09))
            ctx.fill(mouth, with: .color(.black.opacity(0.8)))
        case .needsYou:
            ctx.fill(Path(ellipseIn: CGRect(x: x - u * 0.035, y: my - u * 0.02, width: u * 0.07, height: u * 0.075)),
                     with: .color(.black.opacity(0.8)))
        case .upset:
            mouth.move(to: CGPoint(x: x - mw, y: my + u * 0.03))
            mouth.addQuadCurve(to: CGPoint(x: x + mw, y: my + u * 0.03), control: CGPoint(x: x, y: my - u * 0.03))
            ctx.stroke(mouth, with: .color(.black.opacity(0.8)), style: StrokeStyle(lineWidth: u * 0.02, lineCap: .round))
        case .working:
            mouth.move(to: CGPoint(x: x - mw * 0.6, y: my + u * 0.01))
            mouth.addLine(to: CGPoint(x: x + mw * 0.6, y: my + u * 0.01))
            ctx.stroke(mouth, with: .color(.black.opacity(0.8)), style: StrokeStyle(lineWidth: u * 0.02, lineCap: .round))
        case .resting, .asleep:
            mouth.move(to: CGPoint(x: x - mw * 0.7, y: my))
            mouth.addQuadCurve(to: CGPoint(x: x + mw * 0.7, y: my), control: CGPoint(x: x, y: my + u * 0.035))
            ctx.stroke(mouth, with: .color(.black.opacity(0.8)), style: StrokeStyle(lineWidth: u * 0.018, lineCap: .round))
        }

        // What floats above its head.
        let top = CGPoint(x: x + w * 0.42, y: rect.minY - u * 0.02)
        switch mood {
        case .needsYou:
            let r = u * 0.10
            ctx.fill(Path(ellipseIn: CGRect(x: top.x - r, y: top.y - r, width: r * 2, height: r * 2)), with: .color(.orange))
            ctx.draw(Text("!").font(.system(size: u * 0.15, weight: .heavy, design: .rounded)).foregroundColor(.black), at: top)
        case .working:
            for i in 0..<3 {
                let phase = (t * 2.2 - Double(i) * 0.33).truncatingRemainder(dividingBy: 1)
                let r = u * 0.022
                let p = CGPoint(x: top.x - u * 0.02 + Double(i) * u * 0.06, y: top.y - u * 0.07 - sin(max(0, phase) * .pi) * u * 0.035)
                ctx.fill(Path(ellipseIn: CGRect(x: p.x - r, y: p.y - r, width: r * 2, height: r * 2)), with: .color(.white.opacity(0.9)))
            }
        case .happy:
            let pulse = 0.85 + sin(t * 5) * 0.15
            ctx.draw(Text("✦").font(.system(size: u * 0.17 * pulse)).foregroundColor(.yellow), at: top)
            ctx.draw(Text("✦").font(.system(size: u * 0.10 * (1.85 - pulse))).foregroundColor(.yellow),
                     at: CGPoint(x: x - w * 0.5, y: rect.minY + u * 0.06))
        case .upset:
            let drip = (t * 0.7).truncatingRemainder(dividingBy: 1)
            let p = CGPoint(x: x + w * 0.40, y: rect.minY + h * 0.18 + drip * u * 0.10)
            ctx.fill(Path(ellipseIn: CGRect(x: p.x - u * 0.02, y: p.y - u * 0.03, width: u * 0.04, height: u * 0.06)),
                     with: .color(.cyan.opacity(0.9 * (1 - drip))))
        case .asleep:
            for i in 0..<2 {
                let phase = (t * 0.35 + Double(i) * 0.5).truncatingRemainder(dividingBy: 1)
                let p = CGPoint(x: top.x - u * 0.04 + phase * u * 0.10, y: top.y + u * 0.04 - phase * u * 0.16)
                ctx.draw(Text("z").font(.system(size: u * (0.09 + phase * 0.07), weight: .bold, design: .rounded))
                    .foregroundColor(.white.opacity(0.85 * (1 - phase))), at: p)
            }
        case .resting:
            break
        }
    }
}
