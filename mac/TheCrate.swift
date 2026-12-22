// The Crate.app's own program (mac/build-app.sh compiles it). Two jobs:
//
//   The Crate              the menu-bar app: puts this version's code in ~/Library/Application Support/The Crate,
//                          keeps the three background jobs pointed at this app, opens the page, and updates
//                          itself (Sparkle, signed with the key in Info.plist): it looks every hour and, when
//                          there's a new version, downloads it and installs it at once, without asking.
//   The Crate app|sync|usb the background jobs themselves (launchd starts them, as Crate Helper does for a git
//                          install): the page (app.py on the app's own Python), the sync, the copy to the USB.
//
// Code and the app's state share one folder, as in a git install (every script keeps its state beside itself).
// Only the app's own files are ever written there (the list in Resources/crate), never anything else.
import AppKit
import Darwin
#if canImport(Sparkle)
import Sparkle
#endif

let fm = FileManager.default
let home = fm.homeDirectoryForCurrentUser.path
// CRATE_HOME: another folder, only for trying a build side by side (the tests); never registers jobs then. A build
// with another bundle id (a local try of updates, build-app.sh CRATE_BUNDLE_ID) is a trial too, in its own folder, so
// it never touches the real app's jobs even when Sparkle reopens it without CRATE_HOME.
let realID = "com.thecrate.TheCrate"
let bundleID = Bundle.main.bundleIdentifier ?? realID
let trialEnv = ProcessInfo.processInfo.environment["CRATE_HOME"]
let trial = trialEnv ?? (bundleID == realID ? nil : home + "/Library/Application Support/" + bundleID)
let support = trial ?? home + "/Library/Application Support/The Crate"
let payload = Bundle.main.resourcePath! + "/crate"
let labels = ["app": "com.thecrate.app", "sync": "com.thecrate.sync", "usb": "com.thecrate.usb"]
let agents = ProcessInfo.processInfo.environment["CRATE_AGENTS"] ?? home + "/Library/LaunchAgents"  // (another: the tests)
let appsDirs = ProcessInfo.processInfo.environment["CRATE_APPS"].map { [$0] } ?? ["/Applications", home + "/Applications"]
let port = ProcessInfo.processInfo.environment["CRATE_PORT"] ?? "4780"

func log(_ s: String) {
    FileHandle.standardError.write(("The Crate: " + s + "\n").data(using: .utf8)!)
}

/// This Mac's chip's copy of the app's own Python.
func python() -> String {
    var u = utsname(); uname(&u)
    let m = withUnsafeBytes(of: &u.machine) { String(cString: $0.bindMemory(to: CChar.self).baseAddress!) }
    let arch = m == "x86_64" ? "x86_64" : "arm64"
    return Bundle.main.resourcePath! + "/python-\(arch)/bin/python3"
}

/// Code a Python or shell job could pick up from the support folder that isn't this version's: a stray module,
/// package, compiled file, .pth or script (an older version's, or one put there by another program).
func stray(_ name: String, _ shipped: Set<String>) -> Bool {
    if shipped.contains(name) || name.hasPrefix(".") { return false }
    if name == "__pycache__" { return true }
    if ["py", "pyc", "pyo", "so", "dylib", "pth", "sh", "zsh"].contains((name as NSString).pathExtension) { return true }
    return fm.fileExists(atPath: support + "/" + name + "/__init__.py")
}

