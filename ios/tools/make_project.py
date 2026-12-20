"""Regenera Organizador.xcodeproj sin depender de XcodeGen ni de servicios externos."""
from pathlib import Path
import hashlib
import plistlib

root = Path(__file__).resolve().parents[1]
project = root / "Organizador.xcodeproj" / "project.pbxproj"
debug_info = plistlib.loads((root / "Organizador" / "Info.plist").read_bytes())
debug_info["NSAppTransportSecurity"] = {"NSExceptionDomains": {
    host: {"NSExceptionAllowsInsecureHTTPLoads": True} for host in ["127.0.0.1", "localhost"]
}}
(root / "Organizador" / "Info-Debug.plist").write_bytes(plistlib.dumps(debug_info))


def ident(name):
    return hashlib.sha1(name.encode()).hexdigest()[:24].upper()


app_files = sorted(path.name for path in (root / "Organizador").glob("*.swift"))
core_files = sorted(path.name for path in (root / "OrganizadorCore/Sources/OrganizadorCore").glob("*.swift"))
sources = [("app", name, f"Organizador/{name}") for name in app_files] + [
    ("core", name, f"OrganizadorCore/Sources/OrganizadorCore/{name}") for name in core_files
]
ids = {f"file:{group}:{name}": ident(f"file:{group}:{name}") for group, name, _ in sources}
ids.update({f"build:{group}:{name}": ident(f"build:{group}:{name}") for group, name, _ in sources})
names = ["project", "mainGroup", "appGroup", "coreGroup", "productsGroup", "resourcesGroup", "appTarget", "appProduct",
         "sourcesPhase", "resourcesPhase", "frameworksPhase", "assetsFile", "assetsBuild", "projectConfigs", "targetConfigs",
         "projectDebug", "projectRelease", "targetDebug", "targetRelease"]
ids.update({name: ident(name) for name in names})


def ref(key, comment):
    return f"{ids[key]} /* {comment} */"


lines = ["// !$*UTF8*$!", "{", "  archiveVersion = 1;", "  classes = {};", "  objectVersion = 56;", "  objects = {"]


def section(title, contents):
    lines.append(f"/* Begin {title} section */")
    lines.extend(contents)
    lines.append(f"/* End {title} section */")


section("PBXBuildFile", [
    f"    {ref('build:'+group+':'+name, name+' in Sources')} = {{isa = PBXBuildFile; fileRef = {ref('file:'+group+':'+name, name)}; }};"
    for group, name, _ in sources
] + [f"    {ref('assetsBuild', 'Assets.xcassets in Resources')} = {{isa = PBXBuildFile; fileRef = {ref('assetsFile', 'Assets.xcassets')}; }};"])

section("PBXFileReference", [
    f"    {ref('file:'+group+':'+name, name)} = {{isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = {name}; sourceTree = \"<group>\"; }};"
    for group, name, _ in sources
] + [
    f"    {ref('assetsFile', 'Assets.xcassets')} = {{isa = PBXFileReference; lastKnownFileType = folder.assetcatalog; path = Assets.xcassets; sourceTree = \"<group>\"; }};",
    f"    {ref('appProduct', 'Organizador.app')} = {{isa = PBXFileReference; explicitFileType = wrapper.application; includeInIndex = 0; path = Organizador.app; sourceTree = BUILT_PRODUCTS_DIR; }};",
])

section("PBXFrameworksBuildPhase", [
    f"    {ref('frameworksPhase', 'Frameworks')} = {{isa = PBXFrameworksBuildPhase; buildActionMask = 2147483647; files = (); runOnlyForDeploymentPostprocessing = 0; }};"
])

app_children = ", ".join(ref('file:app:'+name, name) for name in app_files)
core_children = ", ".join(ref('file:core:'+name, name) for name in core_files)
section("PBXGroup", [
    f"    {ref('mainGroup', 'Main')} = {{isa = PBXGroup; children = ({ref('appGroup', 'Organizador')}, {ref('coreGroup', 'OrganizadorCore')}, {ref('resourcesGroup', 'Resources')}, {ref('productsGroup', 'Products')}); sourceTree = \"<group>\"; }};",
    f"    {ref('appGroup', 'Organizador')} = {{isa = PBXGroup; children = ({app_children}); path = Organizador; sourceTree = \"<group>\"; }};",
    f"    {ref('coreGroup', 'OrganizadorCore')} = {{isa = PBXGroup; children = ({core_children}); path = OrganizadorCore/Sources/OrganizadorCore; sourceTree = \"<group>\"; }};",
    f"    {ref('resourcesGroup', 'Resources')} = {{isa = PBXGroup; children = ({ref('assetsFile', 'Assets.xcassets')}); path = Organizador; sourceTree = \"<group>\"; }};",
    f"    {ref('productsGroup', 'Products')} = {{isa = PBXGroup; children = ({ref('appProduct', 'Organizador.app')}); name = Products; sourceTree = \"<group>\"; }};",
])

section("PBXNativeTarget", [
    f"    {ref('appTarget', 'Organizador')} = {{isa = PBXNativeTarget; buildConfigurationList = {ref('targetConfigs', 'Build configuration list for Organizador')}; buildPhases = ({ref('sourcesPhase', 'Sources')}, {ref('frameworksPhase', 'Frameworks')}, {ref('resourcesPhase', 'Resources')}); buildRules = (); dependencies = (); name = Organizador; productName = Organizador; productReference = {ref('appProduct', 'Organizador.app')}; productType = \"com.apple.product-type.application\"; }};"
])

