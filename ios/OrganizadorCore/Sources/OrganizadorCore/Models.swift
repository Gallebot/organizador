import Foundation

public struct AssistantRequest: Codable, Sendable {
    public let text: String
    public let previous_draft_id: Int?
    public init(text: String, previous_draft_id: Int? = nil) {
        self.text = text; self.previous_draft_id = previous_draft_id
    }
}

public struct AssistantAction: Codable, Sendable {
    public let type: String
    public let summary: String
    public let card_id: Int?
    public let card_alias: String?
    public let description: String?
    public let amount_c: Int?
    public let date: String?
    public let status: String?
    public let category: String?
    public let payment_type: String?
    public let installments: Int?
    public let installment_c: Int?
    public let project_name: String?
    public let statement: StatementPreview?
    public let missing: [String]
    public let ready: Bool
}

public struct AssistantReply: Codable, Sendable {
    public let draft_id: Int?
    public let kind: String
    public let message: String
    public let ready: Bool
    public let missing_card: Bool
    public let actions: [AssistantAction]
}

public struct AssistantConfirmInput: Codable, Sendable {
    public let card_id: Int?
    public init(card_id: Int? = nil) { self.card_id = card_id }
}

public struct CreatedRecord: Codable, Sendable {
    public let type: String
    public let id: Int
}

public struct AssistantConfirmation: Codable, Sendable {
    public let message: String
    public let created: [CreatedRecord]
    public let review_path: String?
}

public struct Card: Codable, Identifiable, Equatable, Sendable {
    public let id: Int
    public var alias: String
    public var issuer: String
    public var network: String?
    public var last4: String?
    public var credit_limit_c: Int?
    public var cut_rule: String
    public var cut_day: Int
    public var due_rule: String
    public var due_value: Int
    public var active: Bool
    public var currency: String
    public var color: String
    public var notes: String?
    public var benefits: String?
    public var revision: Int
    public var summary: CardSummary?
    public var next_cut: String?
    public var next_due: String?
}

public struct CardSummary: Codable, Equatable, Sendable {
    public let regular_c: Int
    public let committed_c: Int
    public let available_c: Int?
    public let msi_pending_c: Int
    public let scheduled_c: Int
    public let utilization_percent: Double?
}

public struct Dashboard: Codable, Sendable {
    public let cards: [Card]
    public let totals: DashboardTotals
    public let upcoming: [UpcomingEvent]
    public let as_of: String
}

public struct DashboardTotals: Codable, Sendable {
    public let credit_limit_c: Int
    public let committed_c: Int
    public let available_c: Int
    public let msi_pending_c: Int
    public let scheduled_payments_c: Int
    public let utilization_percent: Double?
    public let cards_without_limit: Int
    public let committed_without_limit_c: Int
}

public struct UpcomingEvent: Codable, Identifiable, Sendable {
    public var id: String { "\(date)-\(type)-\(title)" }
    public let date: String
    public let type: String
    public let title: String
    public let amount_c: Int?
}

public struct Movement: Codable, Identifiable, Equatable, Sendable {
    public let id: Int
    public let card_id: Int
    public let card_alias: String
    public let kind: String
    public let description: String
    public var amount_c: Int
    public let date: String
    public let status: String
    public let category: String?
    public let notes: String?
    public let payment_type: String?
    public let reference: String?
    public let cycle_override: String?
    public let revision: Int
    public var project_id: Int? = nil
    public var project_name: String? = nil
}

public struct MovementCandidate: Codable, Identifiable, Equatable, Sendable {
    public let id: Int
    public let card_id: Int
    public let card_alias: String
    public let description: String
    public let amount_c: Int
    public let date: String

    public var choiceLabel: String {
        "Usar el cargo de \(Money.format(amount_c)) en \(card_alias) del \(CalendarDate.display(date)) (\(description))"
    }
}

public struct CardInput: Codable, Sendable {
    public var alias = ""
    public var issuer = ""
    public var network: String? = nil
    public var last4: String? = nil
    public var credit_limit_c: Int? = nil
    public var cut_rule = "day"
    public var cut_day = 1
    public var due_rule = "day"
    public var due_value = 1
    public var active = true
    public var color = "#0F766E"
    public var notes: String? = nil
    public var benefits: String? = nil
    public init() {}
}

public struct MovementInput: Codable, Sendable {
    public var card_id = 0
    public var kind = "gasto"
    public var description = ""
    public var amount_c = 0
    public var date = ""
    public var status = "confirmado"
    public var category: String? = nil
    public var notes: String? = nil
    public var payment_type: String? = nil
    public var reference: String? = nil
    public var cycle_override: String? = nil
    public init() {}
}

