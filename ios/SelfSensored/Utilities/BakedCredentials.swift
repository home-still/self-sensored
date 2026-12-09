import Foundation

/// The owner's login, built into a release by `scripts/gen_secrets_xcconfig.sh` so the app signs itself in and
/// no one types a password after a reinstall or an expired token. The build settings `SS_LOGIN_EMAIL_HEX` and
/// `SS_LOGIN_PASSWORD_HEX` reach Info.plist hex-encoded (a raw password could hold characters an xcconfig file
/// cannot carry). A build made without them has no credentials and the Settings login is the only way in.
enum BakedCredentials {
    private static let emailKey = "SelfSensoredLoginEmailHex"
    private static let passwordKey = "SelfSensoredLoginPasswordHex"

    static var current: (email: String, password: String)? {
        guard let email = decode(emailKey), let password = decode(passwordKey) else { return nil }
        return (email, password)
    }

    private static func decode(_ key: String) -> String? {
        guard let hex = Bundle.main.object(forInfoDictionaryKey: key) as? String else { return nil }
        return decodeHex(hex)
    }

    /// Nil for an empty string, an odd length, a non-hex digit (an unresolved `$(SS_LOGIN_…)` placeholder is
    /// one) or bytes that are not UTF-8.
    static func decodeHex(_ hex: String) -> String? {
        guard !hex.isEmpty, hex.count.isMultiple(of: 2) else { return nil }
        var bytes = [UInt8]()
        bytes.reserveCapacity(hex.count / 2)
        var index = hex.startIndex
        while index < hex.endIndex {
            let next = hex.index(index, offsetBy: 2)
            guard let byte = UInt8(hex[index..<next], radix: 16) else { return nil }
            bytes.append(byte)
            index = next
        }
        return String(bytes: bytes, encoding: .utf8)
    }
}
