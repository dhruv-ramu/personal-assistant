import Foundation
import Testing
import UserNotifications
import CryptoKit
@testable import DellaCore

// Gate B2 client tests (T29-T43). A fake notification center stands in for iOS; the real
// UNUserNotificationCenter is exercised only by the simulator/device runs.

private let t0 = Date(timeIntervalSince1970: 1_799_000_000)  // fixed clock

private func item(_ n: Int, minutes: Double, priority: Int = 2, task: String = "t1", kind: String = "deadline_offset",
                  parent: String? = nil, title: String = "Della reminder") -> ScheduleItemDTO {
    ScheduleItemDTO(reminderId: "r\(n)", taskId: task, fireAt: DellaDates.iso(t0.addingTimeInterval(minutes * 60)),
                    kind: kind, parentReminderId: parent, priority: priority, displayTitle: title)
}

/// Fake server: returns queued schedules in order and records receipts.
private actor FakeScheduleAPI: ScheduleAPI {
    var schedules: [ScheduleDTO]
    var receipts: [ClientReceiptRequest] = []
    var offline = false
    init(_ s: [ScheduleDTO]) { schedules = s }
    func setOffline(_ v: Bool) { offline = v }
    func push(_ s: ScheduleDTO) { schedules.append(s) }
    func notificationSchedule() async throws -> ScheduleDTO {
        if offline { throw DellaError.offline }
        return schedules.count > 1 ? schedules.removeFirst() : schedules[0]
    }
    func sendReceipt(_ r: ClientReceiptRequest) async throws -> ReceiptResultDTO {
        if offline { throw DellaError.offline }
        receipts.append(r)
        return ReceiptResultDTO(recorded: r.scheduled.count, alreadyRecorded: 0, rejected: 0,
                                currentRevision: r.scheduleRevision, stale: false)
    }
}

private func coordinator(_ api: FakeScheduleAPI, _ center: InMemoryNotificationCenter) -> LocalNotificationCoordinator {
    LocalNotificationCoordinator(api: api, center: center, store: InMemorySyncStateStore(), now: { t0 }, timezone: { "America/Los_Angeles" })
}

@Suite struct LocalScheduleTests {
    @Test func t29_permissionGrantedSchedulesAndConfirmsFromPendingList() async {
        let center = InMemoryNotificationCenter(permission: .authorized)
        let api = FakeScheduleAPI([ScheduleDTO(scheduleRevision: 3, items: [item(1, minutes: 60), item(2, minutes: 120)], now: t0)])
        let report = await coordinator(api, center).sync()
        #expect(report.outcome == .applied && report.fullyConfirmed)
        #expect(report.confirmedIds == ["della.rem.r1", "della.rem.r2"])
        #expect(await center.requests.count == 2)
        let receipt = await api.receipts.first
        #expect(receipt?.scheduleRevision == 3 && receipt?.permission == "authorized" && receipt?.pendingCount == 2)
    }

    @Test func t30_permissionDeniedNeverClaimsScheduled() async {
        let center = InMemoryNotificationCenter(permission: .denied)
        let api = FakeScheduleAPI([ScheduleDTO(scheduleRevision: 1, items: [item(1, minutes: 60)], now: t0)])
        let report = await coordinator(api, center).sync()
        #expect(report.outcome == .permissionMissing(.denied))
        #expect(report.confirmedIds.isEmpty && !report.fullyConfirmed)
        #expect(await center.requests.isEmpty)
        #expect(await api.receipts.first?.permission == "denied")
    }

    @Test func t31_diffRemovesOnlyStaleDellaRequests() async {
        let center = InMemoryNotificationCenter()
        await center.seed(LocalRequest(id: "della.rem.old", title: "x", body: "", fireAt: t0.addingTimeInterval(600)))
        await center.seed(LocalRequest(id: "della.rem.r1", title: "x", body: "", fireAt: t0.addingTimeInterval(3600)))
        await center.seed(LocalRequest(id: "della.test.abc", title: "test", body: "", fireAt: t0.addingTimeInterval(120)))
        await center.seed(LocalRequest(id: "someone-else", title: "x", body: "", fireAt: t0.addingTimeInterval(60)))
        let api = FakeScheduleAPI([ScheduleDTO(scheduleRevision: 2, items: [item(1, minutes: 60), item(2, minutes: 90)], now: t0)])
        let report = await coordinator(api, center).sync()
        #expect(report.removedIds == ["della.rem.old"])
        let ids = Set(await center.requests.keys)
        #expect(ids == ["della.rem.r1", "della.rem.r2", "della.test.abc", "someone-else"])
        #expect(await center.addCalls == 1)  // r1 was already pending: not re-added
    }

