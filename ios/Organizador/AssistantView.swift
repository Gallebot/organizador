import SwiftUI
import PhotosUI
import UniformTypeIdentifiers

struct AssistantView: View {
    @EnvironmentObject private var state: AppState
    @EnvironmentObject private var router: AppRouter
    @Environment(\.openURL) private var openURL
    @State private var input = ""
    @State private var error: String?
    @State private var notice: String?
    @State private var importingStatement = false
    @State private var choosingStatementPhoto = false
    @State private var statementPhoto: PhotosPickerItem?
    @State private var loadingPhoto = false
    @FocusState private var inputFocused: Bool

    var body: some View {
        NavigationStack {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 16) {
                        ConnectionStatus()
                        if state.assistantResults.isEmpty && state.pendingAssistant.isEmpty { suggestions }
                        ForEach(state.assistantResults) { result in
                            VStack(alignment: .leading, spacing: 12) {
                                Text(result.message).textSelection(.enabled)
                                if let path = result.reviewPath, let baseURL = state.client?.baseURL,
                                   let url = URL(string: path, relativeTo: baseURL), url.host == baseURL.host {
                                    Button("Revisar en la web", systemImage: "safari") { openURL(url) }
                                }
                                if let reply = result.reply, reply.kind == "acciones" {
                                    ForEach(Array(reply.actions.enumerated()), id: \.offset) { _, action in actionCard(action) }
                                    if let id = reply.draft_id, !result.resolved { AssistantDraftControls(reply: reply, draftID: id) }
                                }
                            }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
                                .background(Color(.secondarySystemGroupedBackground)).clipShape(RoundedRectangle(cornerRadius: 18))
                        }
                        // La respuesta reutiliza el UUID del cambio; con el mismo id en este LazyVStack la fila pendiente no se redibuja.
                        ForEach(state.pendingAssistant, id: \.pendingRowID) { change in
                            VStack(alignment: .leading, spacing: 8) {
                                Text(change.title).textSelection(.enabled)
                                HStack { PendingMark(); Text("Pendiente de sincronizar").font(.caption).foregroundStyle(.secondary) }
                                if let error = change.error { Text(error).font(.callout).foregroundStyle(.orange) }
                            }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
                                .background(Color.teal.opacity(0.12)).clipShape(RoundedRectangle(cornerRadius: 18))
                        }
                        if loadingPhoto { ProgressView("Preparando foto…") }
                        if let notice { Text(notice).font(.caption).foregroundStyle(.secondary) }
                        if let error { Label(error, systemImage: "exclamationmark.circle").foregroundStyle(.orange).font(.callout) }
                        Color.clear.frame(height: 1).id("bottom")
                    }.padding(16)
                }.onChange(of: state.assistantResults.count) { _, _ in withAnimation { proxy.scrollTo("bottom", anchor: .bottom) } }
                    .onChange(of: state.pendingAssistant.count) { _, _ in withAnimation { proxy.scrollTo("bottom", anchor: .bottom) } }
            }
            .background(Color(.systemGroupedBackground))
            .navigationTitle("Asistente")
            .safeAreaInset(edge: .bottom) { inputBar }
            .fileImporter(isPresented: $importingStatement, allowedContentTypes: [.pdf]) { result in
                switch result {
                case .success(let url): importStatement(url)
                case .failure(let error): self.error = error.localizedDescription
                }
            }
            .photosPicker(isPresented: $choosingStatementPhoto, selection: $statementPhoto, matching: .images)
            .onChange(of: statementPhoto) { _, photo in
                guard let photo, !loadingPhoto else { return }
                loadingPhoto = true; error = nil
                Task {
                    defer { loadingPhoto = false; statementPhoto = nil }
                    do {
                        guard let data = try await photo.loadTransferable(type: Data.self) else { throw APIError.validation("No se pudo cargar la foto.") }
                        try state.queueStatement(AttachmentImage.jpeg(from: data), contentType: "image/jpeg", filename: "estado-de-cuenta.jpg")
                        savedNotice()
                    } catch { self.error = error.localizedDescription }
                }
            }
            .onAppear { applyRoute() }
            .onChange(of: router.assistantPrefill) { _, _ in applyRoute() }
            .onChange(of: router.focusAssistant) { _, _ in applyRoute() }
        }
    }

    private var suggestions: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Cuéntame qué quieres registrar o consultar. Puedes escribir o usar el dictado del teclado.")
                .foregroundStyle(.secondary)
            ForEach([("Agregar un gasto", "Gasto de 250 en gasolina con la "),
                      ("Compra a MSI", "Compré algo de 6000 a 6 MSI con la "),
                      ("Registrar un pago", "Pagué 1500 a la "),
                      ("¿Cuánto debo?", "¿Cuánto debo en mis tarjetas?"),
                      ("Gasto de viaje", "Agrega al viaje a ")], id: \.0) { title, template in
                Button(title) { input = template; inputFocused = true }.buttonStyle(.bordered).clipShape(Capsule())
            }
            Button("Leer estado de cuenta", systemImage: "doc.text.magnifyingglass") { importingStatement = true }
                .buttonStyle(.bordered).clipShape(Capsule())
        }.padding(.vertical)
    }

    private var inputBar: some View {
        VStack(alignment: .leading, spacing: 6) {
            if input.count > 500 { Text("Usa hasta 500 caracteres.").font(.caption).foregroundStyle(.orange) }
            HStack(alignment: .bottom, spacing: 12) {
                Menu {
                    Button("Estado de cuenta PDF", systemImage: "doc") { importingStatement = true }
                    Button("Foto del estado de cuenta", systemImage: "photo") { choosingStatementPhoto = true }
                } label: { Image(systemName: "paperclip").font(.title2).frame(minWidth: 44, minHeight: 44) }
                    .accessibilityLabel("Adjuntar estado de cuenta").disabled(loadingPhoto)
                TextField("Ej.: gasto de 250 en gasolina con la Nu", text: $input, axis: .vertical)
                    .lineLimit(1...5).focused($inputFocused).padding(12)
                    .background(Color(.secondarySystemGroupedBackground)).clipShape(RoundedRectangle(cornerRadius: 16))
                Button(action: send) { Image(systemName: "arrow.up.circle.fill").font(.system(size: 34)) }
                    .accessibilityLabel("Guardar petición")
                    .disabled(input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || input.count > 500)
            }
        }.padding().background(.bar)
    }

    private func actionCard(_ action: AssistantAction) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(action.summary, systemImage: action.type == "estado_cuenta" ? "doc.text.magnifyingglass" : "sparkles")
                .font(.callout).fixedSize(horizontal: false, vertical: true)
            if let statement = action.statement {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Fecha límite: \(statement.due_date.map(CalendarDate.display) ?? "No indicada")")
                    Text("Pago para no generar intereses: \(statement.pay_no_interest_c.map { Money.format($0) } ?? "No indicado")")
                    Text("Pago mínimo: \(statement.min_payment_c.map { Money.format($0) } ?? "No indicado")")
                    Text("\(statement.n_new) nuevos · \(statement.n_matched) ya registrados · \(statement.n_review) por revisar")
                }.font(.caption).foregroundStyle(.secondary)
            }
            if !action.missing.isEmpty { Text("Falta: \(action.missing.joined(separator: ", "))").font(.caption).foregroundStyle(.orange) }
        }.frame(maxWidth: .infinity, alignment: .leading).padding(12)
            .background(Color(.tertiarySystemGroupedBackground)).clipShape(RoundedRectangle(cornerRadius: 12))
    }
    private func applyRoute() {
        if let prefill = router.assistantPrefill { input = prefill; router.assistantPrefill = nil }
        if router.focusAssistant { inputFocused = true; router.focusAssistant = false }
    }
    private func savedNotice() {
        error = nil
        notice = "Guardado en el iPhone; se sincroniza solo cuando tu servidor esté disponible. Te pediré confirmar el borrador aquí."
    }
    private func send() {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, text.count <= 500 else { return }
        do {
            let previousID = state.assistantResults.last { !$0.resolved && $0.reply?.draft_id != nil }?.reply?.draft_id
            try state.queueAssistant(text, previousDraftID: previousID)
            input = ""; inputFocused = false; savedNotice()
        } catch { self.error = error.localizedDescription }
    }
    private func importStatement(_ url: URL) {
        do {
            let access = url.startAccessingSecurityScopedResource()
            defer { if access { url.stopAccessingSecurityScopedResource() } }
            let size = try url.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
            guard size <= 15 * 1024 * 1024 else { throw APIError.validation("El estado de cuenta debe pesar hasta 15 MB.") }
            try state.queueStatement(Data(contentsOf: url), contentType: "application/pdf", filename: url.lastPathComponent)
            savedNotice()
        } catch { self.error = error.localizedDescription }
    }
}

