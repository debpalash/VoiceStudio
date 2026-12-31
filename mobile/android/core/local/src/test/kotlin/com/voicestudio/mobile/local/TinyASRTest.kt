package com.voicestudio.mobile.local

import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Assume.assumeNotNull
import org.junit.Test

class TinyASRTest {
    private val root = File("../../../..").canonicalFile
    private val catalog = ModelCatalog.decode(File(root, "mobile/contract/models.json").readText())

    @Test fun oneInstallationSupportsBothTasks() {
        val models = catalog.models.filter { it.runtime == "tinyasr" }
        assertTrue(models.isNotEmpty())
        for (model in models) {
            assertTrue(model.supports("asr") && model.supports("asr-stream"))
            assertFalse(model.supportsSpeech)
            assertEquals(listOf(model.option("language")), model.languages)
            assertEquals(setOf("model","vad"), model.files.map { it.role }.toSet())
        }
    }

    @Test fun nativeRecordingAndLive() {
        val weights = System.getenv("VS_TINYASR_SMOKE")
        assumeNotNull(weights)
        val directory = File(requireNotNull(weights))
        val model = catalog.models.single { it.id == "tinyasr-en" }
        for (file in model.files) {
            val hash = MessageDigest.getInstance("SHA-256").digest(File(directory,file.path).readBytes())
            assertEquals(file.sha256, hash.joinToString("") { "%02x".format(it) })
        }
        val wav = File(root, "backend/assets/samples/dictation/en_conversational.wav").readBytes()
        val pcm = ByteBuffer.wrap(wav,wav.size-247200,247200).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
        val samples = FloatArray(pcm.remaining()) { pcm.get() / 32768f }
        TinyASR(model, directory, false).use { session ->
            val segments = runBlocking { session.recording(LocalAudio(samples,24000)) {} }
            assertTrue(segments.joinToString(" ") { it.text }.contains("quarterly report", true))
            assertTrue(segments.all { it.start >= 0 && it.start < it.end && it.end <= 5.15 })
        }
        TinyASR(model, directory, true).use { session ->
            var partial = false
            for (start in samples.indices step 481) {
                val input = LocalAudio(samples.copyOfRange(start,minOf(samples.size,start+481)),24000)
                if (!session.accept(input)?.text.isNullOrEmpty()) partial = true
            }
            assertTrue(partial)
            assertTrue(session.accept(null)!!.text.contains("quarterly report", true))
        }
    }
}
