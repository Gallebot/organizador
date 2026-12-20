import Foundation

extension PendingChange {
    public mutating func prepareForQueue(_ contents: OutboxContents) {
        let original = kind
        remap(contents.idMap)
        switch original {
        case .card(let input, let id?, _) where id < 0:
            if let card = contents.snapshot.cards.first(where: { $0.id == contents.resolve(id) }) {
                kind = .card(input, id: card.id, revision: card.revision)
            }
        case .movement(let input, let id?, _) where id < 0:
            if let movement = (contents.snapshot.expenses + contents.snapshot.payments).first(where: { $0.id == contents.resolve(id) }) {
                var input = input; input.card_id = contents.resolve(input.card_id)
                kind = .movement(input, id: movement.id, revision: movement.revision)
            }
        default: break
        }
    }
    mutating func remap(_ ids: [String: Int]) {
        func mapped(_ id: Int) -> Int { ids[String(id)] ?? id }
        switch kind {
        case .card(let input, let id, let revision): kind = .card(input, id: id.map(mapped), revision: revision)
        case .movement(var input, let id, let revision):
            input.card_id = mapped(input.card_id); kind = .movement(input, id: id.map(mapped), revision: revision)
        case .project(let input, let id): kind = .project(input, id: id.map(mapped))
        case .deleteProject(let id): kind = .deleteProject(mapped(id))
        case .person(let id, let name): kind = .person(projectID: mapped(id), name: name)
        case .deletePerson(let id, let person): kind = .deletePerson(projectID: mapped(id), personID: mapped(person))
        case .projectItem(var input, let project, let item):
            input.split = input.split.map(mapped)
            for i in input.payments.indices {
                input.payments[i].card_id = input.payments[i].card_id.map(mapped)
                input.payments[i].person_id = input.payments[i].person_id.map(mapped)
                input.payments[i].movement_id = input.payments[i].movement_id.map(mapped)
            }
            kind = .projectItem(input, projectID: mapped(project), itemID: item.map(mapped))
        case .deleteProjectItem(let project, let item): kind = .deleteProjectItem(projectID: mapped(project), itemID: mapped(item))
        case .settlement(var input, let project):
            input.person_id = mapped(input.person_id); kind = .settlement(input, projectID: mapped(project))
        case .deleteSettlement(let project, let settlement): kind = .deleteSettlement(projectID: mapped(project), settlementID: mapped(settlement))
        case .receipt(let file, let project, let item): kind = .receipt(file, projectID: mapped(project), itemID: mapped(item))
        case .statement(let file, let card): kind = .statement(file, cardID: card.map(mapped))
        case .confirmDraft(let id, let card): kind = .confirmDraft(id, cardID: card.map(mapped))
        case .assistantText, .discardDraft: break
        }
    }
    /// Incluye referencias a padres y participantes para no enviar operaciones dependientes de un rechazo.
    var references: Set<String> {
        var keys: Set<String> = []
        if let id = projectID {
            if case .project(_, nil) = kind { } else { keys.insert("project:\(id)") }
        }
        switch kind {
        case .card(_, let id, _): if let id { keys.insert("card:\(id)") }
        case .movement(let input, let id, _):
            keys.insert("card:\(input.card_id)"); if let id { keys.insert("movement:\(id)") }
        case .deletePerson(_, let id): keys.insert("person:\(id)")
        case .projectItem(let input, _, let id):
            if let id { keys.insert("item:\(id)") }
            input.split.filter { $0 != 0 }.forEach { keys.insert("person:\($0)") }
            for payment in input.payments {
                if let id = payment.card_id { keys.insert("card:\(id)") }
                if let id = payment.person_id { keys.insert("person:\(id)") }
                if let id = payment.movement_id { keys.insert("movement:\(id)") }
            }
        case .deleteProjectItem(_, let id), .receipt(_, _, let id): keys.insert("item:\(id)")
        case .settlement(let input, _): keys.insert("person:\(input.person_id)")
        case .deleteSettlement(_, let id): keys.insert("settlement:\(id)")
        case .statement(_, let card), .confirmDraft(_, let card): if let card { keys.insert("card:\(card)") }
        default: break
        }
        return keys
    }
    var resource: String {
        switch kind {
        case .card(_, let id, _): return "card:\(id ?? localID)"
        case .movement(_, let id, _): return "movement:\(id ?? localID)"
        case .project, .deleteProject: return "project:\(projectID!)"
        case .person: return "person:\(localID)"
        case .deletePerson(_, let id): return "person:\(id)"
        case .projectItem, .deleteProjectItem, .receipt: return "item:\(itemID!)"
        case .settlement: return "settlement:\(localID)"
        case .deleteSettlement(_, let id): return "settlement:\(id)"
        case .confirmDraft(let id, _), .discardDraft(let id): return "draft:\(id)"
        default: return "request:\(id)"
        }
    }
    var createdKeys: Set<String> {
        switch kind {
        case .card(_, nil, _), .movement(_, nil, _), .projectItem(_, _, nil), .person, .settlement: return [resource]
        case .project(_, nil): return Set([resource] + personIDs.map { "person:\($0)" })
        default: return []
        }
    }
    var localReferences: Set<String> { references.filter { ($0.split(separator: ":").last.flatMap { Int($0) } ?? 0) < 0 } }
    var hasLocalReferences: Bool { !localReferences.isEmpty }
}