/// Puts this version's code in the support folder, checked byte for byte at every start (not only when the
/// version changed), so a code file changed there since is put back before it runs; stray code moves to
/// "Old code" (kept, never deleted). Each file is written beside and swapped in; edition.json goes first and
/// .build-id last, the mark that the copy is whole. Never touches a file that isn't code. False when the code
/// there isn't this version's, whole: the job then doesn't run.
func install() -> Bool {
    let want = (try? String(contentsOfFile: payload + "/.build-id", encoding: .utf8)) ?? ""
    if want.isEmpty { log("this copy of the app has no .build-id"); return false }
    try? fm.createDirectory(atPath: support, withIntermediateDirectories: true)
    // One copy at a time (the menu app and a job starting at login can both get here).
    let lock = support + "/.installing"
    var waited = 0
    while mkdir(lock, 0o700) != 0 {
        if errno != EEXIST { log("couldn't lock \(lock)"); return false }
        if waited > 300 { rmdir(lock); waited = 0; continue }  // left by a copy that was stopped (30 s)
        usleep(100_000); waited += 1
    }
    defer { rmdir(lock) }
    guard let walk = fm.enumerator(atPath: payload) else { return false }
    let names = (walk.allObjects as? [String] ?? []).filter { $0 != ".build-id" }
    let order = names.filter { $0 == "edition.json" } + names.filter { $0 != "edition.json" }
    for rel in order {
        let src = payload + "/" + rel, dst = support + "/" + rel
        var dir: ObjCBool = false
        guard fm.fileExists(atPath: src, isDirectory: &dir) else { continue }
        if dir.boolValue { try? fm.createDirectory(atPath: dst, withIntermediateDirectories: true); continue }
        if rel == ".build-id" { continue }  // written last, once everything else is in
        guard let data = fm.contents(atPath: src) else { continue }
        let mode = ((try? fm.attributesOfItem(atPath: src))?[.posixPermissions] as? NSNumber) ?? 0o644
        if fm.contents(atPath: dst) == data { continue }
        let tmp = dst + ".crate-new"
        guard fm.createFile(atPath: tmp, contents: data, attributes: [.posixPermissions: mode]),
              rename(tmp, dst) == 0 else { log("couldn't put \(rel) in place"); unlink(tmp); return false }
    }
    let shipped = Set(names.map { String($0.split(separator: "/")[0]) })
    let old = support + "/Old code/" + String(Int(Date().timeIntervalSince1970))
    for name in ((try? fm.contentsOfDirectory(atPath: support)) ?? []) where stray(name, shipped) {
        try? fm.createDirectory(atPath: old, withIntermediateDirectories: true)
        if rename(support + "/" + name, old + "/" + name) != 0 { log("couldn't move \(name) aside"); return false }
        log("moved \(name), not this version's code, to Old code")
    }
    let have = (try? String(contentsOfFile: support + "/.build-id", encoding: .utf8)) ?? ""
    if have != want {
        do { try want.write(toFile: support + "/.build-id", atomically: true, encoding: .utf8) } catch {
            log("couldn't mark the copy whole"); return false
        }
    }
    return true
}

// One Crate at a time. Two copies of the app (one in Downloads, one in Applications) or the app opened twice never
// both run: the background jobs belong to one copy (the app job's plist), and the copy with the menu bar holds
// support/.menu.lock (its pid and path). The newer version wins, then the one in Applications; a tie stays with the
// copy already in use. The other one says so in one line and closes before it touches anything, so two copies never
// rewrite the jobs or put an older version's code back.
struct Copy {
    let path: String, build: Int, shown: String
    var inApps: Bool { appsDirs.contains { path.hasPrefix(real($0) + "/") } }
    var folder: String { ((path as NSString).deletingLastPathComponent as NSString).lastPathComponent }
    func beats(_ o: Copy) -> Bool { build != o.build ? build > o.build : inApps && !o.inApps }
}

func real(_ p: String) -> String {
    guard let r = realpath(p, nil) else { return p }
    defer { free(r) }
    return String(cString: r)
}

/// The copy of the app at a path, nil when it's gone (or in the Trash).
func copyAt(_ bundle: String) -> Copy? {
    guard !bundle.contains("/.Trash/"), let data = fm.contents(atPath: bundle + "/Contents/Info.plist"),
          let info = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any]
    else { return nil }
    return Copy(path: real(bundle), build: Int(info["CFBundleVersion"] as? String ?? "") ?? 0,
                shown: info["CFBundleShortVersionString"] as? String ?? "")
}
let me = copyAt(Bundle.main.bundlePath) ?? Copy(path: real(Bundle.main.bundlePath), build: 0, shown: "")

/// The other copy the background jobs run from, when it's still there.
func jobsCopy() -> Copy? {
    guard let data = fm.contents(atPath: "\(agents)/\(labels["app"]!).plist"),
          let p = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any], ours(p),
          let exe = (p["ProgramArguments"] as? [String])?.first else { return nil }
    var b = exe
    for _ in 0..<3 { b = (b as NSString).deletingLastPathComponent }  // …/The Crate.app/Contents/MacOS/The Crate
    guard let c = copyAt(b), c.path != me.path else { return nil }
    return c
}

