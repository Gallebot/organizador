import Foundation

/// El UUID se conserva en cada reintento y viaja como Idempotency-Key.
public struct PendingChange: Codable, Identifiable, Sendable {
    public enum Kind: Codable, Sendable {
        case movement(MovementInput, id: Int?, revision: Int?)
        case card(CardInput, id: Int?, revision: Int?)
        case project(ProjectInput, id: Int?)
        case deleteProject(Int)
        case person(projectID: Int, name: String)
        case deletePerson(projectID: Int, personID: Int)
        case projectItem(ProjectItemInput, projectID: Int, itemID: Int?)
        case deleteProjectItem(projectID: Int, itemID: Int)
        case settlement(SettlementInput, projectID: Int)
        case deleteSettlement(projectID: Int, settlementID: Int)
        case receipt(LocalAttachment, projectID: Int, itemID: Int)
        case assistantText(String, previousDraftID: Int?)
        case statement(LocalAttachment, cardID: Int?)
        case confirmDraft(Int, cardID: Int?)
        case discardDraft(Int)
    }
    public let id: UUID
    public var kind: Kind
    public var error: String?
    public var duplicateCandidates: [MovementCandidate]?
    private var people: [Int]?

    public init(id: UUID = UUID(), kind: Kind) {
        self.id = id; self.kind = kind
        if case .project(let input, nil) = kind { people = (input.people ?? []).map { _ in Self.negativeID(UUID()) } }
    }
    private static func negativeID(_ uuid: UUID) -> Int {
        -Int(UInt64(uuid.uuidString.replacingOccurrences(of: "-", with: "").prefix(13), radix: 16)!) - 1
    }
    public var localID: Int { Self.negativeID(id) }
    public var personIDs: [Int] { people ?? [] }
    public var movementKind: String? { if case .movement(let input, _, _) = kind { return input.kind }; return nil }
    public var isCard: Bool { if case .card = kind { return true }; return false }
    public var assistantText: String? { if case .assistantText(let text, _) = kind { return text }; return nil }
    public var isAssistant: Bool {
        switch kind { case .assistantText, .statement, .confirmDraft, .discardDraft: return true; default: return false }
    }
    public var attachment: LocalAttachment? {
        switch kind { case .receipt(let file, _, _), .statement(let file, _): return file; default: return nil }
    }
    public var projectID: Int? {
        switch kind {
        case .project(_, let id): return id ?? localID
        case .deleteProject(let id): return id
        case .person(let id, _), .deletePerson(let id, _), .projectItem(_, let id, _), .deleteProjectItem(let id, _),
             .settlement(_, let id), .deleteSettlement(let id, _), .receipt(_, let id, _): return id
        default: return nil
        }
    }
    public var itemID: Int? {
        switch kind {
        case .projectItem(_, _, let id): return id ?? localID
        case .deleteProjectItem(_, let id), .receipt(_, _, let id): return id
        default: return nil
        }
    }
    public var title: String {
        switch kind {
        case .movement(let input, let id, _): return (id == nil ? "" : "Edición: ") + "\(input.description) · \(Money.format(input.amount_c))"
        case .card(let input, let id, _): return (id == nil ? "Nueva tarjeta: " : "Edición: ") + input.alias
        case .project(let input, _): return "Proyecto: " + input.name
        case .deleteProject: return "Eliminar proyecto"
        case .person(_, let name): return "Agregar a " + name
        case .deletePerson: return "Quitar persona"
        case .projectItem(let input, _, _): return "\(input.description) · \(Money.format(input.payments.reduce(0) { $0 + $1.amount_c }))"
        case .deleteProjectItem: return "Eliminar gasto de proyecto"
        case .settlement(let input, _): return "Reembolso · \(Money.format(input.amount_c))"
        case .deleteSettlement: return "Eliminar reembolso"
        case .receipt: return "Foto del ticket"
        case .assistantText(let text, _): return text
        case .statement(let file, _): return "Estado de cuenta: " + file.filename
        case .confirmDraft: return "Guardar borrador del asistente"
        case .discardDraft: return "Descartar borrador del asistente"
        }
    }
}

public struct AssistantResult: Codable, Identifiable, Sendable {
    public let id: UUID
    public var reply: AssistantReply?
    public var message: String
    public var reviewPath: String?
    public var resolved = false
    public init(id: UUID, reply: AssistantReply) { self.id = id; self.reply = reply; message = reply.message }
    public init(id: UUID, message: String, reviewPath: String? = nil) {
        self.id = id; self.message = message; self.reviewPath = reviewPath
    }
}

public struct OutboxContents: Codable, Sendable {
    public var changes: [PendingChange] = []
    // Se lee el formato anterior y se migra a la misma cola ordenada.
    public var assistant: [String] = []
    public var results: [AssistantResult] = []
    public var snapshot: OfflineSnapshot = .empty
    public var idMap: [String: Int] = [:]
    public var lastSyncedAt: Date?
    public var owner: String?
    public init() {}
    private enum CodingKeys: String, CodingKey { case changes, assistant, results, snapshot, idMap, lastSyncedAt, owner }
    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        changes = try values.decodeIfPresent([PendingChange].self, forKey: .changes) ?? []
        let legacy = try values.decodeIfPresent([String].self, forKey: .assistant) ?? []
        assistant = legacy
        changes += legacy.map { PendingChange(kind: .assistantText($0, previousDraftID: nil)) }
        results = try values.decodeIfPresent([AssistantResult].self, forKey: .results) ?? []
        snapshot = try values.decodeIfPresent(OfflineSnapshot.self, forKey: .snapshot) ?? OfflineSnapshot.file.load() ?? .empty
        idMap = try values.decodeIfPresent([String: Int].self, forKey: .idMap) ?? [:]
        lastSyncedAt = try values.decodeIfPresent(Date.self, forKey: .lastSyncedAt)
        owner = try values.decodeIfPresent(String.self, forKey: .owner)
    }
    public func resolve(_ id: Int) -> Int { idMap[String(id)] ?? id }
}

