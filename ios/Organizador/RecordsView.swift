import SwiftUI
import Charts

struct CardsView: View {
    @EnvironmentObject private var state: AppState
    @State private var selected: Card?
    @State private var creating = false
    var body: some View {
        NavigationStack {
            List {
                ConnectionStatus()
                PendingSection(changes: state.pending.filter { $0.isCard && $0.error != nil })
                CardChartsSection(cards: state.cards)
                if state.cards.isEmpty && !state.isLoading {
                    ContentUnavailableView("Agrega tu primera tarjeta", systemImage: "creditcard", description: Text("Registra su límite y fechas para empezar."))
                }
                ForEach(state.cards) { card in
                    Button { selected = card } label: {
                        VStack(alignment: .leading, spacing: 12) {
                            HStack {
                                Image(systemName: "creditcard.fill").foregroundStyle(Color(hex: card.color))
                                Text(card.alias).font(.headline)
                                if state.pending.contains(where: { $0.isCard && ($0.localID == card.id || $0.resource == "card:\(card.id)") }) { PendingMark() }
                                Spacer()
                                if !card.active { Text("Archivada").font(.caption).foregroundStyle(.secondary) }
                                if let last4 = card.last4 { Text("•• \(last4)").font(.caption.monospaced()) }
                            }
                            HStack {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text("Comprometido").font(.caption).foregroundStyle(.secondary)
                                    Text(Money.format(card.summary?.committed_c ?? 0)).font(.title3.bold())
                                }
                                Spacer()
                                VStack(alignment: .trailing, spacing: 3) {
                                    Text("Disponible").font(.caption).foregroundStyle(.secondary)
                                    Text(Money.format(card.summary?.available_c)).font(.subheadline)
                                }
                            }
                            if let percent = card.summary?.utilization_percent {
                                ProgressView(value: min(max(percent, 0), 100), total: 100)
                                    .tint(percent > 80 ? .orange : .teal)
                                    .accessibilityLabel("Utilización \(Int(percent)) por ciento")
                            }
                            if let due = card.next_due {
                                Text("Próximo vencimiento: \(CalendarDate.display(due))").font(.caption).foregroundStyle(.secondary)
                            }
                        }.padding(.vertical, 10).foregroundStyle(.primary)
                    }.buttonStyle(.plain)
                }
            }.navigationTitle("Mis tarjetas")
                .toolbar { ToolbarItem(placement: .primaryAction) { Button("Agregar tarjeta", systemImage: "plus") { creating = true } } }
                .refreshable { await state.refresh() }
                .sheet(item: $selected) { CardEditor(card: $0).environmentObject(state) }
                .sheet(isPresented: $creating) { CardEditor(card: nil).environmentObject(state) }
        }
    }
}