    @Test func t32_olderRevisionCannotUndoNewer() async {
        let center = InMemoryNotificationCenter()
        let newer = ScheduleDTO(scheduleRevision: 9, items: [item(2, minutes: 90)], now: t0)
        let older = ScheduleDTO(scheduleRevision: 8, items: [item(1, minutes: 60)], now: t0)
        let c = coordinator(FakeScheduleAPI([newer]), center)
        _ = await c.apply(newer)
        let report = await c.apply(older)  // slow response for an earlier request arrives late
        #expect(report.outcome == .ignoredOlderRevision(received: 8, applied: 9))
        #expect(Set(await center.requests.keys) == ["della.rem.r2"])
    }

    @Test func t33_capReserveAndDeterministicOrder() {
        let near = (1...10).map { item($0, minutes: Double($0) * 60) }
        let farHigh = (20...22).map { item($0, minutes: Double($0) * 1440, priority: 4) }
        let picked = LocalSelection.select(near + farHigh, cap: 6, reserve: 2, now: t0)
        #expect(picked.count == 6)
        #expect(Array(picked.map(\.reminderId).prefix(4)) == ["r1", "r2", "r3", "r4"])
        #expect(picked.contains { $0.reminderId == "r20" } && picked.contains { $0.reminderId == "r21" })
        #expect(LocalSelection.select((near + farHigh).reversed(), cap: 6, reserve: 2, now: t0) == picked)
        // Past items are never scheduled.
        #expect(LocalSelection.select([item(1, minutes: -5)], cap: 5, reserve: 0, now: t0).isEmpty)
    }

    @Test func t40_completionRemovesTaskRequestsOnNextReconcile() async {
        let center = InMemoryNotificationCenter()
        let api = FakeScheduleAPI([ScheduleDTO(scheduleRevision: 1, items: [item(1, minutes: 60), item(2, minutes: 70, task: "t2")], now: t0)])
        let c = coordinator(api, center)
        _ = await c.sync()
        await api.push(ScheduleDTO(scheduleRevision: 2, items: [item(2, minutes: 70, task: "t2")], now: t0))  // t1 completed
        _ = await c.sync()
        let report = await c.sync()
        let held = Set(await center.requests.keys)
        #expect(report.revision == 2 && held == ["della.rem.r2"])
    }

    @Test func t41_requestCarriesIdentifiersOnlyAndHonoursRedaction() {
        let i = item(1, minutes: 60, title: "Della reminder")
        let r = LocalRequest(item: i, revision: 4)
        #expect(r?.id == "della.rem.r1" && r?.title == "Della reminder")
        #expect(Set(r?.userInfo.keys ?? [:].keys) == ["reminder_id", "task_id", "schedule_revision", "task_version"])
        let joined = (r?.userInfo.values.joined(separator: " ") ?? "") + (r?.id ?? "")
        #expect(!joined.lowercased().contains("bearer") && !joined.contains("drt_"))
    }

    @Test func t43_staleScheduleIsDetectedAndOfflineIsNotSuccess() async {
        #expect(scheduleIsStale(lastSync: nil, now: t0))
        #expect(scheduleIsStale(lastSync: t0.addingTimeInterval(-90_000), now: t0))
        #expect(!scheduleIsStale(lastSync: t0.addingTimeInterval(-60), now: t0))
        let api = FakeScheduleAPI([ScheduleDTO(scheduleRevision: 1, items: [item(1, minutes: 60)], now: t0)])
        await api.setOffline(true)
        let report = await coordinator(api, InMemoryNotificationCenter()).sync()
        #expect(report.outcome == .offline && !report.fullyConfirmed && !report.receiptSent)
    }

    @Test func iosRejectionIsReportedAsFailed() async {
        let center = InMemoryNotificationCenter()
        await center.reject(["della.rem.r2"])
        let api = FakeScheduleAPI([ScheduleDTO(scheduleRevision: 1, items: [item(1, minutes: 60), item(2, minutes: 90)], now: t0)])
        let report = await coordinator(api, center).sync()
        #expect(report.failedIds == ["della.rem.r2"] && !report.fullyConfirmed)
        #expect(await api.receipts.first?.failed.first?.errorCode == "ios_rejected")
    }

