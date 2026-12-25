import XCTest

final class ScreenTests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func open(_ args: String...) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["-debugFresh", "YES"] + args
        app.launch()
        return app
    }

    private func see(_ element: XCUIElement, _ what: String, wait: TimeInterval = 15) {
        XCTAssertTrue(element.waitForExistence(timeout: wait), "Never saw \(what)")
    }

    private func text(_ words: String, in app: XCUIApplication) -> XCUIElement {
        app.staticTexts.containing(NSPredicate(format: "label CONTAINS[c] %@", words)).firstMatch
    }

    private func shot(_ app: XCUIApplication, _ name: String) {
        let picture = XCTAttachment(screenshot: app.screenshot())
        picture.name = name
        picture.lifetime = .keepAlways
        add(picture)
    }

    private func say(_ words: String, to name: String, in app: XCUIApplication) {
        let box = app.descendants(matching: .any).matching(NSPredicate(format: "placeholderValue == %@ OR label == %@", "Message \(name)", "Message \(name)")).firstMatch
        see(box, "the message box")
        box.tap()
        box.typeText(words)
        app.buttons["Send"].tap()
    }

    func testAnsweringAtTheDesk() {
        let app = open()
        see(app.buttons["Yes"], "Vera's question")
        app.buttons["Yes"].tap()
        XCTAssertTrue(app.buttons["Yes"].waitForNonExistence(timeout: 10), "The question stayed after a yes")
        shot(app, "office")
    }

    func testAskingACoworker() {
        let app = open("-debugOpen", "Sage")
        say("Tidy my notes", to: "Sage", in: app)
        see(text("This is a practice office", in: app), "Sage's reply")
        shot(app, "chat")
        app.buttons["More for this reply"].firstMatch.tap()
        see(app.buttons["Report this reply"], "the way to report a reply")
    }

    func testReadingANoteAndFollowingItsFolder() {
        let app = open("-debugTab", "library")
        see(text("launch", in: app), "the launch note")
        text("launch", in: app).tap()
        see(text("Check every link", in: app), "the note itself")
        shot(app, "note")
    }

    /// The sign-in itself needs a person, so this stops at the system's question.
    func testTheHostedSignInOpensAndCanBeClosed() {
        let app = open("-debugTab", "settings")
        see(app.buttons["Connect your office"], "the way to connect")
        app.buttons["Connect your office"].tap()
        see(app.buttons["Sign in to your hosted office"], "the hosted sign-in")
        shot(app, "connect")
        app.buttons["Sign in to your hosted office"].tap()
        let system = XCUIApplication(bundleIdentifier: "com.apple.springboard")
        see(system.buttons["Cancel"], "the system asking to open the sign-in page")
        system.buttons["Cancel"].tap()
        see(app.buttons["Scan the code"], "the connect screen again")
        XCTAssertFalse(text("cancelled", in: app).exists, "Closing the sign-in is not a problem to report")
    }

    func testARealOffice() throws {
        guard let link = ProcessInfo.processInfo.environment["OFFICE_LINK"], !link.isEmpty else {
            throw XCTSkip("Set TEST_RUNNER_OFFICE_LINK to run this one")
        }
        let app = open("-debugPair", link)
        // The practice staff are on the floor until the office answers.
        app.tabBars.buttons["Chat"].tap()
        see(text("Robin", in: app), "Robin, who only works in the sample office", wait: 30)
        shot(app, "real chat list")
        text("Robin", in: app).tap()
        say("When is the launch?", to: "Robin", in: app)
        see(app.buttons["Agree"], "where messages go")
        app.buttons["Agree"].tap()
        see(text("The launch is on Friday", in: app), "Robin's reply", wait: 30)
        shot(app, "real chat")
        // The keyboard covers the tab bar until the chat is left.
        app.navigationBars.buttons["Chat"].tap()
        app.tabBars.buttons["Library"].tap()
        see(text("Brief", in: app), "the office's own note")
        app.tabBars.buttons["Settings"].tap()
        app.buttons["Disconnect"].firstMatch.tap()
        see(text("Disconnect this phone?", in: app), "the question before disconnecting")
        // The row behind the question has the same name, but can't be tapped.
        app.buttons.matching(identifier: "Disconnect").allElementsBoundByIndex.first { $0.isHittable }?.tap()
        see(app.buttons["Connect your office"], "the practice office again")
    }
}
