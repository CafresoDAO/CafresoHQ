import CafresoKit
import SwiftUI

struct ChatScreen: View {
    let id: String
    @Environment(OfficeStore.self) private var office
    @State private var chat: Conversation?
    @State private var draft = ""
    @State private var decided = false
    /// The office whose brain notice was agreed to. Another office asks again.
    @AppStorage("agreedOffice") private var agreed = ""
    @State private var held: String?
    @FocusState private var typing: Bool

    private var who: Coworker? { office.coworker(id) }

    var body: some View {
        Group {
            if let who, let chat {
                talk(who, chat)
            } else {
                Blank(icon: "person.slash", title: "Not in the office", text: "This coworker is no longer here.")
            }
        }
        .page()
        .navigationTitle(who?.name ?? "")
        .navigationBarTitleDisplayMode(.inline)
        .alert("Where your messages go", isPresented: .init(get: { held != nil }, set: { if !$0 { held = nil } }), presenting: held) { text in
            Button("Agree") { agreed = office.address; ask(text) }
            Button("Not now", role: .cancel) {}
        } message: { _ in
            Text("What you type goes to your office. Your office then sends it to the AI company behind the coworker's brain, unless that brain runs on your own computer. You choose the brain in your office's settings.")
        }
        .onAppear { if chat == nil, let who { chat = Conversation(who: who, api: office.api) } }
        .task(id: chat.map { $0.running?.id ?? "" }) { await chat?.follow() }
        // Their card changes with the job, not up to five seconds later.
        .onChange(of: chat?.running?.id) { Task { await office.refresh() } }
    }