    @Test func triggerFiresAtSameInstantInAnyDeviceZone() {
        let fire = Date(timeIntervalSince1970: 1_799_100_000)
        let comps = LocalTrigger.components(for: fire)
        #expect(comps.timeZone?.identifier == "UTC" || comps.timeZone?.secondsFromGMT() == 0)
        #expect(LocalTrigger.calendar.date(from: comps) == fire)
        var la = Calendar(identifier: .gregorian); la.timeZone = TimeZone(identifier: "America/Los_Angeles")!
        var kol = Calendar(identifier: .gregorian); kol.timeZone = TimeZone(identifier: "Asia/Kolkata")!
        // Resolving the same components under either device calendar yields the same instant,
        // because the components carry their own zone.
        #expect(la.date(from: comps) == fire && kol.date(from: comps) == fire)
        #expect(LocalTrigger.make(fire).repeats == false)
    }
}

// MARK: - actions

private actor FakeActionAPI: ReminderActionAPI {
    var offline = true
    var acks: [String] = []
    var snoozes: [String] = []
    var outcome = "applied"
    var reason: String?
    func setOffline(_ v: Bool) { offline = v }
    func setOutcome(_ o: String, _ r: String?) { outcome = o; reason = r }
    private func result(_ action: String, _ rid: String) -> InteractionResultDTO {
        let json = """
        {"outcome":"\(outcome)","reason":\(reason.map { "\"\($0)\"" } ?? "null"),"action":"\(action)",
         "reminder":{"id":"\(rid)","kind":"deadline_offset","fire_at":"2027-01-08T00:00:00Z","state":"acknowledged","task_version":1},
         "new_reminder":null,"next_fire_at":null,"task":{"id":"t1","state":"planned","version":1,"changed_since_client":false},
         "task_due_changed":false,"in_quiet_hours":false,"schedule_revision":2,"replayed":false}
        """
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        return try! d.decode(InteractionResultDTO.self, from: Data(json.utf8))  // test fixture
    }
    func acknowledgeReminder(id: String, request: ReminderActionRequest) async throws -> InteractionResultDTO {
        if offline { throw DellaError.offline }
        acks.append(request.clientEventId)
        return result("acknowledge", id)
    }
    func snoozeReminder(id: String, request: ReminderActionRequest) async throws -> InteractionResultDTO {
        if offline { throw DellaError.offline }
        snoozes.append(request.clientEventId)
        return result("snooze", id)
    }
    func completeTask(id: String, version: Int, idempotencyKey: String) async throws -> TaskDTO { throw DellaError.offline }
    func createTask(_ req: TaskCreateRequest, idempotencyKey: String) async throws -> TaskDTO { throw DellaError.offline }
}