public enum Money {
    public static func format(_ cents: Int?) -> String {
        guard let cents else { return "Sin límite registrado" }
        let formatter = NumberFormatter()
        formatter.numberStyle = .currency
        formatter.currencyCode = "MXN"
        formatter.locale = Locale(identifier: "es_MX")
        return formatter.string(from: NSDecimalNumber(value: cents).dividing(by: 100)) ?? "—"
    }

    public static func input(_ cents: Int?) -> String {
        guard let cents else { return "" }
        let absolute = abs(cents)
        return "\(cents < 0 ? "-" : "")\(absolute / 100).\(String(format: "%02d", absolute % 100))"
    }

    public static func cents(from text: String, allowZero: Bool = false) throws -> Int {
        let cleaned = text.trimmingCharacters(in: .whitespacesAndNewlines).replacingOccurrences(of: ",", with: ".")
        guard cleaned.range(of: #"^[0-9]+(?:\.[0-9]{1,2})?$"#, options: .regularExpression) != nil else {
            throw APIError.validation("Escribe el importe sin separadores de miles y con hasta dos decimales.")
        }
        let parts = cleaned.split(separator: ".")
        guard let whole = Int(parts[0]), whole <= 10_000_000_000 else {
            throw APIError.validation("El importe es demasiado grande.")
        }
        let fraction = parts.count == 2 ? String(parts[1]).padding(toLength: 2, withPad: "0", startingAt: 0) : "00"
        let value = whole * 100 + (Int(fraction) ?? 0)
        guard value <= 1_000_000_000_000, value > 0 || (allowZero && value == 0) else {
            throw APIError.validation("El importe debe ser mayor que cero y estar dentro del límite permitido.")
        }
        return value
    }
}

public enum CalendarDate {
    public static func string(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.string(from: date)
    }
    public static func date(_ value: String) -> Date? {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        formatter.isLenient = false
        return formatter.date(from: value)
    }
    public static func display(_ value: String) -> String {
        guard let date = date(value) else { return value }
        return date.formatted(.dateTime.day().month(.abbreviated).year().locale(Locale(identifier: "es_MX")))
    }
}

public struct StatementPreview: Codable, Sendable {
    public let cut_date: String?
    public let due_date: String?
    public let balance_c: Int?
    public let pay_no_interest_c: Int?
    public let min_payment_c: Int?
    public let n_txns: Int
    public let n_new: Int
    public let n_matched: Int
    public let n_review: Int
}

public struct Project: Codable, Identifiable, Sendable {
    public var id: Int
    public var name: String
    public var start_date: String?
    public var end_date: String?
    public var budget_c: Int?
    public var status: String
    public var notes: String?
    public var people: [ProjectPerson]
    public var items: [ProjectItem]
    public var settlements: [ProjectSettlement]
    public var summary: ProjectSummary
    /// Sólo en la respuesta de crear/editar un gasto: id del gasto guardado (para subir su ticket).
    public var saved_item_id: Int?
}

public struct ProjectPerson: Codable, Identifiable, Sendable {
    public var id: Int
    public var name: String
}

public struct ProjectItem: Codable, Identifiable, Sendable {
    public var id: Int
    public var description: String
    public var date: String
    public var category: String?
    public var notes: String?
    public var split: [Int]
    public var has_receipt: Bool
    public var total_c: Int
    public var payments: [ProjectPayment]
}

public struct ProjectPayment: Codable, Identifiable, Sendable {
    public var id: Int
    public var method: String
    public var amount_c: Int
    public var card_id: Int?
    public var card_alias: String?
    public var person_id: Int?
    public var person_name: String?
    public var movement_id: Int? = nil
    // Procedencia local: se conserva al actualizar el proyecto desde el servidor.
    public var existing_movement: Bool? = nil
}

public struct ProjectSettlement: Codable, Identifiable, Sendable {
    public var id: Int
    public var person_id: Int
    public var name: String
    public var amount_c: Int
    public var date: String
    public var notes: String?
}

public struct NamedAmount: Codable, Sendable {
    public var name: String
    public var amount_c: Int
}

public struct ProjectBalance: Codable, Sendable {
    public var person_id: Int
    public var name: String
    public var paid_c: Int
    public var share_c: Int
    public var settled_c: Int
    public var net_c: Int
}