struct MovementsView: View {
    let kind: String
    @EnvironmentObject private var state: AppState
    @State private var selected: Movement?
    @State private var creating = false
    @State private var loadingMore = false
    @State private var projectMovement: Movement?
    private var records: [Movement] { kind == "gasto" ? state.expenses : state.payments }
    private var title: String { kind == "gasto" ? "Gastos" : "Pagos" }
    // Los cargos de proyectos pendientes se editan desde el proyecto hasta recibir su id del servidor.
    private func isProjectedCharge(_ movement: Movement) -> Bool {
        movement.id < 0 && !state.pending.contains { $0.movementKind != nil && $0.localID == movement.id }
    }
    var body: some View {
        NavigationStack {
            List {
                ConnectionStatus()
                PendingSection(changes: state.pending.filter { $0.movementKind == kind && $0.error != nil })
                if records.isEmpty && !state.isLoading {
                    ContentUnavailableView("Aún no hay \(title.lowercased())", systemImage: kind == "gasto" ? "cart" : "checkmark.circle",
                                           description: Text(state.cards.isEmpty ? "Agrega una tarjeta para comenzar." : "Usa el botón + para registrar uno."))
                }
                ForEach(records) { movement in
                    Button { selected = movement } label: {
                        HStack(alignment: .top, spacing: 12) {
                            Image(systemName: kind == "gasto" ? "arrow.up.right.circle.fill" : "arrow.down.left.circle.fill")
                                .font(.title2).foregroundStyle(kind == "gasto" ? Color.orange : Color.teal)
                            VStack(alignment: .leading, spacing: 5) {
                                HStack {
                                    Text(movement.description).font(.headline)
                                    if movement.id < 0 || state.pending.contains(where: { $0.movementKind != nil && ($0.localID == movement.id || $0.resource == "movement:\(movement.id)") }) { PendingMark() }
                                }
                                Text(movement.card_alias).font(.subheadline).foregroundStyle(.secondary)
                                if let project = movement.project_name {
                                    Label(project, systemImage: "suitcase").font(.caption).foregroundStyle(.secondary)
                                }
                                Text(CalendarDate.display(movement.date)).font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer(minLength: 5)
                            VStack(alignment: .trailing, spacing: 6) {
                                Text(Money.format(movement.amount_c)).font(.subheadline.bold())
                                Text(movement.status.capitalized).font(.caption)
                                    .foregroundStyle(movement.status == "programado" || movement.status == "pendiente" ? Color.orange : Color.secondary)
                            }
                        }.padding(.vertical, 5).foregroundStyle(.primary)
                    }.buttonStyle(.plain)
                        .swipeActions(edge: .leading) {
                            if kind == "gasto" && movement.project_id == nil && !isProjectedCharge(movement) {
                                Button("Agregar a proyecto", systemImage: "suitcase") { projectMovement = movement }.tint(.teal)
                            }
                        }
                        .disabled(isProjectedCharge(movement))
                }
                if (kind == "gasto" ? state.expenseCursor : state.paymentCursor) != nil {
                    Button {
                        loadingMore = true
                        Task { await state.loadMore(kind: kind); loadingMore = false }
                    } label: { HStack { Text("Cargar anteriores"); if loadingMore { ProgressView() } } }
                        .disabled(loadingMore)
                }
            }.navigationTitle(title)
                .toolbar { ToolbarItem(placement: .primaryAction) {
                    Button(kind == "gasto" ? "Agregar gasto" : "Agregar pago", systemImage: "plus") { creating = true }
                        .disabled(!state.cards.contains(where: \.active))
                } }
                .refreshable { await state.refresh() }
                .sheet(item: $selected) { MovementEditor(movement: $0, kind: kind, cards: state.cards).environmentObject(state) }
                .sheet(isPresented: $creating) { MovementEditor(movement: nil, kind: kind, cards: state.cards).environmentObject(state) }
                .sheet(item: $projectMovement) { AddMovementToProject(movement: $0).environmentObject(state) }
        }
    }
}

struct CardEditor: View {
    let card: Card?
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var input: CardInput
    @State private var amount: String
    @State private var saving = false
    @State private var error: String?
    @State private var requestID = UUID()
    private let colors = ["#0F766E", "#2563EB", "#7C3AED", "#DB2777", "#D97706", "#475569"]

