// swift-tools-version: 5.9
import PackageDescription

#if os(macOS)
let package = Package(
    name: "GrowthDesk",
    platforms: [.macOS(.v14)],
    products: [.executable(name: "GrowthDesk", targets: ["GrowthDesk"])],
    targets: [.executableTarget(name: "GrowthDesk", path: "Sources/GrowthDeskV2")]
)
#else
let package = Package(
    name: "GrowthDesk",
    products: [.executable(name: "growthdesk-mac-required", targets: ["MacOnly"])],
    targets: [.executableTarget(name: "MacOnly", path: "Sources/MacOnly")]
)
#endif