var menuLock: Int32 = -1  // (held while this copy runs: closed with it)
/// Who has the menu bar now: nil when no one, and then this copy takes it (unless only looking, take false).
/// path: the app it says it runs from (nil: one it can't tell); copy: that app, nil when it's gone or in the Trash.
func menuHolder(take: Bool) -> (pid: pid_t, path: String?, copy: Copy?)? {
    try? fm.createDirectory(atPath: support, withIntermediateDirectories: true)
    let path = support + "/.menu.lock"
    let fd = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0o600)
    if fd < 0 { return nil }
    if flock(fd, LOCK_EX | LOCK_NB) == 0 {
        if !take { close(fd); return nil }
        ftruncate(fd, 0)
        let mine = "\(getpid())\n\(me.path)\n"
        _ = mine.withCString { write(fd, $0, strlen($0)) }
        menuLock = fd
        return nil
    }
    close(fd)
    let lines = ((try? String(contentsOfFile: path, encoding: .utf8)) ?? "").split(separator: "\n").map(String.init)
    let app = lines.count > 1 && !lines[1].isEmpty ? lines[1] : nil
    return (pid_t(lines.first ?? "") ?? 0, app, app.flatMap(copyAt))
}

/// Whether this copy wins over the one at a path: a newer version, or the one in Applications. A copy whose app was
/// deleted or put in the Trash always loses (it can't be opened again), so this one takes over and the jobs
/// (registerJobs) move to it. nil: one it can't tell.
func beats(_ path: String?) -> Bool? {
    guard let path = path else { return nil }
    return copyAt(path).map { me.beats($0) } ?? true
}

/// The app a running copy runs from now: the one it was opened from can be moved while it runs (a reinstall puts
/// it in the Trash and a new copy where it was). nil: one it can't tell, or a process that isn't The Crate.
func liveApp(_ pid: pid_t) -> String? {
    var buf = [CChar](repeating: 0, count: 4 * Int(MAXPATHLEN))
    guard pid > 0, proc_pidpath(pid, &buf, UInt32(buf.count)) > 0 else { return nil }
    var b = String(cString: buf)
    for _ in 0..<3 { b = (b as NSString).deletingLastPathComponent }  // …/The Crate.app/Contents/MacOS/The Crate
    guard b.hasSuffix(".app"), let data = fm.contents(atPath: b + "/Contents/Info.plist"),
          let info = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
          info["CFBundleIdentifier"] as? String == bundleID else { return nil }
    return real(b)
}

/// Run from the download or the disk image, macOS hands the app a throwaway path: the jobs would lose it.
func mustMove(_ path: String) -> Bool { path.contains("/AppTranslocation/") || path.hasPrefix("/Volumes/") }

/// nil: this copy goes on (and, taking, has the menu bar); else the copy in use it gives way to (nil inside:
/// one it can't tell). jobs: check the jobs' copy too (never for a trial).
func giveWayTo(take: Bool, jobs: Bool) -> Copy?? {
    if jobs, let j = jobsCopy(), !me.beats(j) { return .some(j) }
    guard var h = menuHolder(take: take) else { return nil }
    // the copy holding it is the app it runs from now, not where it was opened: one in the Trash always loses
    if let live = liveApp(h.pid), live != h.path { h = (h.pid, live, copyAt(live)) }
    guard beats(h.path) == true else { return .some(h.copy) }
    if !take { return nil }
    let old = NSRunningApplication(processIdentifier: h.pid).flatMap {  // (the app's own, never a pid reused since)
        $0.bundleIdentifier == bundleID || $0.bundleURL.map { real($0.path) } == h.path ? $0 : nil }
    old?.terminate()  // an older copy, or one whose app is gone: it closes for this one
    for i in 0..<70 {
        if menuHolder(take: true) == nil { return nil }
        if i == 50 { old?.forceTerminate() }
        usleep(100_000)
    }
    log("the older copy at \(h.path ?? "") didn't close")
    return nil
}

