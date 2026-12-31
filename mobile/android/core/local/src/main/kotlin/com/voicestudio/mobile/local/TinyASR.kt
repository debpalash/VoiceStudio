package com.voicestudio.mobile.local

import com.voicestudio.mobile.network.ClientFailure
import kotlinx.serialization.json.*
import java.io.File

internal object NativeTinyASR {
    init { System.loadLibrary("vs_tinyasr") }
    external fun available(): Int
    external fun open(model: String, vad: String, language: String, live: Boolean): Long
    external fun feed(handle: Long, pcm: FloatArray?, rate: Int): ByteArray?
    external fun next(handle: Long): ByteArray?
    external fun close(handle: Long)
}

/** Only used by one inference coroutine inside the verified model lease. */
internal class TinyASR(model: PhoneModel, root: File, live: Boolean) : AutoCloseable {
    private var handle = NativeTinyASR.open(model.role(root,"model"), model.role(root,"vad"), model.option("language"), live)
    private val committed = mutableListOf<String>()
    private var pending = ""

    init { if (handle == 0L) throw ClientFailure("mobile.local.inference_failed") }

    override fun close() {
        NativeTinyASR.close(handle)
        handle = 0
    }

    private fun feed(samples: FloatArray?, rate: Int): ByteArray =
        NativeTinyASR.feed(handle, samples, rate) ?: throw ClientFailure("mobile.local.inference_failed")

    private fun text(words: List<JsonElement>) = buildString {
        for (element in words) {
            val word = element.jsonObject
            if (isNotEmpty() && word["join"]?.jsonPrimitive?.boolean != true) append(' ')
            append(word.getValue("text").jsonPrimitive.content)
        }
    }

    suspend fun recording(audio: LocalAudio, check: suspend () -> Unit): List<SpeechSegment> {
        require(audio.sampleRate in 8000..192000)
        val duration = audio.samples.size.toDouble() / audio.sampleRate
        val result = mutableListOf<SpeechSegment>()
        suspend fun drain() {
            while (true) {
                check()
                val data = NativeTinyASR.next(handle) ?: break
                val words = Json.parseToJsonElement(data.decodeToString()).jsonArray
                if (words.isEmpty()) continue
                val start = words.first().jsonObject.getValue("start").jsonPrimitive.double
                val end = words.last().jsonObject.getValue("end").jsonPrimitive.double
                if (start < duration) result.add(SpeechSegment(start, minOf(duration, end), text(words)))
            }
        }
        val size = audio.sampleRate * 10
        for (start in audio.samples.indices step size) {
            check()
            feed(audio.samples.copyOfRange(start, start + minOf(size, audio.samples.size-start)), audio.sampleRate)
            drain()
        }
        feed(null, 0)
        drain()
        return result
    }

    fun accept(audio: LocalAudio?): Transcript? {
        val raw = feed(audio?.samples, audio?.sampleRate ?: 0)
        var changed = false
        for (item in Json.parseToJsonElement(raw.decodeToString()).jsonArray) {
            val event = item.jsonObject
            when (event.getValue("type").jsonPrimitive.content) {
                "commit" -> {
                    val value = text(event.getValue("words").jsonArray)
                    if (value.isNotEmpty()) committed.add(value)
                    pending = ""
                }
                "partial" -> pending = text(event.getValue("open").jsonArray + event.getValue("tail").jsonArray)
                else -> continue
            }
            changed = true
        }
        if (!changed && audio != null) return null
        val value = (committed + pending).joinToString(" ").trimEnd()
        return Transcript(value, pending.isEmpty() || audio == null, if (audio == null) 1f else 0f)
    }
}