extension OutboxContents {
    public func duplicateCandidates(for input: ProjectItemInput) -> [MovementCandidate] {
        guard let date = CalendarDate.date(input.date) else { return [] }
        let calendar = Calendar(identifier: .gregorian)
        let linked = Set(input.payments.compactMap { $0.movement_id.map(resolve) })
        let localMovements = Set(changes.compactMap { change -> Int? in
            if case .movement(_, nil, _) = change.kind { return change.localID }; return nil
        })
        return projected.expenses.compactMap { movement in
            guard movement.kind == "gasto", movement.project_id == nil, !linked.contains(movement.id),
                  movement.id > 0 || localMovements.contains(movement.id),
                  input.payments.contains(where: {
                      $0.method == "tarjeta" && $0.movement_id == nil && $0.card_id.map(resolve) == movement.card_id && $0.amount_c == movement.amount_c
                  }), let movementDate = CalendarDate.date(movement.date),
                  let days = calendar.dateComponents([.day], from: date, to: movementDate).day, abs(days) <= 3 else { return nil }
            return MovementCandidate(id: movement.id, card_id: movement.card_id, card_alias: movement.card_alias,
                                     description: movement.description, amount_c: movement.amount_c, date: movement.date)
        }
    }

    public mutating func resolveDuplicate(_ changeID: UUID, candidate: MovementCandidate?) throws {
        guard let index = changes.firstIndex(where: { $0.id == changeID }),
              changes[index].duplicateCandidates != nil,
              case .projectItem(var input, let projectID, let itemID) = changes[index].kind else {
            throw APIError.validation("Este pendiente ya no requiere revisar cargos duplicados.")
        }
        if let candidate {
            guard changes[index].duplicateCandidates?.contains(candidate) == true else {
                throw APIError.validation("Elige uno de los cargos propuestos para este pendiente.")
            }
            try input.useExistingMovement(candidate)
        }
        input.on_duplicate = candidate == nil ? "create" : "ask"
        changes[index].kind = .projectItem(input, projectID: projectID, itemID: itemID)
        changes[index].error = nil; changes[index].duplicateCandidates = nil
        changes[index].prepareForQueue(self)
    }

    @discardableResult
    public mutating func discard(_ id: UUID) -> LocalAttachment? {
        guard let change = changes.first(where: { $0.id == id }) else { return nil }
        changes.removeAll { $0.id == id }
        var missing: Set<String> = []
        if change.resource.split(separator: ":").last.flatMap({ Int($0) }) ?? 0 < 0 { missing.insert(change.resource) }
        var found = true
        while found {
            found = false
            for i in changes.indices where changes[i].error == nil && !changes[i].references.isDisjoint(with: missing) {
                changes[i].error = "Depende de un cambio descartado. Revísalo o descártalo y vuelve a capturarlo."
                missing.insert(changes[i].resource); found = true
            }
        }
        return change.attachment
    }
    public mutating func remap(_ ids: [Int: Int]) {
        for (local, remote) in ids { idMap[String(local)] = remote }
        for i in changes.indices { changes[i].remap(idMap) }
    }
    public func isPending(projectID: Int, itemID: Int? = nil) -> Bool {
        changes.contains { $0.projectID == resolve(projectID) && (itemID == nil || $0.itemID == resolve(itemID!)) }
    }
    public func localItemTotals(projectID: Int) -> (count: Int, amount: Int) {
        let id = resolve(projectID)
        let ids = Set(changes.filter { $0.projectID == id }.compactMap { change -> Int? in
            if case .projectItem(_, _, nil) = change.kind { return change.localID }; return nil
        })
        let items = projected.projects.first { $0.id == id }?.items.filter { ids.contains($0.id) } ?? []
        return (items.count, items.reduce(0) { $0 + $1.total_c })
    }
    public var projected: OfflineSnapshot {
        var result = snapshot
        for change in changes { result.applyLocal(change) }
        return result
    }
}

