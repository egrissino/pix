import BackgroundTasks
import Foundation

enum BackgroundBackup {
    static var identifier: String {
        (Bundle.main.bundleIdentifier ?? "pix-backup") + ".backup"
    }

    static func register(engine: BackupEngine) {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: identifier, using: nil) { task in
            schedule()
            let cancellation = CancellationRelay()
            task.expirationHandler = { cancellation.cancel() }
            Task { @MainActor in
                let run = engine.start(.background)
                cancellation.attach(run)
                let succeeded = await run.value
                task.setTaskCompleted(success: succeeded)
            }
        }
    }

    static func schedule() {
        let request = BGProcessingTaskRequest(identifier: identifier)
        request.requiresExternalPower = true
        request.requiresNetworkConnectivity = true
        request.earliestBeginDate = Date(timeIntervalSinceNow: 60 * 60)
        try? BGTaskScheduler.shared.submit(request)
    }
}

final class CancellationRelay {
    private let lock = NSLock()
    private var task: Task<Bool, Never>?
    private var cancelled = false

    func attach(_ task: Task<Bool, Never>) {
        lock.lock()
        self.task = task
        let alreadyCancelled = cancelled
        lock.unlock()
        if alreadyCancelled {
            task.cancel()
        }
    }

    func cancel() {
        lock.lock()
        cancelled = true
        let task = self.task
        lock.unlock()
        task?.cancel()
    }
}
