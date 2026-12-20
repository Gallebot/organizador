import SwiftUI
import PhotosUI
import UIKit

func projectErrorMessage(_ error: Error) -> String {
    return error.localizedDescription
}

/// Misma conversión para tickets y fotos de estados de cuenta.
enum AttachmentImage {
    static func jpeg(from data: Data) throws -> Data {
        guard let image = UIImage(data: data), image.size.width > 0, image.size.height > 0 else {
            throw APIError.validation("No se pudo leer la foto. Elige otra imagen.")
        }
        let factor = min(1, 2000 / max(image.size.width, image.size.height))
        let size = CGSize(width: image.size.width * factor, height: image.size.height * factor)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1; format.opaque = true
        let resized = UIGraphicsImageRenderer(size: size, format: format).image { context in
            UIColor.white.setFill(); context.fill(CGRect(origin: .zero, size: size))
            image.draw(in: CGRect(origin: .zero, size: size))
        }
        guard let jpeg = resized.jpegData(compressionQuality: 0.7) else {
            throw APIError.validation("No se pudo convertir la foto a JPEG.")
        }
        return jpeg
    }
}

struct ProjectsView: View {
    @EnvironmentObject private var state: AppState
    @State private var creating = false
    @State private var loading = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            List {
                ConnectionStatus()
                PendingSection(changes: state.pending.filter { $0.projectID != nil && $0.error != nil })
                if loading { ProgressView("Cargando proyectos…") }
                if let error {
                    Section {
                        Text(error).foregroundStyle(.orange)
                        Button("Reintentar") { Task { await load() } }.disabled(loading)
                    }
                }
                if state.projects.isEmpty && !loading && error == nil {
                    ContentUnavailableView("Tu próximo proyecto", systemImage: "suitcase",
                                           description: Text("Crea un viaje o proyecto para repartir sus gastos."))
                }
                projectSection("Activos", status: "activo")
                projectSection("Cerrados", status: "cerrado")
            }
            .navigationTitle("Proyectos")
            .toolbar { ToolbarItem(placement: .primaryAction) {
                Button("Crear proyecto", systemImage: "plus") { creating = true }
            } }
            .task { await load() }
            .refreshable { await load() }
            .sheet(isPresented: $creating) { ProjectEditor(project: nil) }
        }
    }

    private func projectSection(_ title: String, status: String) -> some View {
        let projects = state.projects.filter { $0.status == status }.sorted {
            let firstPending = state.projectPending($0.id), secondPending = state.projectPending($1.id)
            return firstPending != secondPending ? firstPending : $0.name.localizedStandardCompare($1.name) == .orderedAscending
        }
        return Section(title) {
            ForEach(projects) { project in
                NavigationLink { ProjectDetailView(projectID: project.id) } label: {
                    VStack(alignment: .leading, spacing: 8) {
                        HStack { Text(project.name).font(.headline); if state.projectPending(project.id) { PendingMark() } }
                        Text("Total: \(Money.format(project.summary.total_c)) · Tu parte: \(Money.format(project.summary.my_share_c))")
                            .font(.subheadline).foregroundStyle(.secondary)
                        if let start = project.start_date { Text(CalendarDate.display(start)).font(.caption).foregroundStyle(.secondary) }
                        LocalProjectTotals(projectID: project.id)
                        ProjectBudgetView(project: project)
                    }.padding(.vertical, 6)
                }
            }
        }
    }

    private func load() async {
        guard !loading else { return }
        loading = true; error = nil
        defer { loading = false }
        do { try await state.loadProjects() }
        catch is CancellationError { }
        catch { self.error = projectErrorMessage(error) }
    }
}