    init(card: Card?) {
        self.card = card
        var value = CardInput()
        if let card {
            value.alias = card.alias; value.issuer = card.issuer; value.network = card.network
            value.last4 = card.last4; value.credit_limit_c = card.credit_limit_c
            value.cut_rule = card.cut_rule; value.cut_day = card.cut_day
            value.due_rule = card.due_rule; value.due_value = card.due_value
            value.active = card.active; value.color = card.color
            value.notes = card.notes; value.benefits = card.benefits
        }
        _input = State(initialValue: value)
        _amount = State(initialValue: Money.input(card?.credit_limit_c))
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("Tarjeta") {
                    TextField("Nombre o alias", text: $input.alias)
                    TextField("Banco o emisor", text: $input.issuer)
                    TextField("Últimos 4 dígitos (opcional)", text: $input.last4.text).keyboardType(.numberPad)
                    TextField("Red (Visa, Mastercard…)", text: $input.network.text)
                    TextField("Límite en MXN (opcional)", text: $amount).keyboardType(.decimalPad)
                }
                Section("Corte") {
                    Picker("Regla", selection: $input.cut_rule) {
                        Text("Día del mes").tag("day")
                        Text("Último día del mes").tag("last")
                    }
                    if input.cut_rule == "day" { Stepper("Día \(input.cut_day)", value: $input.cut_day, in: 1...31) }
                }
                Section("Vencimiento") {
                    Picker("Regla", selection: $input.due_rule) {
                        Text("Día del mes").tag("day")
                        Text("Días después del corte").tag("offset")
                    }.onChange(of: input.due_rule) { _, rule in if rule == "day" { input.due_value = min(input.due_value, 31) } }
                    Stepper(input.due_rule == "day" ? "Día \(input.due_value)" : "\(input.due_value) días después",
                            value: $input.due_value, in: 1...(input.due_rule == "day" ? 31 : 90))
                }
                Section("Detalles") {
                    Picker("Color", selection: $input.color) {
                        ForEach(Array(zip(colors, ["Verde", "Azul", "Violeta", "Rosa", "Ámbar", "Gris"])), id: \.0) { color, name in
                            Text(name).tag(color)
                        }
                        if !colors.contains(input.color) { Text("Color actual").tag(input.color) }
                    }
                    TextField("Beneficios (opcional)", text: $input.benefits.text, axis: .vertical)
                    TextField("Notas (opcional)", text: $input.notes.text, axis: .vertical)
                    if card != nil { Toggle("Tarjeta activa", isOn: $input.active) }
                }
                if let error { Section { Text(error).foregroundStyle(.red).font(.callout) } }
            }
            .disabled(saving)
            .navigationTitle(card == nil ? "Nueva tarjeta" : "Editar tarjeta").navigationBarTitleDisplayMode(.inline)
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
            input.credit_limit_c = amount.trimmingCharacters(in: .whitespaces).isEmpty ? nil : try Money.cents(from: amount)
            if input.cut_rule == "last" { input.cut_day = 31 }
            saving = true; error = nil
            Task {
                do {
                    try await state.saveCard(input, existing: card, requestID: requestID)
                    dismiss(); await state.refresh()
                } catch {
                    self.error = error.localizedDescription
                    if case APIError.conflict = error {
                        self.error = "\(error.localizedDescription) Cierra este formulario y vuelve a abrir la tarjeta para editar la versión actual."
                        await state.refresh()
                    }
                }
                saving = false
            }
        } catch { self.error = error.localizedDescription }
    }
}

struct MovementEditor: View {
    let movement: Movement?
    let kind: String
    let cards: [Card]
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var input: MovementInput
    @State private var amount: String
    @State private var date: Date
    @State private var saving = false
    @State private var error: String?
    @State private var requestID = UUID()
    @State private var addingToProject = false
    private var currentMovement: Movement? {
        guard let movement else { return nil }
        return state.expenses.first { $0.id == state.resolve(movement.id) } ?? movement
    }

    init(movement: Movement?, kind: String, cards: [Card]) {
        self.movement = movement; self.kind = kind; self.cards = cards
        var value = MovementInput()
        value.kind = kind; value.card_id = cards.first(where: \.active)?.id ?? 0
        value.status = kind == "pago" ? "programado" : "confirmado"
        value.payment_type = kind == "pago" ? "parcial" : nil
        if let movement {
            value.card_id = movement.card_id; value.description = movement.description
            value.amount_c = movement.amount_c; value.date = movement.date; value.status = movement.status
            value.category = movement.category; value.notes = movement.notes
            value.payment_type = movement.payment_type; value.reference = movement.reference
            value.cycle_override = movement.cycle_override
        }
        _input = State(initialValue: value)
        _amount = State(initialValue: movement.map { Money.input($0.amount_c) } ?? "")
        _date = State(initialValue: movement.flatMap { CalendarDate.date($0.date) } ?? Date())
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("Movimiento") {
                    Picker("Tarjeta", selection: $input.card_id) {
                        ForEach(cards.filter { $0.active || $0.id == input.card_id }) { card in Text(card.alias).tag(card.id) }
                    }
                    TextField("Descripción", text: $input.description)
                    TextField("Importe en MXN", text: $amount).keyboardType(.decimalPad)
                    DatePicker("Fecha", selection: $date, displayedComponents: .date)
                    Picker("Estado", selection: $input.status) {
                        if kind == "pago" {
                            Text("Programado").tag("programado"); Text("Realizado").tag("realizado")
                        } else {
                            Text("Confirmado").tag("confirmado"); Text("Pendiente").tag("pendiente")
                        }
                        Text("Cancelado").tag("cancelado")
                    }
                }
                if kind == "pago" {
                    Section {
                        Picker("Tipo", selection: $input.payment_type.text) {
                            Text("Parcial").tag("parcial"); Text("Para no generar intereses").tag("no_intereses")
                            Text("Mínimo").tag("minimo"); Text("Otro").tag("otro")
                        }
                        TextField("Referencia (opcional)", text: $input.reference.text)
                    } header: { Text("Pago") }
                      footer: { Text("El saldo disminuye cuando guardas el pago como realizado.") }
                } else {
                    Section { TextField("Categoría (opcional)", text: $input.category.text) }
                }
                Section { TextField("Notas (opcional)", text: $input.notes.text, axis: .vertical) }
                if kind == "gasto", let movement = currentMovement {
                    Section("Proyecto") {
                        if let name = movement.project_name { Label(name, systemImage: "suitcase") }
                        else if movement.project_id == nil {
                            Button("Agregar a proyecto", systemImage: "suitcase") { addingToProject = true }
                        }
                    }
                }
                if let error { Section { Text(error).foregroundStyle(.red).font(.callout) } }
            }.disabled(saving)
                .navigationTitle(movement == nil ? (kind == "pago" ? "Nuevo pago" : "Nuevo gasto") : "Editar movimiento")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { dismiss() }.disabled(saving) }
                    ToolbarItem(placement: .confirmationAction) {
                        if saving { ProgressView() } else { Button("Guardar", action: save).bold() }
                    }
                }.interactiveDismissDisabled(saving)
                .sheet(isPresented: $addingToProject) {
                    if let movement = currentMovement { AddMovementToProject(movement: movement).environmentObject(state) }
                }
        }
    }

    private func save() {
        do {
            input.amount_c = try Money.cents(from: amount)
            input.date = CalendarDate.string(date)
            saving = true; error = nil
            Task {
                do {
                    try await state.saveMovement(input, existing: movement, requestID: requestID)
                    dismiss(); await state.refresh()
                } catch {
                    self.error = error.localizedDescription
                    if case APIError.conflict = error {
                        self.error = "\(error.localizedDescription) Cierra este formulario y vuelve a abrir el movimiento para editar la versión actual."
                        await state.refresh()
                    }
                }
                saving = false
            }
        } catch { self.error = error.localizedDescription }
    }
}

