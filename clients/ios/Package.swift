// swift-tools-version: 6.0

import PackageDescription

let package = Package(
    name: "GrandWizardIOS",
    platforms: [
        .iOS(.v17),
        .macOS(.v14),
    ],
    products: [
        .library(name: "GrandWizardClient", targets: ["GrandWizardClient"]),
    ],
    targets: [
        .target(name: "GrandWizardClient"),
        .testTarget(name: "GrandWizardClientTests", dependencies: ["GrandWizardClient"]),
    ]
)
