import XCTest
@testable import OrganizadorCore

final class SyncTests: XCTestCase {
    private var directory: URL!
    private var client: APIClient!
    override func setUpWithError() throws {
        directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        Outbox.file = LocalFile("outbox.json", directory: directory)
        OfflineSnapshot.file = LocalFile("snapshot.json", directory: directory)
        LocalAttachment.directory = directory.appendingPathComponent("files")
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [SyncProtocol.self]
        client = APIClient(baseURL: URL(string: "https://server.example")!, token: "test", session: URLSession(configuration: config))
    }
    override func tearDownWithError() throws {
        SyncProtocol.handler = nil
        try FileManager.default.removeItem(at: directory)
    }
    private func project() throws -> Project { try JSONDecoder().decode(Project.self, from: Data(CoreTests.projectJSON.utf8)) }

    func testPingAcceptsAnyHTTPResponseAndNetworkFailureIsOffline() async {
        for status in [200, 302, 401, 503] {
            SyncProtocol.handler = { request in
                XCTAssertEqual(request.url?.path, "/login")
                XCTAssertLessThanOrEqual(request.timeoutInterval, 5)
                XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
                return (status, Data())
            }
            let reachable = await client.isReachable()
            XCTAssertTrue(reachable)
        }
        SyncProtocol.handler = { _ in throw URLError(.notConnectedToInternet) }
        let reachable = await client.isReachable()
        XCTAssertFalse(reachable)
    }

    func testNetworkFailureStopsInOrderAndRetryPreservesKey() async throws {
        let first = PendingChange(kind: .card(CardInput(), id: nil, revision: nil))
        let second = PendingChange(kind: .card(CardInput(), id: nil, revision: nil))
        try Outbox.update { $0.changes = [first, second] }
        var attempts: [String] = [], offline = true
        SyncProtocol.handler = { request in
            if request.url?.path == "/login" { return (200, Data()) }
            attempts.append(request.value(forHTTPHeaderField: "Idempotency-Key")!)
            if offline { throw URLError(.timedOut) }
            return (201, Data(CoreTests.cardJSON.utf8))
        }
        let engine = SyncEngine()
        let failed = try await engine.sync(with: client)
        XCTAssertEqual(failed.reachable, false)
        XCTAssertEqual(try Outbox.read().changes.map(\.id), [first.id, second.id])
        XCTAssertNil(try Outbox.read().changes[0].error)
        offline = false
        _ = try await engine.sync(with: client)
        XCTAssertEqual(attempts, [first.id.uuidString, first.id.uuidString, second.id.uuidString])
        XCTAssertTrue(try Outbox.read().changes.isEmpty)
        XCTAssertEqual(try Outbox.read().snapshot.cards.first?.id, 7)
        XCTAssertNotNil(try Outbox.read().lastSyncedAt)
    }