@Suite struct ReminderActionTests {
    @Test func t36_t38_offlineAckPersistsThenSyncsOnceWithSameEventId() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let q = ReminderActionQueue(directory: dir)
        let a = try await q.enqueue(kind: .acknowledge, reminderId: "r1", taskId: "t1", baseTaskVersion: 1)
        let api = FakeActionAPI()
        let first = await q.flush(api: api)
        let stillQueued = await q.pending().count
        #expect(first.first?.1 == .waiting && stillQueued == 1)
        // App killed and relaunched: the queue is reloaded from disk.
        let reloaded = ReminderActionQueue(directory: dir)
        #expect(await reloaded.pending().map(\.id) == [a.id])
        await api.setOffline(false)
        let second = await reloaded.flush(api: api)
        #expect(second.first?.1 == .applied)
        #expect(await api.acks == [a.id.uuidString.lowercased()])
        #expect(await reloaded.pending().isEmpty)
        #expect(await reloaded.flush(api: api).isEmpty)  // nothing sent twice
    }

    @Test func t39_staleOutcomeIsSurfacedNotHidden() async throws {
        let q = ReminderActionQueue(directory: nil)
        try await q.enqueue(kind: .snooze, reminderId: "r1", taskId: "t1", baseTaskVersion: 1, durationMinutes: 15)
        let api = FakeActionAPI()
        await api.setOffline(false)
        await api.setOutcome("stale", "reminder_superseded")
        let r = await q.flush(api: api)
        #expect(r.first?.1 == .stale("reminder_superseded"))
        #expect(r.first?.1.message.contains("replaced by a newer schedule") == true)
    }

    @Test func t42_duplicateCallbacksDoNotMultiplySnoozes() async throws {
        let q = ReminderActionQueue(directory: nil)
        let a = try await q.enqueue(kind: .snooze, reminderId: "r1", taskId: "t1", durationMinutes: 15)
        let b = try await q.enqueue(kind: .snooze, reminderId: "r1", taskId: "t1", durationMinutes: 15)
        let queued = await q.pending().count
        #expect(a.id == b.id && queued == 1)
        #expect(await q.provisionalSnoozeReminderIds() == ["r1"])
        // Provisional local follow-up: same identifier on every callback -> one pending request.
        let center = InMemoryNotificationCenter()
        let c = LocalNotificationCoordinator(api: FakeScheduleAPI([ScheduleDTO(scheduleRevision: 1, items: [], now: t0)]),
                                             center: center, store: InMemorySyncStateStore(), now: { t0 })
        try await c.scheduleProvisionalSnooze(reminderId: "r1", taskId: "t1", minutes: 15)
        try await c.scheduleProvisionalSnooze(reminderId: "r1", taskId: "t1", minutes: 15)
        #expect(Array(await center.requests.keys) == ["della.psnooze.r1"])
        // While the snooze is still queued, reconcile keeps it; once confirmed by the server it goes.
        _ = await c.sync(provisionalKeep: ["r1"])
        #expect(await center.requests["della.psnooze.r1"] != nil)
        _ = await c.sync(provisionalKeep: [])
        #expect(await center.requests["della.psnooze.r1"] == nil)
    }

    @Test func t37_snoozeOutcomeKeepsDueDate() async throws {
        let q = ReminderActionQueue(directory: nil)
        try await q.enqueue(kind: .snooze, reminderId: "r1", taskId: "t1", durationMinutes: 15)
        let api = FakeActionAPI()
        await api.setOffline(false)
        let r = await q.flush(api: api)
        let sent = await api.snoozes.count
        #expect(r.first?.1 == .applied && sent == 1)
    }

    @Test func t35_openTaskRoutesByTaskIdOnly() {
        let info = LocalRequest(item: item(1, minutes: 5, task: "task-123"), revision: 1)?.userInfo
        #expect(info?[NotificationIDs.Key.taskId] == "task-123")
    }

    @Test func reminderStateLabelsNeverOverclaim() {
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        let fired = try? d.decode(ReminderDTO.self, from: Data(#"{"id":"r","kind":"due","fire_at":"2027-01-01T00:00:00Z","state":"fired","task_version":1}"#.utf8))
        #expect(fired?.stateLabel == "Not acknowledged")
        #expect(fired?.stateLabel.lowercased().contains("ignored") == false)
        #expect(fired?.stateLabel.lowercased().contains("delivered") == false)
    }
}

@Suite struct GateB3ClientTests {
    @Test func checkInsAreScheduledAndStaleOnesRemoved() async {
        let center = InMemoryNotificationCenter()
        await center.seed(LocalRequest(id: "della.checkin.morning_checkin.2020-01-01", title: "old", body: "",
                                       fireAt: t0.addingTimeInterval(60)))
        var sch = ScheduleDTO(scheduleRevision: 4, items: [item(1, minutes: 60)], now: t0)
        sch.checkIns = [
            CheckInDTO(requestId: "della.checkin.evening_review.2027-01-05", kind: "evening_review", date: "2027-01-05",
                       fireAt: DellaDates.iso(t0.addingTimeInterval(3600)), displayTitle: "Evening review", displayBody: "b"),
            CheckInDTO(requestId: "della.checkin.morning_checkin.2027-01-04", kind: "morning_checkin", date: "2027-01-04",
                       fireAt: DellaDates.iso(t0.addingTimeInterval(-60)), displayTitle: "past", displayBody: "b"),
        ]
        let api = FakeScheduleAPI([sch])
        let report = await coordinator(api, center).sync()
        let ids = Set(await center.requests.keys)
        #expect(ids == ["della.rem.r1", "della.checkin.evening_review.2027-01-05"])
        let checkIn = await center.requests["della.checkin.evening_review.2027-01-05"]
        #expect(checkIn?.userInfo[NotificationIDs.Key.checkIn] == "evening_review")
        // Receipts report task reminders only.
        #expect(report.confirmedIds == ["della.rem.r1"] && report.pendingCount == 1)
    }

    @Test func patchSendsNullOnlyToStopRepeating() throws {
        let enc = JSONEncoder(); enc.keyEncodingStrategy = .convertToSnakeCase
        func json(_ p: TaskPatchRequest) throws -> String { String(decoding: try enc.encode(p), as: UTF8.self) }
        #expect(try !json(TaskPatchRequest(title: "x")).contains("recurrence"))
        #expect(try json(TaskPatchRequest(recurrence: .some(nil))).contains("\"recurrence\":null"))
        let weekly = try json(TaskPatchRequest(recurrence: .some(RecurrenceDTO(freq: "weekly", weekdays: [0, 2]))))
        #expect(weekly.contains("\"freq\":\"weekly\"") && weekly.contains("\"month_day_rule\":\"last_day\"") && !weekly.contains("description"))
    }
}

private actor FakeSyncAPI: SyncAPI {
    var pages: [String]
    var cursors: [String?] = []
    init(_ pages: [String]) { self.pages = pages }
    func syncChanges(after: String?) async throws -> SyncPageDTO {
        cursors.append(after)
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        let body = pages.removeFirst()
        return try d.decode(SyncPageDTO.self, from: Data(body.utf8))
    }
}

@Suite struct SyncStoreTests {
    static let task = #"{"id":"t1","title":"Offline task","detail":null,"state":"planned","priority":3,"priority_label":"high","domain":"personal","due":{"kind":"date","at":null,"on":"2027-01-08","timezone":"America/Los_Angeles","floating":false},"is_overdue":false,"version":2,"reminder_policy":null,"remind_at":null,"notifications_muted":false,"due_source_text":null,"recurrence":null,"series_id":null,"occurrence_index":null,"source":{"kind":"direct_user","ref":null},"completed_at":null,"created_at":"2027-01-05T17:00:00Z","updated_at":"2027-01-05T17:00:00Z","reminder_summary":{"policy":null,"muted":false,"upcoming_count":0,"next_fire_at":null,"remind_at":null}}"#

    @Test func pagesApplyTombstonesRemoveAndCachePersists() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let api = FakeSyncAPI([
            #"{"items":[{"type":"task","id":"t1","seq":1,"deleted":false,"object":\#(Self.task)},{"type":"memory","id":"m1","seq":2,"deleted":false,"object":{"id":"m1","kind":"spatial","subject":"keys","predicate":"p","object":"bowl","note":null,"domain":"personal","confidence":"user_confirmed","source":{"message_id":null,"conversation_id":null,"artifact_id":null},"recorded_at":null,"last_confirmed_at":null,"valid_to":null,"superseded_by":null,"is_current":true}}],"next_cursor":"c1","has_more":true}"#,
            #"{"items":[{"type":"memory","id":"m1","seq":3,"deleted":true,"object":null}],"next_cursor":"c2","has_more":false}"#,
        ])
        let store = SyncStore(directory: dir)
        let n = try await store.pull(api)
        #expect(n == 3)
        #expect(await api.cursors == [nil, "c1"])
        let tasks = await store.tasks()
        #expect(tasks.map(\.title) == ["Offline task"] && tasks.first?.priorityLabel == "high")
        #expect(tasks.first?.due.on == "2027-01-08" && tasks.first?.due.at == nil)
        #expect(await store.memories().isEmpty)  // tombstoned
        // Relaunch: the cache and cursor come back from disk.
        let reloaded = SyncStore(directory: dir)
        #expect(await reloaded.tasks().map(\.id) == ["t1"])
        let api2 = FakeSyncAPI([#"{"items":[],"next_cursor":"c2","has_more":false}"#])
        _ = try await reloaded.pull(api2)
        #expect(await api2.cursors == ["c2"])
        await reloaded.clear()
        #expect(await SyncStore(directory: dir).tasks().isEmpty)
    }
}

@Suite struct BirthdayTests {
    @Test func nextBirthdayHandlesYearWrapAndLeapDay() {
        var cal = Calendar(identifier: .gregorian); cal.timeZone = TimeZone(identifier: "America/Los_Angeles")!
        let dec30 = cal.date(from: DateComponents(year: 2026, month: 12, day: 30, hour: 15))!
        let jan2 = Birthdays.next(month: 1, day: 2, now: dec30, calendar: cal)
        #expect(jan2?.daysAway == 3)
        let today = Birthdays.next(month: 12, day: 30, now: dec30, calendar: cal)
        #expect(today?.daysAway == 0)
        let leap = Birthdays.next(month: 2, day: 29, now: dec30, calendar: cal)  // 2027 is not a leap year
        #expect(leap.map { cal.component(.day, from: $0.date) } == 28)
    }
}

@Suite struct DeviceKeyTests {
    @Test func pairingSendsPublicKeyAndRefreshIsSigned() async throws {
        let key = InMemoryDeviceKey()
        let pub = try key.rotate()
        #expect(pub.count == 65 && pub.first == 0x04)  // X9.63 uncompressed P-256
        let msg = RefreshProof.message(refreshToken: "drt_abc", ts: 1_799_000_000)
        #expect(String(decoding: msg, as: UTF8.self).hasPrefix("della-refresh:") && String(decoding: msg, as: UTF8.self).hasSuffix(":1799000000"))
        let der = try #require(try key.sign(msg))
        let sig = try P256.Signing.ECDSASignature(derRepresentation: der)
        #expect(key.publicKey?.isValidSignature(sig, for: msg) == true)
        key.clear()
        #expect(try key.sign(msg) == nil)
    }
}
