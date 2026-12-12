"""Small Xcode projects for the iOS tests: classic groups and synchronized folders."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CLASSIC = """// !$*UTF8*$!
{
	archiveVersion = 1;
	classes = {
	};
	objectVersion = 56;
	objects = {

/* Begin PBXBuildFile section */
		B0000001 /* ShopApp.swift in Sources */ = {isa = PBXBuildFile; fileRef = F0000001 /* ShopApp.swift */; };
		B0000002 /* CartView.swift in Sources */ = {isa = PBXBuildFile; fileRef = F0000002 /* CartView.swift */; };
		B0000003 /* Assets.xcassets in Resources */ = {isa = PBXBuildFile; fileRef = F0000003 /* Assets.xcassets */; };
		B0000004 /* Localizable.strings in Resources */ = {isa = PBXBuildFile; fileRef = V0000001 /* Localizable.strings */; };
		B0000005 /* CartTests.swift in Sources */ = {isa = PBXBuildFile; fileRef = F0000005 /* CartTests.swift */; };
		B0000006 /* ShopUITests.swift in Sources */ = {isa = PBXBuildFile; fileRef = F0000006 /* ShopUITests.swift */; };
		B0000007 /* Core in Frameworks */ = {isa = PBXBuildFile; productRef = P0000001 /* Core */; };
/* End PBXBuildFile section */

/* Begin PBXFileReference section */
		F0000001 /* ShopApp.swift */ = {isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = ShopApp.swift; sourceTree = "<group>"; };
		F0000002 /* CartView.swift */ = {isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = CartView.swift; sourceTree = "<group>"; };
		F0000003 /* Assets.xcassets */ = {isa = PBXFileReference; lastKnownFileType = folder.assetcatalog; path = Assets.xcassets; sourceTree = "<group>"; };
		F0000004 /* en */ = {isa = PBXFileReference; lastKnownFileType = text.plist.strings; name = en; path = en.lproj/Localizable.strings; sourceTree = "<group>"; };
		F0000008 /* ar */ = {isa = PBXFileReference; lastKnownFileType = text.plist.strings; name = ar; path = ar.lproj/Localizable.strings; sourceTree = "<group>"; };
		F0000005 /* CartTests.swift */ = {isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = CartTests.swift; sourceTree = "<group>"; };
		F0000006 /* ShopUITests.swift */ = {isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = ShopUITests.swift; sourceTree = "<group>"; };
		F0000007 /* Shop.app */ = {isa = PBXFileReference; explicitFileType = wrapper.application; includeInIndex = 0; path = Shop.app; sourceTree = BUILT_PRODUCTS_DIR; };
/* End PBXFileReference section */

/* Begin PBXGroup section */
		G0000000 = {
			isa = PBXGroup;
			children = (
				G0000001 /* Shop */,
				G0000002 /* ShopTests */,
				G0000003 /* ShopUITests */,
				G0000004 /* Products */,
			);
			sourceTree = "<group>";
		};
		G0000001 /* Shop */ = {
			isa = PBXGroup;
			children = (
				F0000001 /* ShopApp.swift */,
				G0000005 /* Cart */,
				F0000003 /* Assets.xcassets */,
				V0000001 /* Localizable.strings */,
			);
			path = Shop;
			sourceTree = "<group>";
		};
		G0000005 /* Cart */ = {
			isa = PBXGroup;
			children = (
				F0000002 /* CartView.swift */,
			);
			path = Cart;
			sourceTree = "<group>";
		};
		G0000002 /* ShopTests */ = {
			isa = PBXGroup;
			children = (
				F0000005 /* CartTests.swift */,
			);
			path = ShopTests;
			sourceTree = "<group>";
		};
		G0000003 /* ShopUITests */ = {
			isa = PBXGroup;
			children = (
				F0000006 /* ShopUITests.swift */,
			);
			path = ShopUITests;
			sourceTree = "<group>";
		};
		G0000004 /* Products */ = {
			isa = PBXGroup;
			children = (
				F0000007 /* Shop.app */,
			);
			name = Products;
			sourceTree = "<group>";
		};
/* End PBXGroup section */

/* Begin PBXVariantGroup section */
		V0000001 /* Localizable.strings */ = {
			isa = PBXVariantGroup;
			children = (
				F0000004 /* en */,
				F0000008 /* ar */,
			);
			name = Localizable.strings;
			sourceTree = "<group>";
		};
/* End PBXVariantGroup section */

/* Begin PBXNativeTarget section */
		T0000001 /* Shop */ = {
			isa = PBXNativeTarget;
			buildConfigurationList = L0000001;
			buildPhases = (
				S0000001 /* Sources */,
				R0000001 /* Resources */,
				W0000001 /* Frameworks */,
			);
			dependencies = (
			);
			name = Shop;
			packageProductDependencies = (
				P0000001 /* Core */,
			);
			productName = Shop;
			productReference = F0000007 /* Shop.app */;
			productType = "com.apple.product-type.application";
		};
		T0000002 /* ShopTests */ = {
			isa = PBXNativeTarget;
			buildConfigurationList = L0000002;
			buildPhases = (
				S0000002 /* Sources */,
			);
			dependencies = (
				D0000001 /* PBXTargetDependency */,
			);
			name = ShopTests;
			productType = "com.apple.product-type.bundle.unit-test";
		};
		T0000003 /* ShopUITests */ = {
			isa = PBXNativeTarget;
			buildConfigurationList = L0000003;
			buildPhases = (
				S0000003 /* Sources */,
			);
			dependencies = (
			);
			name = ShopUITests;
			productType = "com.apple.product-type.bundle.ui-testing";
		};
/* End PBXNativeTarget section */

/* Begin PBXProject section */
		X0000001 /* Project object */ = {
			isa = PBXProject;
			buildConfigurationList = L0000000;
			mainGroup = G0000000;
			packageReferences = (
				K0000001 /* XCLocalSwiftPackageReference "Packages/Core" */,
			);
			projectDirPath = "";
			projectRoot = "";
			targets = (
				T0000001 /* Shop */,
				T0000002 /* ShopTests */,
				T0000003 /* ShopUITests */,
			);
		};
/* End PBXProject section */

/* Begin PBXSourcesBuildPhase section */
		S0000001 /* Sources */ = {isa = PBXSourcesBuildPhase; files = (B0000001, B0000002, ); };
		S0000002 /* Sources */ = {isa = PBXSourcesBuildPhase; files = (B0000005, ); };
		S0000003 /* Sources */ = {isa = PBXSourcesBuildPhase; files = (B0000006, ); };
		R0000001 /* Resources */ = {isa = PBXResourcesBuildPhase; files = (B0000003, B0000004, ); };
		W0000001 /* Frameworks */ = {isa = PBXFrameworksBuildPhase; files = (B0000007, ); };
/* End PBXSourcesBuildPhase section */

/* Begin PBXTargetDependency section */
		D0000001 /* PBXTargetDependency */ = {
			isa = PBXTargetDependency;
			target = T0000001 /* Shop */;
			targetProxy = C0000001 /* PBXContainerItemProxy */;
		};
/* End PBXTargetDependency section */

/* Begin XCBuildConfiguration section */
		Y0000000 /* Debug */ = {isa = XCBuildConfiguration; buildSettings = {IPHONEOS_DEPLOYMENT_TARGET = 16.0; SWIFT_VERSION = 5.0; }; name = Debug; };
		Y0000001 /* Debug */ = {isa = XCBuildConfiguration; buildSettings = {PRODUCT_BUNDLE_IDENTIFIER = com.shop.app; PRODUCT_NAME = "$(TARGET_NAME)"; INFOPLIST_FILE = Shop/Info.plist; }; name = Debug; };
		Y0000002 /* Debug */ = {isa = XCBuildConfiguration; buildSettings = {TEST_HOST = "$(BUILT_PRODUCTS_DIR)/Shop.app/$(BUNDLE_EXECUTABLE_FOLDER_PATH)/Shop"; }; name = Debug; };
		Y0000003 /* Debug */ = {isa = XCBuildConfiguration; buildSettings = {TEST_TARGET_NAME = Shop; }; name = Debug; };
/* End XCBuildConfiguration section */

/* Begin XCConfigurationList section */
		L0000000 = {isa = XCConfigurationList; buildConfigurations = (Y0000000, ); };
		L0000001 = {isa = XCConfigurationList; buildConfigurations = (Y0000001, ); };
		L0000002 = {isa = XCConfigurationList; buildConfigurations = (Y0000002, ); };
		L0000003 = {isa = XCConfigurationList; buildConfigurations = (Y0000003, ); };
/* End XCConfigurationList section */

/* Begin XCLocalSwiftPackageReference section */
		K0000001 /* XCLocalSwiftPackageReference "Packages/Core" */ = {isa = XCLocalSwiftPackageReference; relativePath = Packages/Core; };
/* End XCLocalSwiftPackageReference section */

/* Begin XCSwiftPackageProductDependency section */
		P0000001 /* Core */ = {isa = XCSwiftPackageProductDependency; productName = Core; };
/* End XCSwiftPackageProductDependency section */
	};
	rootObject = X0000001 /* Project object */;
}
"""

SYNCED = """// !$*UTF8*$!
{
	archiveVersion = 1;
	classes = {
	};
	objectVersion = 77;
	objects = {
		E0000001 /* Exceptions for "Notes" folder in "Notes" target */ = {
			isa = PBXFileSystemSynchronizedBuildFileExceptionSet;
			membershipExceptions = (
				Info.plist,
				Preview,
			);
			target = T0000001 /* Notes */;
		};
		E0000002 /* Exceptions for "Notes" folder in "NotesWidget" target */ = {
			isa = PBXFileSystemSynchronizedBuildFileExceptionSet;
			membershipExceptions = (
				Shared/Note.swift,
			);
			target = T0000003 /* NotesWidget */;
		};
		Z0000001 /* Notes */ = {isa = PBXFileSystemSynchronizedRootGroup; exceptions = (E0000001, E0000002, ); path = Notes; sourceTree = "<group>"; };
		Z0000002 /* NotesTests */ = {isa = PBXFileSystemSynchronizedRootGroup; path = NotesTests; sourceTree = "<group>"; };
		Z0000003 /* NotesWidget */ = {isa = PBXFileSystemSynchronizedRootGroup; path = NotesWidget; sourceTree = "<group>"; };
		G0000000 = {isa = PBXGroup; children = (Z0000001, Z0000002, Z0000003, ); sourceTree = "<group>"; };
		T0000001 /* Notes */ = {isa = PBXNativeTarget; buildPhases = (); dependencies = (); fileSystemSynchronizedGroups = (Z0000001, ); name = Notes; productType = "com.apple.product-type.application"; };
		T0000002 /* NotesTests */ = {isa = PBXNativeTarget; buildPhases = (); dependencies = (D0000001, ); fileSystemSynchronizedGroups = (Z0000002, ); name = NotesTests; productType = "com.apple.product-type.bundle.unit-test"; };
		T0000003 /* NotesWidget */ = {isa = PBXNativeTarget; buildPhases = (); dependencies = (); fileSystemSynchronizedGroups = (Z0000003, ); name = NotesWidget; productType = "com.apple.product-type.app-extension"; };
		D0000001 = {isa = PBXTargetDependency; targetProxy = C0000001; };
		C0000001 = {isa = PBXContainerItemProxy; containerPortal = X0000001; proxyType = 1; remoteGlobalIDString = T0000001; remoteInfo = Notes; };
		X0000001 /* Project object */ = {isa = PBXProject; mainGroup = G0000000; projectDirPath = ""; targets = (T0000001, T0000002, T0000003, ); };
	};
	rootObject = X0000001 /* Project object */;
}
"""

SCHEME = """<?xml version="1.0" encoding="UTF-8"?>
<Scheme LastUpgradeVersion = "1600" version = "1.7">
   <BuildAction parallelizeBuildables = "YES" buildImplicitDependencies = "YES">
      <BuildActionEntries>
         <BuildActionEntry buildForTesting = "YES" buildForRunning = "YES">
            <BuildableReference BuildableIdentifier = "primary" BlueprintIdentifier = "T0000001"
               BuildableName = "Shop.app" BlueprintName = "Shop" ReferencedContainer = "container:Shop.xcodeproj">
            </BuildableReference>
         </BuildActionEntry>
      </BuildActionEntries>
   </BuildAction>
   <TestAction buildConfiguration = "Debug">
      <TestPlans>
         <TestPlanReference reference = "container:Shop.xctestplan" default = "YES">
         </TestPlanReference>
      </TestPlans>
   </TestAction>
   <LaunchAction buildConfiguration = "Debug">
      <BuildableProductRunnable runnableDebuggingMode = "0">
         <BuildableReference BuildableIdentifier = "primary" BlueprintIdentifier = "T0000001"
            BuildableName = "Shop.app" BlueprintName = "Shop" ReferencedContainer = "container:Shop.xcodeproj">
         </BuildableReference>
      </BuildableProductRunnable>
   </LaunchAction>
