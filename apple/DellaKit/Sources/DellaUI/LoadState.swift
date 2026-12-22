import DellaCore

public enum LoadState<T: Sendable>: Sendable {
    case idle, loading, loaded(T), failed(DellaError)

    var value: T? { if case .loaded(let v) = self { v } else { nil } }
}