private struct ProjectBudgetView: View {
    let project: Project
    var body: some View {
        if let budget = project.budget_c {
            let spent = project.summary.my_share_c
            VStack(alignment: .leading, spacing: 4) {
                ProgressView(value: Double(min(max(spent, 0), max(budget, 1))), total: Double(max(budget, 1)))
                    .tint(spent > budget ? .orange : .teal)
                    .accessibilityLabel("Presupuesto de tu parte")
                    .accessibilityValue("\(Money.format(spent)) de \(Money.format(budget))")
                Text("Presupuesto: \(Money.format(budget))\(spent > budget ? " · Te pasaste" : "")")
                    .font(.caption).foregroundStyle(spent > budget ? Color.orange : .secondary)
            }
        }
    }
}

private enum ProjectDeletion {
    case project, item(ProjectItem), person(ProjectPerson), settlement(ProjectSettlement)
    var key: String {
        switch self {
        case .project: return "project"
        case .item(let item): return "item-\(item.id)"
        case .person(let person): return "person-\(person.id)"
        case .settlement(let settlement): return "settlement-\(settlement.id)"
        }
    }
    var warning: String {
        switch self {
        case .project: return "Se eliminará el proyecto. Los cargos a tarjetas se conservan en Gastos."
        case .item: return "Se eliminará el gasto. Los cargos creados aquí se borran; los que ya estaban en Gastos se conservan."
        case .person(let person): return "¿Eliminar a \(person.name) del proyecto?"
        case .settlement: return "Se eliminará el reembolso y se recalcularán las cuentas."
        }
    }
}

private struct ProjectDetailView: View {
    let projectID: Int
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var editing = false
    @State private var creatingItem = false
    @State private var selectedItem: ProjectItem?
    @State private var addingPerson = false
    @State private var addingSettlement = false
    @State private var deletion: ProjectDeletion?
    @State private var confirmingDelete = false
    @State private var deleteIDs: [String: UUID] = [:]
    @State private var busy = false
    @State private var loading = false
    @State private var error: String?
    private var project: Project? { state.projects.first { $0.id == state.resolve(projectID) } }

    var body: some View {
        Group {
            if let project {
                List {
                    ConnectionStatus()
                    PendingSection(changes: state.pending.filter { $0.projectID == project.id && $0.error != nil })
                    if loading { ProgressView("Actualizando proyecto…") }
                    if let error { Text(error).foregroundStyle(.orange) }
                    summarySection(project)
                    expensesSection(project)
                    peopleSection(project)
                    accountsSection(project)
                    Section {
                        Button("Editar proyecto") { editing = true }
                        Button("Eliminar proyecto", role: .destructive) { askToDelete(.project) }
                    }
                }
                .navigationTitle(project.name).navigationBarTitleDisplayMode(.inline)
                .disabled(busy)
                .sheet(isPresented: $editing) { ProjectEditor(project: project) }
                .sheet(isPresented: $creatingItem) { ProjectItemEditor(project: project, item: nil) }
                .sheet(item: $selectedItem) { ProjectItemEditor(project: project, item: $0) }
                .sheet(isPresented: $addingPerson) { ProjectPersonEditor(projectID: projectID) }
                .sheet(isPresented: $addingSettlement) { SettlementEditor(project: project) }
            } else {
                ContentUnavailableView("Proyecto no disponible", systemImage: "suitcase")
            }
        }
        .overlay { if busy { ProgressView("Guardando…").padding().background(.regularMaterial).clipShape(RoundedRectangle(cornerRadius: 12)) } }
        .task { await load() }
        .refreshable { await load() }
        .confirmationDialog("Eliminar", isPresented: $confirmingDelete, titleVisibility: .visible, presenting: deletion) { selection in
            Button("Eliminar", role: .destructive) { remove(selection) }
            Button("Cancelar", role: .cancel) { }
        } message: { Text($0.warning) }
    }

