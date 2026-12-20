import SwiftUI
import BackgroundTasks

enum AppTab: Hashable { case dashboard, assistant, proyectos, expenses, payments, recurring, msi, cards, settings }

@MainActor
final class AppRouter: ObservableObject {
    static let shared = AppRouter()
    @Published var tab: AppTab = .dashboard
    @Published var assistantPrefill: String?
    @Published var focusAssistant = false
}

@main
struct OrganizadorApp: App {
    @UIApplicationDelegateAdaptor(SyncAppDelegate.self) private var delegate
    @StateObject private var state = AppState()
    @StateObject private var router = AppRouter.shared
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            Group {
                if state.isLoggedIn { MainView() }
                else { LoginView() }
            }
            .environmentObject(state)
            .environmentObject(router)
            .tint(.teal)
            .onChange(of: scenePhase) { _, phase in
                state.setActive(phase == .active)
            }
        }
    }
}

struct LoginView: View {
    @EnvironmentObject private var state: AppState
    @AppStorage("serverURL") private var server = "https://my-server.example.ts.net"
    @State private var password = ""
    @State private var isLoading = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    VStack(alignment: .leading, spacing: 14) {
                        Image(systemName: "creditcard.fill").font(.system(size: 42)).foregroundStyle(.teal)
                        Text("Tus cuentas,\na tu alcance.").font(.largeTitle.bold())
                        Text("Consulta tus tarjetas y registra cada gasto o pago desde tu iPhone.")
                            .foregroundStyle(.secondary)
                    }.padding(.vertical, 20)
                }.listRowBackground(Color.clear)
                Section("Tu servidor") {
                    TextField("https://tu-servidor.ts.net", text: $server)
                        .keyboardType(.URL).textContentType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                    SecureField("Contraseña", text: $password).textContentType(.password)
                }
                Section {
                    Button {
                        isLoading = true; error = nil
                        Task {
                            do { try await state.login(server: server, password: password); password = "" }
                            catch { self.error = error.localizedDescription }
                            isLoading = false
                        }
                    } label: {
                        HStack { Spacer(); if isLoading { ProgressView() }; Text("Conectar").bold(); Spacer() }
                    }.disabled(isLoading || server.isEmpty || password.isEmpty)
                } footer: {
                    Text("Activa Tailscale en el iPhone para acceder a tu servidor privado. Usa la misma contraseña que en la web.")
                }
                Section {
                    Button {
                        isLoading = true; error = nil
                        Task {
                            // Cuenta pública de la demo en Render: datos ficticios que se reinician cada 6 horas.
                            do { try await state.login(server: "https://organizador-demo-b937.onrender.com", password: "demo1234") }
                            catch { self.error = error.localizedDescription }
                            isLoading = false
                        }
                    } label: {
                        HStack { Spacer(); Text("Probar demo"); Spacer() }
                    }.disabled(isLoading)
                } footer: {
                    Text("Entra a un servidor de prueba con datos ficticios, sin contraseña ni Tailscale. Si estaba dormido tarda cerca de un minuto; si falla, vuelve a intentarlo.")
                }
                if let message = error ?? state.loginMessage {
                    Section { Label(message, systemImage: "exclamationmark.circle").foregroundStyle(.orange) }
                }
            }.navigationTitle("Organizador")
            #if DEBUG
            // Solo para pruebas en simulador, donde el campo seguro no acepta texto pegado.
            .onAppear {
                if password.isEmpty, let value = ProcessInfo.processInfo.environment["ORGANIZADOR_DEBUG_PASSWORD"] { password = value }
            }
            #endif
        }
    }
}

