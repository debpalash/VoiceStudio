import AVFoundation
import Foundation
import Testing
@testable import VoiceStudioKit

private enum Broken: Error { case first, second }

@Test func onlyFileAndConnectionErrorsBlameThem() {
    let known = ClientError("mobile.local.model_required")
    #expect(ClientError.from(known, fallback: "fallback") == known)
    let outside: [any Error] = [CocoaError(.fileReadNoSuchFile), URLError(.timedOut), POSIXError(.EACCES)]
    for error in outside { #expect(ClientError.from(error, fallback: "fallback").key == "fallback") }

    let bug = ClientError.from(Broken.second, fallback: "fallback")
    #expect(bug.key == "mobile.errors.unexpected")
    #expect(bug.params["code"]?.hasPrefix("Broken") == true)
    let unreadable = DecodingError.dataCorrupted(.init(codingPath: [], debugDescription: "private words"))
    let decoding = ClientError.from(unreadable, fallback: "fallback")
    #expect(decoding.key == "mobile.errors.unexpected")
    #expect(decoding.params["code"]?.contains("private") == false)
}

@Test func aFullDeviceIsNeverBlamedOnTheConnection() {
    let wrapped = NSError(domain: NSURLErrorDomain, code: NSURLErrorCannotWriteToFile, userInfo: [NSUnderlyingErrorKey: POSIXError(.ENOSPC) as NSError])
    let full: [any Error] = [CocoaError(.fileWriteOutOfSpace), POSIXError(.ENOSPC), wrapped]
    for error in full { #expect(ClientError.from(error, fallback: "fallback").key == "mobile.local.storage_required") }
    #expect(ClientError.storageFull(URLError(.timedOut)) == nil)
}

/// Core Audio reports a damaged file with its own error domain, so the message must also
/// suggest another file instead of only blaming the app.
@Test func aDamagedRecordingSuggestsAnotherFile() throws {
    let file = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID().uuidString).wav")
    try Data("not a recording".utf8).write(to: file)
    defer { try? FileManager.default.removeItem(at: file) }
    do { _ = try AVAudioFile(forReading: file); Issue.record("the damaged file opened") }
    catch {
        let shown = ClientError.from(error, fallback: "mobile.simple.error")
        #expect(shown.key == "mobile.errors.unexpected")
        #expect(shown.params["code"]?.isEmpty == false)
    }
    let shared = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("../../../../contract/strings.mobile.en.json").standardizedFileURL
    let text = try String(contentsOf: shared, encoding: .utf8)
    #expect(text.contains("If you chose a file, try a different one."))
}
