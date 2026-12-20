import AppIntents
import Foundation

struct IntentMessage: Error, CustomLocalizedStringResourceConvertible {
    let message: String
    var localizedStringResource: LocalizedStringResource { "\(message)" }
}

struct AssistantIntent: AppIntent {
    static var title: LocalizedStringResource = "Asistente"
    static var description = IntentDescription("Registra gastos, pagos y compras a MSI o pregunta por tus tarjetas usando lenguaje natural.")

    @Parameter(title: "Petición", requestValueDialog: "¿Qué quieres registrar o consultar?")
    var peticion: String

    @Parameter(title: "Confirmar antes de guardar", default: true)
    var confirmar: Bool

    func perform() async throws -> some IntentResult & ReturnsValue<String> & ProvidesDialog {
        guard let client = SecureSession.storedClient() else {
            throw IntentMessage(message: "Abre Organizador e inicia sesión primero.")
        }
        guard !peticion.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, peticion.count <= 500 else {
            throw IntentMessage(message: "Escribe una petición de hasta 500 caracteres.")
        }
        do {
            let request = PendingChange(kind: .assistantText(peticion, previousDraftID: nil))
            var contents = try await IntentSync.save(request, client: client)
            guard var reply = contents.results.first(where: { $0.id == request.id })?.reply else {
                let message = IntentSync.message(for: request, in: contents)
                return .result(value: message, dialog: IntentDialog(stringLiteral: message))
            }
            if reply.kind == "aclaracion" || (reply.kind == "acciones" && !reply.ready && !reply.missing_card) {
                let details = try await $peticion.requestValue(IntentDialog(stringLiteral: reply.message))
                let correction = PendingChange(kind: .assistantText(details, previousDraftID: reply.draft_id))
                contents = try await IntentSync.save(correction, client: client)
                guard let corrected = contents.results.first(where: { $0.id == correction.id })?.reply else {
                    let message = IntentSync.message(for: correction, in: contents)
                    return .result(value: message, dialog: IntentDialog(stringLiteral: message))
                }
                reply = corrected
            }
            guard reply.kind == "acciones", let draftID = reply.draft_id else {
                return .result(value: reply.message, dialog: IntentDialog(stringLiteral: reply.message))
            }
            var cardID: Int?
            var selectedAlias: String?
            if !reply.ready && reply.missing_card {
                let cards = contents.projected.cards.filter(\.active)
                guard !cards.isEmpty else { throw IntentMessage(message: "Abre Organizador y agrega una tarjeta activa primero.") }
                let aliases = cards.map { card in
                    cards.filter { $0.alias == card.alias }.count > 1 ? "\(card.alias) (\(card.id))" : card.alias
                }
                let alias = try await $peticion.requestDisambiguation(among: aliases, dialog: "¿Con qué tarjeta?")
                guard let index = aliases.firstIndex(of: alias) else { throw IntentMessage(message: "No se pudo elegir la tarjeta.") }
                cardID = cards[index].id; selectedAlias = cards[index].alias
            }
            guard reply.ready || (reply.missing_card && cardID != nil) else {
                return .result(value: reply.message, dialog: IntentDialog(stringLiteral: reply.message))
            }
            if confirmar {
                // El mensaje del servidor ya describe todo; con tarjeta elegida aquí, se resume de nuevo con ella.
                let text = selectedAlias.map { alias in
                    reply.actions.map(\.summary).joined(separator: "\n")
                        .replacingOccurrences(of: "tarjeta sin definir", with: alias) + "\n¿Lo guardo?"
                } ?? reply.message
                let dialog = IntentDialog(stringLiteral: text)
                let approved: Bool
                do {
                    if #available(iOS 18.0, *) {
                        try await requestConfirmation(actionName: .add, dialog: dialog)
                        approved = true
                    } else {
                        approved = try await $confirmar.requestConfirmation(for: true, dialog: dialog)
                    }
                } catch {
                    _ = try await IntentSync.save(PendingChange(kind: .discardDraft(draftID)), client: client)
                    return .result(value: "Borrador descartado.", dialog: "Borrador descartado.")
                }
                if !approved {
                    _ = try await IntentSync.save(PendingChange(kind: .discardDraft(draftID)), client: client)
                    return .result(value: "Borrador descartado.", dialog: "Borrador descartado.")
                }
            }
            let confirmation = PendingChange(kind: .confirmDraft(draftID, cardID: cardID))
            contents = try await IntentSync.save(confirmation, client: client)
            let message = contents.results.first { $0.id == confirmation.id }?.message ?? IntentSync.message(for: confirmation, in: contents)
            return .result(value: message, dialog: IntentDialog(stringLiteral: message))
        } catch let error as APIError {
            throw IntentMessage(message: error.localizedDescription)
        }
    }
}

struct OpenAssistantIntent: AppIntent {
    static var title: LocalizedStringResource = "Abrir asistente"
    static var openAppWhenRun = true

    @Parameter(title: "Petición")
    var peticion: String?

    @MainActor
    func perform() async throws -> some IntentResult {
        AppRouter.shared.assistantPrefill = peticion
        AppRouter.shared.focusAssistant = true
        AppRouter.shared.tab = .assistant
        return .result()
    }
}

