import XCTest
@testable import OrganizadorCore

final class CoreTests: XCTestCase {
    func testMoneyUsesExactCents() throws {
        XCTAssertEqual(try Money.cents(from: "125.50"), 12550)
        XCTAssertEqual(try Money.cents(from: " 0,01 "), 1)
        XCTAssertEqual(try Money.cents(from: "12.3"), 1230)
        XCTAssertEqual(Money.input(1001), "10.01")
        XCTAssertEqual(Money.input(-299), "-2.99")
        XCTAssertEqual(try Money.cents(from: "10000000000.00"), 1_000_000_000_000)
        for invalid in ["1.234", "-1", "0", "NaN", "1,234.50", "1e3", "", "10000000000.01"] {
            XCTAssertThrowsError(try Money.cents(from: invalid), invalid)
        }
    }

    func testServerRequiresHTTPSAndNoEmbeddedCredentials() throws {
        XCTAssertEqual(try ServerAddress.parse(" https://servidor.example.ts.net/ ").host, "servidor.example.ts.net")
        for invalid in ["http://servidor", "https://user:secret@servidor", "https://servidor/login", "https://servidor?token=abc", "", "file:///etc/passwd"] {
            XCTAssertThrowsError(try ServerAddress.parse(invalid), invalid)
        }
    }

    func testCalendarDatesDoNotTurnIntoUTCTimestamps() throws {
        let date = try XCTUnwrap(CalendarDate.date("2028-02-29"))
        XCTAssertEqual(CalendarDate.string(date), "2028-02-29")
        XCTAssertNil(CalendarDate.date("2027-02-29"))
    }

    func testLocalHTTPRequiresExplicitOptInAndLoopbackWithPort() throws {
        for address in ["http://127.0.0.1:8410", "http://localhost:8410/"] {
            XCTAssertThrowsError(try ServerAddress.parse(address))
            XCTAssertEqual(try ServerAddress.parse(address, allowLocalHTTP: true).scheme, "http")
        }
        for address in ["http://servidor:8410", "http://192.0.2.2:8410", "http://localhost.example:8410",
                        "http://localhost", "http://127.0.0.1:0", "http://localhost:65536",
                        "http://user:secret@localhost:8410", "http://localhost:8410/login",
                        "http://localhost:8410?token=abc", "http://localhost:8410#fragment"] {
            XCTAssertThrowsError(try ServerAddress.parse(address, allowLocalHTTP: true), address)
        }
        XCTAssertEqual(try ServerAddress.parse("https://servidor", allowLocalHTTP: true).scheme, "https")
    }

    func testDecodesAssistantContractFixture() throws {
        let data = try Data(contentsOf: XCTUnwrap(Bundle.module.url(forResource: "assistant", withExtension: "json")))
        let reply = try JSONDecoder().decode(AssistantReply.self, from: data)
        XCTAssertEqual(reply.draft_id, 13)
        XCTAssertEqual(reply.kind, "acciones")
        XCTAssertTrue(reply.ready)
        XCTAssertFalse(reply.missing_card)
        XCTAssertEqual(reply.actions.count, 1)
        let action = try XCTUnwrap(reply.actions.first)
        XCTAssertEqual(action.type, "msi")
        XCTAssertEqual(action.card_id, 3)
        XCTAssertEqual(action.card_alias, "Oro")
        XCTAssertEqual(action.description, "Almacén Sol de Tinta")
        XCTAssertEqual(action.amount_c, 600_000)
        XCTAssertEqual(action.date, "2026-10-12")
        XCTAssertEqual(action.status, "activo")
        XCTAssertEqual(action.installments, 6)
        XCTAssertEqual(action.installment_c, 100_000)
        XCTAssertNil(action.category)
        XCTAssertNil(action.payment_type)
        XCTAssertTrue(action.missing.isEmpty)
        XCTAssertTrue(action.ready)
    }

    func testDecodesAssistantResponsesGeneratedByFlask() throws {
        func fixture(_ name: String) throws -> Data {
            try Data(contentsOf: XCTUnwrap(Bundle.module.url(forResource: name, withExtension: "json")))
        }
        let reply = try JSONDecoder().decode(AssistantReply.self, from: fixture("assistant_interpret"))
        XCTAssertNotNil(reply.draft_id)
        XCTAssertEqual(reply.actions.first?.type, "msi")
        XCTAssertEqual(reply.actions.first?.installment_c, 100_000)
        let confirmation = try JSONDecoder().decode(AssistantConfirmation.self, from: fixture("assistant_confirm"))
        XCTAssertEqual(confirmation.created.first?.type, "msi")
        XCTAssertTrue(confirmation.message.hasPrefix("Listo"))
    }

