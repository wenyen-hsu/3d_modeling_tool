import AppKit
import Darwin
import Foundation

final class ModelingToolLauncher: NSObject, NSApplicationDelegate {
    private var backend: Process?
    private var outputPipe: Pipe?
    private var readinessFile: URL?
    private var appURL: URL?
    private var backendOutput = ""
    private var shouldOpenWhenReady = false
    private var isStopping = false
    private var startupFailed = false
    private var startTime: Date?
    private let startupTimeout: TimeInterval = 30

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        installMenu()
        startBackend(openWhenReady: true)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        shouldOpenWhenReady = true
        if let backend, backend.isRunning {
            if appURL != nil {
                openBrowser()
            }
        } else {
            startBackend(openWhenReady: true)
        }
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        stopBackend()
        return .terminateNow
    }

    func applicationWillTerminate(_ notification: Notification) {
        if let readinessFile {
            try? FileManager.default.removeItem(at: readinessFile)
        }
    }

    private func installMenu() {
        let menu = NSMenu()
        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(
            withTitle: "Quit 3D Modeling Tool",
            action: #selector(NSApplication.terminate(_:)),
            keyEquivalent: "q"
        )
        appMenuItem.submenu = appMenu
        menu.addItem(appMenuItem)
        NSApp.mainMenu = menu
    }

    private func startBackend(openWhenReady: Bool) {
        shouldOpenWhenReady = shouldOpenWhenReady || openWhenReady
        if let backend, backend.isRunning {
            return
        }
        startupFailed = false
        appURL = nil
        backendOutput = ""

        guard let resources = Bundle.main.resourceURL else {
            showFailure("The application resource folder is missing.")
            return
        }
        let executable = resources.appendingPathComponent("Backend/ModelingBackend")
        guard FileManager.default.isExecutableFile(atPath: executable.path) else {
            showFailure("The bundled ModelingBackend executable is missing.")
            return
        }

        let readyFile = FileManager.default.temporaryDirectory
            .appendingPathComponent("modeling-tool-\(UUID().uuidString).json")
        readinessFile = readyFile
        let process = Process()
        process.executableURL = executable
        process.arguments = ["--ready-file", readyFile.path]
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONUNBUFFERED"] = "1"
        process.environment = environment

        let pipe = Pipe()
        outputPipe = pipe
        process.standardOutput = pipe
        process.standardError = pipe
        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty else {
                handle.readabilityHandler = nil
                return
            }
            let output = String(decoding: data, as: UTF8.self)
            DispatchQueue.main.async {
                self?.record(output)
            }
        }
        process.terminationHandler = { [weak self] process in
            DispatchQueue.main.async {
                guard let self, !self.isStopping else { return }
                self.record("Backend exited with status \(process.terminationStatus).\n")
                if self.appURL == nil && !self.startupFailed {
                    self.showFailure("The backend exited before it became ready.")
                } else if self.appURL != nil {
                    self.showFailure("The backend stopped unexpectedly. Click the app in the Dock to restart it.")
                }
            }
        }

        do {
            try process.run()
            backend = process
            startTime = Date()
            record("Started backend process \(process.processIdentifier).\n")
            pollForReadiness()
        } catch {
            showFailure("Could not start the bundled backend: \(error.localizedDescription)")
        }
    }

    private func pollForReadiness() {
        guard !isStopping, !startupFailed, let process = backend, let readinessFile else { return }
        if FileManager.default.fileExists(atPath: readinessFile.path) {
            do {
                let data = try Data(contentsOf: readinessFile)
                let response = try JSONSerialization.jsonObject(with: data) as? [String: Any]
                guard let host = response?["host"] as? String,
                      host == "127.0.0.1",
                      let port = response?["port"] as? Int,
                      (1...65535).contains(port) else {
                    throw CocoaError(.fileReadCorruptFile)
                }
                appURL = URL(string: "http://\(host):\(port)/")
                try? FileManager.default.removeItem(at: readinessFile)
                record("Backend ready at http://\(host):\(port)/\n")
                if shouldOpenWhenReady {
                    openBrowser()
                }
                return
            } catch {
                showFailure("The backend wrote an invalid readiness file: \(error.localizedDescription)")
                return
            }
        }
        if !process.isRunning {
            showFailure("The backend exited before it became ready.")
            return
        }
        if let startTime, Date().timeIntervalSince(startTime) > startupTimeout {
            showFailure("The backend did not become ready within \(Int(startupTimeout)) seconds.")
            return
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { [weak self] in
            self?.pollForReadiness()
        }
    }

    private func openBrowser() {
        guard let appURL else {
            shouldOpenWhenReady = true
            return
        }
        shouldOpenWhenReady = false
        if !NSWorkspace.shared.open(appURL) {
            showFailure("macOS could not open the default browser for \(appURL.absoluteString).")
        }
    }

    private func showFailure(_ reason: String) {
        guard !startupFailed else { return }
        startupFailed = true
        record("ERROR: \(reason)\n")
        if let backend, backend.isRunning {
            backend.terminate()
        }
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = "3D Modeling Tool could not start"
        alert.informativeText = "\(reason)\n\nLog: \(logFileURL.path)\n\n\(backendOutput.suffix(6000))"
        alert.addButton(withTitle: "OK")
        alert.runModal()
    }

    private var logFileURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/3D Modeling Tool/launcher.log")
    }

    private func record(_ text: String) {
        backendOutput = String((backendOutput + text).suffix(12000))
        let line = "[\(ISO8601DateFormatter().string(from: Date()))] \(text)"
        let logURL = logFileURL
        do {
            try FileManager.default.createDirectory(
                at: logURL.deletingLastPathComponent(),
                withIntermediateDirectories: true
            )
            if !FileManager.default.fileExists(atPath: logURL.path) {
                FileManager.default.createFile(atPath: logURL.path, contents: nil)
            }
            let handle = try FileHandle(forWritingTo: logURL)
            try handle.seekToEnd()
            try handle.write(contentsOf: Data(line.utf8))
            try handle.close()
        } catch {
            fputs("Could not write launcher log: \(error.localizedDescription)\n", stderr)
        }
    }

    private func stopBackend() {
        guard !isStopping else { return }
        isStopping = true
        if let backend, backend.isRunning {
            backend.terminate()
            let deadline = Date().addingTimeInterval(3)
            while backend.isRunning && Date() < deadline {
                RunLoop.current.run(until: Date().addingTimeInterval(0.05))
            }
            if backend.isRunning {
                kill(backend.processIdentifier, SIGKILL)
                backend.waitUntilExit()
            }
        }
        if let readinessFile {
            try? FileManager.default.removeItem(at: readinessFile)
        }
    }
}

@main
enum LauncherMain {
    static func main() {
        let application = NSApplication.shared
        let delegate = ModelingToolLauncher()
        application.delegate = delegate
        application.run()
    }
}