    private func summarySection(_ project: Project) -> some View {
        Section("Resumen") {
            VStack(alignment: .leading, spacing: 12) {
                Text("Total sincronizado").font(.subheadline).foregroundStyle(.secondary)
                Text(Money.format(project.summary.total_c)).font(.largeTitle.bold()).minimumScaleFactor(0.6)
                LabeledContent("Pagado por ti", value: Money.format(project.summary.paid_by_me_c))
                LabeledContent("Tu parte", value: Money.format(project.summary.my_share_c))
                if let left = project.summary.budget_left_c {
                    LabeledContent(left < 0 ? "Te pasaste" : "Te quedan", value: Money.format(abs(left)))
                        .foregroundStyle(left < 0 ? Color.orange : .primary)
                }
                ProjectBudgetView(project: project)
                LocalProjectTotals(projectID: project.id)
            }.padding(.vertical, 8)
            LabeledContent("Efectivo", value: Money.format(project.summary.cash_c))
            if !project.summary.by_card.isEmpty { Text("Por tarjeta").font(.caption).foregroundStyle(.secondary).accessibilityAddTraits(.isHeader) }
            ForEach(Array(project.summary.by_card.enumerated()), id: \.offset) { _, amount in
                LabeledContent(amount.name, value: Money.format(amount.amount_c))
            }
            LabeledContent("Pagado por otros", value: Money.format(project.summary.others_c))
            if !project.summary.by_category.isEmpty { Text("Por categoría").font(.caption).foregroundStyle(.secondary).accessibilityAddTraits(.isHeader) }
            ForEach(Array(project.summary.by_category.enumerated()), id: \.offset) { _, amount in
                LabeledContent(amount.name, value: Money.format(amount.amount_c))
            }
            if let end = project.end_date { LabeledContent("Fin", value: CalendarDate.display(end)) }
            if let notes = project.notes, !notes.isEmpty { Text(notes).foregroundStyle(.secondary) }
        }
    }

    private func expensesSection(_ project: Project) -> some View {
        Section("Gastos") {
            Button("Agregar gasto", systemImage: "plus") { creatingItem = true }
            if project.items.isEmpty { Text("Todavía no hay gastos.").foregroundStyle(.secondary) }
            ForEach(project.items) { item in
                Button { selectedItem = item } label: {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text(item.description).font(.headline)
                            if state.projectPending(project.id, itemID: item.id) { PendingMark() }
                            if item.has_receipt { Image(systemName: "doc.richtext").accessibilityLabel("Tiene ticket") }
                            Spacer()
                            Text(Money.format(item.total_c)).font(.subheadline.bold())
                        }
                        Text(CalendarDate.display(item.date)).font(.caption).foregroundStyle(.secondary)
                        Text(item.payments.map { payment in
                            let name = payment.method == "tarjeta" ? payment.card_alias ?? "Tarjeta" : payment.method == "persona" ? "Pagó \(payment.person_name ?? "otra persona")" : "Efectivo"
                            return "\(name) \(Money.format(payment.amount_c))"
                        }.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary)
                    }.foregroundStyle(.primary).padding(.vertical, 4)
                }.buttonStyle(.plain)
                    .swipeActions { Button("Eliminar", role: .destructive) { askToDelete(.item(item)) } }
            }
        }
    }

    private func peopleSection(_ project: Project) -> some View {
        Section("Personas") {
            Text("Tú")
            ForEach(project.people) { person in
                HStack { Text(person.name); if person.id < 0 { PendingMark() } }.swipeActions { Button("Eliminar", role: .destructive) { askToDelete(.person(person)) } }
            }
            Button("Agregar persona", systemImage: "person.badge.plus") { addingPerson = true }
        }
    }

    private func accountsSection(_ project: Project) -> some View {
        Section("Cuentas") {
            ForEach(project.summary.balances, id: \.person_id) { balance in
                if balance.net_c > 0 { Text("Le debes \(Money.format(balance.net_c)) a \(balance.name)") }
                else if balance.net_c < 0 { Text("\(balance.name) te debe \(Money.format(-balance.net_c))") }
                else { Text("\(balance.name) · A mano").foregroundStyle(.secondary) }
            }
            Button("Registrar reembolso", systemImage: "arrow.left.arrow.right") { addingSettlement = true }
                .disabled(project.people.isEmpty)
            ForEach(project.settlements) { settlement in
                VStack(alignment: .leading, spacing: 4) {
                    Text(settlement.amount_c > 0 ? "\(settlement.name) te pagó \(Money.format(settlement.amount_c))" : "Le pagaste \(Money.format(-settlement.amount_c)) a \(settlement.name)")
                    HStack { Text(CalendarDate.display(settlement.date)); if settlement.id < 0 { PendingMark() } }.font(.caption).foregroundStyle(.secondary)
                }.swipeActions { Button("Eliminar", role: .destructive) { askToDelete(.settlement(settlement)) } }
            }
        }
    }

    private func load() async {
        guard !loading, !busy else { return }
        loading = true; error = nil
        defer { loading = false }
        do { try await state.loadProject(projectID) }
        catch is CancellationError { }
        catch { self.error = projectErrorMessage(error) }
    }

    private func askToDelete(_ selection: ProjectDeletion) {
        deletion = selection; confirmingDelete = true
    }

    private func remove(_ selection: ProjectDeletion) {
        let id = deleteIDs[selection.key] ?? UUID()
        deleteIDs[selection.key] = id
        busy = true; error = nil
        Task {
            defer { busy = false }
            do {
                switch selection {
                case .project: try await state.deleteProject(projectID, requestID: id); dismiss()
                case .item(let item): try await state.deleteProjectItem(projectID: projectID, itemID: item.id, requestID: id)
                case .person(let person): try await state.deleteProjectPerson(projectID: projectID, personID: person.id, requestID: id)
                case .settlement(let settlement): try await state.deleteSettlement(projectID: projectID, settlementID: settlement.id, requestID: id)
                }
            } catch { self.error = projectErrorMessage(error) }
        }
    }
}