/// The background job: its program as this process's child, so macOS counts it as The Crate's own (its
/// permissions, for the USB and Downloads, are the app's). Signals go on to it; its exit is ours.
var child: pid_t = 0
func runJob(_ job: String) -> Int32 {
    if !install() { log("the code in \(support) isn't this version's, whole: \(job) not started"); return 75 }
    var args: [String]
    switch job {
    case "app": args = [python(), support + "/app.py"]
    case "sync", "usb": args = ["/bin/zsh", support + "/\(job).sh"]
    default: log("unknown job '\(job)' (app, sync or usb)"); return 64
    }
    // The app's Python first, so every script's python3 is the one that shipped with it.
    // Python reads nothing from outside the app: no PYTHON* settings, no user site-packages, no compiled
    // files (a .pyc beside the code would run instead of the file checked above).
    var env = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("PYTHON") }
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    let pybin = (python() as NSString).deletingLastPathComponent
    env["PATH"] = pybin + ":" + (env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin")
    env["CRATE_PY"] = python()  // aiff.py's helpers run on it too (a Mac without Apple's developer tools has none)
    env["CRATE_APP"] = Bundle.main.bundlePath  // what Full Disk Access is turned on for (app.py: the Get started list)
    let cenv = env.map { strdup("\($0)=\($1)") } + [nil]
    let cargs = args.map { strdup($0) } + [nil]
    for s in [SIGTERM, SIGINT, SIGHUP] { signal(s) { sig in if child > 0 { kill(child, sig) } } }
    let r = posix_spawn(&child, args[0], nil, nil, cargs, cenv)
    if r != 0 { log("couldn't start \(job): \(String(cString: strerror(r)))"); return 70 }
    var status: Int32 = 0
    while waitpid(child, &status, 0) < 0 && errno == EINTR {}
    return (status & 0x7f) == 0 ? (status >> 8) & 0xff : 128 + (status & 0x7f)
}

/// launchd jobs, as install.sh writes them, pointed at this app. The page changes the sync's time in its own
/// plist (app.py apply_sync_time), so an existing time is kept. A git install's jobs are never taken over.
func plist(_ job: String, _ old: [String: Any]?) -> [String: Any] {
    var p: [String: Any] = [
        "Label": labels[job]!,
        // the folder is for app.py's check that the job is this copy's own (apply_sync_time)
        "ProgramArguments": [Bundle.main.executablePath!, job, support + "/"],
        "StandardOutPath": support + "/launchd.log", "StandardErrorPath": support + "/launchd.log",
    ]
    switch job {
    case "app": p["RunAtLoad"] = true; p["KeepAlive"] = true
    case "sync": p["StartCalendarInterval"] = old?["StartCalendarInterval"] ?? ["Hour": 3, "Minute": 10]
    default: p["StartOnMount"] = true
    }
    return p
}

func ours(_ p: [String: Any]?) -> Bool {
    guard let a = p?["ProgramArguments"] as? [String] else { return true }  // none yet
    return a.contains(support + "/")
}

/// Writes and loads the three jobs. Returns a problem to show, or nil.
func registerJobs(restartPage: Bool) -> String? {
    let uid = getuid()
    try? fm.createDirectory(atPath: agents, withIntermediateDirectories: true)
    for job in ["app", "sync", "usb"] {
        let path = "\(agents)/\(labels[job]!).plist"
        let old = (try? Data(contentsOf: URL(fileURLWithPath: path))).flatMap {
            try? PropertyListSerialization.propertyList(from: $0, format: nil) as? [String: Any] }
        if !ours(old) {
            return "The Crate is already installed on this Mac from the command line. Run its uninstall.sh first, "
                + "then open this app again. Your music stays where it is."
        }
        let new = plist(job, old)
        let same = old.map { NSDictionary(dictionary: $0).isEqual(to: new) } ?? false
        if !same {
            guard let data = try? PropertyListSerialization.data(fromPropertyList: new, format: .xml, options: 0),
                  (try? data.write(to: URL(fileURLWithPath: path), options: .atomic)) != nil
            else { return "Couldn't write the background job \(labels[job]!)." }
            launchctl(["bootout", "gui/\(uid)/\(labels[job]!)"])
        }
        launchctl(["bootstrap", "gui/\(uid)", path])  // (already loaded: launchctl says so, nothing changes)
    }
    if restartPage { launchctl(["kickstart", "-k", "gui/\(uid)/com.thecrate.app"]) }
    return nil
}

