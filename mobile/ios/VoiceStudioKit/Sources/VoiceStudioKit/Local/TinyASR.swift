import Foundation
import VSNative

/// Owned by one inference worker for the duration of its verified model lease.
final class TinyASR {
    private struct Word: Decodable {
        let text: String
        let start, end: Double
        let join: Bool?
    }
    private struct Event: Decodable {
        let type: String
        let words, open, tail: [Word]?
    }
    private let handle: OpaquePointer
    private let decoder = JSONDecoder()
    private var committed = [String]()
    private var pending = ""

    init(_ model: PhoneModel, _ root: URL, live: Bool) throws {
        guard let session = vs_tiny_open(model.path(role: "model", root: root),
                                         model.path(role: "vad", root: root),
                                         model.option("language"), live ? 1 : 0)
        else { throw ClientError("mobile.local.inference_failed") }
        handle = session
    }

    deinit { vs_tiny_close(handle) }

    private func text(_ words: [Word]) -> String {
        words.reduce(into: "") { result, word in
            if !result.isEmpty && word.join != true { result += " " }
            result += word.text
        }
    }

    private func feed(_ samples: UnsafePointer<Float>?, _ count: Int, _ rate: Int) throws -> Data {
        guard let result = vs_tiny_feed(handle, samples, Int32(count), Int32(rate))
        else { throw ClientError("mobile.local.inference_failed") }
        return Data(bytes: result, count: strlen(result))
    }

    func recording(_ audio: PCMChunk) throws -> [SpeechSegment] {
        let duration = Double(audio.samples.count) / Double(audio.sampleRate)
        var segments = [SpeechSegment]()
        func drain() throws {
            while let raw = vs_tiny_next(handle) {
                try Task.checkCancellation()
                let words = try decoder.decode([Word].self, from: Data(bytes: raw, count: strlen(raw)))
                guard let first = words.first, let last = words.last, first.start < duration else { continue }
                segments.append(SpeechSegment(start: first.start, end: min(last.end, duration), text: text(words)))
            }
        }
        try audio.samples.withUnsafeBufferPointer { samples in
            let size = 10 * audio.sampleRate
            for start in stride(from: 0, to: samples.count, by: size) {
                try Task.checkCancellation()
                _ = try feed(samples.baseAddress?.advanced(by: start), min(size, samples.count-start), audio.sampleRate)
                try drain()
            }
        }
        _ = try feed(nil, 0, 0)
        try drain()
        return segments
    }

    func accept(_ audio: PCMChunk?) throws -> TranscriptUpdate? {
        let raw: Data
        if let audio {
            raw = try audio.samples.withUnsafeBufferPointer { try feed($0.baseAddress, $0.count, audio.sampleRate) }
        } else {
            raw = try feed(nil, 0, 0)
        }
        var changed = false
        for event in try decoder.decode([Event].self, from: raw) {
            switch event.type {
            case "commit":
                let value = text(event.words ?? [])
                if !value.isEmpty { committed.append(value) }
                pending = ""
            case "partial": pending = text((event.open ?? []) + (event.tail ?? []))
            default: continue
            }
            changed = true
        }
        guard changed || audio == nil else { return nil }
        let value = (committed + (pending.isEmpty ? [] : [pending])).joined(separator: " ")
        return TranscriptUpdate(text: value, isFinal: pending.isEmpty || audio == nil, finished: audio == nil)
    }
}