extension OfflineSnapshot {
    mutating func store(_ project: Project) {
        var project = project
        let previous = projects.first { $0.id == project.id }
        var used = Set((project.items + (previous?.items ?? [])).flatMap(\.payments).compactMap(\.movement_id))
        for i in project.items.indices {
            let old = previous?.items.first { $0.id == project.items[i].id }
            for p in project.items[i].payments.indices {
                if project.items[i].payments[p].existing_movement == nil,
                   let payment = old?.payments.first(where: { $0.id == project.items[i].payments[p].id }) {
                    if project.items[i].payments[p].movement_id == nil, let id = payment.movement_id, id > 0 { project.items[i].payments[p].movement_id = id }
                    project.items[i].payments[p].existing_movement = payment.existing_movement
                }
                let payment = project.items[i].payments[p]
                if payment.method == "tarjeta", payment.movement_id == nil, payment.existing_movement == false {
                    let matches = expenses.filter {
                        $0.project_id == project.id && $0.card_id == payment.card_id && $0.amount_c == payment.amount_c
                        && $0.date == project.items[i].date && !used.contains($0.id)
                    }
                    let matchingPayments = project.items.filter { $0.date == project.items[i].date }.flatMap(\.payments).filter {
                        $0.method == "tarjeta" && $0.card_id == payment.card_id && $0.amount_c == payment.amount_c
                    }
                    if matches.count == 1 && matchingPayments.count == 1 { project.items[i].payments[p].movement_id = matches[0].id }
                }
                if let id = project.items[i].payments[p].movement_id { used.insert(id) }
            }
        }
        projects.removeAll { $0.id == project.id }; projects.insert(project, at: 0)
    }
    mutating func store(_ card: Card) { cards.removeAll { $0.id == card.id }; cards.insert(card, at: 0) }
    mutating func store(_ movement: Movement) {
        if movement.kind == "pago" { payments.removeAll { $0.id == movement.id }; payments.insert(movement, at: 0) }
        else { expenses.removeAll { $0.id == movement.id }; expenses.insert(movement, at: 0) }
    }
    mutating func applyLocal(_ change: PendingChange) {
        switch change.kind {
        case .card(let input, let id, let revision):
            let old = cards.first { $0.id == id }
            store(Card(id: id ?? change.localID, alias: input.alias, issuer: input.issuer, network: input.network, last4: input.last4,
                       credit_limit_c: input.credit_limit_c, cut_rule: input.cut_rule, cut_day: input.cut_day, due_rule: input.due_rule,
                       due_value: input.due_value, active: input.active, currency: old?.currency ?? "MXN", color: input.color,
                       notes: input.notes, benefits: input.benefits, revision: revision ?? 0, summary: old?.summary, next_cut: old?.next_cut, next_due: old?.next_due))
        case .movement(let input, let id, let revision):
            let old = expenses.first { $0.id == id }
            store(Movement(id: id ?? change.localID, card_id: input.card_id, card_alias: cards.first { $0.id == input.card_id }?.alias ?? "Tarjeta",
                           kind: input.kind, description: input.description, amount_c: input.amount_c, date: input.date, status: input.status,
                           category: input.category, notes: input.notes, payment_type: input.payment_type, reference: input.reference,
                           cycle_override: input.cycle_override, revision: revision ?? 0, project_id: old?.project_id, project_name: old?.project_name))
        case .project(let input, let id):
            let old = projects.first { $0.id == id }
            let people = old?.people ?? zip(change.personIDs, input.people ?? []).map { ProjectPerson(id: $0, name: $1) }
            store(Project(id: id ?? change.localID, name: input.name, start_date: input.start_date, end_date: input.end_date,
                          budget_c: input.budget_c, status: input.status, notes: input.notes, people: people, items: old?.items ?? [],
                          settlements: old?.settlements ?? [], summary: old?.summary ?? ProjectSummary(total_c: 0, paid_by_me_c: 0, my_share_c: 0,
                          budget_left_c: input.budget_c, cash_c: 0, others_c: 0, by_card: [], by_category: [], balances: []), saved_item_id: nil))
        case .deleteProject(let id):
            for i in expenses.indices where expenses[i].project_id == id { expenses[i].project_id = nil; expenses[i].project_name = nil }
            projects.removeAll { $0.id == id }
        default:
            guard let id = change.projectID, let index = projects.firstIndex(where: { $0.id == id }) else { return }
            var project = projects[index]
            switch change.kind {
            case .person(_, let name): project.people.append(ProjectPerson(id: change.localID, name: name))
            case .deletePerson(_, let id): project.people.removeAll { $0.id == id }
            case .projectItem(let input, _, let itemID):
                let id = itemID ?? change.localID
                let old = project.items.first { $0.id == id }
                let hasReceipt = old?.has_receipt ?? false
                let payments = input.payments.enumerated().map { offset, input in
                    ProjectPayment(id: offset, method: input.method, amount_c: input.amount_c, card_id: input.card_id,
                                   card_alias: cards.first { $0.id == input.card_id }?.alias, person_id: input.person_id,
                                   person_name: project.people.first { $0.id == input.person_id }?.name,
                                   movement_id: input.method == "tarjeta" ? input.movement_id ?? (change.localID - offset - 1) : nil,
                                   existing_movement: input.method == "tarjeta" ? input.movement_id != nil : nil)
                }
                releaseMovements(old?.payments ?? [], keeping: Set(payments.compactMap(\.movement_id)))
                for payment in payments where payment.method == "tarjeta" {
                    guard let movementID = payment.movement_id else { continue }
                    if let i = expenses.firstIndex(where: { $0.id == movementID }) {
                        expenses[i].amount_c = payment.amount_c; expenses[i].project_id = project.id; expenses[i].project_name = project.name
                    } else if payment.existing_movement == false, let cardID = payment.card_id {
                        store(Movement(id: movementID, card_id: cardID, card_alias: payment.card_alias ?? "Tarjeta", kind: "gasto",
                                       description: input.description, amount_c: payment.amount_c, date: input.date, status: "confirmado",
                                       category: input.category, notes: input.notes, payment_type: nil, reference: nil, cycle_override: nil,
                                       revision: 0, project_id: project.id, project_name: project.name))
                    }
                }
                let item = ProjectItem(id: id, description: input.description, date: input.date, category: input.category, notes: input.notes,
                                       split: input.split, has_receipt: hasReceipt, total_c: payments.reduce(0) { $0 + $1.amount_c }, payments: payments)
                project.items.removeAll { $0.id == id }; project.items.insert(item, at: 0); project.saved_item_id = id
            case .deleteProjectItem(_, let id):
                releaseMovements(project.items.first { $0.id == id }?.payments ?? [])
                project.items.removeAll { $0.id == id }
            case .receipt(_, _, let id): if let i = project.items.firstIndex(where: { $0.id == id }) { project.items[i].has_receipt = true }
            case .settlement(let input, _):
                project.settlements.insert(ProjectSettlement(id: change.localID, person_id: input.person_id,
                    name: project.people.first { $0.id == input.person_id }?.name ?? "Persona", amount_c: input.amount_c,
                    date: input.date, notes: input.notes), at: 0)
            case .deleteSettlement(_, let id): project.settlements.removeAll { $0.id == id }
            default: break
            }
            projects[index] = project
        }
    }

    private mutating func releaseMovements(_ payments: [ProjectPayment], keeping: Set<Int> = []) {
        for payment in payments {
            guard let id = payment.movement_id, !keeping.contains(id) else { continue }
            if payment.existing_movement == false { expenses.removeAll { $0.id == id } }
            else if let index = expenses.firstIndex(where: { $0.id == id }) {
                // shortcut: sin procedencia en la API se conserva el cargo hasta sincronizar; quitar al publicarse ese dato.
                expenses[index].project_id = nil; expenses[index].project_name = nil
            }
        }
    }
}
