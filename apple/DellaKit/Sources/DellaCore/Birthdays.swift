import Foundation

public enum Birthdays {
    /// Next occurrence (today or later) of a month/day birthday. Feb 29 falls on Feb 28 in common
    /// years. Returns the date and whole days from the start of `now`'s day.
    public static func next(month: Int, day: Int, now: Date, calendar: Calendar) -> (date: Date, daysAway: Int)? {
        let today = calendar.startOfDay(for: now)
        let year = calendar.component(.year, from: today)
        for y in [year, year + 1] {
            var d = day
            if month == 2, day == 29, let feb = calendar.date(from: DateComponents(year: y, month: 2)),
               calendar.range(of: .day, in: .month, for: feb)?.count == 28 { d = 28 }
            if let date = calendar.date(from: DateComponents(year: y, month: month, day: d)), date >= today {
                return (date, calendar.dateComponents([.day], from: today, to: date).day ?? 0)
            }
        }
        return nil
    }
}
