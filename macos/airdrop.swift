// Opens the AirDrop picker of the system with one file, and leaves once it has been sent or cancelled.
//   airdrop <file>
import AppKit

final class Delegate: NSObject, NSSharingServiceDelegate {
    func sharingService(_ service: NSSharingService, didShareItems items: [Any]) {
        exit(0)
    }

    func sharingService(_ service: NSSharingService, didFailToShareItems items: [Any], error: Error) {
        let cancelled = (error as NSError).code == NSUserCancelledError
        if !cancelled { fail(error.localizedDescription) }
        exit(0)
    }
}

func fail(_ reason: String) -> Never {
    FileHandle.standardError.write(Data("airdrop: \(reason)\n".utf8))
    exit(1)
}

guard CommandLine.arguments.count == 2 else { fail("one file is needed") }
let file = URL(fileURLWithPath: CommandLine.arguments[1])
guard let service = NSSharingService(named: .sendViaAirDrop), service.canPerform(withItems: [file]) else {
    fail("AirDrop cannot send this file")
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
app.activate(ignoringOtherApps: true)
let delegate = Delegate()
service.delegate = delegate
service.perform(withItems: [file])
DispatchQueue.main.asyncAfter(deadline: .now() + 30 * 60) { exit(1) }      // nobody chose anything
app.run()
