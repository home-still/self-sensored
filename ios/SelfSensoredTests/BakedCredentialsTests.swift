import XCTest
@testable import SelfSensored

final class BakedCredentialsTests: XCTestCase {
    func testDecodesPasswordWithCharactersAnXcconfigCannotCarry() {
        XCTAssertEqual(BakedCredentials.decodeHex("702f2f61242878292377"), "p//a$(x)#w")
    }

    func testDecodesNonAscii() {
        XCTAssertEqual(BakedCredentials.decodeHex("c3a9"), "é")
    }

    func testUnresolvedPlaceholderIsNotCredentials() {
        XCTAssertNil(BakedCredentials.decodeHex("$(SS_LOGIN_PASSWORD_HEX)"))
    }

    func testEmptyOddAndInvalidUtf8AreNotCredentials() {
        XCTAssertNil(BakedCredentials.decodeHex(""))
        XCTAssertNil(BakedCredentials.decodeHex("abc"))
        XCTAssertNil(BakedCredentials.decodeHex("ff"))
    }
}
