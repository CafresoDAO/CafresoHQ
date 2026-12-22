import Foundation

/// Turns what a coworker's brain wrote into what they said. The raw reply holds
/// the actions they took, written as `[VAULT_READ: path]`, and sometimes their
/// private reasoning; the app shows actions as their own rows and never shows
/// the reasoning. The grammar is night_runner.py's.
public enum Transcript {
    private static let blockTools = "VAULT_APPEND|VAULT_NEW"
    private static let lineTools = "SEARCH|VAULT_SEARCH|VAULT_READ|FILE_READ|DIR_LIST|BROWSER_FETCH"
    private static let thoughts = "think|thinking|reasoning|reflection"

    private static let hidden: [NSRegularExpression] = [
        "<(\(thoughts))\\b[^>]*>[\\s\\S]*?</\\1\\s*>",
        "^[\\s\\S]*?</(?:\(thoughts))\\s*>",
        "<(?:\(thoughts))\\b[^>]*>[\\s\\S]*$",
        "\\[\\s*(\(blockTools))\\s*:[^\\]\\n]+\\]\\s*\\n[\\s\\S]*?\\n?\\[\\s*/\\s*\\1\\s*\\]",
        "\\[\\s*(?:\(lineTools))\\s*:[^\\]\\n]+\\]",
    ].map { try! NSRegularExpression(pattern: $0, options: .caseInsensitive) }

    public static func spoken(_ reply: String) -> String {
        var text = reply
        for re in hidden {
            text = re.stringByReplacingMatches(in: text, range: NSRange(text.startIndex..., in: text), withTemplate: "")
        }
        return text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// An action in plain words, such as "Read Notes/launch.md".
    public static func action(_ name: String, _ arg: String) -> String {
        switch name.uppercased() {
        case "SEARCH": return "Searched the web for \(arg)"
        case "VAULT_SEARCH": return "Searched the Library for \(arg)"
        case "VAULT_READ", "FILE_READ": return "Read \(arg)"
        case "VAULT_NEW": return "Filed \(arg)"
        case "VAULT_APPEND": return "Added to \(arg)"
        case "DIR_LIST": return "Looked in \(arg)"
        case "BROWSER_FETCH": return "Opened \(arg)"
        default: return arg.isEmpty ? name : "\(name) \(arg)"
        }
    }
}