public struct LocalFile<Value: Codable> {
    public let url: URL
    public init(_ name: String, directory: URL? = nil) {
        let base = directory ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        url = base.appendingPathComponent(name)
    }
    public func read() throws -> Value? {
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        return try JSONDecoder().decode(Value.self, from: Data(contentsOf: url))
    }
    public func load() -> Value? { try? read() }
    public func write(_ value: Value) throws {
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try JSONEncoder().encode(value).write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
    public func save(_ value: Value) { try? write(value) }
    public func delete() { try? FileManager.default.removeItem(at: url) }
}

/// Acceso serial a disco, compartido por la app y los App Intents del mismo proceso.
public enum Outbox {
    public static var file = LocalFile<OutboxContents>("outbox.json")
    private static let lock = NSRecursiveLock()
    public static func read() throws -> OutboxContents {
        lock.lock(); defer { lock.unlock() }
        if var contents = try file.read() {
            if !contents.assistant.isEmpty {
                contents.assistant = []
                try file.write(contents) // Los UUID de los textos antiguos se asignan una sola vez.
            }
            return contents
        }
        var contents = OutboxContents(); contents.snapshot = OfflineSnapshot.file.load() ?? .empty
        return contents
    }
    public static func load() -> OutboxContents { (try? read()) ?? OutboxContents() }
    @discardableResult
    public static func update(_ change: (inout OutboxContents) throws -> Void) throws -> OutboxContents {
        lock.lock()
        var contents: OutboxContents
        do {
            contents = try read()
            try change(&contents)
            try file.write(contents)
        } catch { lock.unlock(); throw error }
        lock.unlock()
        NotificationCenter.default.post(name: .outboxDidChange, object: nil)
        return contents
    }
    /// Las direcciones aceptadas no tienen ruta; una barra final o mayúsculas no cambian el servidor.
    public static func serverIdentity(_ address: String) -> String {
        address.trimmingCharacters(in: CharacterSet(charactersIn: "/")).lowercased()
    }
    public static func claim(server: String) throws {
        let server = serverIdentity(server)
        try update { contents in
            if let owner = contents.owner, owner != server {
                guard contents.changes.isEmpty else { throw APIError.validation("Hay cambios guardados para otro servidor. Inicia sesión en ese servidor para sincronizarlos primero.") }
                contents = OutboxContents()
            }
            contents.owner = server
        }
    }
    public static func enqueue(_ change: PendingChange) throws {
        try update { contents in
            guard !contents.changes.contains(where: { $0.id == change.id }) else { return }
            var change = change
            change.prepareForQueue(contents)
            contents.changes.append(change)
        }
    }
}

public struct LocalAttachment: Codable, Sendable {
    public static var directory = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("outbox-files", isDirectory: true)
    public let name: String
    public let filename: String
    public let contentType: String
    public static func save(_ data: Data, contentType: String, filename: String) throws -> LocalAttachment {
        guard !data.isEmpty, data.count <= 15 * 1024 * 1024 else { throw APIError.validation("El archivo debe pesar hasta 15 MB y contener datos.") }
        let file = LocalAttachment(name: UUID().uuidString, filename: filename, contentType: contentType)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try data.write(to: file.url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        return file
    }
    private var url: URL { Self.directory.appendingPathComponent(name) }
    public func data() throws -> Data { try Data(contentsOf: url) }
    public func delete() { try? FileManager.default.removeItem(at: url) }
}

/// Sólo datos del servidor; la proyección local se vuelve a calcular al leer la cola.
public struct OfflineSnapshot: Codable, Sendable {
    public var dashboard: Dashboard?
    public var cards: [Card]
    public var expenses: [Movement]
    public var payments: [Movement]
    public var projects: [Project]
    public var updatedAt: Date
    public init(dashboard: Dashboard?, cards: [Card], expenses: [Movement], payments: [Movement], updatedAt: Date, projects: [Project] = []) {
        self.dashboard = dashboard; self.cards = cards; self.expenses = expenses; self.payments = payments
        self.updatedAt = updatedAt; self.projects = projects
    }
    private enum CodingKeys: String, CodingKey { case dashboard, cards, expenses, payments, projects, updatedAt }
    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        dashboard = try values.decodeIfPresent(Dashboard.self, forKey: .dashboard)
        cards = try values.decode([Card].self, forKey: .cards)
        expenses = try values.decode([Movement].self, forKey: .expenses)
        payments = try values.decode([Movement].self, forKey: .payments)
        projects = try values.decodeIfPresent([Project].self, forKey: .projects) ?? []
        updatedAt = try values.decode(Date.self, forKey: .updatedAt)
    }
    public static var empty: OfflineSnapshot { OfflineSnapshot(dashboard: nil, cards: [], expenses: [], payments: [], updatedAt: .distantPast) }
    public static var file = LocalFile<OfflineSnapshot>("offline-cache.json")
}

extension Notification.Name {
    public static let outboxDidChange = Notification.Name("Organizador.outboxDidChange")
}
