import Foundation
import Testing
@testable import VoiceStudioKit

@Test func tinyASRCatalogueSupportsBothTasks() throws {
    let catalogue = try ModelCatalogue.decode(Data(contentsOf: repository.appendingPathComponent("mobile/contract/models.json")))
    let models = catalogue.models.filter { $0.runtime == .tinyasr }
    #expect(!models.isEmpty)
    for model in models {
        #expect(model.supports(.stream) && model.supports(.asr))
        #expect(!model.supportsSpeech)
        #expect(model.languages == [model.option("language")])
        #expect(Set(model.files.map(\.role)) == ["model", "vad"])
    }
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["VS_TINYASR_SMOKE"] != nil))
func tinyASRNativeRecordingAndLive() throws {
    let root = URL(fileURLWithPath: try #require(ProcessInfo.processInfo.environment["VS_TINYASR_SMOKE"]))
    let catalogue = try ModelCatalogue.decode(Data(contentsOf: repository.appendingPathComponent("mobile/contract/models.json")))
    let model = try #require(catalogue.models.first { $0.id == "tinyasr-en" })
    for file in model.files {
        #expect(try ModelHash.file(root.appendingPathComponent(file.path)) == file.sha256)
    }
    let sample = try Data(contentsOf: repository.appendingPathComponent("backend/assets/samples/dictation/en_conversational.wav"))
    let pcm = try PCMChunk(pcm16: sample.suffix(247200), sampleRate: 24000)
    let segments = try TinyASR(model, root, live: false).recording(pcm)
    #expect(segments.map(\.text).joined(separator: " ").lowercased().contains("quarterly report"))
    #expect(segments.allSatisfy { $0.start >= 0 && $0.start < $0.end && $0.end <= 5.15 })
    let live = try TinyASR(model, root, live: true)
    var partial = false
    for i in stride(from: 0, to: pcm.samples.count, by: 481) {
        let chunk = PCMChunk(samples: Array(pcm.samples[i..<min(i+481, pcm.samples.count)]), sampleRate: 24000)
        if let update = try live.accept(chunk), !update.text.isEmpty { partial = true }
    }
    #expect(partial)
    #expect(try live.accept(nil)?.text.lowercased().contains("quarterly report") == true)
}