/// Los rechazos se revisan aquí; el resto permanece guardado hasta poder enviarse.
struct PendingSection: View {
    let changes: [PendingChange]
    @EnvironmentObject private var state: AppState
    @State private var duplicate: PendingChange?
    @State private var reviewingDuplicate = false
    var body: some View {
        if !changes.isEmpty {
            Section("Por enviar al servidor") {
                ForEach(changes) { change in
                    VStack(alignment: .leading, spacing: 4) {
                        Label(change.title, systemImage: change.error == nil ? "clock.arrow.circlepath" : "exclamationmark.triangle")
                        Text(change.error == nil ? "Pendiente de sincronizar" : "Revisa este cambio").font(.caption).foregroundStyle(.secondary)
                        if let error = change.error { Text(error).font(.caption).foregroundStyle(.red) }
                        if change.duplicateCandidates != nil {
                            Button("Revisar cargos") { duplicate = change; reviewingDuplicate = true }
                        }
                    }
                    .swipeActions {
                        if change.error != nil {
                            Button("Descartar", role: .destructive) { state.discardPending(change) }
                            if change.duplicateCandidates == nil { Button("Reintentar") { state.retryPending(change) } }
                        }
                    }
                }
            }
            .confirmationDialog("¿Es un cargo que ya está en Gastos?", isPresented: $reviewingDuplicate, titleVisibility: .visible, presenting: duplicate) { change in
                ForEach(change.duplicateCandidates ?? []) { candidate in
                    Button(candidate.choiceLabel) { state.resolveDuplicate(change, candidate: candidate) }
                }
                Button("Es otra compra: crear cargo nuevo") { state.resolveDuplicate(change, candidate: nil) }
                Button("Cancelar", role: .cancel) { }
            }
        }
    }
}

private extension Binding where Value == String? {
    var text: Binding<String> {
        Binding<String>(get: { wrappedValue ?? "" }, set: { wrappedValue = $0.isEmpty ? nil : $0 })
    }
}

private extension Color {
    init(hex: String) {
        let value = UInt64(hex.trimmingCharacters(in: CharacterSet(charactersIn: "#")), radix: 16) ?? 0x0F766E
        self.init(red: Double((value >> 16) & 255) / 255, green: Double((value >> 8) & 255) / 255, blue: Double(value & 255) / 255)
    }
}