section("PBXProject", [
    f"    {ref('project', 'Project object')} = {{isa = PBXProject; attributes = {{BuildIndependentTargetsInParallel = YES; LastUpgradeCheck = 2700; TargetAttributes = {{{ids['appTarget']} = {{CreatedOnToolsVersion = 27.0; }}; }}; }}; buildConfigurationList = {ref('projectConfigs', 'Build configuration list for project')}; compatibilityVersion = \"Xcode 14.0\"; developmentRegion = es; hasScannedForEncodings = 0; knownRegions = (es, en, Base); mainGroup = {ref('mainGroup', 'Main')}; productRefGroup = {ref('productsGroup', 'Products')}; projectDirPath = \"\"; projectRoot = \"\"; targets = ({ref('appTarget', 'Organizador')}); }};"
])

section("PBXResourcesBuildPhase", [
    f"    {ref('resourcesPhase', 'Resources')} = {{isa = PBXResourcesBuildPhase; buildActionMask = 2147483647; files = ({ref('assetsBuild', 'Assets.xcassets in Resources')}); runOnlyForDeploymentPostprocessing = 0; }};"
])

source_builds = ", ".join(ref('build:'+group+':'+name, name+' in Sources') for group, name, _ in sources)
section("PBXSourcesBuildPhase", [
    f"    {ref('sourcesPhase', 'Sources')} = {{isa = PBXSourcesBuildPhase; buildActionMask = 2147483647; files = ({source_builds}); runOnlyForDeploymentPostprocessing = 0; }};"
])

common_project = [
    "ALWAYS_SEARCH_USER_PATHS = NO;", "CLANG_ENABLE_MODULES = YES;", "IPHONEOS_DEPLOYMENT_TARGET = 17.0;",
    "SDKROOT = iphoneos;", "SWIFT_VERSION = 5.0;", "TARGETED_DEVICE_FAMILY = 1;"
]
common_target = [
    "ASSETCATALOG_COMPILER_APPICON_NAME = AppIcon;", "CODE_SIGN_STYLE = Automatic;",
    "CURRENT_PROJECT_VERSION = 1;", "DEVELOPMENT_TEAM = \"\";", "GENERATE_INFOPLIST_FILE = YES;",
    "INFOPLIST_KEY_CFBundleDisplayName = Organizador;", "INFOPLIST_KEY_UILaunchScreen_Generation = YES;",
    "IPHONEOS_DEPLOYMENT_TARGET = 17.0;", "MARKETING_VERSION = 0.1.0;",
    "PRODUCT_BUNDLE_IDENTIFIER = com.example.organizador;", "PRODUCT_NAME = \"$(TARGET_NAME)\";",
    "SUPPORTED_PLATFORMS = \"iphoneos iphonesimulator\";", "SWIFT_EMIT_LOC_STRINGS = YES;",
    "SWIFT_VERSION = 5.0;", "TARGETED_DEVICE_FAMILY = 1;"
]
config_rows = []
for name, settings, config_name in [
    ("projectDebug", common_project + ["DEBUG_INFORMATION_FORMAT = dwarf;", "SWIFT_OPTIMIZATION_LEVEL = \"-Onone\";", "GCC_PREPROCESSOR_DEFINITIONS = (\"DEBUG=1\", \"$(inherited)\");"], "Debug"),
    ("projectRelease", common_project + ["DEBUG_INFORMATION_FORMAT = \"dwarf-with-dsym\";", "SWIFT_OPTIMIZATION_LEVEL = \"-O\";"], "Release"),
    ("targetDebug", common_target + ['SWIFT_ACTIVE_COMPILATION_CONDITIONS = "$(inherited) DEBUG";',
                                    'INFOPLIST_FILE = Organizador/Info-Debug.plist;'], "Debug"),
    ("targetRelease", common_target + ["INFOPLIST_FILE = Organizador/Info.plist;"], "Release"),
]:
    config_rows.append(f"    {ref(name, config_name)} = {{isa = XCBuildConfiguration; buildSettings = {{{' '.join(settings)}}}; name = {config_name}; }};")
section("XCBuildConfiguration", config_rows)

section("XCConfigurationList", [
    f"    {ref('projectConfigs', 'Build configuration list for project')} = {{isa = XCConfigurationList; buildConfigurations = ({ref('projectDebug', 'Debug')}, {ref('projectRelease', 'Release')}); defaultConfigurationIsVisible = 0; defaultConfigurationName = Release; }};",
    f"    {ref('targetConfigs', 'Build configuration list for Organizador')} = {{isa = XCConfigurationList; buildConfigurations = ({ref('targetDebug', 'Debug')}, {ref('targetRelease', 'Release')}); defaultConfigurationIsVisible = 0; defaultConfigurationName = Release; }};",
])

lines += ["  };", f"  rootObject = {ref('project', 'Project object')};", "}"]
project.parent.mkdir(parents=True, exist_ok=True)
project.write_text("\n".join(lines) + "\n")
print(project)