    private func talk(_ who: Coworker, _ chat: Conversation) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) {
                Header(who: who)
                if !chat.loaded, chat.trouble == nil {
                    ProgressView().frame(maxWidth: .infinity).padding(30)
                } else if chat.turns.isEmpty, chat.loaded {
                    Text("Nothing asked yet. Say what you need, in your own words.")
                        .font(.subheadline).foregroundStyle(Theme.ink2).frame(maxWidth: .infinity).padding(.vertical, 24)
                }
                ForEach(chat.turns) { turn in
                    if turn.run.continues.isEmpty, turn.id != chat.turns.first?.id { TopicLine() }
                    TurnView(turn: turn, name: who.name)
                }
                if chat.newTopic { TopicLine() }
                ForEach(who.asks) { ask in
                    AskCard(ask: ask, name: who.name, busy: decided) { yes in
                        decided = true
                        Task { chat.trouble = await office.decide(ask, allow: yes); decided = false }
                    }
                }
                if let trouble = chat.trouble { Notice(text: trouble) }
            }
            .padding(16)
        }
        .modifier(StartAtNewest())
        .scrollDismissesKeyboard(.interactively)
        .safeAreaInset(edge: .bottom, spacing: 0) { composer(who, chat) }
        .toolbar {
            Button { chat.newTopic.toggle() } label: { Image(systemName: chat.newTopic ? "square.and.pencil.circle.fill" : "square.and.pencil") }
                .disabled(chat.turns.isEmpty || chat.running != nil)
                .accessibilityLabel("New topic")
                .accessibilityHint("Your next message starts fresh, without the earlier conversation")
        }
    }

    private func composer(_ who: Coworker, _ chat: Conversation) -> some View {
        VStack(spacing: 8) {
            if draft.isEmpty, chat.running == nil {
                HStack(spacing: 8) {
                    ForEach(Order.quick, id: \.title) { order in
                        Button { ask(order.prompt) } label: {
                            Label(order.title, systemImage: order.icon).font(.footnote.weight(.semibold)).foregroundStyle(Theme.ink)
                                .padding(.horizontal, 12).frame(minHeight: 36).card(fill: Theme.paper2)
                        }
                        .buttonStyle(.plain)
                    }
                    Spacer(minLength: 0)
                }
                .disabled(chat.sending)
            }
            HStack(alignment: .bottom, spacing: 8) {
                TextField("Message \(who.name)", text: $draft, axis: .vertical)
                    .lineLimit(1...6).focused($typing)
                    .foregroundStyle(Theme.ink)
                    .padding(.horizontal, 12).padding(.vertical, 11).card(fill: Theme.paper2)
                if chat.running != nil {
                    Button { Task { await chat.stop() } } label: { Image(systemName: "stop.fill") }
                        .buttonStyle(PixelButton(fill: Art.alert, text: .white)).accessibilityLabel("Stop this job")
                } else {
                    Button(action: send) {
                        if chat.sending { ProgressView().tint(Theme.coffee) } else { Image(systemName: "arrow.up") }
                    }
                    .buttonStyle(PixelButton()).accessibilityLabel("Send")
                    .disabled(chat.sending || draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
        }
        .padding(12)
        .background(Theme.paper)
        .overlay(alignment: .top) { Rectangle().fill(Theme.rule).frame(height: 1) }
    }

    private func send() {
        ask(draft)
    }

    /// Before the first message to a real office, say where messages go.
    private func ask(_ text: String) {
        guard let chat else { return }
        if office.link != .practice, agreed != office.address { held = text; return }
        Task { if await chat.send(text), draft == text { draft = "" } }
    }
}

/// Opens at the newest message and stays there as replies grow, while a short
/// conversation still starts at the top.
private struct StartAtNewest: ViewModifier {
    func body(content: Content) -> some View {
        if #available(iOS 18, *) {
            content.defaultScrollAnchor(.bottom).defaultScrollAnchor(.top, for: .alignment)
        } else {
            content.defaultScrollAnchor(.bottom)
        }
    }
}

private struct Header: View {
    let who: Coworker

    var body: some View {
        HStack(spacing: 14) {
            Person(look: who.look, mood: who.mood == .working ? .resting : who.mood, scale: 3)
                .padding(.top, 14)
            VStack(alignment: .leading, spacing: 5) {
                Text(who.name.uppercased()).font(Theme.pixel(12, .headline)).foregroundStyle(Theme.ink)
                if !who.role.isEmpty { Text(who.role).font(.subheadline).foregroundStyle(Theme.ink2) }
                Text(who.line).font(.footnote).foregroundStyle(who.mood.tint)
                Text(who.jobsToday == 1 ? "1 job today" : "\(who.jobsToday) jobs today").font(.caption).foregroundStyle(Theme.ink3)
            }
            Spacer(minLength: 0)
        }
        .padding(14).card()
        .accessibilityElement(children: .combine)
    }
}

private struct TopicLine: View {
    var body: some View {
        HStack(spacing: 10) {
            Rectangle().fill(Theme.rule).frame(height: 1)
            Text("New topic").font(.caption).foregroundStyle(Theme.ink3)
            Rectangle().fill(Theme.rule).frame(height: 1)
        }
    }
}

/// One thing you asked, and everything that came of it.
private struct TurnView: View {
    let turn: Conversation.Turn
    let name: String

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Spacer(minLength: 48)
                Text(turn.prompt).font(.body).foregroundStyle(Theme.coffee).textSelection(.enabled)
                    .padding(12).background(Theme.banana).clipShape(RoundedRectangle(cornerRadius: 6))
                    .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(Theme.coffee, lineWidth: 1.5))
                    .accessibilityLabel("You asked: \(turn.prompt)")
            }
            ForEach(turn.events) { event in step(event) }
            let typing = Transcript.spoken(turn.typing)
            if !typing.isEmpty { MarkdownText(source: typing).padding(12).card().padding(.trailing, 24) }
            if turn.run.isRunning {
                HStack(spacing: 8) {
                    ProgressView()
                    Text("\(name) is working").font(.footnote).foregroundStyle(Theme.ink2)
                }
            }
        }
    }

    @ViewBuilder private func step(_ event: RunEvent) -> some View {
        switch event.kind {
        case .reply:
            let said = Transcript.spoken(event.text)
            if !said.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    MarkdownText(source: said).padding(12).card()
                    ReplyMenu(said: said, name: name)
                }
                .padding(.trailing, 24)
            }
        case .tool:
            Label(Transcript.action(event.name, event.arg), systemImage: "wrench.and.screwdriver")
                .font(.footnote).foregroundStyle(Theme.ink3).lineLimit(2)
        case .toolResult where !event.ok:
            Label("That step didn't work", systemImage: "exclamationmark.circle")
                .font(.footnote).foregroundStyle(Theme.accent)
        case .finished:
            if !event.warning.isEmpty { Notice(text: "Check this one: \(name) \(event.warning).") }
            switch event.status {
            case .cancelled: Ending(icon: "stop.circle", text: "You stopped this job")
            case .error, .interrupted, .outOfTurns: Notice(text: event.error.isEmpty ? "This job didn't finish." : event.error)
            default: EmptyView()
            }
        default: EmptyView()
        }
    }
}