struct CardEntity: AppEntity {
    static var typeDisplayRepresentation: TypeDisplayRepresentation = "Tarjeta"
    static var defaultQuery = CardQuery()
    let id: Int
    let alias: String
    var displayRepresentation: DisplayRepresentation { DisplayRepresentation(title: "\(alias)") }
}

struct CardQuery: EntityQuery {
    private func activeCards() async throws -> [CardEntity] {
        guard let client = SecureSession.storedClient() else {
            throw IntentMessage(message: "Abre Organizador e inicia sesión primero.")
        }
        let cached = try Outbox.read().projected.cards.filter(\.active).map { CardEntity(id: $0.id, alias: $0.alias) }
        if !cached.isEmpty { return cached }
        do { return try await client.shortTimeout().cards().filter(\.active).map { CardEntity(id: $0.id, alias: $0.alias) } }
        catch { return cached }
    }
    func entities(for identifiers: [Int]) async throws -> [CardEntity] {
        let contents = try Outbox.read()
        return try await activeCards().filter { card in identifiers.contains { contents.resolve($0) == card.id } }
    }
    func suggestedEntities() async throws -> [CardEntity] { try await activeCards() }
}

/// Atajo manual (tarjeta fija, monto "Preguntar siempre") y destino de la automatización de Apple Pay.
struct AddExpenseIntent: AppIntent {
    static var title: LocalizedStringResource = "Agregar gasto a tarjeta"
    static var description = IntentDescription("Registra un gasto en la tarjeta elegida sin pasar por el asistente.")

    @Parameter(title: "Tarjeta")
    var tarjeta: CardEntity

    @Parameter(title: "Monto", requestValueDialog: "¿Cuánto fue el gasto?")
    var monto: Double

    @Parameter(title: "Descripción", default: "Gasto")
    var descripcion: String

    static var parameterSummary: some ParameterSummary {
        Summary("Gasto de \(\.$monto) en \(\.$tarjeta)") { \.$descripcion }
    }

    func perform() async throws -> some IntentResult & ReturnsValue<String> & ProvidesDialog {
        guard let client = SecureSession.storedClient() else {
            throw IntentMessage(message: "Abre Organizador e inicia sesión primero.")
        }
        guard monto.isFinite, monto > 0, monto <= 10_000_000_000 else { throw IntentMessage(message: "Revisa el monto del gasto.") }
        let cents = Int((monto * 100).rounded())
        guard cents > 0 else { throw IntentMessage(message: "El monto debe ser mayor que cero.") }
        var input = MovementInput()
        input.card_id = tarjeta.id
        input.description = String(descripcion.trimmingCharacters(in: .whitespacesAndNewlines).prefix(120))
        if input.description.isEmpty { input.description = "Gasto" }
        input.amount_c = cents
        input.date = CalendarDate.string(Date())
        let change = PendingChange(kind: .movement(input, id: nil, revision: nil))
        let contents = try await IntentSync.save(change, client: client)
        let queued = contents.changes.contains { $0.id == change.id }
        let message = queued ? IntentSync.message(for: change, in: contents) : "Gasto de \(Money.format(cents)) guardado en \(tarjeta.alias)."
        return .result(value: message, dialog: IntentDialog(stringLiteral: message))
    }
}

struct OrganizadorShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: AssistantIntent(), phrases: [
            "Asistente de \(.applicationName)",
            "Registrar en \(.applicationName)",
            "Agregar gasto en \(.applicationName)"
        ], shortTitle: "Asistente", systemImageName: "sparkles")
        AppShortcut(intent: AddExpenseIntent(), phrases: [
            "Agregar gasto a \(\.$tarjeta) en \(.applicationName)"
        ], shortTitle: "Gasto a tarjeta", systemImageName: "creditcard")
        AppShortcut(intent: OpenAssistantIntent(), phrases: [
            "Abrir asistente de \(.applicationName)"
        ], shortTitle: "Abrir asistente", systemImageName: "bubble.left.and.text.bubble.right")
    }
}

/// La captura se confirma en disco antes de gastar hasta cuatro segundos intentando enviarla.
enum IntentSync {
    static func save(_ change: PendingChange, client: APIClient) async throws -> OutboxContents {
        try Outbox.claim(server: client.baseURL.absoluteString)
        try Outbox.enqueue(change)
        await BackgroundSync.scheduleIfNeeded()
        await withTaskGroup(of: Void.self) { group in
            group.addTask { _ = try? await SyncEngine.shared.sync(with: client.shortTimeout()) }
            group.addTask { try? await Task.sleep(for: .seconds(4)) }
            await group.next()
            group.cancelAll()
        }
        return try Outbox.read()
    }
    static func message(for change: PendingChange, in contents: OutboxContents) -> String {
        if contents.changes.first(where: { $0.id == change.id })?.error != nil {
            return "Guardado en el iPhone. Abre Ajustes de Organizador para revisar este cambio."
        }
        return "Guardado en el iPhone; se sincroniza solo cuando tu servidor esté disponible."
    }
}
