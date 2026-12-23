import CafresoKit
import SwiftUI
import UIKit

/// The desktop's colours (styles.css, :root and body.night) and its two voices:
/// the pixel face for names and labels, the system face for anything you read.
enum Theme {
    static let bg = pair((0.949, 0.918, 0.878), (0, 0, 0))
    static let paper = pair((0.994, 0.984, 0.966), (0.067, 0.067, 0.067))
    static let paper2 = pair((0.987, 0.965, 0.933), (0.118, 0.118, 0.125))
    static let ink = pair((0.133, 0.083, 0.047), (0.918, 0.925, 0.965))
    static let ink2 = pair((0.364, 0.266, 0.196), (0.690, 0.722, 0.847))
    static let ink3 = pair((0.450, 0.365, 0.300), (0.545, 0.576, 0.741))
    static let rule = pair((0.849, 0.797, 0.731), (0.165, 0.180, 0.282))
    static let banana = Color(red: 0.981, green: 0.796, blue: 0.259)
    static let coffee = Color(red: 0.133, green: 0.083, blue: 0.047)
    /// For small marks and links on paper: the banana is too pale for text by day.
    static let accent = pair((0.600, 0.360, 0.060), (0.981, 0.796, 0.259))
    static let leaf = pair((0.190, 0.460, 0.170), (0.420, 0.800, 0.400))
    static let alert = pair((0.750, 0.170, 0.170), (0.960, 0.450, 0.430))

    private typealias RGB = (CGFloat, CGFloat, CGFloat)
    private static func pair(_ day: RGB, _ night: RGB) -> Color {
        Color(UIColor { traits in
            let c = traits.userInterfaceStyle == .dark ? night : day
            return UIColor(red: c.0, green: c.1, blue: c.2, alpha: 1)
        })
    }

    /// Follows the reader's text size, as every label in the app must.
    static func pixel(_ size: CGFloat, _ style: Font.TextStyle = .caption) -> Font {
        .custom("PressStart2P-Regular", size: size, relativeTo: style)
    }
}

extension Mood {
    var tint: Color {
        switch self {
        case .needsYou: return Theme.alert
        case .working: return Theme.leaf
        case .upset: return Theme.accent
        case .happy: return Theme.leaf
        case .resting, .asleep: return Theme.ink3
        }
    }
}

extension Coworker {
    /// Which pixel character they are: the one they have on the desktop, else one picked from their name.
    var look: String {
        if id.isEmpty { return "cafresohq" }
        return color.isEmpty || Art.pose(color: color) == nil ? Art.looks[Art.seed(name) % Art.looks.count] : color
    }
}

private extension Art {
    static func pose(color: String) -> UIImage? { pose(color, 1) }
}

/// The square-cornered paper card everything sits on.
struct Card: ViewModifier {
    var fill = Theme.paper
    var border = Theme.rule

    func body(content: Content) -> some View {
        content
            .background(fill)
            .clipShape(RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(border, lineWidth: 1.5))
    }
}

extension View {
    func card(fill: Color = Theme.paper, border: Color = Theme.rule) -> some View { modifier(Card(fill: fill, border: border)) }

    /// The page behind a screen, with content kept to a readable width on an iPad.
    func page() -> some View {
        frame(maxWidth: 720).frame(maxWidth: .infinity, maxHeight: .infinity).background(Theme.bg)
    }
}

/// A chunky button, as on the desktop.
struct PixelButton: ButtonStyle {
    var fill = Theme.banana
    var text = Theme.coffee

    func makeBody(configuration: Configuration) -> some View {
        Styled(configuration: configuration, fill: fill, text: text)
    }

    private struct Styled: View {
        let configuration: Configuration
        let fill: Color, text: Color
        @Environment(\.isEnabled) private var enabled

        var body: some View {
            configuration.label
                .font(.subheadline.weight(.semibold)).foregroundStyle(text)
                .padding(.horizontal, 14).frame(minHeight: 44)
                .background(fill)
                .clipShape(RoundedRectangle(cornerRadius: 4))
                .overlay(RoundedRectangle(cornerRadius: 4).strokeBorder(Theme.coffee, lineWidth: 2))
                .offset(y: configuration.isPressed ? 1 : 0)
                .opacity(enabled ? 1 : 0.45)
                .contentShape(Rectangle())
        }
    }
}

/// A coworker's face on a tile.
struct Portrait: View {
    let who: Coworker
    var scale: CGFloat = 2

    var body: some View {
        Group {
            if let img = Art.pose(who.look, who.mood == .asleep ? 2 : 1) {
                Image(uiImage: img).interpolation(.none).resizable()
                    .frame(width: 16 * scale, height: 24 * scale)
            }
        }
        .frame(width: 22 * scale, height: 26 * scale, alignment: .bottom)
        .card(fill: Theme.paper2)
        .accessibilityHidden(true)
    }
}

/// Nothing to show, and why.
struct Blank: View {
    let icon: String, title: String, text: String

    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: icon).font(.largeTitle).foregroundStyle(Theme.ink3)
            Text(title).font(.headline).foregroundStyle(Theme.ink)
            Text(text).font(.subheadline).foregroundStyle(Theme.ink2).multilineTextAlignment(.center)
        }
        .padding(32)
        .frame(maxWidth: .infinity)
        .accessibilityElement(children: .combine)
    }
}