/// What you can do with a reply: copy it, or report it to the people who make the app.
private struct ReplyMenu: View {
    let said: String
    let name: String
    @Environment(\.openURL) private var openURL
    @State private var noMail = false

    var body: some View {
        Menu {
            Button("Copy", systemImage: "doc.on.doc") { UIPasteboard.general.string = said }
            Button("Report this reply", systemImage: "flag", action: report)
        } label: {
            Image(systemName: "ellipsis").foregroundStyle(Theme.ink3).frame(width: 44, height: 36).contentShape(Rectangle())
        }
        .accessibilityLabel("More for this reply")
        .alert("No mail app is set up", isPresented: $noMail) {
            Button("Copy the address") { UIPasteboard.general.string = Support.email }
            Button("OK", role: .cancel) {}
        } message: { Text("Write to \(Support.email) and paste in the reply you want to report.") }
    }

    /// Opens an email for the person to read, change and send. Nothing is sent by itself.
    private func report() {
        var mail = URLComponents()
        mail.scheme = "mailto"
        mail.path = Support.email
        mail.queryItems = [URLQueryItem(name: "subject", value: "Report a CafresoHQ reply"),
                           URLQueryItem(name: "body", value: "What was wrong with it:\n\n\nThe reply, from \(name):\n\(said.prefix(1500))")]
        guard let url = mail.url else { return }
        openURL(url) { opened in noMail = !opened }
    }
}

enum Support { static let email = "contact@cafreso.com" }

private struct Ending: View {
    let icon: String, text: String
    var body: some View { Label(text, systemImage: icon).font(.footnote).foregroundStyle(Theme.ink3) }
}

private struct AskCard: View {
    let ask: Ask
    let name: String
    let busy: Bool
    let answer: (Bool) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("\(name) needs your yes").font(.subheadline.weight(.semibold)).foregroundStyle(Theme.alert)
            Text(ask.summary).font(.body).foregroundStyle(Theme.ink)
            HStack(spacing: 10) {
                Button { answer(false) } label: { Text("No").frame(maxWidth: .infinity) }
                    .buttonStyle(PixelButton(fill: Art.alert, text: .white))
                Button { answer(true) } label: { Text("Yes, go ahead").frame(maxWidth: .infinity) }
                    .buttonStyle(PixelButton(fill: Art.live, text: Art.ink))
            }
            .disabled(busy)
        }
        .padding(14).card(border: Theme.alert)
    }
}

/// One-tap orders, the same two the watch has.
struct Order {
    let title: String, icon: String, prompt: String
    static let quick = [
        Order(title: "Report in", icon: "text.bubble",
              prompt: "Give me a short report: what you finished today, what is in progress, and anything you need from me."),
        Order(title: "Carry on", icon: "arrow.forward.circle",
              prompt: "Carry on with the most useful next step of your current work, then tell me what you did."),
    ]
}
