import XCTest

final class ScreenTests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func open(_ args: String...) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = args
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

    /// These start from the practice office, so they need a simulator with no office saved.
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
    }

    func testReadingANoteAndFollowingItsFolder() {
        let app = open("-debugTab", "library")
        see(text("launch", in: app), "the launch note")
        text("launch", in: app).tap()
        see(text("Check every link", in: app), "the note itself")
        shot(app, "note")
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
        app.tabBars.buttons["Library"].tap()
        see(text("Brief", in: app), "the office's own note")
        app.tabBars.buttons["Settings"].tap()
        app.buttons["Disconnect"].firstMatch.tap()
        app.buttons["Disconnect"].allElementsBoundByIndex.last?.tap()
        see(app.buttons["Connect your office"], "the practice office again")
    }
}