public struct ProjectSummary: Codable, Sendable {
    public var total_c: Int
    public var paid_by_me_c: Int
    public var my_share_c: Int
    public var budget_left_c: Int?
    public var cash_c: Int
    public var others_c: Int
    public var by_card: [NamedAmount]
    public var by_category: [NamedAmount]
    public var balances: [ProjectBalance]
}

public struct ProjectInput: Codable, Sendable {
    public var name = ""
    public var start_date: String?
    public var end_date: String?
    public var budget_c: Int?
    public var status = "activo"
    public var notes: String?
    public var people: [String]?
    public init() {}

    enum CodingKeys: String, CodingKey { case name, start_date, end_date, budget_c, status, notes, people }
    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(name, forKey: .name)
        // Un null explícito permite quitar fechas, presupuesto y notas al editar.
        try container.encode(start_date, forKey: .start_date)
        try container.encode(end_date, forKey: .end_date)
        try container.encode(budget_c, forKey: .budget_c)
        try container.encode(status, forKey: .status)
        try container.encode(notes, forKey: .notes)
        try container.encodeIfPresent(people, forKey: .people)
    }
}

public struct ProjectPaymentInput: Codable, Sendable {
    public var method = "efectivo"
    public var amount_c = 0
    public var card_id: Int?
    public var person_id: Int?
    public var movement_id: Int?
    public init() {}
}

public struct ProjectItemInput: Codable, Sendable {
    public var description = ""
    public var date = ""
    public var category: String?
    public var notes: String?
    public var split: [Int] = []
    public var payments: [ProjectPaymentInput] = []
    public var on_duplicate: String?
    public init() {}

    public mutating func useExistingMovement(_ candidate: MovementCandidate) throws {
        guard !payments.contains(where: { $0.movement_id == candidate.id }),
              let index = payments.firstIndex(where: {
                  $0.method == "tarjeta" && $0.movement_id == nil && $0.card_id == candidate.card_id && $0.amount_c == candidate.amount_c
              }) else { throw APIError.validation("Este cargo ya no corresponde a un pago nuevo. Revisa el gasto.") }
        payments[index].movement_id = candidate.id
    }
}

public struct SettlementInput: Codable, Sendable {
    public var person_id = 0
    public var amount_c = 0
    public var date = ""
    public var notes: String?
    public init() {}
}

// MARK: - MSI (histórico) y gastos recurrentes. Sólo en línea: se leen y se guardan directo en el servidor.

public struct MSIPlan: Codable, Identifiable, Sendable {
    public let id: Int
    public let card_id: Int
    public let alias: String
    public let description: String
    public let total_c: Int
    public let purchase_date: String
    public let n_installments: Int
    public let installment_c: Int
    public let first_charge_date: String?
    public let applied: Int
    public let state: String          // activo | terminado | cancelado
    public let pending_c: Int
    public let cycle_charge_c: Int
    public let paid_c: Int
    public let end_date: String
    public let notes: String?
}

public struct MSIList: Codable, Sendable {
    public let items: [MSIPlan]
    public let cycle_charge_c: Int
    public let pending_c: Int
}

public struct RecurringCharge: Codable, Sendable {
    public let movement_id: Int
    public let amount_c: Int
    public let date: String
    public let card_id: Int
    public let card_alias: String
}

public struct RecurringItem: Codable, Identifiable, Sendable {
    public let id: Int
    public let description: String
    public let amount_c: Int
    public let day: Int
    public let card_id: Int?
    public let card_alias: String?
    public let category: String?
    public let notes: String?
    public let active: Bool
    public let due: String
    public let this_month: RecurringCharge?
}

public struct RecurringBudget: Codable, Sendable {
    public let recurring_c: Int
    public let registered_c: Int
    public let pending_c: Int
    public let msi_c: Int
    public let total_c: Int
}

public struct RecurringList: Codable, Sendable {
    public let month: String
    public let budget: RecurringBudget
    public let items: [RecurringItem]
}

public struct RecurringInput: Codable, Sendable {
    public var description = ""
    public var amount_c = 0
    public var day = 1
    public var card_id: Int? = nil
    public var category: String? = nil
    public var active = true
    public var notes: String? = nil
    public init() {}
}

public struct RecurringRegisterInput: Codable, Sendable {
    public var card_id: Int
    public var amount_c: Int
    public var date: String
    public init(card_id: Int, amount_c: Int, date: String) { self.card_id = card_id; self.amount_c = amount_c; self.date = date }
}