private struct ProjectEditor: View {
    let project: Project?
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var input: ProjectInput
    @State private var start: Date
    @State private var end: Date
    @State private var hasStart: Bool
    @State private var hasEnd: Bool
    @State private var budget: String
    @State private var people = ""
    @State private var notes: String
    @State private var saving = false
    @State private var error: String?
    @State private var requestID = UUID()

    init(project: Project?) {
        self.project = project
        var value = ProjectInput()
        if let project { value.name = project.name; value.status = project.status }
        _input = State(initialValue: value)
        _start = State(initialValue: project?.start_date.flatMap(CalendarDate.date) ?? Date())
        _end = State(initialValue: project?.end_date.flatMap(CalendarDate.date) ?? Date())
        _hasStart = State(initialValue: project?.start_date != nil)
        _hasEnd = State(initialValue: project?.end_date != nil)
        _budget = State(initialValue: Money.input(project?.budget_c))
        _notes = State(initialValue: project?.notes ?? "")
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("Proyecto") {
                    TextField("Nombre", text: $input.name)
                    Toggle("Fecha de inicio", isOn: $hasStart)
                    if hasStart { DatePicker("Inicio", selection: $start, displayedComponents: .date) }
                    Toggle("Fecha de fin", isOn: $hasEnd)
                    if hasEnd { DatePicker("Fin", selection: $end, displayedComponents: .date) }
                    TextField("Presupuesto de tu parte en MXN (opcional)", text: $budget).keyboardType(.decimalPad)
                    if project == nil { TextField("Personas separadas por coma", text: $people) }
                    if project != nil {
                        Picker("Estado", selection: $input.status) {
                            Text("Activo").tag("activo"); Text("Cerrado").tag("cerrado")
                        }
                    }
                    TextField("Notas (opcional)", text: $notes, axis: .vertical)
                }
                if let error { Text(error).font(.callout).foregroundStyle(.red) }
            }.disabled(saving)
                .navigationTitle(project == nil ? "Nuevo proyecto" : "Editar proyecto").navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { dismiss() }.disabled(saving) }
                    ToolbarItem(placement: .confirmationAction) {
                        if saving { ProgressView() } else { Button("Guardar", action: save).bold() }
                    }
                }.interactiveDismissDisabled(saving)
        }
    }

    private func save() {
        do {
            input.name = input.name.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !input.name.isEmpty else { throw APIError.validation("Escribe el nombre del proyecto.") }
            if hasStart && hasEnd && CalendarDate.string(end) < CalendarDate.string(start) { throw APIError.validation("La fecha de fin debe ser igual o posterior al inicio.") }
            input.start_date = hasStart ? CalendarDate.string(start) : nil
            input.end_date = hasEnd ? CalendarDate.string(end) : nil
            input.budget_c = budget.trimmingCharacters(in: .whitespaces).isEmpty ? nil : try Money.cents(from: budget, allowZero: true)
            input.notes = notes.isEmpty ? nil : notes
            input.people = project == nil ? people.split(separator: ",").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty } : nil
            saving = true; error = nil
            Task {
                defer { saving = false }
                do { try await state.saveProject(input, id: project?.id, requestID: requestID); dismiss() }
                catch { self.error = projectErrorMessage(error) }
            }
        } catch { self.error = error.localizedDescription }
    }
}