@discardableResult
func launchctl(_ a: [String]) -> Int32 {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
    p.arguments = a
    p.standardOutput = FileHandle.nullDevice; p.standardError = FileHandle.nullDevice
    try? p.run(); p.waitUntilExit()
    return p.terminationStatus
}

final class Menu: NSObject, NSApplicationDelegate, NSMenuItemValidation {
    let sparkle = Updates()
    var item: NSStatusItem!
    #if canImport(Sparkle)
    var updater: SPUStandardUpdaterController?
    #endif

    func applicationWillFinishLaunching(_ n: Notification) {
        NSAppleEventManager.shared().setEventHandler(self, andSelector: #selector(url(_:_:)),
            forEventClass: AEEventClass(kInternetEventClass), andEventID: AEEventID(kAEGetURL))
    }

    func applicationDidFinishLaunching(_ n: Notification) {
        // (before anything closes for this copy: one that has to be moved first never takes over)
        if mustMove(Bundle.main.bundlePath) { stop("Move The Crate into your Applications folder, then open it from there.") }
        if case .some(let c) = giveWayTo(take: true, jobs: trial == nil) { giveWay(c) }
        // older copies still open from before this check: they close for this one
        for a in NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
            where trial == nil && a.processIdentifier != getpid() {
            let at = liveApp(a.processIdentifier) ?? a.bundleURL.map { real($0.path) }  // (where it runs from now)
            if let at = at, beats(at) == true { a.terminate() }  // (or its app is gone, or in the Trash)
        }
        let before = (try? String(contentsOfFile: support + "/.build-id", encoding: .utf8)) ?? ""
        let first = before.isEmpty
        if !install() { stop("The Crate couldn't put its files in \(support). Check there's room on this Mac, then open it again.") }
        let want = (try? String(contentsOfFile: payload + "/.build-id", encoding: .utf8)) ?? ""
        let copied = before != want  // first open, or a new version
        if trial == nil, let problem = registerJobs(restartPage: copied) { stop(problem) }
        // The first time, one sync at once: it brings the virus check's list and the analyser (as install.sh does).
        if trial == nil && first { launchctl(["kickstart", "gui/\(getuid())/com.thecrate.sync"]) }
        #if canImport(Sparkle)
        let info = Bundle.main.infoDictionary ?? [:]
        if !((info["SUFeedURL"] as? String) ?? "").isEmpty && !((info["SUPublicEDKey"] as? String) ?? "").isEmpty {
            updater = SPUStandardUpdaterController(startingUpdater: true, updaterDelegate: sparkle, userDriverDelegate: nil)
        }
        #endif
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = NSImage(systemSymbolName: "square.stack.3d.down.right", accessibilityDescription: "The Crate")
        let m = NSMenu()
        m.addItem(NSMenuItem(title: "Open The Crate", action: #selector(openPage), keyEquivalent: "o"))
        let up = NSMenuItem(title: "Check for Updates…", action: #selector(checkUpdates), keyEquivalent: "")
        m.addItem(up)
        m.addItem(.separator())
        m.addItem(NSMenuItem(title: "Quit The Crate (the page keeps running)", action: #selector(quit), keyEquivalent: "q"))
        for i in m.items { i.target = self }
        item.menu = m
        if copied && trial == nil { openPage() }  // first open, or a new version: the page (never for a trial copy)
    }

    /// Another copy is in use: one line, then its page (and its menu bar, when it isn't open), and this copy closes.
    func giveWay(_ c: Copy?) -> Never {
        if let c = c, c.path != me.path {
            NSApp.activate(ignoringOtherApps: true)
            let a = NSAlert()
            a.messageText = "The Crate in \(c.folder) (version \(c.shown)) is already in use, so this copy is closing."
            a.runModal()
            let open = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
                .contains { $0.processIdentifier != getpid() && $0.bundleURL.map { real($0.path) } == c.path }
            if !open { NSWorkspace.shared.open(URL(fileURLWithPath: c.path)) }
        }
        openPage()
        exit(0)
    }

    func applicationShouldHandleReopen(_ s: NSApplication, hasVisibleWindows: Bool) -> Bool {
        openPage()  // opened again while open: its page
        return false
    }

    /// Quit: the menu bar only. Work going on keeps going (app.py runs on its own): one line says so first.
    @objc func quit() {
        if let w = busyNow(), !w.isEmpty {
            NSApp.activate(ignoringOtherApps: true)
            let a = NSAlert()
            a.messageText = "\(w) keeps going after you quit."
            a.addButton(withTitle: "Quit")
            a.addButton(withTitle: "Cancel")
            if a.runModal() != .alertFirstButtonReturn { return }
        }
        NSApp.terminate(nil)
    }

    func stop(_ why: String) -> Never {
        let a = NSAlert()
        a.messageText = "The Crate"
        a.informativeText = why
        a.runModal()
        exit(1)
    }

    @objc func openPage() {
        NSWorkspace.shared.open(URL(string: "http://localhost:\(port)/")!)
    }

    @objc func checkUpdates() {
        #if canImport(Sparkle)
        if let u = updater { u.checkForUpdates(nil); return }
        #endif
        let a = NSAlert()
        a.messageText = "Updates aren't set up in this copy of The Crate."
        a.runModal()
    }

    // thecrate://update: the page's Update button (app.py)
    @objc func url(_ e: NSAppleEventDescriptor, _ r: NSAppleEventDescriptor) {
        if e.paramDescriptor(forKeyword: keyDirectObject)?.stringValue == "thecrate://update" { checkUpdates() }
    }

    func validateMenuItem(_ i: NSMenuItem) -> Bool {
        #if canImport(Sparkle)
        if i.action == #selector(checkUpdates), let u = updater { return u.updater.canCheckForUpdates }
        #endif
        return true
    }
}

/// Sparkle's side: a new version found on the hourly look is downloaded in the background (SUAutomaticallyUpdate)
/// and installed at once rather than when the app quits (this menu-bar app rarely quits), then the app opens again
/// and puts the new code in place (install(), the page restarted). A CRATE_HOME trial is updated but not opened
/// again (it would open without CRATE_HOME): it installs when it quits.
#if canImport(Sparkle)
final class Updates: NSObject, SPUUpdaterDelegate {
    func updater(_ u: SPUUpdater, willInstallUpdateOnQuit item: SUAppcastItem,
                 immediateInstallationBlock install: @escaping () -> Void) -> Bool {
        log("installing version \(item.displayVersionString) (build \(item.versionString)) now")
        install()
        return true
    }
    func updaterShouldRelaunchApplication(_ u: SPUUpdater) -> Bool { trialEnv == nil }
    func updater(_ u: SPUUpdater, didFindValidUpdate item: SUAppcastItem) {
        log("found version \(item.displayVersionString) (build \(item.versionString))")
    }
    func updaterDidNotFindUpdate(_ u: SPUUpdater) { log("up to date") }
    func updater(_ u: SPUUpdater, didAbortWithError e: Error) {
        let why = (e as NSError).userInfo[NSUnderlyingErrorKey].map { " (\($0))" } ?? ""
        log("update stopped: \(e.localizedDescription)\(why)")
    }
}
#else
final class Updates: NSObject {}
#endif

/// The work going on now that keeps going after Quit (the page's /api/busy), nil when the page doesn't answer.
func busyNow() -> String? {
    final class Got: @unchecked Sendable { var say: String? }
    let got = Got(), done = DispatchSemaphore(value: 0)
    URLSession.shared.dataTask(with: URLRequest(url: URL(string: "http://localhost:\(port)/api/busy")!, timeoutInterval: 1)) { d, _, _ in
        got.say = d.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }?["busy"] as? String
        done.signal()
    }.resume()
    _ = done.wait(timeout: .now() + 2)
    return got.say
}

let argv = CommandLine.arguments
// `The Crate which`: what this copy would do if opened now, "go", "yield<TAB>the copy in use" or "move" (it has to be
// moved into Applications first) (the tests; reads only)
if argv.count >= 2 && argv[1] == "which" {
    if mustMove(Bundle.main.bundlePath) { print("move"); exit(0) }
    switch giveWayTo(take: false, jobs: true) {
    case .none: print("go")
    case .some(let c): print("yield\t" + (c?.path ?? ""))
    }
    exit(0)
}
if argv.count >= 2 && !argv[1].hasPrefix("-") {
    exit(runJob(argv[1]))
}
let app = NSApplication.shared
let delegate = Menu()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