private struct AssistantDraftControls: View {
    let reply: AssistantReply
    let draftID: Int
    @EnvironmentObject private var state: AppState
    @State private var selectedCardID: Int?
    @State private var error: String?
    private var cards: [Card] { state.cards.filter(\.active) }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if state.draftQueued(draftID) {
                HStack { PendingMark(); Text("Decisión guardada en el iPhone").font(.caption).foregroundStyle(.secondary) }
            } else {
                if reply.missing_card {
                    Picker("Tarjeta", selection: $selectedCardID) {
                        Text("Elige una tarjeta").tag(nil as Int?)
                        ForEach(cards) { Text($0.alias).tag(Optional($0.id)) }
                    }.pickerStyle(.menu)
                    if cards.isEmpty { Text("Agrega una tarjeta activa en Tarjetas para guardar.").font(.caption).foregroundStyle(.secondary) }
                }
                HStack {
                    Button("Guardar") {
                        do { try state.confirmDraft(draftID, cardID: reply.missing_card ? selectedCardID : nil) }
                        catch { self.error = error.localizedDescription }
                    }.buttonStyle(.borderedProminent)
                        .disabled(!(reply.ready || (reply.missing_card && cards.contains { $0.id == selectedCardID })))
                    Button("Descartar") {
                        do { try state.discardDraft(draftID) } catch { self.error = error.localizedDescription }
                    }.buttonStyle(.bordered)
                }
            }
            if let error { Text(error).font(.callout).foregroundStyle(.orange) }
        }
    }
}

private extension PendingChange {
    var pendingRowID: String { "pending-\(id.uuidString)" }
}
