import Foundation

/// Parses server timestamps and renders deadlines without inventing precision:
/// a date-only deadline never gains a time of day.
public enum DellaDates {
    public static func parseInstant(_ s: String) -> Date? {
        let withFraction = Date.ISO8601FormatStyle(includingFractionalSeconds: true)
        let plain = Date.ISO8601FormatStyle()
        return (try? withFraction.parse(s)) ?? (try? plain.parse(s))
    }

    /// Parses `YYYY-MM-DD` as a calendar date (components only, no instant).
    public static func parseDay(_ s: String) -> DateComponents? {
        let parts = s.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3 else { return nil }
        return DateComponents(year: parts[0], month: parts[1], day: parts[2])
    }

    /// Human label for a deadline, shown in the deadline's own zone (or the home zone if floating).
    public static func dueLabel(_ due: DueDTO, homeTimeZone: TimeZone = .current, now: Date = .now,
                                locale: Locale = .current) -> String? {
        switch due.kind {
        case .none:
            return nil
        case .date:
            guard let on = due.on, let comps = parseDay(on) else { return nil }
            let tz = due.timezone.flatMap(TimeZone.init(identifier:)) ?? homeTimeZone
            var cal = Calendar(identifier: .gregorian)
            cal.timeZone = tz
            guard let noon = cal.date(from: DateComponents(year: comps.year, month: comps.month, day: comps.day, hour: 12)) else { return nil }
            if cal.isDate(noon, inSameDayAs: now) { return "Today" }
            if let tomorrow = cal.date(byAdding: .day, value: 1, to: now), cal.isDate(noon, inSameDayAs: tomorrow) { return "Tomorrow" }
            var style = Date.FormatStyle(date: .abbreviated, time: .omitted, locale: locale, calendar: cal, timeZone: tz)
            style = style.weekday(.abbreviated)
            return noon.formatted(style)
        case .datetime:
            guard let at = due.at, let instant = parseInstant(at) else { return nil }
            let tz = due.timezone.flatMap(TimeZone.init(identifier:)) ?? homeTimeZone
            var cal = Calendar(identifier: .gregorian)
            cal.timeZone = tz
            let time = instant.formatted(Date.FormatStyle(date: .omitted, time: .shortened, locale: locale, calendar: cal, timeZone: tz))
            let zoneSuffix = tz.identifier == homeTimeZone.identifier ? "" : " \(tz.abbreviation(for: instant) ?? tz.identifier)"
            if cal.isDate(instant, inSameDayAs: now) { return "Today \(time)\(zoneSuffix)" }
            if let tomorrow = cal.date(byAdding: .day, value: 1, to: now), cal.isDate(instant, inSameDayAs: tomorrow) {
                return "Tomorrow \(time)\(zoneSuffix)"
            }
            let day = instant.formatted(Date.FormatStyle(date: .abbreviated, time: .omitted, locale: locale, calendar: cal, timeZone: tz).weekday(.abbreviated))
            return "\(day) \(time)\(zoneSuffix)"
        }
    }

    /// An instant shown in a specific zone (the owner's home zone), not the device's current zone.
    public static func instantLabel(_ s: String, in tz: TimeZone, locale: Locale = .current) -> String {
        guard let d = parseInstant(s) else { return "" }
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = tz
        return d.formatted(Date.FormatStyle(date: .abbreviated, time: .shortened, locale: locale, calendar: cal, timeZone: tz))
    }

    public static func relative(_ s: String) -> String {
        guard let d = parseInstant(s) else { return "" }
        return d.formatted(.relative(presentation: .named, unitsStyle: .abbreviated))
    }

    /// Unambiguous confirmation label: full date, time and the deadline's own zone abbreviation.
    /// "Wed, Jan 13, 2027 · 4:00 PM PST" or "Fri, Jan 8, 2027 (date only)".
    public static func fullDueLabel(_ due: DueDTO, homeTimeZone: TimeZone = .current, locale: Locale = Locale(identifier: "en_US")) -> String? {
        let tz = due.timezone.flatMap(TimeZone.init(identifier:)) ?? homeTimeZone
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = tz
        let dayStyle = Date.FormatStyle(date: .abbreviated, time: .omitted, locale: locale, calendar: cal, timeZone: tz).weekday(.abbreviated)
        switch due.kind {
        case .none:
            return nil
        case .date:
            guard let on = due.on, let c = parseDay(on),
                  let noon = cal.date(from: DateComponents(year: c.year, month: c.month, day: c.day, hour: 12)) else { return nil }
            return "\(noon.formatted(dayStyle)) (date only)"
        case .datetime:
            guard let at = due.at, let d = parseInstant(at) else { return nil }
            let time = d.formatted(Date.FormatStyle(date: .omitted, time: .shortened, locale: locale, calendar: cal, timeZone: tz))
            return "\(d.formatted(dayStyle)) · \(time) \(tz.abbreviation(for: d) ?? tz.identifier)"
        }
    }

    /// A reminder instant in the owner's home zone, short form: "Jan 12, 4:00 PM".
    public static func reminderLabel(_ s: String, in tz: TimeZone, locale: Locale = .current) -> String {
        guard let d = parseInstant(s) else { return s }
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = tz
        let day = d.formatted(Date.FormatStyle(locale: locale, calendar: cal, timeZone: tz).month(.abbreviated).day())
        let time = d.formatted(Date.FormatStyle(date: .omitted, time: .shortened, locale: locale, calendar: cal, timeZone: tz))
        return "\(day), \(time)"
    }

    /// ISO-8601 with offset for the API.
    public static func iso(_ d: Date) -> String { d.formatted(Date.ISO8601FormatStyle()) }
}