/// Mismas gráficas que el Resumen web: límite vs. saldo usado por tarjeta y usado vs. disponible.
struct CardChartsSection: View {
    let cards: [Card]
    private var rows: [Card] { cards.filter { $0.active && ($0.credit_limit_c ?? 0) > 0 } }
    private var used: Int { rows.reduce(0) { $0 + ($1.summary?.committed_c ?? 0) } }
    private var limit: Int { rows.reduce(0) { $0 + ($1.credit_limit_c ?? 0) } }

    var body: some View {
        if !rows.isEmpty {
            Section("Límite vs. saldo usado") {
                Chart {
                    ForEach(rows) { card in
                        BarMark(x: .value("Importe", Double(card.credit_limit_c ?? 0) / 100), y: .value("Tarjeta", card.alias))
                            .foregroundStyle(Color.secondary.opacity(0.25))
                        BarMark(x: .value("Importe", Double(card.summary?.committed_c ?? 0) / 100), y: .value("Tarjeta", card.alias))
                            .foregroundStyle(Color(hex: card.color))
                            .annotation(position: .trailing) {
                                Text(Money.format(card.summary?.committed_c ?? 0)).font(.caption2).foregroundStyle(.secondary)
                            }
                    }
                }
                .chartXAxis { AxisMarks { AxisGridLine(); AxisValueLabel() } }
                .frame(height: CGFloat(rows.count) * 34 + 30)
                .accessibilityLabel("Barras de límite y saldo usado por tarjeta")
                .padding(.vertical, 6)
            }
            Section("Usado vs. disponible") {
                HStack(spacing: 16) {
                    Chart {
                        SectorMark(angle: .value("Importe", Double(used)), innerRadius: .ratio(0.62)).foregroundStyle(.orange)
                        SectorMark(angle: .value("Importe", Double(max(limit - used, 0))), innerRadius: .ratio(0.62)).foregroundStyle(.teal)
                    }
                    .frame(width: 120, height: 120)
                    .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 6) {
                        Label("Usado: \(Money.format(used))", systemImage: "circle.fill").foregroundStyle(.orange)
                        Label("Disponible: \(Money.format(max(limit - used, 0)))", systemImage: "circle.fill").foregroundStyle(.teal)
                        Text("Límite total: \(Money.format(limit))").font(.caption).foregroundStyle(.secondary)
                        if limit > 0 { Text("Utilización: \(Int((Double(used) / Double(limit) * 100).rounded())) %").font(.caption).foregroundStyle(.secondary) }
                    }.font(.subheadline)
                }.padding(.vertical, 6)
            }
        }
    }
}

// MARK: - MSI: planes activos e histórico (en línea)

struct MSIView: View {
    @EnvironmentObject private var state: AppState
    @State private var data: MSIList?
    @State private var error: String?
    @State private var busy: Int?

    var body: some View {
        NavigationStack {
            List {
                if let error { Section { Text(error).foregroundStyle(.orange); Button("Reintentar") { Task { await load() } } } }
                if let data {
                    Section {
                        LabeledContent("Cuotas de este ciclo", value: Money.format(data.cycle_charge_c))
                        LabeledContent("Pendiente total", value: Money.format(data.pending_c))
                    }
                    plans("Activos", data.items.filter { $0.state == "activo" }, empty: "Sin planes MSI activos.")
                    plans("Histórico", data.items.filter { $0.state != "activo" }, empty: "Aún no hay planes terminados.")
                } else if error == nil { ProgressView("Cargando planes…") }
            }
            .navigationTitle("MSI")
            .task { await load() }
            .refreshable { await load() }
        }
    }

    private func plans(_ title: String, _ items: [MSIPlan], empty: String) -> some View {
        Section(title) {
            if items.isEmpty { Text(empty).foregroundStyle(.secondary) }
            ForEach(items) { plan in
                VStack(alignment: .leading, spacing: 6) {
                    HStack {
                        Text(plan.description).font(.headline)
                        Spacer()
                        Text(Money.format(plan.total_c)).font(.subheadline.bold())
                    }
                    Text("\(plan.alias) · \(plan.applied) de \(plan.n_installments) cuotas de \(Money.format(plan.installment_c))")
                        .font(.subheadline).foregroundStyle(.secondary)
                    ProgressView(value: Double(plan.applied), total: Double(plan.n_installments))
                    HStack {
                        Text(plan.state == "activo" ? "Pendiente \(Money.format(plan.pending_c))" : plan.state.capitalized)
                        Spacer()
                        Text("Última cuota: \(CalendarDate.display(plan.end_date))")
                    }.font(.caption).foregroundStyle(.secondary)
                }
                .padding(.vertical, 4)
                .swipeActions {
                    if plan.state == "activo" {
                        Button("+1 cuota") { Task { await advance(plan) } }.tint(.teal)
                    }
                }
                .disabled(busy == plan.id)
            }
        }
    }

