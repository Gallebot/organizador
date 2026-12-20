import Foundation

public enum APIError: LocalizedError, Equatable {
    case validation(String)
    case unauthorized
    case conflict(String)
    case possibleDuplicate(message: String, candidates: [MovementCandidate])
    case server(String)
    case connection
    case incompatible

    public var errorDescription: String? {
        switch self {
        case .validation(let message), .conflict(let message), .server(let message): return message
        case .possibleDuplicate(let message, _): return message
        case .unauthorized: return "La sesión venció. Vuelve a iniciar sesión."
        case .connection: return "Sin conexión con tu servidor. Tus cambios se conservan en el iPhone."
        case .incompatible: return "El servidor no devolvió una respuesta compatible. Comprueba la dirección y la versión de la API."
        }
    }
}

public enum ServerAddress {
    public static func parse(_ raw: String, allowLocalHTTP: Bool = false) throws -> URL {
        let value = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let candidate = URL(string: value)
        let localHTTP = allowLocalHTTP && candidate?.scheme?.lowercased() == "http"
            && ["127.0.0.1", "localhost"].contains(candidate?.host?.lowercased() ?? "")
            && (1...65535).contains(candidate?.port ?? 0)
        guard let url = URL(string: value), let host = url.host, !host.isEmpty,
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil,
              url.path.isEmpty || url.path == "/", url.scheme?.lowercased() == "https" || localHTTP else {
            throw APIError.validation("Usa la dirección HTTPS del servidor, sin rutas ni credenciales: https://tu-servidor.ts.net")
        }
        return url
    }
}

public struct SessionResponse: Codable, Sendable {
    public let token: String
    public let expires_at: String
}

public struct MovementPage: Codable, Sendable {
    public let items: [Movement]
    public let has_more: Bool
    public let next_cursor: Int?
}

private struct APIErrorBody: Decodable {
    struct Detail: Decodable { let code: String; let message: String; let candidates: [MovementCandidate]? }
    let error: Detail
}
private struct LoginInput: Encodable { let password: String; let device_name: String }
private struct OK: Decodable { let ok: Bool }
private struct ProjectPage: Decodable { let items: [Project] }
private struct PersonInput: Encodable { let name: String }
private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

public struct APIClient: Sendable {
    public let baseURL: URL
    public let token: String?
    private let session: URLSession
    private let requestTimeout: TimeInterval?

    public init(baseURL: URL, token: String? = nil, session: URLSession = .shared, requestTimeout: TimeInterval? = nil) {
        self.baseURL = baseURL
        self.token = token
        self.session = session
        self.requestTimeout = requestTimeout
    }

    public func shortTimeout(_ seconds: TimeInterval = 4) -> APIClient {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = seconds
        configuration.timeoutIntervalForResource = seconds
        configuration.waitsForConnectivity = false
        return APIClient(baseURL: baseURL, token: token, session: URLSession(configuration: configuration), requestTimeout: seconds)
    }

    /// Cualquier respuesta HTTP prueba que el servidor se puede alcanzar; no requiere una sesión vigente.
    public func isReachable() async -> Bool {
        var request = URLRequest(url: baseURL.appendingPathComponent("login"))
        request.timeoutInterval = min(5, requestTimeout ?? 5)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        do {
            let (_, response) = try await session.data(for: request, delegate: NoRedirect())
            return response is HTTPURLResponse
        } catch { return false }
    }

