// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "OrganizadorCore",
    platforms: [.iOS(.v17), .macOS(.v13)],
    products: [.library(name: "OrganizadorCore", targets: ["OrganizadorCore"])],
    targets: [
        .target(name: "OrganizadorCore"),
        .testTarget(name: "OrganizadorCoreTests", dependencies: ["OrganizadorCore"], resources: [.process("Fixtures")])
    ]
)