    func testAssistantRequestEncodingKeepsRequiredTextAndCorrection() throws {
        let encoder = JSONEncoder()
        let initial = try JSONSerialization.jsonObject(with: encoder.encode(AssistantRequest(text: "¿Cuánto debo?"))) as? [String: Any]
        XCTAssertEqual(initial?.count, 1)
        XCTAssertEqual(initial?["text"] as? String, "¿Cuánto debo?")
        let correction = try JSONSerialization.jsonObject(with: encoder.encode(AssistantRequest(text: "No, con la Cuarzo", previous_draft_id: 12))) as? [String: Any]
        XCTAssertEqual(correction?.count, 2)
        XCTAssertEqual(correction?["text"] as? String, "No, con la Cuarzo")
        XCTAssertEqual(correction?["previous_draft_id"] as? Int, 12)
        let emptyConfirmation = try JSONSerialization.jsonObject(with: encoder.encode(AssistantConfirmInput())) as? [String: Any]
        XCTAssertEqual(emptyConfirmation?.count, 0)
    }

    func testAssistantAcceptsNullableActionsAndNonDraftReplies() throws {
        let data = Data(#"{"draft_id":14,"kind":"acciones","message":"¿Con qué tarjeta?","ready":false,"missing_card":true,"actions":[{"type":"gasto","summary":"Gasto de $350","card_id":null,"card_alias":null,"description":"Tienda Trébol","amount_c":35000,"date":"2026-10-12","status":"confirmado","category":null,"payment_type":null,"installments":null,"installment_c":null,"missing":["tarjeta"],"ready":false}]}"#.utf8)
        let reply = try JSONDecoder().decode(AssistantReply.self, from: data)
        XCTAssertFalse(reply.ready)
        XCTAssertTrue(reply.missing_card)
        XCTAssertNil(reply.actions.first?.card_id)
        XCTAssertNil(reply.actions.first?.installments)
        XCTAssertEqual(reply.actions.first?.missing, ["tarjeta"])
        for kind in ["respuesta", "aclaracion"] {
            let data = Data("{\"draft_id\":null,\"kind\":\"\(kind)\",\"message\":\"Consulta\",\"ready\":false,\"missing_card\":false,\"actions\":[]}".utf8)
            let reply = try JSONDecoder().decode(AssistantReply.self, from: data)
            XCTAssertNil(reply.draft_id)
            XCTAssertTrue(reply.actions.isEmpty)
        }
    }

    func testInterpretUsesAuthenticatedPostAndLongerTimeout() async throws {
        let fixture = try Data(contentsOf: XCTUnwrap(Bundle.module.url(forResource: "assistant", withExtension: "json")))
        StubProtocol.handler = { request in
            XCTAssertEqual(request.url?.path, "/api/v1/assistant/interpret")
            XCTAssertEqual(request.httpMethod, "POST")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer test-token")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
            XCTAssertEqual(request.timeoutInterval, 60)
            let body = Self.requestBody(request)
            XCTAssertEqual(body["text"] as? String, "No, con la Oro")
            XCTAssertEqual(body["previous_draft_id"] as? Int, 12)
            return (200, fixture)
        }
        let reply = try await makeClient().interpret(text: "No, con la Oro", previousDraftID: 12)
        XCTAssertEqual(reply.draft_id, 13)
    }

    func testAssistantConfirmAndDiscardUseStableKeysAndContractBodies() async throws {
        let confirmID = UUID(), discardID = UUID()
        StubProtocol.handler = { request in
            XCTAssertEqual(request.httpMethod, "POST")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer test-token")
            XCTAssertEqual(request.timeoutInterval, 25)
            if request.url?.path == "/api/v1/assistant/drafts/13/confirm" {
                XCTAssertEqual(request.value(forHTTPHeaderField: "Idempotency-Key"), confirmID.uuidString)
                XCTAssertEqual(Self.requestBody(request)["card_id"] as? Int, 3)
                return (201, Data(#"{"message":"Listo: guardé el plan MSI de $6,000.00 en Oro.","created":[{"type":"msi","id":41}]}"#.utf8))
            }
            XCTAssertEqual(request.url?.path, "/api/v1/assistant/drafts/14/discard")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Idempotency-Key"), discardID.uuidString)
            XCTAssertTrue(Self.requestBody(request).isEmpty)
            return (200, Data(#"{"ok":true}"#.utf8))
        }
        let client = makeClient()
        for _ in 0..<2 {
            let confirmation = try await client.confirmDraft(13, cardID: 3, requestID: confirmID)
            XCTAssertEqual(confirmation.created.first?.type, "msi")
            XCTAssertEqual(confirmation.created.first?.id, 41)
            try await client.discardDraft(14, requestID: discardID)
        }
    }

    func testAssistantUnavailablePreservesServerMessage() async throws {
        StubProtocol.handler = { _ in (503, Data(#"{"error":{"code":"ai_unavailable","message":"Gemini no está disponible."}}"#.utf8)) }
        do { let _ = try await makeClient().interpret(text: "¿Cuánto debo?"); XCTFail("Expected server error") }
        catch { XCTAssertEqual(error as? APIError, .server("Gemini no está disponible.")) }
    }

    func testCardSupportsUnknownLimit() throws {
        let card = try JSONDecoder().decode(Card.self, from: Data(Self.cardJSON.utf8))
        XCTAssertNil(card.credit_limit_c)
        XCTAssertNil(card.summary?.available_c)
        XCTAssertEqual(card.revision, 3)
        XCTAssertTrue(card.active)
    }

    func testDecodesActualFlaskResponses() throws {
        func fixture(_ name: String) throws -> Data {
            try Data(contentsOf: XCTUnwrap(Bundle.module.url(forResource: name, withExtension: "json")))
        }
        let dashboard = try JSONDecoder().decode(Dashboard.self, from: fixture("dashboard"))
        let cards = try JSONDecoder().decode([Card].self, from: fixture("cards"))
        let movements = try JSONDecoder().decode(MovementPage.self, from: fixture("movements"))
        XCTAssertEqual(dashboard.totals.committed_c, 12_550)
        XCTAssertEqual(cards.count, 1)
        XCTAssertEqual(cards.first?.summary?.available_c, 87_450)
        XCTAssertEqual(movements.items.first?.amount_c, 12_550)
    }

    func testUpdateSendsVersionAndStableIdempotencyKey() async throws {
        let id = UUID()
        StubProtocol.handler = { request in
            XCTAssertEqual(request.url?.path, "/api/v1/cards/7")
            XCTAssertEqual(request.httpMethod, "PATCH")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer test-token")
            XCTAssertEqual(request.value(forHTTPHeaderField: "If-Match"), "\"2\"")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Idempotency-Key"), id.uuidString)
            return (200, Data(Self.cardJSON.utf8))
        }
        let client = makeClient()
        var input = CardInput(); input.alias = "Personal"; input.issuer = "Banco"
        let first = try await client.saveCard(input, id: 7, revision: 2, requestID: id)
        let retry = try await client.saveCard(input, id: 7, revision: 2, requestID: id)
        XCTAssertEqual(first, retry)
    }

    func testConflictIsNotReportedAsSuccessfulSave() async throws {
        StubProtocol.handler = { _ in (409, Data(#"{"error":{"code":"stale_record","message":"El registro cambió."}}"#.utf8)) }
        do {
            let _ = try await makeClient().saveCard(CardInput(), id: 7, revision: 1, requestID: UUID())
            XCTFail("The stale update must fail")
        } catch { XCTAssertEqual(error as? APIError, .conflict("El registro cambió.")) }
    }

    func testHTMLLoginRedirectCannotDecodeAsDashboard() async throws {
        StubProtocol.handler = { _ in (200, Data("<html>Login</html>".utf8)) }
        do { let _ = try await makeClient().dashboard(); XCTFail("Expected incompatible response") }
        catch { XCTAssertEqual(error as? APIError, .incompatible) }
    }

    func testProjectContractAndItemEncoding() throws {
        let project = try JSONDecoder().decode(Project.self, from: Data(Self.projectJSON.utf8))
        XCTAssertEqual(project.name, "Viaje a Puerto Lucero")
        XCTAssertNil(project.end_date)
        XCTAssertEqual(project.people.first?.name, "Persona A")
        XCTAssertEqual(project.items.first?.split, [0, 3])
        XCTAssertEqual(project.items.first?.payments.first?.card_alias, "Oro")
        XCTAssertEqual(project.items.first?.has_receipt, true)
        XCTAssertEqual(project.summary.by_card.first?.amount_c, 25500)
        XCTAssertEqual(project.summary.by_category.first?.name, "Hotel")
        XCTAssertEqual(project.summary.balances.first?.net_c, -12750)
        XCTAssertEqual(project.settlements.first?.amount_c, 5000)
        var input = ProjectItemInput()
        input.description = "Hospedaje"; input.date = "2026-11-02"; input.split = [0, 3]
        var payment = ProjectPaymentInput()
        payment.method = "tarjeta"; payment.amount_c = 25500; payment.card_id = 2
        input.payments = [payment]
        let data = try JSONEncoder().encode(input)
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(body["split"] as? [Int], [0, 3])
        let payments = try XCTUnwrap(body["payments"] as? [[String: Any]])
        XCTAssertEqual(payments.first?["amount_c"] as? Int, 25500)
        XCTAssertEqual(payments.first?["card_id"] as? Int, 2)
        XCTAssertNil(payments.first?["person_id"])
    }

    func testStatementAndLegacyAssistantReplies() throws {
        let data = Data(#"{"draft_id":15,"kind":"acciones","message":"Revisa el estado de cuenta","ready":true,"missing_card":false,"actions":[{"type":"estado_cuenta","summary":"Estado de cuenta","project_name":null,"missing":[],"ready":true,"statement":{"cut_date":"2026-10-15","due_date":"2026-11-04","balance_c":845000,"pay_no_interest_c":845000,"min_payment_c":42000,"n_txns":23,"n_new":18,"n_matched":4,"n_review":1}}]}"#.utf8)
        let reply = try JSONDecoder().decode(AssistantReply.self, from: data)
        XCTAssertEqual(reply.actions.first?.statement?.due_date, "2026-11-04")
        XCTAssertEqual(reply.actions.first?.statement?.n_review, 1)
        let counters = Data(#"{"n_txns":0,"n_new":0,"n_matched":0,"n_review":0}"#.utf8)
        XCTAssertNil(try JSONDecoder().decode(StatementPreview.self, from: counters).balance_c)
        let legacy = try Data(contentsOf: XCTUnwrap(Bundle.module.url(forResource: "assistant", withExtension: "json")))
        let old = try JSONDecoder().decode(AssistantReply.self, from: legacy)
        XCTAssertNil(old.actions.first?.project_name)
        XCTAssertNil(old.actions.first?.statement)
        let confirmation = try JSONDecoder().decode(AssistantConfirmation.self, from: Data(#"{"message":"Listo","created":[],"review_path":"/documentos/12"}"#.utf8))
        XCTAssertEqual(confirmation.review_path, "/documentos/12")
        XCTAssertNil(try JSONDecoder().decode(AssistantConfirmation.self, from: Data(#"{"message":"Listo","created":[]}"#.utf8)).review_path)
    }

    func testProjectEditCanClearOptionalFields() throws {
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(ProjectInput())) as? [String: Any])
        for field in ["start_date", "end_date", "budget_c", "notes"] { XCTAssertTrue(body[field] is NSNull, field) }
        XCTAssertNil(body["people"])
    }

    func testBinaryUploadsAndAuthenticatedReceiptDownload() async throws {
        let bytes = Data([0xff, 0xd8, 0x00, 0xff, 0xd9])
        StubProtocol.handler = { request in
            XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer test-token")
            if request.url?.path == "/api/v1/assistant/statement" {
                XCTAssertEqual(request.httpMethod, "POST")
                XCTAssertEqual(request.timeoutInterval, 120)
                XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/pdf")
                XCTAssertEqual(Self.requestData(request), bytes)
                let query = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?.queryItems
                XCTAssertEqual(query?.first { $0.name == "filename" }?.value, "corte #1 & oro.pdf")
                XCTAssertEqual(query?.first { $0.name == "card_id" }?.value, "2")
                return (200, Data(#"{"kind":"respuesta","message":"Listo","ready":false,"missing_card":false,"actions":[]}"#.utf8))
            }
            XCTAssertEqual(request.url?.path, "/api/v1/projects/1/items/7/receipt")
            if request.httpMethod == "PUT" {
                XCTAssertEqual(request.timeoutInterval, 60)
                XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "image/jpeg")
                XCTAssertEqual(Self.requestData(request), bytes)
                return (200, Data(Self.projectJSON.utf8))
            }
            XCTAssertEqual(request.httpMethod, "GET")
            return (200, bytes)
        }
        let client = makeClient()
        _ = try await client.uploadReceipt(projectID: 1, itemID: 7, jpeg: bytes)
        let receipt = try await client.receiptData(projectID: 1, itemID: 7)
        XCTAssertEqual(receipt, bytes)
        _ = try await client.readStatement(data: bytes, contentType: "application/pdf", filename: "corte #1 & oro.pdf", cardID: 2)
    }

    func testProjectEndpointsUseStableKeysAndNoRevisionHeader() async throws {
        let id = UUID()
        var seen: [String] = []
        StubProtocol.handler = { request in
            let route = "\(request.httpMethod ?? "") \(request.url?.path ?? "")"
            seen.append(route)
            XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer test-token")
            XCTAssertNil(request.value(forHTTPHeaderField: "If-Match"))
            if request.httpMethod != "GET" {
                XCTAssertEqual(request.value(forHTTPHeaderField: "Idempotency-Key"), id.uuidString)
            }
            if route == "GET /api/v1/projects" { return (200, Data("{\"items\":[\(Self.projectJSON)]}".utf8)) }
            if route == "DELETE /api/v1/projects/1" { return (200, Data(#"{"ok":true}"#.utf8)) }
            if route == "PATCH /api/v1/projects/1" { XCTAssertNil(Self.requestBody(request)["people"]) }
            if route == "POST /api/v1/projects/1/settlements" { XCTAssertEqual(Self.requestBody(request)["amount_c"] as? Int, -5000) }
            return (200, Data(Self.projectJSON.utf8))
        }
        let client = makeClient()
        let projects = try await client.projects()
        XCTAssertEqual(projects.first?.id, 1)
        _ = try await client.project(1)
        var project = ProjectInput(); project.name = "Viaje"
        _ = try await client.saveProject(project, id: nil, requestID: id)
        _ = try await client.saveProject(project, id: 1, requestID: id)
        _ = try await client.addProjectPerson(projectID: 1, name: "Persona A", requestID: id)
        _ = try await client.deleteProjectPerson(projectID: 1, personID: 3, requestID: id)
        _ = try await client.saveProjectItem(ProjectItemInput(), projectID: 1, itemID: nil, requestID: id)
        _ = try await client.saveProjectItem(ProjectItemInput(), projectID: 1, itemID: 7, requestID: id)
        _ = try await client.deleteProjectItem(projectID: 1, itemID: 7, requestID: id)
        var settlement = SettlementInput(); settlement.person_id = 3; settlement.amount_c = -5000; settlement.date = "2026-11-05"
        _ = try await client.addSettlement(settlement, projectID: 1, requestID: id)
        _ = try await client.deleteSettlement(projectID: 1, settlementID: 2, requestID: id)
        try await client.deleteProject(1, requestID: id)
        XCTAssertEqual(seen, ["GET /api/v1/projects", "GET /api/v1/projects/1", "POST /api/v1/projects", "PATCH /api/v1/projects/1",
                              "POST /api/v1/projects/1/people", "DELETE /api/v1/projects/1/people/3", "POST /api/v1/projects/1/items",
                              "PATCH /api/v1/projects/1/items/7", "DELETE /api/v1/projects/1/items/7", "POST /api/v1/projects/1/settlements",
                              "DELETE /api/v1/projects/1/settlements/2", "DELETE /api/v1/projects/1"])
    }

    static let projectJSON = #"""
{
  "id": 1, "name": "Viaje a Puerto Lucero", "start_date": "2026-11-01", "end_date": null,
  "budget_c": 500000, "status": "activo", "notes": null,
  "people": [{"id": 3, "name": "Persona A"}],
  "items": [{
    "id": 7, "description": "Hospedaje", "date": "2026-11-02", "category": "Hotel", "notes": null,
    "split": [0, 3], "has_receipt": true, "total_c": 35500,
    "payments": [
      {"id": 1, "method": "tarjeta", "amount_c": 25500, "card_id": 2, "card_alias": "Oro", "person_id": null, "person_name": null},
      {"id": 2, "method": "efectivo", "amount_c": 10000, "card_id": null, "card_alias": null, "person_id": null, "person_name": null}
    ]
  }],
  "settlements": [{"id": 1, "person_id": 3, "name": "Persona A", "amount_c": 5000, "date": "2026-11-05", "notes": null}],
  "summary": {
    "total_c": 35500, "paid_by_me_c": 35500, "my_share_c": 17750, "budget_left_c": 482250,
    "cash_c": 10000, "others_c": 0,
    "by_card": [{"name": "Oro", "amount_c": 25500}],
    "by_category": [{"name": "Hotel", "amount_c": 35500}],
    "balances": [{"person_id": 3, "name": "Persona A", "paid_c": 0, "share_c": 17750, "settled_c": 5000, "net_c": -12750}]
  }
}
"""#

    private func makeClient() -> APIClient {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubProtocol.self]
        return APIClient(baseURL: URL(string: "https://servidor.example.ts.net")!, token: "test-token", session: URLSession(configuration: configuration))
    }

    private static func requestData(_ request: URLRequest) -> Data {
        var data = request.httpBody ?? Data()
        if data.isEmpty, let stream = request.httpBodyStream {
            stream.open()
            defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 1024)
            while stream.hasBytesAvailable {
                let count = stream.read(&buffer, maxLength: buffer.count)
                if count <= 0 { break }
                data.append(contentsOf: buffer.prefix(count))
            }
        }
        return data
    }

    private static func requestBody(_ request: URLRequest) -> [String: Any] {
        do { return try XCTUnwrap(JSONSerialization.jsonObject(with: requestData(request)) as? [String: Any]) }
        catch { XCTFail("Expected JSON request body: \(error)"); return [:] }
    }

    static let cardJSON = ##"{"id":7,"alias":"Personal","issuer":"Banco","network":null,"last4":null,"credit_limit_c":null,"cut_rule":"day","cut_day":12,"due_rule":"day","due_value":28,"active":true,"currency":"MXN","color":"#0F766E","notes":null,"benefits":null,"revision":3,"summary":{"regular_c":12550,"committed_c":12550,"available_c":null,"msi_pending_c":0,"scheduled_c":0,"utilization_percent":null},"next_cut":"2026-10-12","next_due":"2026-09-28"}"##
}

private final class StubProtocol: URLProtocol {
    static var handler: ((URLRequest) -> (Int, Data))?
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        guard let handler = Self.handler else { return }
        let (status, data) = handler(request)
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

final class OutboxTests: XCTestCase {
    func testPendingChangesSurviveDiskRoundTripInOrder() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        Outbox.file = LocalFile("outbox.json", directory: dir)
        XCTAssertTrue(Outbox.load().changes.isEmpty)

        var expense = MovementInput(); expense.description = "Gasolina"; expense.amount_c = 25000
        var card = CardInput(); card.alias = "Luz"
        let first = PendingChange(kind: .movement(expense, id: nil, revision: nil))
        let second = PendingChange(kind: .card(card, id: 7, revision: 3))
        try Outbox.update { $0.changes += [first, second]; $0.assistant.append("pagué 1500 a la Luz") }

        let loaded = Outbox.load()
        XCTAssertEqual(Array(loaded.changes.prefix(2)).map(\.id), [first.id, second.id])
        XCTAssertEqual(loaded.changes[0].movementKind, "gasto")
        XCTAssertTrue(loaded.changes[1].isCard)
        XCTAssertEqual(loaded.changes[1].title, "Edición: Luz")
        guard case .card(_, let id, let revision) = loaded.changes[1].kind else { return XCTFail() }
        XCTAssertEqual(id, 7); XCTAssertEqual(revision, 3)
        XCTAssertEqual(loaded.changes.last?.assistantText, "pagué 1500 a la Luz")

        try Outbox.update { $0.changes.removeAll { $0.id == first.id } }
        XCTAssertEqual(Outbox.load().changes.first?.id, second.id)
    }
}