    private func request<T: Decodable>(_ path: String, method: String = "GET", body: Data? = nil,
                                      revision: Int? = nil, requestID: UUID? = nil,
                                      query: [URLQueryItem] = [], timeout: TimeInterval? = nil,
                                      contentType: String = "application/json") async throws -> T {
        var components = URLComponents(url: baseURL.appendingPathComponent("api/v1/" + path), resolvingAgainstBaseURL: false)!
        if !query.isEmpty { components.queryItems = query }
        var request = URLRequest(url: components.url!)
        request.httpMethod = method
        request.timeoutInterval = min(timeout ?? 25, requestTimeout ?? .infinity)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        request.setValue(T.self == Data.self ? "image/*" : "application/json", forHTTPHeaderField: "Accept")
        if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        if let body {
            request.httpBody = body
            request.setValue(contentType, forHTTPHeaderField: "Content-Type")
        }
        if let revision { request.setValue("\"\(revision)\"", forHTTPHeaderField: "If-Match") }
        if let requestID { request.setValue(requestID.uuidString, forHTTPHeaderField: "Idempotency-Key") }
        let data: Data
        let response: URLResponse
        do { (data, response) = try await session.data(for: request, delegate: NoRedirect()) }
        catch is CancellationError { throw CancellationError() }
        catch let error as URLError where error.code == .cancelled { throw CancellationError() }
        catch { throw APIError.connection }
        guard let http = response as? HTTPURLResponse else { throw APIError.incompatible }
        if http.statusCode == 401 {
            let error = try? JSONDecoder().decode(APIErrorBody.self, from: data)
            if error?.error.code == "invalid_credentials" {
                throw APIError.validation(error?.error.message ?? "Contraseña incorrecta.")
            }
            throw APIError.unauthorized
        }
        if !(200..<300).contains(http.statusCode) {
            let error = try? JSONDecoder().decode(APIErrorBody.self, from: data)
            let message = error?.error.message ?? "El servidor respondió con un error (\(http.statusCode))."
            if http.statusCode == 409, error?.error.code == "possible_duplicate", let candidates = error?.error.candidates {
                throw APIError.possibleDuplicate(message: message, candidates: candidates)
            }
            if http.statusCode == 409 || http.statusCode == 412 { throw APIError.conflict(message) }
            if (400..<500).contains(http.statusCode) && ![408, 429].contains(http.statusCode) { throw APIError.validation(message) }
            throw APIError.server(message)
        }
        if let raw = data as? T { return raw }
        do { return try JSONDecoder().decode(T.self, from: data) }
        catch { throw APIError.incompatible }
    }

    public func login(password: String, deviceName: String) async throws -> SessionResponse {
        try await request("session", method: "POST", body: JSONEncoder().encode(LoginInput(password: password, device_name: deviceName)))
    }
    public func logout() async throws {
        let _: OK = try await request("session", method: "DELETE")
    }
    public func dashboard() async throws -> Dashboard { try await request("dashboard") }
    public func cards() async throws -> [Card] { try await request("cards") }
    public func interpret(text: String, previousDraftID: Int? = nil, requestID: UUID? = nil) async throws -> AssistantReply {
        try await request("assistant/interpret", method: "POST",
                          body: JSONEncoder().encode(AssistantRequest(text: text, previous_draft_id: previousDraftID)), requestID: requestID, timeout: 60)
    }
    public func confirmDraft(_ id: Int, cardID: Int?, requestID: UUID) async throws -> AssistantConfirmation {
        try await request("assistant/drafts/\(id)/confirm", method: "POST",
                          body: JSONEncoder().encode(AssistantConfirmInput(card_id: cardID)), requestID: requestID)
    }
    public func discardDraft(_ id: Int, requestID: UUID) async throws {
        let _: OK = try await request("assistant/drafts/\(id)/discard", method: "POST", body: Data("{}".utf8), requestID: requestID)
    }
    public func movements(kind: String, cursor: Int? = nil) async throws -> MovementPage {
        var query = [URLQueryItem(name: "kind", value: kind)]
        if let cursor { query.append(URLQueryItem(name: "cursor", value: String(cursor))) }
        return try await request("movements", query: query)
    }
    public func saveCard(_ input: CardInput, id: Int?, revision: Int?, requestID: UUID) async throws -> Card {
        try await request(id.map { "cards/\($0)" } ?? "cards", method: id == nil ? "POST" : "PATCH",
                          body: JSONEncoder().encode(input), revision: revision, requestID: requestID)
    }
    public func saveMovement(_ input: MovementInput, id: Int?, revision: Int?, requestID: UUID) async throws -> Movement {
        try await request(id.map { "movements/\($0)" } ?? "movements", method: id == nil ? "POST" : "PATCH",
                          body: JSONEncoder().encode(input), revision: revision, requestID: requestID)
    }
    public func completePayment(_ payment: Movement, requestID: UUID) async throws -> Movement {
        try await request("payments/\(payment.id)/complete", method: "POST", body: Data("{}".utf8),
                          revision: payment.revision, requestID: requestID)
    }