    func testRejectionBlocksDependentsAndContinuesIndependentChanges() async throws {
        var bad = CardInput(); bad.alias = "Rechazada"
        let card = PendingChange(kind: .card(bad, id: nil, revision: nil))
        var input = MovementInput(); input.card_id = card.localID
        let dependent = PendingChange(kind: .movement(input, id: nil, revision: nil))
        let independent = PendingChange(kind: .card(CardInput(), id: nil, revision: nil))
        try Outbox.update { $0.changes = [card, dependent, independent] }
        var keys: [String] = []
        SyncProtocol.handler = { request in
            if request.url?.path == "/login" { return (200, Data()) }
            let key = request.value(forHTTPHeaderField: "Idempotency-Key")!; keys.append(key)
            if key == card.id.uuidString { return (422, Data(#"{"error":{"code":"bad","message":"Revisa el banco"}}"#.utf8)) }
            return (201, Data(CoreTests.cardJSON.utf8))
        }
        _ = try await SyncEngine().sync(with: client)
        let contents = try Outbox.read()
        XCTAssertEqual(keys, [card.id.uuidString, independent.id.uuidString])
        XCTAssertEqual(contents.changes.map(\.id), [card.id, dependent.id])
        XCTAssertEqual(contents.changes[0].error, "Revisa el banco")
        XCTAssertNil(contents.changes[1].error)
    }

    func testUnauthorizedAndServerFailureNeverDeleteOrRejectPending() async throws {
        let change = PendingChange(kind: .card(CardInput(), id: nil, revision: nil))
        try Outbox.enqueue(change)
        for status in [401, 503] {
            SyncProtocol.handler = { request in
                (request.url?.path == "/login" ? 200 : status, Data(#"{"error":{"code":"unavailable","message":"Intenta luego"}}"#.utf8))
            }
            do {
                _ = try await SyncEngine().sync(with: client)
                if status == 401 { XCTFail("Se debe pedir iniciar sesión") }
            } catch { XCTAssertEqual(error as? APIError, .unauthorized) }
            XCTAssertEqual(try Outbox.read().changes.first?.id, change.id)
            XCTAssertNil(try Outbox.read().changes.first?.error)
        }
    }

    func testProjectChainMapsAllReferencesAndUploadsSavedItemReceipt() async throws {
        var input = ProjectInput(); input.name = "Viaje a Puerto Lucero"; input.people = ["Persona A"]
        let creation = PendingChange(kind: .project(input, id: nil))
        let person = PendingChange(kind: .person(projectID: creation.localID, name: "Persona B"))
        var item = ProjectItemInput(); item.description = "Hotel"; item.date = "2026-11-02"
        item.split = [0, creation.personIDs[0], person.localID]
        var payment = ProjectPaymentInput(); payment.method = "persona"; payment.person_id = person.localID; payment.amount_c = 35500
        item.payments = [payment]
        let expense = PendingChange(kind: .projectItem(item, projectID: creation.localID, itemID: nil))
        let edit = PendingChange(kind: .projectItem(item, projectID: creation.localID, itemID: expense.localID))
        let bytes = Data([1, 2, 3])
        let file = try LocalAttachment.save(bytes, contentType: "image/jpeg", filename: "ticket.jpg")
        let receipt = PendingChange(kind: .receipt(file, projectID: creation.localID, itemID: expense.localID))
        var settlementInput = SettlementInput(); settlementInput.person_id = person.localID; settlementInput.amount_c = 100; settlementInput.date = "2026-11-05"
        let settlement = PendingChange(kind: .settlement(settlementInput, projectID: creation.localID))
        let deletion = PendingChange(kind: .deleteSettlement(projectID: creation.localID, settlementID: settlement.localID))
        try Outbox.update { $0.changes = [creation, person, expense, edit, receipt, settlement, deletion] }
        var remote = try project(); remote.items = []; remote.settlements = []
        var seen: [String] = []
        SyncProtocol.handler = { request in
            let path = request.url!.path
            if path == "/login" { return (200, Data()) }
            seen.append("\(request.httpMethod!) \(path)")
            let data = Self.body(request)
            switch path {
            case "/api/v1/projects": break
            case "/api/v1/projects/1/people": remote.people.append(ProjectPerson(id: 4, name: "Persona B"))
            case "/api/v1/projects/1/items", "/api/v1/projects/1/items/7":
                let body = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
                XCTAssertEqual(body["split"] as? [Int], [0, 3, 4])
                XCTAssertEqual((body["payments"] as? [[String: Any]])?.first?["person_id"] as? Int, 4)
                remote.saved_item_id = 7
            case "/api/v1/projects/1/items/7/receipt": XCTAssertEqual(data, bytes)
            case "/api/v1/projects/1/settlements":
                let body = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
                XCTAssertEqual(body["person_id"] as? Int, 4)
                remote.settlements = [ProjectSettlement(id: 8, person_id: 4, name: "Persona B", amount_c: 100, date: "2026-11-05", notes: nil)]
            case "/api/v1/projects/1/settlements/8": remote.settlements = []
            default: XCTFail("Ruta inesperada: \(path)")
            }
            XCTAssertNotNil(request.value(forHTTPHeaderField: "Idempotency-Key"))
            return (200, try JSONEncoder().encode(remote))
        }
        _ = try await SyncEngine().sync(with: client)
        let contents = try Outbox.read()
        XCTAssertTrue(contents.changes.isEmpty)
        XCTAssertEqual(contents.resolve(creation.localID), 1)
        XCTAssertEqual(contents.resolve(creation.personIDs[0]), 3)
        XCTAssertEqual(contents.resolve(person.localID), 4)
        XCTAssertEqual(contents.resolve(expense.localID), 7)
        XCTAssertEqual(contents.resolve(settlement.localID), 8)
        XCTAssertEqual(seen, ["POST /api/v1/projects", "POST /api/v1/projects/1/people", "POST /api/v1/projects/1/items", "PATCH /api/v1/projects/1/items/7", "PUT /api/v1/projects/1/items/7/receipt", "POST /api/v1/projects/1/settlements", "DELETE /api/v1/projects/1/settlements/8"])
        XCTAssertThrowsError(try file.data())
    }

    func testAssistantFileDraftAndConfirmationPersistAcrossRetries() async throws {
        let file = try LocalAttachment.save(Data([1]), contentType: "application/pdf", filename: "corte.pdf")
        let statement = PendingChange(kind: .statement(file, cardID: nil))
        try Outbox.enqueue(statement)
        var confirmUnavailable = true, keys: [String] = []
        SyncProtocol.handler = { request in
            let path = request.url!.path
            if path == "/login" { return (200, Data()) }
            if path == "/api/v1/assistant/statement" {
                return (200, Data(#"{"draft_id":15,"kind":"acciones","message":"Revisa el corte","ready":true,"missing_card":false,"actions":[]}"#.utf8))
            }
            keys.append(request.value(forHTTPHeaderField: "Idempotency-Key")!)
            if confirmUnavailable { return (503, Data()) }
            return (200, Data(#"{"message":"Listo","created":[],"review_path":"/documentos/12"}"#.utf8))
        }
        let engine = SyncEngine()
        _ = try await engine.sync(with: client)
        XCTAssertEqual(try Outbox.read().results.first?.reply?.draft_id, 15)
        XCTAssertEqual(try Outbox.read().results.first?.resolved, false)
        XCTAssertThrowsError(try file.data())
        let confirm = PendingChange(kind: .confirmDraft(15, cardID: nil))
        try Outbox.enqueue(confirm)
        _ = try await engine.sync(with: client)
        XCTAssertEqual(try Outbox.read().results.first?.resolved, false)
        XCTAssertEqual(try Outbox.read().changes.first?.id, confirm.id)
        confirmUnavailable = false
        _ = try await engine.sync(with: client)
        XCTAssertEqual(try Outbox.read().results.first?.resolved, true)
        XCTAssertEqual(try Outbox.read().results.last?.reviewPath, "/documentos/12")
        XCTAssertEqual(keys, [confirm.id.uuidString, confirm.id.uuidString])
    }

    func testConcurrentCaptureDuringDeliveryIsKeptAndRemapped() async throws {
        let card = PendingChange(kind: .card(CardInput(), id: nil, revision: nil))
        try Outbox.enqueue(card)
        var routes: [String] = []
        SyncProtocol.handler = { request in
            let path = request.url!.path
            if path == "/login" { return (200, Data()) }
            routes.append(path)
            if path == "/api/v1/cards" {
                var input = MovementInput(); input.card_id = card.localID
                try Outbox.enqueue(PendingChange(kind: .movement(input, id: nil, revision: nil)))
                return (201, Data(CoreTests.cardJSON.utf8))
            }
            let body = try XCTUnwrap(JSONSerialization.jsonObject(with: Self.body(request)) as? [String: Any])
            XCTAssertEqual(body["card_id"] as? Int, 7)
            return (201, Data(#"{"id":8,"card_id":7,"card_alias":"Personal","kind":"gasto","description":"Hotel","amount_c":100,"date":"2026-11-03","status":"confirmado","revision":1}"#.utf8))
        }
        _ = try await SyncEngine().sync(with: client)
        XCTAssertEqual(routes, ["/api/v1/cards", "/api/v1/movements"])
        XCTAssertTrue(try Outbox.read().changes.isEmpty)
        XCTAssertEqual(try Outbox.read().snapshot.expenses.first?.id, 8)
    }

    func testOrphanLocalReferencesAreMarkedForReviewWithoutSendingThem() async throws {
        let orphan = PendingChange(kind: .deleteProjectItem(projectID: -100, itemID: -101))
        try Outbox.enqueue(orphan)
        SyncProtocol.handler = { request in
            XCTAssertEqual(request.url?.path, "/login")
            return (200, Data())
        }
        _ = try await SyncEngine().sync(with: client)
        XCTAssertEqual(try Outbox.read().changes.first?.id, orphan.id)
        XCTAssertNotNil(try Outbox.read().changes.first?.error)
    }

    func testLegacyAssistantTextIsDeliveredOnlyOnce() async throws {
        try Data(#"{"changes":[],"assistant":["gasto de 150"]}"#.utf8).write(to: Outbox.file.url)
        let firstID = try XCTUnwrap(Outbox.read().changes.first?.id)
        var keys: [String] = []
        SyncProtocol.handler = { request in
            if request.url?.path == "/login" { return (200, Data()) }
            keys.append(request.value(forHTTPHeaderField: "Idempotency-Key")!)
            return (200, Data(#"{"kind":"respuesta","message":"Listo","ready":false,"missing_card":false,"actions":[]}"#.utf8))
        }
        _ = try await SyncEngine().sync(with: client)
        XCTAssertTrue(try Outbox.read().changes.isEmpty)
        XCTAssertEqual(keys, [firstID.uuidString])
        XCTAssertEqual(try Outbox.read().results.count, 1)
    }


    func testPossibleDuplicate409DecodesItsCandidates() async throws {
        SyncProtocol.handler = { _ in
            (409, Data(#"{"error":{"code":"possible_duplicate","message":"Este cargo podría estar en Gastos","candidates":[{"id":8,"card_id":7,"card_alias":"Oro","description":"Hotel","amount_c":12000,"date":"2026-11-01"}]}}"#.utf8))
        }
        do {
            _ = try await client.saveProjectItem(ProjectItemInput(), projectID: 1, itemID: nil, requestID: UUID())
            XCTFail("El 409 debe conservar los candidatos para revisión")
        } catch APIError.possibleDuplicate(let message, let candidates) {
            XCTAssertEqual(message, "Este cargo podría estar en Gastos")
            XCTAssertEqual(candidates, [MovementCandidate(id: 8, card_id: 7, card_alias: "Oro", description: "Hotel", amount_c: 12000, date: "2026-11-01")])
        }
    }

    func testPossibleDuplicateWaitsForReviewAndRetriesBothChoicesWithSameKey() async throws {
        for useExisting in [true, false] {
            var payment = ProjectPaymentInput(); payment.method = "tarjeta"; payment.card_id = 7; payment.amount_c = 12000
            var input = ProjectItemInput(); input.description = "Hotel"; input.date = "2026-11-01"
            input.on_duplicate = "ask"; input.payments = [payment]
            let item = PendingChange(kind: .projectItem(input, projectID: 1, itemID: nil))
            let independent = PendingChange(kind: .card(CardInput(), id: nil, revision: nil))
            try Outbox.update { $0.changes = [item, independent] }
            var reviewed = false, keys: [String] = []
            var remote = try project(); remote.saved_item_id = 7
            SyncProtocol.handler = { request in
                if request.url?.path == "/login" { return (200, Data()) }
                let key = try XCTUnwrap(request.value(forHTTPHeaderField: "Idempotency-Key")); keys.append(key)
                if key == independent.id.uuidString { return (201, Data(CoreTests.cardJSON.utf8)) }
                if !reviewed {
                    return (409, Data(#"{"error":{"code":"possible_duplicate","message":"Revisa el cargo","candidates":[{"id":8,"card_id":7,"card_alias":"Oro","description":"Hotel","amount_c":12000,"date":"2026-11-01"}]}}"#.utf8))
                }
                let body = try XCTUnwrap(JSONSerialization.jsonObject(with: Self.body(request)) as? [String: Any])
                let sentPayment = try XCTUnwrap((body["payments"] as? [[String: Any]])?.first)
                XCTAssertEqual(sentPayment["movement_id"] as? Int, useExisting ? 8 : nil)
                XCTAssertEqual(body["on_duplicate"] as? String, useExisting ? "ask" : "create")
                return (201, try JSONEncoder().encode(remote))
            }
            let engine = SyncEngine()
            _ = try await engine.sync(with: client)
            let rejected = try Outbox.read()
            XCTAssertEqual(rejected.changes.map(\.id), [item.id])
            XCTAssertEqual(rejected.changes[0].error, "Revisa el cargo")
            let candidate = try XCTUnwrap(rejected.changes[0].duplicateCandidates?.first)
            XCTAssertEqual(candidate.id, 8)
            XCTAssertEqual(keys, [item.id.uuidString, independent.id.uuidString])
            reviewed = true
            try Outbox.update { try $0.resolveDuplicate(item.id, candidate: useExisting ? candidate : nil) }
            _ = try await engine.sync(with: client)
            XCTAssertTrue(try Outbox.read().changes.isEmpty)
            XCTAssertEqual(keys, [item.id.uuidString, independent.id.uuidString, item.id.uuidString])
        }
    }

    func testLocalExpenseIsDeliveredBeforeLinkingProjectPayment() async throws {
        var remote = try project(); remote.saved_item_id = 7
        remote.items[0].payments = [remote.items[0].payments[0]]
        remote.items[0].payments[0].card_id = 7; remote.items[0].payments[0].amount_c = 12000
        var snapshot = remote; snapshot.items = []
        var capture = MovementInput(); capture.card_id = 7; capture.description = "Atajo sin conexión"
        capture.amount_c = 12000; capture.date = "2026-11-02"
        let movement = PendingChange(kind: .movement(capture, id: nil, revision: nil))
        var payment = ProjectPaymentInput(); payment.method = "tarjeta"; payment.card_id = 7
        payment.amount_c = 12000; payment.movement_id = movement.localID
        var input = ProjectItemInput(); input.description = "Hotel"; input.date = capture.date; input.payments = [payment]; input.on_duplicate = "ask"
        let item = PendingChange(kind: .projectItem(input, projectID: 1, itemID: nil))
        try Outbox.update { $0.snapshot.projects = [snapshot]; $0.changes = [item, movement] }
        var routes: [String] = []
        SyncProtocol.handler = { request in
            let path = request.url!.path
            if path == "/login" { return (200, Data()) }
            routes.append(path)
            if path == "/api/v1/movements" {
                XCTAssertEqual(request.value(forHTTPHeaderField: "Idempotency-Key"), movement.id.uuidString)
                return (201, Data(#"{"id":81,"card_id":7,"card_alias":"Oro","kind":"gasto","description":"Atajo sin conexión","amount_c":12000,"date":"2026-11-02","status":"confirmado","revision":1}"#.utf8))
            }
            XCTAssertEqual(path, "/api/v1/projects/1/items")
            let body = try XCTUnwrap(JSONSerialization.jsonObject(with: Self.body(request)) as? [String: Any])
            XCTAssertEqual((body["payments"] as? [[String: Any]])?.first?["movement_id"] as? Int, 81)
            XCTAssertEqual(request.value(forHTTPHeaderField: "Idempotency-Key"), item.id.uuidString)
            return (201, try JSONEncoder().encode(remote))
        }
        _ = try await SyncEngine().sync(with: client)
        let contents = try Outbox.read()
        XCTAssertEqual(routes, ["/api/v1/movements", "/api/v1/projects/1/items"])
        XCTAssertTrue(contents.changes.isEmpty)
        XCTAssertEqual(contents.snapshot.expenses.first?.project_id, 1)
        XCTAssertEqual(contents.snapshot.projects[0].items[0].payments[0].movement_id, 81)
        XCTAssertEqual(contents.snapshot.projects[0].items[0].payments[0].existing_movement, true)
    }

    private static func body(_ request: URLRequest) -> Data {
        if let data = request.httpBody { return data }
        guard let stream = request.httpBodyStream else { return Data() }
        stream.open(); defer { stream.close() }
        var data = Data(), buffer = [UInt8](repeating: 0, count: 1024)
        while stream.hasBytesAvailable {
            let count = stream.read(&buffer, maxLength: buffer.count)
            if count <= 0 { break }; data.append(contentsOf: buffer.prefix(count))
        }
        return data
    }
}

private final class SyncProtocol: URLProtocol {
    static var handler: ((URLRequest) throws -> (Int, Data))?
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        do {
            let (status, data) = try Self.handler!(request)
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: nil)!, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data); client?.urlProtocolDidFinishLoading(self)
        } catch { client?.urlProtocol(self, didFailWithError: error) }
    }
    override func stopLoading() {}
}
