import SwiftUI
import Security
import Network

struct Credentials: Codable {
    let server: String
    let token: String
}

enum SecureSession {
    private static let service = "com.example.organizador.session"
    private static var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service, kSecAttrAccount as String: "owner"]
    }
    static func load() -> Credentials? {
        var values = query
        values[kSecReturnData as String] = true
        values[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        guard SecItemCopyMatching(values as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data else { return nil }
        return try? JSONDecoder().decode(Credentials.self, from: data)
    }
    static func save(_ credentials: Credentials) throws {
        let data = try JSONEncoder().encode(credentials)
        let updates = [kSecValueData as String: data,
                       kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly] as [String: Any]
        var status = SecItemUpdate(query as CFDictionary, updates as CFDictionary)
        if status == errSecItemNotFound {
            status = SecItemAdd(query.merging(updates) { _, new in new } as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw APIError.server("No se pudo guardar la sesión en el llavero del iPhone.") }
    }
    static func clear() { SecItemDelete(query as CFDictionary) }
    static func serverURL(_ raw: String) throws -> URL {
        #if DEBUG
        return try ServerAddress.parse(raw, allowLocalHTTP: true)
        #else
        return try ServerAddress.parse(raw)
        #endif
    }
    static func storedClient() -> APIClient? {
        guard let saved = load(), let url = try? serverURL(saved.server) else { return nil }
        return APIClient(baseURL: url, token: saved.token)
    }
}

@MainActor
final class AppState: ObservableObject {
    @Published var isLoggedIn = false
    @Published var dashboard: Dashboard?
    @Published var cards: [Card] = []
    @Published var expenses: [Movement] = []
    @Published var payments: [Movement] = []
    @Published var projects: [Project] = []
    @Published var expenseCursor: Int?
    @Published var paymentCursor: Int?
    @Published var isLoading = false
    @Published var errorMessage: String?
    @Published var lastUpdated: Date?
    @Published var loginMessage: String?
    @Published var serverReachable = false
    @Published var pending: [PendingChange] = []
    @Published var assistantResults: [AssistantResult] = []
    @Published var isSyncing = false
    @Published var lastSyncedAt: Date?
    private(set) var client: APIClient?
    private(set) var contents = OutboxContents()
    private let monitor = NWPathMonitor()
    private var outboxObserver: NSObjectProtocol?
    private var retryTimer: Task<Void, Never>?
    var server: String { client?.baseURL.absoluteString ?? "" }
    var pendingAssistant: [PendingChange] { pending.filter(\.isAssistant) }

    init() {
        client = SecureSession.storedClient()
        isLoggedIn = client != nil
        if let client {
            do { try Outbox.claim(server: client.baseURL.absoluteString) }
            catch { self.client = nil; isLoggedIn = false; loginMessage = error.localizedDescription }
            if let saved = SecureSession.load() { try? SecureSession.save(saved) }
        }
        reloadOutbox()
        outboxObserver = NotificationCenter.default.addObserver(forName: .outboxDidChange, object: nil, queue: nil) { [weak self] _ in
            Task { @MainActor in self?.reloadOutbox() }
        }
        monitor.pathUpdateHandler = { [weak self] _ in
            Task { @MainActor in
                guard let self, self.isLoggedIn else { return }
                await self.synchronize()
            }
        }
        monitor.start(queue: DispatchQueue(label: "organizador.network"))
    }

    func login(server: String, password: String) async throws {
        let url = try SecureSession.serverURL(server)
        let saved = try Outbox.read()
        if let owner = saved.owner, owner != Outbox.serverIdentity(url.absoluteString), !saved.changes.isEmpty {
            throw APIError.validation("Hay cambios guardados para otro servidor. Inicia sesión en ese servidor para sincronizarlos primero.")
        }
        let result = try await APIClient(baseURL: url).login(password: password, deviceName: "iPhone")
        try Outbox.claim(server: url.absoluteString)
        try SecureSession.save(Credentials(server: url.absoluteString, token: result.token))
        UserDefaults.standard.set(url.absoluteString, forKey: "serverURL")
        client = APIClient(baseURL: url, token: result.token)
        loginMessage = nil; isLoggedIn = true
        await synchronize()
    }

    func logout() async {
        do { try await client?.shortTimeout().logout(); loginMessage = nil }
        catch { loginMessage = "Sesión cerrada en este iPhone. El servidor no respondió para revocar el acceso; el token caducará automáticamente." }
        clearSession()
    }

    private func clearSession() {
        SecureSession.clear(); client = nil; isLoggedIn = false; serverReachable = false
        retryTimer?.cancel(); retryTimer = nil
        // La cola, los archivos y el snapshot permanecen en el iPhone al vencer o cerrar la sesión.
    }

    func report(_ error: Error) {
        if error is CancellationError { return }
        if error as? APIError == .unauthorized {
            clearSession(); loginMessage = error.localizedDescription
        } else if error as? APIError == .connection {
            serverReachable = false; errorMessage = nil
        } else { errorMessage = error.localizedDescription }
    }

    func setActive(_ active: Bool) {
        retryTimer?.cancel(); retryTimer = nil
        if active {
            reloadOutbox()
            retryTimer = Task { [weak self] in
                while !Task.isCancelled {
                    do { try await Task.sleep(for: .seconds(60)) } catch { return }
                    guard let self, self.isLoggedIn else { continue }
                    self.reloadOutbox()
                    if !self.pending.isEmpty || !self.serverReachable { await self.synchronize() }
                }
            }
            Task { await synchronize() }
        } else { BackgroundSync.scheduleIfNeeded() }
    }

    func synchronize() async {
        reloadOutbox()
        guard let client, isLoggedIn, !isSyncing else { return }
        isSyncing = true
        defer { isSyncing = false; reloadOutbox() }
        do {
            let result = try await SyncEngine.shared.sync(with: client)
            if let reachable = result.reachable {
                serverReachable = reachable
                if !reachable { errorMessage = nil }
            }
            reloadOutbox()
            if serverReachable { await download(client) }
        } catch { report(error) }
    }

    func refresh() async {
        guard let client, !isLoading, !isSyncing else { return }
        serverReachable = await client.isReachable()
        guard serverReachable else { errorMessage = nil; return }
        await download(client)
    }

    private func download(_ client: APIClient) async {
        guard !isLoading else { return }
        isLoading = true; defer { isLoading = false }
        do {
            async let summary = client.dashboard()
            async let allCards = client.cards()
            async let expensePage = client.movements(kind: "gasto")
            async let paymentPage = client.movements(kind: "pago")
            async let allProjects = client.projects()
            let (d, c, e, p, projects) = try await (summary, allCards, expensePage, paymentPage, allProjects)
            guard isLoggedIn, self.client?.token == client.token else { return }
            try Outbox.update { contents in
                var snapshot = OfflineSnapshot(dashboard: d, cards: c, expenses: e.items, payments: p.items, updatedAt: Date(),
                                               projects: contents.snapshot.projects.filter { old in projects.contains { $0.id == old.id } })
                for project in projects { snapshot.store(project) }
                contents.snapshot = snapshot
                contents.lastSyncedAt = Date()
            }
            expenseCursor = e.next_cursor; paymentCursor = p.next_cursor
            errorMessage = nil; serverReachable = true; reloadOutbox()
        } catch { report(error) }
    }

    func loadMore(kind: String) async {
        guard let client, let cursor = kind == "gasto" ? expenseCursor : paymentCursor else { return }
        do {
            let page = try await client.shortTimeout(5).movements(kind: kind, cursor: cursor)
            try Outbox.update { contents in
                if kind == "gasto" {
                    let ids = Set(contents.snapshot.expenses.map(\.id))
                    contents.snapshot.expenses += page.items.filter { !ids.contains($0.id) }
                } else {
                    let ids = Set(contents.snapshot.payments.map(\.id))
                    contents.snapshot.payments += page.items.filter { !ids.contains($0.id) }
                }
                for project in contents.snapshot.projects { contents.snapshot.store(project) }
            }
            if kind == "gasto" { expenseCursor = page.next_cursor } else { paymentCursor = page.next_cursor }
            reloadOutbox()
        } catch { report(error) }
    }

    func saveCard(_ input: CardInput, existing: Card?, requestID: UUID) async throws {
        guard !input.alias.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !input.issuer.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { throw APIError.validation("Escribe el nombre y el banco de la tarjeta.") }
        try enqueue(PendingChange(id: requestID, kind: .card(input, id: existing?.id, revision: existing?.revision)))
    }

    func saveMovement(_ input: MovementInput, existing: Movement?, requestID: UUID) async throws {
        guard input.amount_c > 0, !input.description.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              cards.contains(where: { $0.id == contents.resolve(input.card_id) }) else { throw APIError.validation("Revisa la tarjeta, la descripción y el importe del movimiento.") }
        try enqueue(PendingChange(id: requestID, kind: .movement(input, id: existing?.id, revision: existing?.revision)))
    }

    func loadProjects() async throws { await refresh() }
    func loadProject(_ id: Int) async throws { if contents.resolve(id) > 0 { await refresh() } }
    func resolve(_ id: Int) -> Int { contents.resolve(id) }
    func projectPending(_ id: Int, itemID: Int? = nil) -> Bool { contents.isPending(projectID: id, itemID: itemID) }
    func localItemTotals(_ id: Int) -> (count: Int, amount: Int) { contents.localItemTotals(projectID: id) }

    @discardableResult
    func saveProject(_ input: ProjectInput, id: Int?, requestID: UUID) async throws -> Project {
        let change = PendingChange(id: requestID, kind: .project(input, id: id))
        try enqueue(change)
        guard let project = projects.first(where: { $0.id == resolve(id ?? change.localID) }) else { throw APIError.incompatible }
        return project
    }
    func deleteProject(_ id: Int, requestID: UUID) async throws { try enqueue(PendingChange(id: requestID, kind: .deleteProject(id))) }
    func addProjectPerson(projectID: Int, name: String, requestID: UUID) async throws {
        try enqueue(PendingChange(id: requestID, kind: .person(projectID: projectID, name: name)))
    }
    func deleteProjectPerson(projectID: Int, personID: Int, requestID: UUID) async throws {
        try enqueue(PendingChange(id: requestID, kind: .deletePerson(projectID: projectID, personID: personID)))
    }
    @discardableResult
    func saveProjectItem(_ input: ProjectItemInput, projectID: Int, itemID: Int?, requestID: UUID, jpeg: Data? = nil) async throws -> Project {
        guard client != nil else { throw APIError.unauthorized }
        let change = PendingChange(id: requestID, kind: .projectItem(input, projectID: projectID, itemID: itemID))
        var attachment: LocalAttachment?
        if let jpeg {
            guard jpeg.count <= 10 * 1024 * 1024 else { throw APIError.validation("El ticket debe pesar hasta 10 MB.") }
            attachment = try LocalAttachment.save(jpeg, contentType: "image/jpeg", filename: "ticket.jpg")
        }
        do {
            try Outbox.update { contents in
                var change = change; change.prepareForQueue(contents)
                if !contents.changes.contains(where: { $0.id == requestID }) { contents.changes.append(change) }
                if let attachment {
                    var receipt = PendingChange(kind: .receipt(attachment, projectID: projectID, itemID: itemID ?? change.localID))
                    receipt.prepareForQueue(contents); contents.changes.append(receipt)
                }
            }
        } catch { attachment?.delete(); throw error }
        didEnqueue()
        guard let project = projects.first(where: { $0.id == resolve(projectID) }) else { throw APIError.incompatible }
        return project
    }
    func deleteProjectItem(projectID: Int, itemID: Int, requestID: UUID) async throws {
        try enqueue(PendingChange(id: requestID, kind: .deleteProjectItem(projectID: projectID, itemID: itemID)))
    }
    func addSettlement(_ input: SettlementInput, projectID: Int, requestID: UUID) async throws {
        try enqueue(PendingChange(id: requestID, kind: .settlement(input, projectID: projectID)))
    }
    func deleteSettlement(projectID: Int, settlementID: Int, requestID: UUID) async throws {
        try enqueue(PendingChange(id: requestID, kind: .deleteSettlement(projectID: projectID, settlementID: settlementID)))
    }
    func receiptData(projectID: Int, itemID: Int) async throws -> Data {
        if let change = pending.last(where: { $0.projectID == resolve(projectID) && $0.itemID == resolve(itemID) && $0.attachment != nil }),
           let file = change.attachment { return try file.data() }
        guard let client else { throw APIError.unauthorized }
        return try await client.shortTimeout(5).receiptData(projectID: resolve(projectID), itemID: resolve(itemID))
    }

    func queueAssistant(_ text: String, previousDraftID: Int? = nil) throws {
        try enqueue(PendingChange(kind: .assistantText(text, previousDraftID: previousDraftID)))
    }
    func queueStatement(_ data: Data, contentType: String, filename: String) throws {
        let file = try LocalAttachment.save(data, contentType: contentType, filename: filename)
        do { try enqueue(PendingChange(kind: .statement(file, cardID: nil))) }
        catch { file.delete(); throw error }
    }
    func confirmDraft(_ id: Int, cardID: Int?) throws { try enqueue(PendingChange(kind: .confirmDraft(id, cardID: cardID))) }
    func discardDraft(_ id: Int) throws { try enqueue(PendingChange(kind: .discardDraft(id))) }
    func draftQueued(_ id: Int) -> Bool {
        pending.contains { change in
            switch change.kind { case .confirmDraft(let draft, _), .discardDraft(let draft): return draft == id; default: return false }
        }
    }
    func reloadOutbox() {
        do {
            contents = try Outbox.read()
            let snapshot = contents.projected
            dashboard = snapshot.dashboard; cards = snapshot.cards; expenses = snapshot.expenses; payments = snapshot.payments; projects = snapshot.projects
            lastUpdated = snapshot.updatedAt == .distantPast ? nil : snapshot.updatedAt
            pending = contents.changes; assistantResults = contents.results; lastSyncedAt = contents.lastSyncedAt
        } catch { errorMessage = "No se pudieron leer los datos guardados en el iPhone: \(error.localizedDescription)" }
    }
    private func enqueue(_ change: PendingChange) throws {
        guard client != nil else { throw APIError.unauthorized }
        try Outbox.enqueue(change); didEnqueue()
    }
    private func didEnqueue() {
        reloadOutbox(); BackgroundSync.scheduleIfNeeded()
        Task { await synchronize() }
    }
    func discardPending(_ change: PendingChange) {
        do {
            var attachment: LocalAttachment?
            try Outbox.update { attachment = $0.discard(change.id) }
            attachment?.delete(); reloadOutbox()
        } catch { report(error) }
    }
    func retryPending(_ change: PendingChange) {
        do {
            try Outbox.update { contents in
                if let i = contents.changes.firstIndex(where: { $0.id == change.id }) { contents.changes[i].error = nil }
            }
            didEnqueue()
        } catch { report(error) }
    }
    func resolveDuplicate(_ change: PendingChange, candidate: MovementCandidate?) {
        do {
            try Outbox.update { try $0.resolveDuplicate(change.id, candidate: candidate) }
            didEnqueue()
        } catch { report(error) }
    }
}
