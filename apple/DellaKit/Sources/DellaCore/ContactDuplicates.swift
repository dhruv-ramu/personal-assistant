import Foundation

/// On-device duplicate detection for the owner's contacts. Pure and deterministic; nothing is
/// uploaded and nothing is merged here (merging edits the owner's real Contacts, so it is done in
/// the Contacts app). Two contacts are grouped when they share a normalized full name, a phone
/// number (last 10 digits) or an email address; groups are transitive (A~B, B~C => {A,B,C}).
public struct ContactSummary: Sendable, Equatable, Identifiable {
    public let id: String
    public let name: String
    public let phones: [String]
    public let emails: [String]
    public init(id: String, name: String, phones: [String] = [], emails: [String] = []) {
        self.id = id; self.name = name; self.phones = phones; self.emails = emails
    }
}

public struct DuplicateGroup: Sendable, Equatable, Identifiable {
    public let contacts: [ContactSummary]
    /// Why they were grouped, e.g. ["same name", "same phone"].
    public let reasons: [String]
    /// Stable for "Not duplicates" dismissals: the sorted member ids.
    public var id: String { contacts.map(\.id).sorted().joined(separator: "|") }
}

public enum ContactDuplicates {
    public static func normalizedName(_ s: String) -> String {
        s.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
            .components(separatedBy: CharacterSet.alphanumerics.inverted)
            .filter { !$0.isEmpty }
            .joined(separator: " ")
    }

    public static func normalizedPhone(_ s: String) -> String? {
        let digits = s.filter(\.isNumber)
        guard digits.count >= 7 else { return nil }  // short codes and extensions are too ambiguous
        return String(digits.suffix(10))
    }

    public static func normalizedEmail(_ s: String) -> String? {
        let e = s.trimmingCharacters(in: .whitespaces).lowercased()
        return e.contains("@") ? e : nil
    }

    public static func groups(_ contacts: [ContactSummary], dismissed: Set<String> = []) -> [DuplicateGroup] {
        var parent = Array(contacts.indices)
        func find(_ i: Int) -> Int {
            var i = i
            while parent[i] != i { parent[i] = parent[parent[i]]; i = parent[i] }
            return i
        }
        var reasonsByPair: [Int: Set<String>] = [:]  // keyed by member index; merged into roots below
        func link(_ idx: [Int], _ reason: String) {
            guard idx.count > 1 else { return }
            for i in idx { reasonsByPair[i, default: []].insert(reason) }
            for i in idx.dropFirst() { parent[find(i)] = find(idx[0]) }
        }
        var byName: [String: [Int]] = [:], byPhone: [String: [Int]] = [:], byEmail: [String: [Int]] = [:]
        for (i, c) in contacts.enumerated() {
            let n = normalizedName(c.name)
            if n.split(separator: " ").count >= 2 || n.count >= 6 { byName[n, default: []].append(i) }
            for p in Set(c.phones.compactMap(normalizedPhone)) { byPhone[p, default: []].append(i) }
            for e in Set(c.emails.compactMap(normalizedEmail)) { byEmail[e, default: []].append(i) }
        }
        for v in byName.values { link(v, "same name") }
        for v in byPhone.values { link(v, "same phone number") }
        for v in byEmail.values { link(v, "same email") }

        var members: [Int: [Int]] = [:]
        for i in contacts.indices { members[find(i), default: []].append(i) }
        let order = ["same name", "same phone number", "same email"]
        return members.values
            .filter { $0.count > 1 }
            .map { idx -> DuplicateGroup in
                let reasons = idx.reduce(into: Set<String>()) { $0.formUnion(reasonsByPair[$1] ?? []) }
                return DuplicateGroup(contacts: idx.map { contacts[$0] }.sorted { $0.name < $1.name },
                                      reasons: order.filter(reasons.contains))
            }
            .filter { !dismissed.contains($0.id) }
            .sorted { ($0.contacts.first?.name ?? "") < ($1.contacts.first?.name ?? "") }
    }
}