</Scheme>
"""

TEST_PLAN = """{
  "configurations" : [ { "id" : "1", "name" : "Default", "options" : { } } ],
  "testTargets" : [
    { "target" : { "containerPath" : "container:Shop.xcodeproj", "identifier" : "T0000002", "name" : "ShopTests" } },
    { "target" : { "containerPath" : "container:Shop.xcodeproj", "identifier" : "T0000003", "name" : "ShopUITests" } },
    { "target" : { "containerPath" : "container:Packages/Core", "identifier" : "CoreTests", "name" : "CoreTests" } },
    { "enabled" : false, "target" : { "containerPath" : "container:Shop.xcodeproj", "identifier" : "T9", "name" : "SlowTests" } }
  ],
  "version" : 1
}
"""

PACKAGE = """// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "Core",
    platforms: [.iOS(.v16)],
    products: [.library(name: "Core", targets: ["Core"])],
    targets: [
        .target(name: "Core"),
        .testTarget(name: "CoreTests", dependencies: ["Core"]),
    ]
)
"""


def write_files(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def classic_shop(root: Path) -> Path:
    """An app with classic groups, a unit and a UI test target, a test plan and a package."""
    return write_files(
        root,
        {
            "Shop.xcodeproj/project.pbxproj": CLASSIC,
            "Shop.xcodeproj/xcshareddata/xcschemes/Shop.xcscheme": SCHEME,
            "Shop.xctestplan": TEST_PLAN,
            "Shop/ShopApp.swift": "import SwiftUI\n@main struct ShopApp: App {}\n",
            "Shop/Cart/CartView.swift": "import SwiftUI\nstruct CartView: View {}\n",
            "Shop/Assets.xcassets/Contents.json": "{}\n",
            "Shop/en.lproj/Localizable.strings": '"cart.title" = "Cart";\n',
            "Shop/ar.lproj/Localizable.strings": '"cart.title" = "السلة";\n',
            "ShopTests/CartTests.swift": "import XCTest\nfinal class CartTests: XCTestCase {}\n",
            "ShopUITests/ShopUITests.swift": "import XCTest\n",
            "Packages/Core/Package.swift": PACKAGE,
            "Packages/Core/Sources/Core/Money.swift": "public struct Money {}\n",
            "Packages/Core/Tests/CoreTests/MoneyTests.swift": "import Testing\n",
        },
    )


def synced_notes(root: Path) -> Path:
    """An Xcode 16 app with synchronized folders and membership exceptions."""
    return write_files(
        root,
        {
            "Notes.xcodeproj/project.pbxproj": SYNCED,
            "Notes/NotesApp.swift": "import SwiftUI\n",
            "Notes/Shared/Note.swift": "struct Note {}\n",
            "Notes/Info.plist": "<plist/>\n",
            "Notes/Preview/Sample.swift": "let sample = 1\n",
            "NotesTests/NoteTests.swift": "import Testing\n",
            "NotesWidget/Widget.swift": "import WidgetKit\n",
        },
    )


def ips(header: dict[str, Any], body: dict[str, Any]) -> str:
    """An .ips crash report: one line of JSON metadata, then the report."""
    return json.dumps(header) + "\n" + json.dumps(body, indent=2)


SIM_APP = "/Users/m/Library/Developer/CoreSimulator/Devices/NEW-1/data/Containers/Bundle"
RUNTIME = "/Library/Developer/CoreSimulator/Volumes/iOS_23A/RuntimeRoot"
IMAGES = [
    {"name": "Shop.debug.dylib", "path": f"{SIM_APP}/Application/A1/Shop.app/Shop.debug.dylib"},
    {"name": "libswiftCore.dylib", "path": f"{RUNTIME}/usr/lib/swift/libswiftCore.dylib"},
    {"name": "UIKitCore", "path": f"{RUNTIME}/System/Library/PrivateFrameworks/UIKitCore"},
    {"name": "CoreFoundation", "path": f"{RUNTIME}/System/Library/Frameworks/CoreFoundation"},
]
HEADER = {
    "app_name": "Shop",
    "timestamp": "2026-12-12 13:01:05.00 +0200",
    "app_version": "1.0",
    "build_version": "1",
    "platform": 7,
    "bundleID": "com.shop.app",
    "bug_type": "309",
    "os_version": "macOS 26.1 (25B78)",
    "name": "Shop",
}
SWIFT_CRASH = ips(
    HEADER,
    {
        "captureTime": "2026-12-12 13:01:04.8812 +0200",
        "procName": "Shop",
        "pid": 4242,
        "exception": {"type": "EXC_BREAKPOINT", "signal": "SIGTRAP", "codes": "0x1"},
        "termination": {"namespace": "SIGNAL", "code": 5, "indicator": "Trace/BPT trap: 5"},
        "asi": {
            "libswiftCore.dylib": [
                "Shop/CartModel.swift:42: Fatal error: Unexpectedly found nil while "
                "unwrapping an Optional value"
            ]
        },
        "faultingThread": 0,
        "threads": [
            {
                "triggered": True,
                "queue": "com.apple.main-thread",
                "frames": [
                    {
                        "imageOffset": 1000,
                        "symbol": "_assertionFailure(_:_:file:line:flags:)",
                        "imageIndex": 1,
                    },
                    {
                        "imageOffset": 2000,
                        "symbol": "CartModel.total.getter",
                        "imageIndex": 0,
                        "sourceFile": "/Users/m/Shop/Shop/CartModel.swift",
                        "sourceLine": 42,
                    },
                    {
                        "imageOffset": 3000,
                        "symbol": "CartView.body.getter",
                        "imageIndex": 0,
                        "sourceFile": "CartView.swift",
                        "sourceLine": 12,
                    },
                    {"imageOffset": 4000, "symbol": "UIApplicationMain", "imageIndex": 2},
                ],
            }
        ],
        "usedImages": IMAGES,
    },
)
OBJC_CRASH = ips(
    {**HEADER, "bundleID": "com.shop.app.widget", "name": "ShopWidget"},
    {
        "captureTime": "2026-12-12 13:02:00.0000 +0200",
        "procName": "ShopWidget",
        "exception": {"type": "EXC_CRASH", "signal": "SIGABRT"},
        "asi": {
            "CoreFoundation": [
                "*** Terminating app due to uncaught exception 'NSInvalidArgumentException', "
                "reason: 'unrecognized selector'"
            ]
        },
        "lastExceptionBacktrace": [
            {"imageOffset": 10, "symbol": "__exceptionPreprocess", "imageIndex": 3},
            {"imageOffset": 20, "imageIndex": 0},
        ],
        "faultingThread": 0,
        "threads": [{"frames": [{"imageOffset": 5, "symbol": "__pthread_kill", "imageIndex": 1}]}],
        "usedImages": IMAGES,
    },
)
OTHER_APP_CRASH = ips({**HEADER, "bundleID": "com.other", "name": "Other"}, {"procName": "Other"})
HANG_REPORT = ips({**HEADER, "bug_type": "288"}, {"procName": "Shop"})