    public func msiPlans() async throws -> MSIList { try await request("msi") }
    public func advanceMSI(_ id: Int, requestID: UUID) async throws -> MSIPlan {
        try await request("msi/\(id)/advance", method: "POST", body: Data("{}".utf8), requestID: requestID)
    }
    public func recurring() async throws -> RecurringList { try await request("recurring") }
    public func saveRecurring(_ input: RecurringInput, id: Int?, requestID: UUID) async throws -> RecurringItem {
        try await request(id.map { "recurring/\($0)" } ?? "recurring", method: id == nil ? "POST" : "PATCH",
                          body: JSONEncoder().encode(input), requestID: requestID)
    }
    public func deleteRecurring(_ id: Int, requestID: UUID) async throws {
        let _: OK = try await request("recurring/\(id)", method: "DELETE", requestID: requestID)
    }
    public func registerRecurring(_ id: Int, _ input: RecurringRegisterInput, requestID: UUID) async throws -> RecurringItem {
        try await request("recurring/\(id)/register", method: "POST", body: JSONEncoder().encode(input), requestID: requestID)
    }

    public func projects() async throws -> [Project] {
        let page: ProjectPage = try await request("projects")
        return page.items
    }
    public func project(_ id: Int) async throws -> Project { try await request("projects/\(id)") }
    public func saveProject(_ input: ProjectInput, id: Int?, requestID: UUID) async throws -> Project {
        try await request(id.map { "projects/\($0)" } ?? "projects", method: id == nil ? "POST" : "PATCH",
                          body: JSONEncoder().encode(input), requestID: requestID)
    }
    public func deleteProject(_ id: Int, requestID: UUID) async throws {
        let _: OK = try await request("projects/\(id)", method: "DELETE", requestID: requestID)
    }
    public func addProjectPerson(projectID: Int, name: String, requestID: UUID) async throws -> Project {
        try await request("projects/\(projectID)/people", method: "POST",
                          body: JSONEncoder().encode(PersonInput(name: name)), requestID: requestID)
    }
    public func deleteProjectPerson(projectID: Int, personID: Int, requestID: UUID) async throws -> Project {
        try await request("projects/\(projectID)/people/\(personID)", method: "DELETE", requestID: requestID)
    }
    public func saveProjectItem(_ input: ProjectItemInput, projectID: Int, itemID: Int?, requestID: UUID) async throws -> Project {
        let path = "projects/\(projectID)/items" + (itemID.map { "/\($0)" } ?? "")
        return try await request(path, method: itemID == nil ? "POST" : "PATCH",
                                 body: JSONEncoder().encode(input), requestID: requestID)
    }
    public func deleteProjectItem(projectID: Int, itemID: Int, requestID: UUID) async throws -> Project {
        try await request("projects/\(projectID)/items/\(itemID)", method: "DELETE", requestID: requestID)
    }
    public func addSettlement(_ input: SettlementInput, projectID: Int, requestID: UUID) async throws -> Project {
        try await request("projects/\(projectID)/settlements", method: "POST",
                          body: JSONEncoder().encode(input), requestID: requestID)
    }
    public func deleteSettlement(projectID: Int, settlementID: Int, requestID: UUID) async throws -> Project {
        try await request("projects/\(projectID)/settlements/\(settlementID)", method: "DELETE", requestID: requestID)
    }
    public func uploadReceipt(projectID: Int, itemID: Int, jpeg: Data, requestID: UUID? = nil) async throws -> Project {
        guard jpeg.count <= 10 * 1024 * 1024 else { throw APIError.validation("El ticket debe pesar hasta 10 MB.") }
        return try await request("projects/\(projectID)/items/\(itemID)/receipt", method: "PUT", body: jpeg,
                                 requestID: requestID, timeout: 60, contentType: "image/jpeg")
    }
    public func receiptData(projectID: Int, itemID: Int) async throws -> Data {
        try await request("projects/\(projectID)/items/\(itemID)/receipt")
    }
    public func readStatement(data: Data, contentType: String, filename: String, cardID: Int? = nil, requestID: UUID? = nil) async throws -> AssistantReply {
        guard data.count <= 15 * 1024 * 1024 else { throw APIError.validation("El estado de cuenta debe pesar hasta 15 MB.") }
        var query = [URLQueryItem(name: "filename", value: filename)]
        if let cardID { query.append(URLQueryItem(name: "card_id", value: String(cardID))) }
        return try await request("assistant/statement", method: "POST", body: data, requestID: requestID, query: query,
                                 timeout: 120, contentType: contentType)
    }

}
