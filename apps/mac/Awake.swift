import Foundation

/// macOS applies -s only on AC. Watching the app PID also covers a crash.
final class Awake {
    private var task: Process?

    func setEnabled(_ enabled: Bool) throws {
        if !enabled {
            if let task, task.isRunning { task.terminate() }
            task = nil
            return
        }
        guard task?.isRunning != true else { return }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/caffeinate")
        process.arguments = ["-s", "-w", String(ProcessInfo.processInfo.processIdentifier)]
        try process.run()
        task = process
    }
}