private struct ProjectPersonEditor: View {
    let projectID: Int
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var requestID = UUID()
    @State private var saving = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                TextField("Nombre", text: $name)
                if let error { Text(error).foregroundStyle(.red) }
            }.disabled(saving)
                .navigationTitle("Agregar persona").navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { dismiss() }.disabled(saving) }
                    ToolbarItem(placement: .confirmationAction) {
                        if saving { ProgressView() } else { Button("Guardar") { save() }.disabled(name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty) }
                    }
                }.interactiveDismissDisabled(saving)
        }
    }
    private func save() {
        saving = true; error = nil
        Task {
            defer { saving = false }
            do { try await state.addProjectPerson(projectID: projectID, name: name.trimmingCharacters(in: .whitespacesAndNewlines), requestID: requestID); dismiss() }
            catch { self.error = projectErrorMessage(error) }
        }
    }
}

private struct SettlementEditor: View {
    let project: Project
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var personID: Int
    @State private var amount = ""
    @State private var paidMe = true
    @State private var date = Date()
    @State private var requestID = UUID()
    @State private var saving = false
    @State private var error: String?

    init(project: Project) {
        self.project = project
        _personID = State(initialValue: project.people.first?.id ?? 0)
    }
    var body: some View {
        NavigationStack {
            Form {
                Picker("Persona", selection: $personID) { ForEach(project.people) { Text($0.name).tag($0.id) } }
                TextField("Importe en MXN", text: $amount).keyboardType(.decimalPad)
                Picker("Dirección", selection: $paidMe) { Text("Me pagó").tag(true); Text("Le pagué").tag(false) }
                DatePicker("Fecha", selection: $date, displayedComponents: .date)
                if let error { Text(error).foregroundStyle(.red) }
            }.disabled(saving)
                .navigationTitle("Registrar reembolso").navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { dismiss() }.disabled(saving) }
                    ToolbarItem(placement: .confirmationAction) { if saving { ProgressView() } else { Button("Guardar", action: save).bold() } }
                }.interactiveDismissDisabled(saving)
        }
    }
    private func save() {
        do {
            guard project.people.contains(where: { $0.id == personID }) else { throw APIError.validation("Elige una persona.") }
            var input = SettlementInput()
            input.person_id = personID; input.amount_c = try Money.cents(from: amount) * (paidMe ? 1 : -1)
            input.date = CalendarDate.string(date)
            saving = true; error = nil
            Task {
                defer { saving = false }
                do { try await state.addSettlement(input, projectID: project.id, requestID: requestID); dismiss() }
                catch { self.error = projectErrorMessage(error) }
            }
        } catch { self.error = error.localizedDescription }
    }
}

