import Foundation
import Testing
@testable import VoiceStudioKit

private enum Broken: Error { case first, second }

@Test func onlyFileAndConnectionErrorsBlameThem() {
    let known = ClientError("mobile.local.model_required")
    #expect(ClientError.from(known, fallback: "fallback") == known)
    let outside: [any Error] = [CocoaError(.fileWriteOutOfSpace), CocoaError(.fileReadNoSuchFile), URLError(.timedOut), POSIXError(.ENOSPC)]
    for error in outside { #expect(ClientError.from(error, fallback: "fallback").key == "fallback") }

    let bug = ClientError.from(Broken.second, fallback: "fallback")
    #expect(bug.key == "mobile.errors.unexpected")
    #expect(bug.params["code"]?.hasPrefix("Broken") == true)
    let unreadable = DecodingError.dataCorrupted(.init(codingPath: [], debugDescription: "private words"))
    let decoding = ClientError.from(unreadable, fallback: "fallback")
    #expect(decoding.key == "mobile.errors.unexpected")
    #expect(decoding.params["code"]?.contains("private") == false)
}
