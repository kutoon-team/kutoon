import Foundation

/// The app was called Comic Translate (`com.comictranslate.app`) before it became Kutoon (咕咚汉化)
/// in 2026-12. Once, at first launch under the new identity: its settings, its DeepSeek key in the
/// Keychain and its folders (fonts, user data, models; logs) move over, so nothing has to be set up
/// again. Each step only runs when the new place is still empty.
enum LegacyMigration {
    private static let oldBundle = "com.comictranslate.app"
    private static let doneKey = "migratedFromComicTranslate"

    static func run() {
        let defaults = UserDefaults.standard
        guard !defaults.bool(forKey: doneKey) else { return }
        if let old = UserDefaults.standard.persistentDomain(forName: oldBundle) {
            for (key, value) in old where defaults.object(forKey: key) == nil {
                defaults.set(value, forKey: key)
            }
        }
        if Keychain.read(Keychain.deepSeekAccount) == nil,
           let key = Keychain.read(Keychain.deepSeekAccount, service: oldBundle), !key.isEmpty {
            Keychain.write(Keychain.deepSeekAccount, key)
        }
        let home = URL.homeDirectory
        move(URL.applicationSupportDirectory.appending(path: "ComicTranslate"),
             to: URL.applicationSupportDirectory.appending(path: "Kutoon"))
        move(home.appending(path: "Library/Logs/ComicTranslate"), to: home.appending(path: "Library/Logs/Kutoon"))
        defaults.set(true, forKey: doneKey)
    }

    private static func move(_ old: URL, to new: URL) {
        let fm = FileManager.default
        guard fm.fileExists(atPath: old.path(percentEncoded: false)),
              !fm.fileExists(atPath: new.path(percentEncoded: false)) else { return }
        try? fm.createDirectory(at: new.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? fm.moveItem(at: old, to: new)
    }
}