struct MainView: View {
    @EnvironmentObject private var state: AppState
    @EnvironmentObject private var router: AppRouter
    var body: some View {
        TabView(selection: $router.tab) {
            DashboardView().tabItem { Label("Inicio", systemImage: "square.grid.2x2") }.tag(AppTab.dashboard)
            AssistantView().tabItem { Label("Asistente", systemImage: "sparkles") }.badge(state.pendingAssistant.count).tag(AppTab.assistant)
            ProjectsView().tabItem { Label("Proyectos", systemImage: "suitcase") }.tag(AppTab.proyectos)
            MovementsView(kind: "gasto").tabItem { Label("Gastos", systemImage: "arrow.up.right") }.tag(AppTab.expenses)
            MovementsView(kind: "pago").tabItem { Label("Pagos", systemImage: "checkmark.circle") }.tag(AppTab.payments)
            RecurringView().tabItem { Label("Recurrentes", systemImage: "repeat") }.tag(AppTab.recurring)
            MSIView().tabItem { Label("MSI", systemImage: "calendar.badge.clock") }.tag(AppTab.msi)
            CardsView().tabItem { Label("Tarjetas", systemImage: "creditcard") }.tag(AppTab.cards)
            SettingsView().tabItem { Label("Ajustes", systemImage: "gearshape") }.tag(AppTab.settings)
        }
        .task { state.setActive(true) }
    }
}

struct PendingMark: View {
    var body: some View {
        Image(systemName: "clock.arrow.circlepath").font(.caption).foregroundStyle(.secondary)
            .accessibilityLabel("Pendiente de sincronizar")
    }
}

struct ConnectionStatus: View {
    @EnvironmentObject private var state: AppState
    var body: some View {
        let time = state.lastUpdated?.formatted(date: .omitted, time: .shortened) ?? "sin descargar"
        if !state.serverReachable {
            Text("Sin conexión con tu servidor · datos del \(time) · \(state.pending.count) cambios guardados en el iPhone")
                .font(.caption).foregroundStyle(.secondary)
        } else if state.isSyncing || state.isLoading {
            HStack { ProgressView(); Text("Sincronizando…").font(.caption).foregroundStyle(.secondary) }
        } else {
            Text("Datos del \(time) · \(state.pending.count) cambios guardados en el iPhone")
                .font(.caption).foregroundStyle(.secondary)
        }
        if let error = state.errorMessage {
            Label(error, systemImage: "exclamationmark.circle").font(.callout).foregroundStyle(.orange)
        }
    }
}

struct DashboardView: View {
    @EnvironmentObject private var state: AppState
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    ConnectionStatus()
                    if let dashboard = state.dashboard {
                        VStack(alignment: .leading, spacing: 10) {
                            Text("Saldo comprometido").font(.subheadline).opacity(0.85)
                            Text(Money.format(dashboard.totals.committed_c)).font(.system(.largeTitle, design: .rounded).bold())
                                .minimumScaleFactor(0.6).lineLimit(1)
                            Text("Tarjetas con límite registrado").font(.caption).opacity(0.85)
                            Divider().overlay(.white.opacity(0.2))
                            HStack {
                                Metric(title: "Disponible", amount: dashboard.totals.available_c)
                                Spacer()
                                Metric(title: "Límite total", amount: dashboard.totals.credit_limit_c)
                            }
                        }.padding(24).foregroundStyle(.white)
                            .background(LinearGradient(colors: [Color(red: 0.04, green: 0.32, blue: 0.32), .teal], startPoint: .topLeading, endPoint: .bottomTrailing))
                            .clipShape(RoundedRectangle(cornerRadius: 26))
                        if dashboard.totals.cards_without_limit > 0 {
                            Label("Saldo adicional sin límite registrado: \(Money.format(dashboard.totals.committed_without_limit_c))", systemImage: "info.circle")
                                .font(.footnote).foregroundStyle(.secondary)
                        }
                        HStack(alignment: .top, spacing: 12) {
                            StatTile(title: "Pagos programados", amount: dashboard.totals.scheduled_payments_c, icon: "calendar")
                            StatTile(title: "MSI pendientes", amount: dashboard.totals.msi_pending_c, icon: "square.stack.3d.up")
                        }
                        Text("Próximas fechas").font(.title2.bold())
                        if dashboard.upcoming.isEmpty {
                            Text("No hay pagos ni vencimientos en los próximos 30 días.").foregroundStyle(.secondary)
                        }
                        ForEach(dashboard.upcoming) { event in
                            HStack(alignment: .top, spacing: 14) {
                                Image(systemName: event.type == "pago" ? "checkmark.circle" : "calendar")
                                    .font(.title2).foregroundStyle(.teal).frame(width: 30)
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(event.title).font(.headline)
                                    Text(CalendarDate.display(event.date)).font(.subheadline).foregroundStyle(.secondary)
                                }
                                Spacer()
                                if let amount = event.amount_c { Text(Money.format(amount)).font(.subheadline.bold()) }
                            }.padding().background(.background).clipShape(RoundedRectangle(cornerRadius: 16))
                        }
                    } else if !state.isLoading && state.errorMessage == nil {
                        ContentUnavailableView("Tu resumen", systemImage: "creditcard", description: Text("Desliza hacia abajo para actualizar."))
                    }
                }.padding(20)
            }.background(Color(.systemGroupedBackground))
                .navigationTitle("Mi resumen").refreshable { await state.refresh() }
        }
    }
}

