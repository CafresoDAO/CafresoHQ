// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "CafresoKit",
    platforms: [.iOS(.v17), .watchOS(.v10), .macOS(.v14)],
    products: [.library(name: "CafresoKit", targets: ["CafresoKit"])],
    targets: [
        .target(name: "CafresoKit"),
        .testTarget(name: "CafresoKitTests", dependencies: ["CafresoKit"]),
    ]
)