    private func load() async {
        guard let client = state.client else { return }
        do { data = try await client.msiPlans(); error = nil }
        catch { self.error = error.localizedDescription }
    }

    private func advance(_ plan: MSIPlan) async {
        guard let client = state.client else { return }
        busy = plan.id
        defer { busy = nil }
        do { _ = try await client.advanceMSI(plan.id, requestID: UUID()); await load(); await state.refresh() }
        catch { self.error = error.localizedDescription }
    }
}

// MARK: - Gastos recurrentes y presupuesto mensual (en línea)

struct RecurringView: View {
    @EnvironmentObject private var state: AppState
    @State private var data: RecurringList?
    @State private var error: String?
    @State private var editing: RecurringItem?
    @State private var creating = false
    @State private var registering: RecurringItem?

    var body: some View {
        NavigationStack {
            List {
                if let error { Section { Text(error).foregroundStyle(.orange); Button("Reintentar") { Task { await load() } } } }
                if let data {
                    Section {
                        LabeledContent("Presupuesto del mes", value: Money.format(data.budget.total_c)).bold()
                        LabeledContent("Recurrentes", value: Money.format(data.budget.recurring_c))
                        LabeledContent("Ya registrados", value: Money.format(data.budget.registered_c))
                        LabeledContent("Por registrar", value: Money.format(data.budget.pending_c))
                        LabeledContent("Cuotas MSI del ciclo", value: Money.format(data.budget.msi_c))
                    } header: { Text("Mes \(data.month)") }
                    Section {
                        if data.items.isEmpty { Text("Agrega suscripciones, servicios o cualquier cargo mensual.").foregroundStyle(.secondary) }
                        ForEach(data.items) { item in row(item) }
                    } header: { Text("Recurrentes") }
                      footer: { Text("Registra cada mes el cargo real en la tarjeta donde se cobró; esa tarjeta queda como la habitual.") }
                } else if error == nil { ProgressView("Cargando…") }
            }
            .navigationTitle("Recurrentes")
            .toolbar { ToolbarItem(placement: .primaryAction) { Button("Nuevo recurrente", systemImage: "plus") { creating = true } } }
            .task { await load() }
            .refreshable { await load() }
            .sheet(isPresented: $creating, onDismiss: { Task { await load() } }) { RecurringEditor(item: nil, cards: state.cards) }
            .sheet(item: $editing, onDismiss: { Task { await load() } }) { RecurringEditor(item: $0, cards: state.cards) }
            .sheet(item: $registering, onDismiss: { Task { await load() } }) { RecurringRegister(item: $0, cards: state.cards) }
        }
    }

    private func row(_ item: RecurringItem) -> some View {
        Button { editing = item } label: {
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text(item.description).font(.headline)
                    if !item.active { Text("pausado").font(.caption).foregroundStyle(.secondary) }
                    Spacer()
                    Text(Money.format(item.this_month?.amount_c ?? item.amount_c)).font(.subheadline.bold())
                }
                if let charge = item.this_month {
                    Label("Registrado en \(charge.card_alias) el \(CalendarDate.display(charge.date))", systemImage: "checkmark.circle.fill")
                        .font(.caption).foregroundStyle(.green)
                } else {
                    Text("Día \(item.day) · \(item.card_alias ?? "sin tarjeta habitual")").font(.caption).foregroundStyle(.secondary)
                }
            }
        }
        .tint(.primary)
        .swipeActions {
            if item.active && item.this_month == nil {
                Button("Registrar") { registering = item }.tint(.teal)
            }
        }
    }

    private func load() async {
        guard let client = state.client else { return }
        do { data = try await client.recurring(); error = nil }
        catch { self.error = error.localizedDescription }
    }
}

struct RecurringRegister: View {
    let item: RecurringItem
    let cards: [Card]
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var cardID: Int
    @State private var amount: String
    @State private var date: Date
    @State private var saving = false
    @State private var error: String?
    @State private var requestID = UUID()

