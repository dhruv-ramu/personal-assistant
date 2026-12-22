import Testing
@testable import DellaCore

struct ContactDuplicatesTests {
    let a = ContactSummary(id: "a", name: "[Sample] José Pérez", phones: ["+1 (415) 555-0100"])
    let b = ContactSummary(id: "b", name: "[sample] jose PEREZ", phones: [], emails: ["JP@example.com"])
    let c = ContactSummary(id: "c", name: "J. P.", phones: ["415.555.0100"])
    let d = ContactSummary(id: "d", name: "Unrelated Person", emails: ["jp@example.com "])
    let e = ContactSummary(id: "e", name: "Someone Else", phones: ["555-0100"])  // 7 digits, different number

    @Test func groupsByNamePhoneAndEmailTransitively() {
        let g = ContactDuplicates.groups([a, b, c, d, e])
        #expect(g.count == 1)
        #expect(Set(g[0].contacts.map(\.id)) == ["a", "b", "c", "d"])
        #expect(g[0].reasons == ["same name", "same phone number", "same email"])
    }

    @Test func dismissedGroupsStayHidden() {
        let g = ContactDuplicates.groups([a, c])
        #expect(g.count == 1)
        #expect(ContactDuplicates.groups([a, c], dismissed: [g[0].id]).isEmpty)
    }

    @Test func singleWordShortNamesAndShortNumbersDontMatch() {
        let x = ContactSummary(id: "x", name: "Mom", phones: ["611"])
        let y = ContactSummary(id: "y", name: "mom", phones: ["611"])
        #expect(ContactDuplicates.groups([x, y]).isEmpty)
    }
}