private struct ProjectPaymentRow: Identifiable {
    let id = UUID()
    var method = "efectivo"
    var cardID = 0
    var personID = 0
    var amount = ""
    var movementID: Int?
}

struct AddMovementToProject: View {
    let movement: Movement
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var selected: Project?

    var body: some View {
        let current = state.expenses.first { $0.id == state.resolve(movement.id) } ?? movement
        Group {
            if let selected, let project = state.projects.first(where: { $0.id == state.resolve(selected.id) }) {
                ProjectItemEditor(project: project, item: nil, movement: current)
            } else {
                NavigationStack {
                    List {
                        if current.project_id != nil {
                            Text("Este cargo ya pertenece a \(current.project_name ?? "un proyecto").")
                        } else {
                            let projects = state.projects.filter { $0.status == "activo" }
                            if projects.isEmpty {
                                ContentUnavailableView("No hay proyectos activos", systemImage: "suitcase", description: Text("Crea uno desde Proyectos para agregar este cargo."))
                            }
                            ForEach(projects) { project in
                                Button(project.name) { selected = project }
                            }
                        }
                    }
                    .navigationTitle("Agregar a proyecto").navigationBarTitleDisplayMode(.inline)
                    .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { dismiss() } } }
                }
            }
        }
    }
}

private struct ProjectItemEditor: View {
    let project: Project
    let item: ProjectItem?
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var description: String
    @State private var date: Date
    @State private var category: String
    @State private var notes: String
    @State private var split: Set<Int>
    @State private var payments: [ProjectPaymentRow]
    @State private var photo: PhotosPickerItem?
    @State private var jpeg: Data?
    @State private var receipt: UIImage?
    @State private var loadingPhoto = false
    @State private var loadingReceipt = false
    @State private var saving = false
    @State private var error: String?
    @State private var requestID = UUID()
    @State private var duplicateInput: ProjectItemInput?
    @State private var duplicateCandidates: [MovementCandidate] = []
    @State private var reviewingDuplicate = false

    init(project: Project, item: ProjectItem?, movement: Movement? = nil) {
        self.project = project; self.item = item
        _description = State(initialValue: item?.description ?? movement?.description ?? "")
        _date = State(initialValue: (item?.date ?? movement?.date).flatMap(CalendarDate.date) ?? Date())
        _category = State(initialValue: item?.category ?? movement?.category ?? "")
        _notes = State(initialValue: item?.notes ?? "")
        _split = State(initialValue: Set(item?.split ?? ([0] + project.people.map(\.id))))
        _payments = State(initialValue: item?.payments.map {
            ProjectPaymentRow(method: $0.method, cardID: $0.card_id ?? 0, personID: $0.person_id ?? 0, amount: Money.input($0.amount_c),
                              movementID: $0.existing_movement == false ? nil : $0.movement_id)
        } ?? movement.map { [ProjectPaymentRow(method: "tarjeta", cardID: $0.card_id, amount: Money.input($0.amount_c), movementID: $0.id)] } ?? [ProjectPaymentRow()])
    }

