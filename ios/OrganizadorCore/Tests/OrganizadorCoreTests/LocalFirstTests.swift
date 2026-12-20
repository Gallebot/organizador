import XCTest
@testable import OrganizadorCore

final class LocalFirstTests: XCTestCase {
    private var directory: URL!
    override func setUpWithError() throws {
        directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        Outbox.file = LocalFile("outbox.json", directory: directory)
        LocalAttachment.directory = directory.appendingPathComponent("files")
        OfflineSnapshot.file = LocalFile("snapshot.json", directory: directory)
    }
    override func tearDownWithError() throws { try FileManager.default.removeItem(at: directory) }

    func testLegacySnapshotAndOutboxMigrateWithoutLosingChanges() throws {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try Data(#"{"changes":[],"assistant":["pagué 1500"]}"#.utf8).write(to: Outbox.file.url)
        let project = try JSONDecoder().decode(Project.self, from: Data(CoreTests.projectJSON.utf8))
        var snapshot = OfflineSnapshot.empty
        snapshot.projects = [project]
        try OfflineSnapshot.file.write(snapshot)
        let loaded = try Outbox.read()
        XCTAssertEqual(loaded.changes.count, 1)
        XCTAssertEqual(try Outbox.read().changes.first?.id, loaded.changes.first?.id)
        XCTAssertTrue(try Outbox.read().assistant.isEmpty)
        XCTAssertEqual(loaded.changes.first?.assistantText, "pagué 1500")
        XCTAssertEqual(loaded.snapshot.projects.first?.id, 1)
        let old = Data(#"{"cards":[],"expenses":[],"payments":[],"updatedAt":0}"#.utf8)
        XCTAssertTrue(try JSONDecoder().decode(OfflineSnapshot.self, from: old).projects.isEmpty)
    }

    func testProjectProjectionKeepsServerSummaryAndCountsOnlyCurrentLocalItems() throws {
        var project = ProjectInput(); project.name = "Viaje"; project.people = ["Persona A"]
        let creation = PendingChange(kind: .project(project, id: nil))
        var item = ProjectItemInput(); item.description = "Hotel"; item.split = [0, creation.personIDs[0]]
        var payment = ProjectPaymentInput(); payment.amount_c = 12000
        item.payments = [payment]
        let expense = PendingChange(kind: .projectItem(item, projectID: creation.localID, itemID: nil))
        item.payments[0].amount_c = 15500
        let edit = PendingChange(kind: .projectItem(item, projectID: creation.localID, itemID: expense.localID))
        var contents = OutboxContents(); contents.changes = [creation, expense, edit]
        let local = try XCTUnwrap(contents.projected.projects.first)
        XCTAssertLessThan(local.id, 0)
        XCTAssertEqual(local.people.first?.id, creation.personIDs[0])
        XCTAssertEqual(local.items.count, 1)
        XCTAssertEqual(local.items.first?.total_c, 15500)
        XCTAssertEqual(local.summary.total_c, 0)
        XCTAssertEqual(contents.localItemTotals(projectID: local.id).amount, 15500)
        contents.changes.append(PendingChange(kind: .deleteProjectItem(projectID: local.id, itemID: expense.localID)))
        XCTAssertEqual(contents.localItemTotals(projectID: local.id).count, 0)
    }

    func testMappingRewritesPeopleSplitsPaymentsReceiptAndKeepsRequestIDs() throws {
        var input = ProjectInput(); input.name = "Viaje"; input.people = ["Persona A"]
        let creation = PendingChange(kind: .project(input, id: nil))
        let person = creation.personIDs[0]
        var item = ProjectItemInput(); item.split = [0, person]
        var payment = ProjectPaymentInput(); payment.person_id = person; payment.method = "persona"; payment.amount_c = 100
        item.payments = [payment]
        let expense = PendingChange(kind: .projectItem(item, projectID: creation.localID, itemID: nil))
        var contents = OutboxContents(); contents.changes = [creation, expense]
        contents.remap([creation.localID: 42, person: 81])
        XCTAssertEqual(contents.changes[1].id, expense.id)
        guard case .projectItem(let mapped, let projectID, _) = contents.changes[1].kind else { return XCTFail() }
        XCTAssertEqual(projectID, 42); XCTAssertEqual(mapped.split, [0, 81]); XCTAssertEqual(mapped.payments[0].person_id, 81)
        XCTAssertEqual(contents.resolve(creation.localID), 42)
    }

    func testDiskFailureDoesNotAcknowledgeSaveOrOverwriteCorruptQueue() throws {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let bad = Data("invalid json".utf8)
        try bad.write(to: Outbox.file.url)
        XCTAssertThrowsError(try Outbox.update { $0.changes.append(PendingChange(kind: .card(CardInput(), id: nil, revision: nil))) })
        XCTAssertEqual(try Data(contentsOf: Outbox.file.url), bad)
    }

    func testDiscardedLocalParentLeavesDependentsAvailableForReview() throws {
        let card = PendingChange(kind: .card(CardInput(), id: nil, revision: nil))
        var input = MovementInput(); input.card_id = card.localID
        let expense = PendingChange(kind: .movement(input, id: nil, revision: nil))
        let edit = PendingChange(kind: .movement(input, id: expense.localID, revision: 0))
        var contents = OutboxContents(); contents.changes = [card, expense, edit]
        contents.discard(card.id)
        XCTAssertEqual(contents.changes.map(\.id), [expense.id, edit.id])
        XCTAssertTrue(contents.changes.allSatisfy { $0.error != nil })
    }

    func testEditingAnAlreadySynchronizedLocalCardUsesItsRealRevision() throws {
        let card = try JSONDecoder().decode(Card.self, from: Data(CoreTests.cardJSON.utf8))
        let creation = PendingChange(kind: .card(CardInput(), id: nil, revision: nil))
        try Outbox.update { contents in
            contents.snapshot.cards = [card]
            contents.remap([creation.localID: card.id])
        }
        let edit = PendingChange(kind: .card(CardInput(), id: creation.localID, revision: 0))
        try Outbox.enqueue(edit)
        guard case .card(_, let id, let revision) = try Outbox.read().changes[0].kind else { return XCTFail() }
        XCTAssertEqual(id, card.id); XCTAssertEqual(revision, card.revision)
    }

    func testExistingProjectExpenseEditsDoNotCountAsAdditionalExpenses() throws {
        let project = try JSONDecoder().decode(Project.self, from: Data(CoreTests.projectJSON.utf8))
        var contents = OutboxContents(); contents.snapshot.projects = [project]
        var input = ProjectItemInput(); input.description = "Hotel corregido"
        var payment = ProjectPaymentInput(); payment.amount_c = 40000; input.payments = [payment]
        contents.changes = [PendingChange(kind: .projectItem(input, projectID: 1, itemID: 7))]
        XCTAssertEqual(contents.projected.projects[0].items[0].total_c, 40000)
        XCTAssertEqual(contents.projected.projects[0].summary.total_c, project.summary.total_c)
        XCTAssertEqual(contents.localItemTotals(projectID: 1).count, 0)
    }

    func testPendingChangesCannotBeSentToAnotherServer() throws {
        try Outbox.claim(server: "https://original.example")
        let change = PendingChange(kind: .card(CardInput(), id: nil, revision: nil))
        try Outbox.enqueue(change)
        XCTAssertNoThrow(try Outbox.claim(server: "https://ORIGINAL.example/"))
        XCTAssertThrowsError(try Outbox.claim(server: "https://other.example"))
        XCTAssertEqual(try Outbox.read().owner, "https://original.example")
        XCTAssertEqual(try Outbox.read().changes[0].id, change.id)
    }

    func testAttachmentsSurviveRestartAndCanBeRemoved() throws {
        let bytes = Data([1, 2, 3])
        let attachment = try LocalAttachment.save(bytes, contentType: "application/pdf", filename: "corte.pdf")
        XCTAssertEqual(try attachment.data(), bytes)
        var contents = OutboxContents(); contents.changes = [PendingChange(kind: .statement(attachment, cardID: nil))]
        try Outbox.file.write(contents)
        guard case .statement(let stored, _) = try Outbox.read().changes[0].kind else { return XCTFail() }
        XCTAssertEqual(try stored.data(), bytes)
        stored.delete()
        XCTAssertThrowsError(try stored.data())
    }

    func testDuplicateCandidatesUseProjectedExpensesAndInclusiveThreeDayWindow() throws {
        func expense(_ id: Int, date: String = "2026-11-01", card: Int = 7, amount: Int = 12000, project: Int? = nil) throws -> Movement {
            let json: [String: Any] = ["id": id, "card_id": card, "card_alias": "Oro", "kind": "gasto",
                "description": "Compra \(id)", "amount_c": amount, "date": date, "status": "confirmado", "revision": 1,
                "project_id": project.map { $0 as Any } ?? NSNull()]
            return try JSONDecoder().decode(Movement.self, from: JSONSerialization.data(withJSONObject: json))
        }
        var contents = OutboxContents()
        contents.snapshot.expenses = try [expense(1, date: "2026-10-29"), expense(2, date: "2026-11-04"),
            expense(3, date: "2026-10-28"), expense(4, date: "2026-11-05"), expense(5, card: 8),
            expense(6, amount: 12001), expense(7, project: 1), expense(8)]
        contents.snapshot.projects = [try JSONDecoder().decode(Project.self, from: Data(CoreTests.projectJSON.utf8))]
        var linkedPayment = ProjectPaymentInput(); linkedPayment.method = "tarjeta"; linkedPayment.card_id = 7
        linkedPayment.amount_c = 12000; linkedPayment.movement_id = 8
        var linkedItem = ProjectItemInput(); linkedItem.date = "2026-11-01"; linkedItem.payments = [linkedPayment]
        let linked = PendingChange(kind: .projectItem(linkedItem, projectID: 1, itemID: nil))
        var capture = MovementInput(); capture.card_id = 7; capture.description = "Atajo sin conexión"
        capture.date = "2026-11-02"; capture.amount_c = 12000
        let pending = PendingChange(kind: .movement(capture, id: nil, revision: nil))
        contents.changes = [linked, pending]
        var input = ProjectItemInput(); input.date = "2026-11-01"
        var payment = ProjectPaymentInput(); payment.method = "tarjeta"; payment.card_id = 7; payment.amount_c = 12000
        input.payments = [payment]
        XCTAssertEqual(Set(contents.duplicateCandidates(for: input).map(\.id)), [1, 2, pending.localID])
        input.payments[0].movement_id = 1
        XCTAssertTrue(contents.duplicateCandidates(for: input).isEmpty)
        input.payments[0].movement_id = nil
        input.payments[0].card_id = -77
        contents.remap([-77: 7])
        XCTAssertEqual(Set(contents.duplicateCandidates(for: input).map(\.id)), [1, 2, pending.localID])
    }

    func testDuplicateResolutionPersistsBothChoicesAndKeepsIdempotencyID() throws {
        let candidate = MovementCandidate(id: 8, card_id: 7, card_alias: "Oro", description: "Hotel", amount_c: 12000, date: "2026-11-01")
        for useExisting in [true, false] {
            var payment = ProjectPaymentInput(); payment.method = "tarjeta"; payment.card_id = 7; payment.amount_c = 12000
            var input = ProjectItemInput(); input.date = "2026-11-01"; input.on_duplicate = "ask"; input.payments = [payment]
            var rejected = PendingChange(kind: .projectItem(input, projectID: 1, itemID: nil))
            rejected.error = "Posible cargo duplicado"; rejected.duplicateCandidates = [candidate]
            try Outbox.update { $0.changes = [rejected] }
            try Outbox.update { try $0.resolveDuplicate(rejected.id, candidate: useExisting ? candidate : nil) }
            let resolved = try XCTUnwrap(Outbox.read().changes.first)
            XCTAssertEqual(resolved.id, rejected.id)
            XCTAssertNil(resolved.error)
            XCTAssertNil(resolved.duplicateCandidates)
            guard case .projectItem(let saved, let projectID, let itemID) = resolved.kind else { return XCTFail() }
            XCTAssertEqual(projectID, 1); XCTAssertNil(itemID)
            XCTAssertEqual(saved.payments[0].movement_id, useExisting ? 8 : nil)
            XCTAssertEqual(saved.payments[0].card_id, 7)
            XCTAssertEqual(saved.payments[0].amount_c, 12000)
            XCTAssertEqual(saved.on_duplicate, useExisting ? "ask" : "create")
        }
    }

    func testLinkedPendingMovementIsADependencyAndRemapsBeforeDelivery() throws {
        var capture = MovementInput(); capture.card_id = 7; capture.date = "2026-11-01"; capture.amount_c = 12000
        let movement = PendingChange(kind: .movement(capture, id: nil, revision: nil))
        var payment = ProjectPaymentInput(); payment.method = "tarjeta"; payment.card_id = 7
        payment.amount_c = 12000; payment.movement_id = movement.localID
        var input = ProjectItemInput(); input.payments = [payment]
        let item = PendingChange(kind: .projectItem(input, projectID: 1, itemID: nil))
        XCTAssertTrue(item.localReferences.contains("movement:\(movement.localID)"))
        var contents = OutboxContents(); contents.changes = [movement, item]
        contents.remap([movement.localID: 81])
        guard case .projectItem(let mapped, _, _) = contents.changes[1].kind else { return XCTFail() }
        XCTAssertEqual(mapped.payments[0].movement_id, 81)
        XCTAssertEqual(contents.changes[1].id, item.id)
        XCTAssertFalse(contents.changes[1].hasLocalReferences)
    }

    func testDeletingProjectedProjectExpensePreservesExistingChargeAndDeletesNewCharge() throws {
        var project = try JSONDecoder().decode(Project.self, from: Data(CoreTests.projectJSON.utf8)); project.items = []
        let original = try JSONDecoder().decode(Movement.self, from: Data(#"{"id":8,"card_id":7,"card_alias":"Oro","kind":"gasto","description":"Atajo","amount_c":12000,"date":"2026-11-01","status":"confirmado","revision":1}"#.utf8))
        var linked = ProjectPaymentInput(); linked.method = "tarjeta"; linked.card_id = 7
        linked.amount_c = 12000; linked.movement_id = original.id
        var fresh = ProjectPaymentInput(); fresh.method = "tarjeta"; fresh.card_id = 7; fresh.amount_c = 3000
        var input = ProjectItemInput(); input.description = "Hotel"; input.date = "2026-11-01"; input.payments = [linked, fresh]
        let creation = PendingChange(kind: .projectItem(input, projectID: project.id, itemID: nil))
        var contents = OutboxContents(); contents.snapshot.projects = [project]; contents.snapshot.expenses = [original]
        contents.changes = [creation]
        let beforeDelete = contents.projected
        XCTAssertEqual(beforeDelete.expenses.count, 2)
        XCTAssertEqual(beforeDelete.expenses.first { $0.id == original.id }?.project_id, project.id)
        XCTAssertEqual(beforeDelete.expenses.first { $0.id == original.id }?.project_name, project.name)
        contents.changes.append(PendingChange(kind: .deleteProjectItem(projectID: project.id, itemID: creation.localID)))
        let afterDelete = contents.projected
        XCTAssertEqual(afterDelete.expenses, [original])
        XCTAssertTrue(afterDelete.projects[0].items.isEmpty)
        contents.changes.removeLast()
        contents.changes.append(PendingChange(kind: .deleteProject(project.id)))
        var newItem = ProjectItemInput(); newItem.date = input.date; newItem.payments = [fresh]
        XCTAssertTrue(contents.duplicateCandidates(for: newItem).isEmpty, "Un cargo de proyecto aún sin id del servidor no puede vincularse por un id sintético")
    }

    func testRefreshPreservesLinkedChargeAndFindsOnlyUnambiguousOwnedCharge() throws {
        var project = try JSONDecoder().decode(Project.self, from: Data(CoreTests.projectJSON.utf8))
        var owned = project.items[0].payments[0]
        owned.card_id = 7; owned.amount_c = 12000; owned.existing_movement = false
        var linked = owned; linked.id = 99; linked.movement_id = 8; linked.existing_movement = true
        project.items[0].payments = [owned, linked]
        let original = try JSONDecoder().decode(Movement.self, from: Data(#"{"id":8,"card_id":7,"card_alias":"Oro","kind":"gasto","description":"Atajo","amount_c":12000,"date":"2026-11-02","status":"confirmado","revision":1,"project_id":1,"project_name":"Viaje a Puerto Lucero"}"#.utf8))
        var snapshot = OfflineSnapshot.empty; snapshot.expenses = [original]; snapshot.projects = [project]
        var remote = project
        for p in remote.items[0].payments.indices {
            remote.items[0].payments[p].movement_id = nil; remote.items[0].payments[p].existing_movement = nil
        }
        snapshot.store(remote)
        XCTAssertNil(snapshot.projects[0].items[0].payments[0].movement_id, "No asignar a un pago nuevo el cargo de otro pago igual")
        XCTAssertEqual(snapshot.projects[0].items[0].payments[1].movement_id, 8)
        XCTAssertEqual(snapshot.projects[0].items[0].payments[1].existing_movement, true)

        project.items[0].payments = [owned]
        snapshot.projects = [project]
        snapshot.store(project)
        XCTAssertEqual(snapshot.projects[0].items[0].payments[0].movement_id, 8)
        snapshot.applyLocal(PendingChange(kind: .deleteProjectItem(projectID: project.id, itemID: project.items[0].id)))
        XCTAssertTrue(snapshot.expenses.isEmpty)
    }

    func testOldProjectQueueAndMovementSnapshotDecodeWithoutDuplicateFields() throws {
        let oldMovement = Data(#"{"id":8,"card_id":7,"card_alias":"Oro","kind":"gasto","description":"Atajo","amount_c":12000,"date":"2026-11-01","status":"confirmado","revision":1}"#.utf8)
        let movement = try JSONDecoder().decode(Movement.self, from: oldMovement)
        XCTAssertNil(movement.project_id); XCTAssertNil(movement.project_name)
        var payment = ProjectPaymentInput(); payment.method = "tarjeta"; payment.card_id = 7; payment.amount_c = 12000
        var input = ProjectItemInput(); input.payments = [payment]
        let change = PendingChange(kind: .projectItem(input, projectID: 1, itemID: nil))
        var json = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(change)) as? [String: Any])
        json.removeValue(forKey: "duplicateCandidates")
        let loaded = try JSONDecoder().decode(PendingChange.self, from: JSONSerialization.data(withJSONObject: json))
        XCTAssertEqual(loaded.id, change.id); XCTAssertNil(loaded.duplicateCandidates)
        guard case .projectItem(let restored, _, _) = loaded.kind else { return XCTFail() }
        XCTAssertNil(restored.on_duplicate); XCTAssertNil(restored.payments[0].movement_id)
    }

}
