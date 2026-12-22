// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "DellaKit",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [
        .library(name: "DellaCore", targets: ["DellaCore"]),
        .library(name: "DellaUI", targets: ["DellaUI"]),
    ],
    targets: [
        .target(name: "DellaCore"),
        .target(name: "DellaUI", dependencies: ["DellaCore"]),
        .testTarget(name: "DellaCoreTests", dependencies: ["DellaCore"]),
    ]
)