    private var total: Int { payments.reduce(0) { $0 + ((try? Money.cents(from: $1.amount)) ?? 0) } }
    var body: some View {
        NavigationStack {
            Form {
                Section("Gasto") {
                    TextField("Descripción", text: $description)
                    DatePicker("Fecha", selection: $date, displayedComponents: .date)
                    TextField("Categoría (opcional)", text: $category)
                    TextField("Notas (opcional)", text: $notes, axis: .vertical)
                }
                Section("Formas de pago") {
                    ForEach($payments) { $payment in paymentRow($payment) }
                    Button("Agregar forma de pago", systemImage: "plus") { payments.append(ProjectPaymentRow()) }
                    LabeledContent("Suma", value: Money.format(total))
                }
                Section("Participantes · partes iguales") {
                    Toggle("Tú", isOn: participant(0))
                    ForEach(project.people) { person in Toggle(person.name, isOn: participant(person.id)) }
                }
                Section("Ticket") {
                    PhotosPicker(selection: $photo, matching: .images) { Label("Elegir foto del ticket", systemImage: "photo") }
                    if loadingPhoto { ProgressView("Preparando foto…") }
                    if jpeg != nil { Label("Foto lista para guardar en el iPhone", systemImage: "checkmark.circle") }
                    if item?.has_receipt == true {
                        Button("Ver ticket existente") { loadReceipt() }.disabled(loadingReceipt)
                        if loadingReceipt { ProgressView("Cargando ticket…") }
                    }
                    if let receipt {
                        Image(uiImage: receipt).resizable().scaledToFit().frame(maxHeight: 320).accessibilityLabel("Foto del ticket")
                    }
                }
                if let error { Text(error).font(.callout).foregroundStyle(.red) }
            }.disabled(saving || loadingPhoto)
                .navigationTitle(item == nil ? "Nuevo gasto" : "Editar gasto").navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Cerrar") { dismiss() }.disabled(saving || loadingPhoto) }
                    ToolbarItem(placement: .confirmationAction) {
                        if saving { ProgressView() } else { Button("Guardar", action: save).bold().disabled(loadingPhoto) }
                    }
                }.interactiveDismissDisabled(saving || loadingPhoto)
                .confirmationDialog("¿Es un cargo que ya está en Gastos?", isPresented: $reviewingDuplicate, titleVisibility: .visible) {
                    ForEach(duplicateCandidates) { candidate in
                        Button(candidate.choiceLabel) {
                            guard var input = duplicateInput else { return }
                            do {
                                try input.useExistingMovement(candidate)
                                Task { @MainActor in
                                    await Task.yield()
                                    reviewDuplicates(input)
                                }
                            } catch { self.error = error.localizedDescription }
                        }
                    }
                    Button("Es otra compra: crear cargo nuevo") {
                        guard var input = duplicateInput else { return }
                        input.on_duplicate = "create"; persist(input)
                    }
                    Button("Cancelar", role: .cancel) { duplicateInput = nil }
                }
                .onChange(of: photo) { _, selected in
                    guard let selected else { return }
                    loadingPhoto = true; error = nil
                    Task {
                        defer { loadingPhoto = false }
                        do {
                            guard let data = try await selected.loadTransferable(type: Data.self) else { throw APIError.validation("No se pudo cargar la foto.") }
                            let dataJPEG = try AttachmentImage.jpeg(from: data)
                            guard dataJPEG.count <= 10 * 1024 * 1024 else { throw APIError.validation("El ticket debe pesar hasta 10 MB.") }
                            jpeg = dataJPEG; receipt = UIImage(data: dataJPEG)
                        } catch { self.error = error.localizedDescription }
                    }
                }
        }
    }

    private func paymentRow(_ payment: Binding<ProjectPaymentRow>) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if payment.wrappedValue.movementID != nil {
                Label("Cargo existente en Gastos", systemImage: "link").font(.caption).foregroundStyle(.secondary)
            }
            Picker("Forma de pago", selection: payment.method) {
                Text("Efectivo").tag("efectivo")
                Text("Tarjeta").tag("tarjeta")
                if !project.people.isEmpty || payment.wrappedValue.method == "persona" { Text("Pagó otra persona").tag("persona") }
            }.disabled(payment.wrappedValue.movementID != nil)
            if payment.wrappedValue.method == "tarjeta" {
                if payment.wrappedValue.movementID != nil {
                    LabeledContent("Tarjeta", value: state.cards.first { $0.id == state.resolve(payment.wrappedValue.cardID) }?.alias ?? "Tarjeta")
                } else {
                    Picker("Tarjeta", selection: payment.cardID) {
                        Text("Elige una tarjeta").tag(0)
                        ForEach(state.cards.filter { $0.active || $0.id == payment.wrappedValue.cardID }) { Text($0.alias).tag($0.id) }
                    }
                }
            }
            if payment.wrappedValue.method == "persona" {
                Picker("Persona que pagó", selection: payment.personID) {
                    Text("Elige una persona").tag(0)
                    ForEach(project.people) { Text("Pagó \($0.name)").tag($0.id) }
                }
            }
            TextField("Importe en MXN", text: payment.amount).keyboardType(.decimalPad)
            if payments.count > 1 {
                Button("Quitar forma de pago", role: .destructive) { payments.removeAll { $0.id == payment.wrappedValue.id } }
            }
        }.padding(.vertical, 4)
    }

    private func participant(_ id: Int) -> Binding<Bool> {
        Binding(get: { split.contains(id) }, set: { if $0 { split.insert(id) } else { split.remove(id) } })
    }

    private func loadReceipt() {
        guard let item else { return }
        loadingReceipt = true; error = nil
        Task {
            defer { loadingReceipt = false }
            do {
                let data = try await state.receiptData(projectID: project.id, itemID: item.id)
                guard let image = UIImage(data: data) else { throw APIError.incompatible }
                receipt = image
            } catch { self.error = projectErrorMessage(error) }
        }
    }

    private func save() {
        do {
            var input = ProjectItemInput()
            input.description = description.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !input.description.isEmpty else { throw APIError.validation("Escribe la descripción del gasto.") }
            guard !split.isEmpty else { throw APIError.validation("Selecciona al menos un participante.") }
            input.date = CalendarDate.string(date); input.category = category.isEmpty ? nil : category
            input.notes = notes.isEmpty ? nil : notes; input.split = split.map(state.resolve).sorted()
            input.payments = try payments.map { row in
                var payment = ProjectPaymentInput()
                payment.method = row.method; payment.amount_c = try Money.cents(from: row.amount)
                if row.method == "tarjeta" {
                    guard state.cards.contains(where: { $0.id == state.resolve(row.cardID) }) else { throw APIError.validation("Elige una tarjeta para cada pago con tarjeta.") }
                    payment.card_id = state.resolve(row.cardID)
                    payment.movement_id = row.movementID.map(state.resolve)
                }
                if row.method == "persona" {
                    guard project.people.contains(where: { state.resolve($0.id) == state.resolve(row.personID) }) else { throw APIError.validation("Elige quién pagó.") }
                    payment.person_id = state.resolve(row.personID)
                }
                return payment
            }
            guard !input.payments.isEmpty else { throw APIError.validation("Agrega una forma de pago.") }
            input.on_duplicate = "ask"
            reviewDuplicates(input)
        } catch { self.error = error.localizedDescription }
    }

    private func reviewDuplicates(_ input: ProjectItemInput) {
        do {
            let candidates = try Outbox.read().duplicateCandidates(for: input)
            if candidates.isEmpty { persist(input) }
            else { duplicateInput = input; duplicateCandidates = candidates; reviewingDuplicate = true }
        } catch { self.error = error.localizedDescription }
    }

    private func persist(_ input: ProjectItemInput) {
        saving = true; error = nil
        Task {
            defer { saving = false }
            do {
                try await state.saveProjectItem(input, projectID: project.id, itemID: item?.id, requestID: requestID, jpeg: jpeg)
                dismiss(); await state.refresh()
            } catch { self.error = projectErrorMessage(error) }
        }
    }
}

private struct LocalProjectTotals: View {
    let projectID: Int
    @EnvironmentObject private var state: AppState
    var body: some View {
        let totals = state.localItemTotals(projectID)
        if totals.count > 0 {
            Text("+ \(totals.count) gastos sin sincronizar por \(Money.format(totals.amount))")
                .font(.caption).foregroundStyle(.secondary)
        }
    }
}