    init(item: RecurringItem, cards: [Card]) {
        self.item = item; self.cards = cards
        _cardID = State(initialValue: item.card_id ?? cards.first(where: \.active)?.id ?? 0)
        _amount = State(initialValue: Money.input(item.amount_c))
        _date = State(initialValue: CalendarDate.date(item.due) ?? Date())
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("Tarjeta", selection: $cardID) {
                        ForEach(cards.filter { $0.active || $0.id == cardID }) { Text($0.alias).tag($0.id) }
                    }
                    TextField("Importe en MXN", text: $amount).keyboardType(.decimalPad)
                    DatePicker("Fecha", selection: $date, displayedComponents: .date)
                } footer: { Text("Se guarda como gasto confirmado en esa tarjeta.") }
                if let error { Section { Text(error).foregroundStyle(.red).font(.callout) } }
            }.disabled(saving)
            .navigationTitle(item.description).navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { dismiss() }.disabled(saving) }
                ToolbarItem(placement: .confirmationAction) {
                    if saving { ProgressView() } else { Button("Registrar", action: save).bold() }
                }
            }
        }
    }

    private func save() {
        guard let client = state.client else { return }
        do {
            let input = RecurringRegisterInput(card_id: cardID, amount_c: try Money.cents(from: amount), date: CalendarDate.string(date))
            saving = true; error = nil
            Task {
                do { _ = try await client.registerRecurring(item.id, input, requestID: requestID); dismiss(); await state.refresh() }
                catch { self.error = error.localizedDescription; saving = false }
            }
        } catch { self.error = error.localizedDescription }
    }
}

struct RecurringEditor: View {
    let item: RecurringItem?
    let cards: [Card]
    @EnvironmentObject private var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var input = RecurringInput()
    @State private var amount: String
    @State private var saving = false
    @State private var error: String?
    @State private var confirmDelete = false
    @State private var requestID = UUID()

    init(item: RecurringItem?, cards: [Card]) {
        self.item = item; self.cards = cards
        var value = RecurringInput()
        if let item {
            value.description = item.description; value.amount_c = item.amount_c; value.day = item.day
            value.card_id = item.card_id; value.category = item.category; value.active = item.active; value.notes = item.notes
        }
        _input = State(initialValue: value)
        _amount = State(initialValue: item.map { Money.input($0.amount_c) } ?? "")
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Concepto (suscripción, luz, gimnasio…)", text: $input.description)
                    TextField("Importe estimado en MXN", text: $amount).keyboardType(.decimalPad)
                    Stepper("Día de cobro: \(input.day)", value: $input.day, in: 1...31)
                    Picker("Tarjeta habitual", selection: $input.card_id) {
                        Text("Sin definir").tag(Int?.none)
                        ForEach(cards.filter { $0.active || $0.id == input.card_id }) { Text($0.alias).tag(Int?.some($0.id)) }
                    }
                    TextField("Categoría (opcional)", text: $input.category.text)
                    Toggle("Activo", isOn: $input.active)
                }
                Section { TextField("Notas (opcional)", text: $input.notes.text, axis: .vertical) }
                if item != nil {
                    Section { Button("Eliminar recurrente", role: .destructive) { confirmDelete = true } }
                }
                if let error { Section { Text(error).foregroundStyle(.red).font(.callout) } }
            }.disabled(saving)
            .navigationTitle(item == nil ? "Nuevo recurrente" : "Editar recurrente").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { dismiss() }.disabled(saving) }
                ToolbarItem(placement: .confirmationAction) {
                    if saving { ProgressView() } else { Button("Guardar", action: save).bold() }
                }
            }
            .confirmationDialog("Los gastos ya registrados se conservan.", isPresented: $confirmDelete, titleVisibility: .visible) {
                Button("Eliminar", role: .destructive) { remove() }
            }
        }
    }

    private func save() {
        guard let client = state.client else { return }
        do {
            input.amount_c = try Money.cents(from: amount)
            input.category = input.category ?? ""; input.notes = input.notes ?? ""  // "" borra el valor anterior al editar
            saving = true; error = nil
            Task {
                do { _ = try await client.saveRecurring(input, id: item?.id, requestID: requestID); dismiss() }
                catch { self.error = error.localizedDescription; saving = false }
            }
        } catch { self.error = error.localizedDescription }
    }

    private func remove() {
        guard let client = state.client, let item else { return }
        saving = true
        Task {
            do { try await client.deleteRecurring(item.id, requestID: UUID()); dismiss() }
            catch { self.error = error.localizedDescription; saving = false }
        }
    }
}
