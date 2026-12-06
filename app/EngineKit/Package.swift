// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "EngineKit",
    platforms: [.macOS(.v15)],
    products: [
        .library(name: "EngineKit", targets: ["EngineKit"]),
    ],
    targets: [
        .target(name: "EngineKit"),
        .testTarget(name: "EngineKitTests", dependencies: ["EngineKit"]),
    ]
)
