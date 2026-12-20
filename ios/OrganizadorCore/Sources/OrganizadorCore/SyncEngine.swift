import Foundation

public struct SyncReport: Sendable {
    public var reachable: Bool?
    public var sent = 0
}

/// Una sola entrega a la vez, también cuando coinciden un Atajo y la app.
public actor SyncEngine {
    public static let shared = SyncEngine()
    private var running = false
    public init() {}

    public func sync(with client: APIClient) async throws -> SyncReport {
        guard !running else { return SyncReport(reachable: nil) }
        running = true; defer { running = false }
        var report = SyncReport(reachable: await client.isReachable())
        guard report.reachable == true else { return report }
        while !Task.isCancelled {
            let contents = try Outbox.read()
            guard contents.owner == nil || contents.owner == Outbox.serverIdentity(client.baseURL.absoluteString) else {
                throw APIError.validation("Los cambios locales pertenecen a otro servidor. Inicia sesión en ese servidor para sincronizarlos.")
            }
            let creators = contents.changes.reduce(into: Set<String>()) { $0.formUnion($1.createdKeys) }
            if let orphan = contents.changes.first(where: { $0.error == nil && !$0.localReferences.isSubset(of: creators) }) {
                try markRejected(orphan, message: "Depende de un registro local que ya no está en la cola. Revísalo o descártalo y vuelve a capturarlo.")
                continue
            }
            let blocked = Set(contents.changes.filter { $0.error != nil }.map(\.resource))
            guard let change = contents.changes.first(where: {
                $0.error == nil && !$0.hasLocalReferences && $0.references.isDisjoint(with: blocked)
            }) else { return report }
            do {
                let response = try await send(change, with: client, snapshot: contents.snapshot)
                // Respuesta, ids reales y retiro de la cola se confirman en una sola escritura atómica.
                try Outbox.update { current in
                    guard current.changes.contains(where: { $0.id == change.id }) else { return }
                    response.apply(to: &current, change: change)
                    current.changes.removeAll { $0.id == change.id }
                    current.lastSyncedAt = Date()
                }
                change.attachment?.delete()
                report.sent += 1
            } catch is CancellationError { throw CancellationError() }
            catch APIError.connection { report.reachable = false; return report }
            catch APIError.unauthorized { throw APIError.unauthorized }
            catch let error as APIError {
                switch error {
                case .possibleDuplicate(let message, let candidates):
                    try Outbox.update { contents in
                        if let index = contents.changes.firstIndex(where: { $0.id == change.id }) {
                            contents.changes[index].error = message
                            contents.changes[index].duplicateCandidates = candidates
                        }
                    }
                case .validation, .conflict:
                    try markRejected(change, message: error.localizedDescription)
                default: return report // 5xx y respuestas incompatibles se reintentan sin perder el cambio.
                }
            } catch let error as CocoaError where error.code == .fileReadNoSuchFile {
                try markRejected(change, message: "No se encontró el archivo guardado en el iPhone. Revisa este cambio.")
            } catch { throw error }
        }
        throw CancellationError()
    }

    private func markRejected(_ change: PendingChange, message: String) throws {
        try Outbox.update { contents in
            if let index = contents.changes.firstIndex(where: { $0.id == change.id }) { contents.changes[index].error = message }
        }
    }

    private struct Response {
        var project: Project?
        var card: Card?
        var movement: Movement?
        var result: AssistantResult?
        var ids: [Int: Int] = [:]
        func apply(to contents: inout OutboxContents, change: PendingChange) {
            switch change.kind {
            case .projectItem, .deleteProjectItem, .deleteProject: contents.snapshot.applyLocal(change)
            default: break
            }
            if var project {
                if case .projectItem(let input, _, let itemID) = change.kind,
                   let index = project.items.firstIndex(where: { $0.id == (project.saved_item_id ?? itemID) }) {
                    for p in project.items[index].payments.indices where p < input.payments.count {
                        if input.payments[p].method == "tarjeta" {
                            project.items[index].payments[p].existing_movement = input.payments[p].movement_id != nil
                        }
                        if let id = input.payments[p].movement_id {
                            project.items[index].payments[p].movement_id = id
                        }
                    }
                }
                // Los cargos nuevos reciben su id real en GET /movements; no guardar ids de la proyección.
                contents.snapshot.expenses.removeAll { $0.id < 0 && $0.project_id == project.id }
                contents.snapshot.store(project)
            }
            if let card { contents.snapshot.store(card) }
            if let movement { contents.snapshot.store(movement) }
            if case .deleteProject(let id) = change.kind { contents.snapshot.projects.removeAll { $0.id == id } }
            if let result {
                contents.results.removeAll { $0.id == result.id }; contents.results.append(result)
            }
            switch change.kind {
            case .confirmDraft(let id, _), .discardDraft(let id):
                for i in contents.results.indices where contents.results[i].reply?.draft_id == id { contents.results[i].resolved = true }
            case .assistantText(_, let previousID):
                if let previousID {
                    for i in contents.results.indices where contents.results[i].reply?.draft_id == previousID { contents.results[i].resolved = true }
                }
            default: break
            }
            contents.remap(ids)
            for i in contents.changes.indices where contents.changes[i].id != change.id && contents.changes[i].error == nil {
                if let card, case .card(let input, let id, _) = contents.changes[i].kind, id == card.id {
                    contents.changes[i].kind = .card(input, id: id, revision: card.revision)
                }
                if let movement, case .movement(let input, let id, _) = contents.changes[i].kind, id == movement.id {
                    contents.changes[i].kind = .movement(input, id: id, revision: movement.revision)
                }
            }
        }
    }

    private func send(_ change: PendingChange, with client: APIClient, snapshot: OfflineSnapshot) async throws -> Response {
        var response = Response()
        switch change.kind {
        case .card(let input, let id, let revision):
            let card = try await client.saveCard(input, id: id, revision: revision, requestID: change.id)
            response.card = card
            if id == nil { response.ids[change.localID] = card.id }
        case .movement(let input, let id, let revision):
            let movement = try await client.saveMovement(input, id: id, revision: revision, requestID: change.id)
            response.movement = movement
            if id == nil { response.ids[change.localID] = movement.id }
        case .project(let input, let id):
            let project = try await client.saveProject(input, id: id, requestID: change.id)
            response.project = project
            if id == nil {
                response.ids[change.localID] = project.id
                var people = project.people
                for (localID, name) in zip(change.personIDs, input.people ?? []) {
                    guard let index = people.firstIndex(where: { $0.name == name }) else { throw APIError.incompatible }
                    response.ids[localID] = people.remove(at: index).id
                }
            }
        case .deleteProject(let id): try await client.deleteProject(id, requestID: change.id)
        case .person(let projectID, let name):
            let project = try await client.addProjectPerson(projectID: projectID, name: name, requestID: change.id)
            let oldIDs = Set(snapshot.projects.first { $0.id == projectID }?.people.map(\.id) ?? [])
            guard let person = project.people.first(where: { $0.name == name && !oldIDs.contains($0.id) }) else { throw APIError.incompatible }
            response.project = project; response.ids[change.localID] = person.id
        case .deletePerson(let projectID, let personID):
            response.project = try await client.deleteProjectPerson(projectID: projectID, personID: personID, requestID: change.id)
        case .projectItem(let input, let projectID, let itemID):
            let project = try await client.saveProjectItem(input, projectID: projectID, itemID: itemID, requestID: change.id)
            response.project = project
            if itemID == nil {
                guard let id = project.saved_item_id else { throw APIError.incompatible }
                response.ids[change.localID] = id
            }
        case .deleteProjectItem(let projectID, let itemID):
            response.project = try await client.deleteProjectItem(projectID: projectID, itemID: itemID, requestID: change.id)
        case .settlement(let input, let projectID):
            let project = try await client.addSettlement(input, projectID: projectID, requestID: change.id)
            let oldIDs = Set(snapshot.projects.first { $0.id == projectID }?.settlements.map(\.id) ?? [])
            guard let settlement = project.settlements.first(where: { !oldIDs.contains($0.id) && $0.person_id == input.person_id && $0.amount_c == input.amount_c && $0.date == input.date }) else { throw APIError.incompatible }
            response.project = project; response.ids[change.localID] = settlement.id
        case .deleteSettlement(let projectID, let settlementID):
            response.project = try await client.deleteSettlement(projectID: projectID, settlementID: settlementID, requestID: change.id)
        case .receipt(let file, let projectID, let itemID):
            response.project = try await client.uploadReceipt(projectID: projectID, itemID: itemID, jpeg: file.data(), requestID: change.id)
        case .assistantText(let text, let previousDraftID):
            response.result = AssistantResult(id: change.id, reply: try await client.interpret(text: text, previousDraftID: previousDraftID, requestID: change.id))
        case .statement(let file, let cardID):
            response.result = AssistantResult(id: change.id, reply: try await client.readStatement(data: file.data(), contentType: file.contentType,
                filename: file.filename, cardID: cardID, requestID: change.id))
        case .confirmDraft(let id, let cardID):
            let confirmation = try await client.confirmDraft(id, cardID: cardID, requestID: change.id)
            response.result = AssistantResult(id: change.id, message: confirmation.message, reviewPath: confirmation.review_path)
        case .discardDraft(let id):
            try await client.discardDraft(id, requestID: change.id)
            response.result = AssistantResult(id: change.id, message: "Borrador descartado.")
        }
        return response
    }
}
