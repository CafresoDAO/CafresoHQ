#if canImport(Security)
import Foundation
import Security

/// Remembers the office between launches. It holds the pass, so it lives in the
/// keychain, on this device only, and never in settings, backups or logs.
public enum ConnectionStore {
    private static let base: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "com.cafreso.hq.office",
        kSecAttrAccount as String: "connection",
    ]

    public static func load() -> OfficeConnection? {
        var query = base
        query[kSecReturnData as String] = true
        var out: AnyObject?
        guard SecItemCopyMatching(query as CFDictionary, &out) == errSecSuccess, let data = out as? Data else { return nil }
        return try? JSONDecoder().decode(OfficeConnection.self, from: data)
    }

    /// False when the keychain would not take it.
    @discardableResult
    public static func save(_ connection: OfficeConnection) -> Bool {
        guard let data = try? JSONEncoder().encode(connection) else { return false }
        clear()
        var item = base
        item[kSecValueData as String] = data
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
    }

    public static func clear() { SecItemDelete(base as CFDictionary) }
}
#endif