private struct Metric: View {
    let title: String
    let amount: Int
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.caption)
            Text(Money.format(amount)).font(.headline).minimumScaleFactor(0.7).lineLimit(1)
        }
    }
}

private struct StatTile: View {
    let title: String
    let amount: Int
    let icon: String
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Image(systemName: icon).foregroundStyle(.teal)
            Text(Money.format(amount)).font(.headline).minimumScaleFactor(0.7).lineLimit(1)
            Text(title).font(.caption).foregroundStyle(.secondary)
        }.frame(maxWidth: .infinity, alignment: .leading).padding(18).background(.background)
            .clipShape(RoundedRectangle(cornerRadius: 18))
    }
}

struct SettingsView: View {
    @EnvironmentObject private var state: AppState
    @State private var isLoggingOut = false
    var body: some View {
        NavigationStack {
            Form {
                Section("Conexión") {
                    LabeledContent("Servidor") { Text(state.server).font(.footnote).textSelection(.enabled) }
                    ConnectionStatus()
                    LabeledContent("Estado", value: state.serverReachable ? "Servidor alcanzable" : "Servidor no alcanzable")
                    LabeledContent("Última sincronización", value: state.lastSyncedAt?.formatted(date: .abbreviated, time: .shortened) ?? "Todavía no")
                    LabeledContent("Pendientes", value: String(state.pending.count))
                    Button("Sincronizar ahora") { Task { await state.synchronize() } }.disabled(state.isSyncing)
                }
                Section("Tu información") {
                    Text("Todo se guarda primero en el iPhone y se sincroniza automáticamente por WiFi o datos móviles.")
                    Text("Para sincronizar, el iPhone necesita alcanzar tu servidor (Tailscale activo). Sin él, todo se guarda en el iPhone.")
                }.font(.callout)
                PendingSection(changes: state.pending)
                Section {
                    Button("Cerrar sesión", role: .destructive) {
                        isLoggingOut = true
                        Task { await state.logout(); isLoggingOut = false }
                    }.disabled(isLoggingOut)
                }
            }.navigationTitle("Ajustes")
        }
    }
}

/// Registro antes de terminar el arranque, incluso si iOS abre la app sólo para sincronizar.
final class SyncAppDelegate: NSObject, UIApplicationDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: BackgroundSync.identifier, using: nil) { task in
            let work = Task {
                var success = false
                do {
                    if let client = SecureSession.storedClient() {
                        let report = try await SyncEngine.shared.sync(with: client)
                        success = report.reachable == true
                    }
                } catch { success = false }
                await MainActor.run { BackgroundSync.scheduleIfNeeded() }
                task.setTaskCompleted(success: success)
            }
            task.expirationHandler = { work.cancel() }
        }
        return true
    }
}

enum BackgroundSync {
    static var identifier: String { (Bundle.main.bundleIdentifier ?? "com.example.organizador") + ".sync" }
    @MainActor static func scheduleIfNeeded() {
        guard !Outbox.load().changes.isEmpty else { return }
        let request = BGAppRefreshTaskRequest(identifier: identifier)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 60)
        BGTaskScheduler.shared.cancel(taskRequestWithIdentifier: identifier)
        do { try BGTaskScheduler.shared.submit(request) }
        catch { NSLog("Organizador: no se pudo programar la sincronización en segundo plano: %@", error.localizedDescription) }
    }
}
