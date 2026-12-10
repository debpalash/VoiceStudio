package com.voicestudio.mobile

import android.Manifest
import android.content.ContentValues
import android.content.Intent
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.MediaMuxer
import android.os.Environment
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.provider.MediaStore
import android.util.Log
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.uiautomator.By
import androidx.test.uiautomator.UiDevice
import androidx.test.uiautomator.UiObject2
import androidx.test.uiautomator.Until
import androidx.work.WorkInfo
import androidx.work.WorkManager
import com.voicestudio.mobile.data.AutomaticDiagnostics
import com.voicestudio.mobile.data.DubWorker
import com.voicestudio.mobile.data.PhoneDubWorker
import com.voicestudio.mobile.data.Secret
import com.voicestudio.mobile.data.SessionStore
import com.voicestudio.mobile.l10n.L10n
import com.voicestudio.mobile.local.AndroidDubMedia
import com.voicestudio.mobile.local.ModelCatalog
import com.voicestudio.mobile.local.PcmFile
import com.voicestudio.mobile.local.PhoneRuntime
import com.voicestudio.mobile.local.markSynthetic
import com.voicestudio.mobile.local.writePcm
import com.voicestudio.mobile.network.PairingAddress
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.*
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.FixMethodOrder
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.junit.runners.MethodSorters
import java.io.File
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.ceil
import kotlin.random.Random

/**
 * Screen recordings for Google Play's foreground-service declaration, from the
 * real debug app on an Android 15 emulator (Android 15 is where a phone dub runs
 * as `mediaProcessing`; older releases use `dataSync`):
 *
 *  - data-sync: paired with a computer, the user dubs a video on the computer.
 *    DubWorker uploads it and follows the host job under a `dataSync`
 *    foreground service while the app is in the background. The computer is a
 *    local fake (MockWebServer) answering the same API; the upload is throttled
 *    so its progress is visible.
 *  - media-processing: the user dubs a video on the phone (PhoneDubWorker:
 *    transcribe, translate, voice, mux) with real models while the app is in the
 *    background.
 *
 * Each flow is recorded with `screenrecord` as short clips named
 * `<flow>-<nn>-<label>-<ms>ms.mp4` in /data/local/tmp/fgs-videos; the mobile
 * workflow's `android-fgs-videos` job joins them into one MP4 per flow.
 * Skipped unless `playFgsVideos=true`; downloads only with the same explicit
 * flags as LocalInferenceTest.
 */
@RunWith(AndroidJUnit4::class)
@FixMethodOrder(MethodSorters.NAME_ASCENDING)
class PlayForegroundServiceVideos {
    @get:Rule val compose=createEmptyComposeRule()
    private val instrumentation get()=InstrumentationRegistry.getInstrumentation()
    private val context get()=instrumentation.targetContext
    private val device by lazy {UiDevice.getInstance(instrumentation)}
    private val l by lazy {L10n.load(context,"en")}
    private val logs by lazy {File(checkNotNull(context.getExternalFilesDir(null)),"fgs-videos").apply {mkdirs()}}
    private val args get()=InstrumentationRegistry.getArguments()

    @Before fun prepareDevice() {
        assumeTrue("Pass playFgsVideos=true to record the foreground-service videos",args.getString("playFgsVideos")=="true")
        assertEquals("Record in English","en",Locale.getDefault().language)
        val pkg=context.packageName
        listOf("pm grant $pkg ${Manifest.permission.POST_NOTIFICATIONS}","svc power stayon true",
            "settings put system screen_off_timeout 1800000","settings put system show_touches 1","wm dismiss-keyguard",
            "mkdir -p $CLIPS").forEach {device.executeShellCommand(it)}
        statusBarDemo(true)
        device.wakeUp()
        // Start from an empty shade: the emulator posts its own keyboard and serial-console notices.
        device.openNotification()
        device.wait(Until.findObject(By.text("Clear all")),5_000)?.click()
        beat(800)
        device.pressBack()
        beat(800)
    }

    // ---- FOREGROUND_SERVICE_DATA_SYNC: a dub that runs on the paired computer ----

    @Test fun a_dataSyncDubOnThePairedComputer() {
        val name="Product demo.mp4"
        val video=File(context.cacheDir,"fgs-product-demo.mp4")
        // Noise compresses badly, so the upload is several megabytes: long enough to show.
        makeVideo(video,640,360,12.0,6_000_000,noisy=true)
        publishVideo(video,name)
        val computer=FakeComputer(name)
        computer.server.dispatcher=computer
        computer.server.start()
        // Upload in about eighteen seconds, whatever size the encoder produced.
        computer.bytesPerSecond=(video.length()/18).coerceAtLeast(64*1024)
        val host=computer.server.url("/").toString()
        val store=SessionStore(context)
        val clips=Clips("data-sync")
        try {
            runBlocking {
                store.pair(PairingAddress.parse(host),Secret())
                store.update {it.copy(consent=false,notifications=true,runLocations=emptyMap())}
            }
            launchApp()
            clips.start("flow")
            beat(1500)
            tab("mobile.tabs.dub")
            beat()
            // The run-on switch appears once a computer is paired.
            tap(hasText(l.t("mobile.simple.computer")) and isSelectable() and !SemanticsMatcher.expectValue(SemanticsProperties.Role,Role.Tab),scroll=false)
            beat()
            pickMedia(name)
            pickLanguage("French")
            chooseVoice("Narrator")
            tap(hasText(l.t("mobile.simple.dub")) and hasClickAction() and SemanticsMatcher.expectValue(SemanticsProperties.Role,Role.Button))
            val work=awaitRunning(DubWorker.TAG)
            val running=SystemClock.elapsedRealtime()
            compose.waitUntil(15_000) {exists(hasText(l.t("mobile.dub.abort")))}
            showJobCard(l.t("mobile.dub.abort"))
            // Android shows a foreground-service notification without actions after
            // up to ten seconds; watch the upload in the app meanwhile.
            beat((11_000-(SystemClock.elapsedRealtime()-running)).coerceAtLeast(2_000))
            device.pressHome()
            beat(1200)
            openShade(l.t("mobile.tabs.dub"))
            dumpServices("data-sync")
            val done=awaitFinished(work,180_000) {}
            assertEquals("Computer dub ended as ${done.state}: ${done.outputData.keyValueMap}",WorkInfo.State.SUCCEEDED,done.state)
            val notice=device.wait(Until.findObject(By.textStartsWith(l.t("mobile.dub.done_notification",mapOf("title" to "")))),20_000)
            beat(2500)
            openApp(notice)
            compose.waitUntil(20_000) {exists(hasText(l.t("mobile.dub.download")) and hasClickAction())}
            compose.onNode(hasText(l.t("mobile.dub.download")) and hasClickAction()).performScrollTo()
            beat(3500)
            clips.stop()
            File(logs,"data-sync-requests.txt").writeText(computer.requests.joinToString("\n"))
        } finally {
            clips.stop()
            device.pressHome()
            runBlocking {store.forget(store.preferences.first().activeUrl ?: host)}
            computer.server.shutdown()
            video.delete()
        }
    }

    // ---- FOREGROUND_SERVICE_MEDIA_PROCESSING: a dub that runs on the phone ----

    @Test fun b_mediaProcessingDubOnThePhone() {
        val runtime=PhoneRuntime.get(context)
        val catalog=context.assets.open("models.json").bufferedReader().use {ModelCatalog.decode(it.readText())}.models
        val tts=catalog.filter {it.capability=="tts"}.minBy {it.totalBytes}
        val asr=catalog.filter {it.capability=="asr"}.minBy {it.totalBytes}
        // The phone Dub screen runs the first installed translator and voice model.
        val translator=catalog.first {it.capability=="translate"}
        val clone=catalog.first {it.capability=="clone"}
        for(model in listOf(tts,asr,translator,clone)) {
            if(model.gated&&!runtime.licence.accepted(model)) {
                assertEquals("Pass acceptModelLicencesForSmoke=true only after reviewing the bundled terms","true",args.getString("acceptModelLicencesForSmoke"))
                runtime.licence.record(model,true)
            }
            if(args.getString("downloadSmokeModels")=="true"&&!runtime.downloads.installed(model)) runBlocking {runtime.downloads.download(model,true)}
            assertTrue("Explicitly provision ${model.id} first",runtime.downloads.installed(model))
        }
        val name="Interview.mp4"
        val video=File(context.cacheDir,"fgs-interview.mp4")
        runBlocking {speakingVideo(runtime,tts,video)}
        publishVideo(video,name)
        val store=SessionStore(context)
        runBlocking {
            store.preferences.first().activeUrl?.let {store.forget(it)}
            store.update {it.copy(consent=false,notifications=true,runLocations=emptyMap())}
        }
        val clips=Clips("media-processing")
        try {
            launchApp()
            clips.start("start")
            beat(1500)
            tab("mobile.tabs.dub")
            beat()
            pickMedia(name)
            pickLanguage("French")
            val consent=l.t("mobile.simple.voice_consent")
            tap(hasContentDescription(consent) and isToggleable())
            beat()
            tap(hasText(l.t("mobile.simple.dub")) and hasClickAction() and SemanticsMatcher.expectValue(SemanticsProperties.Role,Role.Button))
            val work=awaitRunning(PhoneDubWorker.TAG)
            compose.waitUntil(15_000) {exists(hasText(l.t("common.cancel")) and hasClickAction())}
            showJobCard(l.t("common.cancel"))
            beat(3500)
            device.pressHome()
            beat(1200)
            openShade(l.t("mobile.tabs.dub"))
            dumpServices("media-processing")
            beat(4000)
            clips.stop()
            // The pipeline takes minutes on an emulator: keep the shade open and
            // record a few seconds of the notification at each new stage.
            val shown=mutableSetOf<String>()
            val done=awaitFinished(work,90*60_000L) {info ->
                val stage=info.progress.getString("stage")
                if(stage!=null&&stage in STAGES&&shown.add(stage)) {
                    clips.start(stage.substringAfterLast('.'))
                    beat(4500)
                    clips.stop()
                }
            }
            assertEquals("Phone dub ended as ${done.state}: ${done.outputData.keyValueMap}",WorkInfo.State.SUCCEEDED,done.state)
            clips.start("done")
            beat(1000)
            val notice=device.wait(Until.findObject(By.text(l.t("mobile.android.stage_done"))),20_000)
            beat(2500)
            openApp(notice)
            val play=hasContentDescription(l.t("player.play")) and hasClickAction()
            compose.waitUntil(30_000) {exists(play)}
            compose.onAllNodes(play).onFirst().performScrollTo()
            beat(1500)
            val before=compose.onAllNodes(play).fetchSemanticsNodes().size
            tapVisible(play)
            beat(1500)
            // The row opens the player; start it from the player's own Play button.
            if(compose.onAllNodes(play).fetchSemanticsNodes().size>before) {
                compose.onAllNodes(play).onLast().let {runCatching {it.performScrollTo()}}
                tapVisible(play,last=true)
            }
            beat(6000)
            clips.stop()
        } finally {
            clips.stop()
            device.pressHome()
            video.delete()
        }
    }

    // ---- app and system UI ----

    private fun launchApp() {
        val launch=checkNotNull(context.packageManager.getLaunchIntentForPackage(context.packageName))
        context.startActivity(launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK))
        val home=hasTestTag("home.speak")
        compose.waitUntil(60_000) {exists(home)}
        compose.waitForIdle()
        val no=hasText(l.t("consent.no")) and hasClickAction()
        if(exists(no)) compose.onNode(no).performClick()
        compose.waitUntil(30_000) {AutomaticDiagnostics.state.value.let {it.ready&&!it.saving}}
        compose.waitForIdle()
        val keepOff=hasText(l.t("diagnostics.keep_off")) and hasClickAction()
        if(exists(keepOff)) compose.onNode(keepOff).performClick()
        compose.waitUntil(10_000) {!exists(isDialog())}
    }

    private fun tab(key: String) {
        tap(hasText(l.t(key)) and SemanticsMatcher.expectValue(SemanticsProperties.Role,Role.Tab),scroll=false)
        compose.waitUntil(15_000) {exists(hasText(l.t(key)) and isHeading())}
    }

    /** The source card opens the system document picker; choose the published video there. */
    private fun pickMedia(name: String) {
        tap(hasText(l.t("mobile.dub.pick_media")) and hasClickAction())
        var file=device.wait(Until.findObject(By.text(name)),20_000)
        if(file==null) {
            // Not under Recent: open the drawer and browse Videos.
            device.findObject(By.desc("Show roots"))?.click()
            device.wait(Until.findObject(By.text("Videos")),5_000)?.click()
            file=device.wait(Until.findObject(By.text(name)),20_000)
        }
        checkNotNull(file) {"$name is not in the document picker"}
        beat(1200)
        file.click()
        compose.waitUntil(30_000) {exists(hasText(name))}
        beat()
    }

    private fun pickLanguage(language: String) {
        val picker=hasText(l.t("mobile.dub.target_languages")) and hasClickAction() and isEnabled()
        compose.waitUntil(15_000) {exists(picker)}
        tap(picker)
        val search=hasText(l.t("mobile.android.search")) and hasSetTextAction() and hasAnyAncestor(isDialog())
        compose.waitUntil(5_000) {exists(search)}
        compose.onNode(search).performTextInput(language)
        val row=hasText(language) and !hasSetTextAction() and hasClickAction() and hasAnyAncestor(isDialog())
        compose.waitUntil(5_000) {exists(row)}
        beat(600)
        tap(row,scroll=false)
        beat(600)
        tap(hasText(l.t("common.confirm")) and hasClickAction() and hasAnyAncestor(isDialog()),scroll=false)
        compose.waitUntil(5_000) {!exists(isDialog())}
        beat()
    }

    private fun chooseVoice(voice: String) {
        tap(hasText(l.t("mobile.speak.voice")) and hasClickAction())
        val row=hasText(voice) and hasClickAction() and hasAnyAncestor(isDialog())
        compose.waitUntil(5_000) {exists(row)}
        beat(600)
        tap(row,scroll=false)
        compose.waitUntil(5_000) {!exists(isDialog())}
        beat()
    }

    private fun exists(matcher: SemanticsMatcher)=compose.onAllNodes(matcher).fetchSemanticsNodes().isNotEmpty()

    /** A real touch at the node's centre (shown by show_touches), scrolled into view first. */
    private fun tap(matcher: SemanticsMatcher, scroll: Boolean = true, nth: Int? = null) {
        val node=when(nth) {null -> compose.onNode(matcher);-1 -> compose.onAllNodes(matcher).onLast();else -> compose.onAllNodes(matcher)[nth]}
        if(scroll) runCatching {node.performScrollTo()}
        compose.waitForIdle()
        val semantics=node.fetchSemanticsNode()
        val position=semantics.positionOnScreen
        val x=(position.x+semantics.size.width/2f).toInt()
        val y=(position.y+semantics.size.height/2f).toInt()
        assertTrue("Tap at $x,$y failed",device.click(x,y))
        compose.waitForIdle()
    }

    /** A real touch on the first (or last) matching node whose centre is on screen. */
    private fun tapVisible(matcher: SemanticsMatcher, last: Boolean = false) {
        compose.waitForIdle()
        val width=device.displayWidth;val height=device.displayHeight
        val centres=compose.onAllNodes(matcher).fetchSemanticsNodes().map {
            (it.positionOnScreen.x+it.size.width/2f).toInt() to (it.positionOnScreen.y+it.size.height/2f).toInt()
        }.filter {(x,y) -> x in 1 until width&&y in 1 until height}
        val (x,y)=checkNotNull(if(last) centres.lastOrNull() else centres.firstOrNull()) {"No visible node to tap"}
        assertTrue("Tap at $x,$y failed",device.click(x,y))
        compose.waitForIdle()
    }

    /** Scroll the running job's card (its cancel button) into view. */
    private fun showJobCard(cancel: String) {
        runCatching {compose.onAllNodes(hasText(cancel) and hasClickAction()).onFirst().performScrollTo()}
        compose.waitForIdle()
    }

    private fun beat(ms: Long = 900) = SystemClock.sleep(ms)

    private fun openShade(title: String) {
        device.openNotification()
        val row=device.wait(Until.findObject(By.text(title)),30_000)
        checkNotNull(row) {"No \"$title\" notification in the shade"}
        beat(800)
        // Expand the dub notification when the shade shows it collapsed, so its progress bar is visible.
        runCatching {
            device.findObjects(By.res("com.android.systemui","expandableNotificationRow"))
                .firstOrNull {it.hasObject(By.text(title))}
                ?.findObject(By.res("android","expand_button"))
                ?.takeIf {it.contentDescription?.contains("Expand",true)==true}
                ?.click()
        }
        beat(1500)
    }

    /** Back to the app the way a user would: tap its notification. */
    private fun openApp(notice: UiObject2?) {
        checkNotNull(notice) {"No completion notification in the shade"}.click()
        assertTrue("The app did not come back",device.wait(Until.hasObject(By.pkg(context.packageName).depth(0)),15_000))
        beat(1500)
    }

    private fun dumpServices(flow: String) {
        val dump=device.executeShellCommand("dumpsys activity services ${context.packageName}")
        File(logs,"$flow-services.txt").writeText(dump)
        Log.i(TAG,"$flow services:\n$dump")
    }

    private fun awaitRunning(tag: String): UUID {
        val work=WorkManager.getInstance(context)
        val deadline=SystemClock.elapsedRealtime()+60_000
        while(SystemClock.elapsedRealtime()<deadline) {
            runBlocking {work.getWorkInfosByTagFlow(tag).first()}.firstOrNull {it.state==WorkInfo.State.RUNNING}?.let {return it.id}
            SystemClock.sleep(250)
        }
        fail("No running $tag work")
        error("unreachable")
    }

    private fun awaitFinished(id: UUID, timeout: Long, each: (WorkInfo)->Unit): WorkInfo {
        val work=WorkManager.getInstance(context)
        val deadline=SystemClock.elapsedRealtime()+timeout
        while(SystemClock.elapsedRealtime()<deadline) {
            val info=checkNotNull(runBlocking {work.getWorkInfoByIdFlow(id).first()})
            if(info.state.isFinished) return info
            each(info)
            SystemClock.sleep(1000)
        }
        fail("Work $id did not finish")
        error("unreachable")
    }

    /** SystemUI demo mode: a fixed clock, full battery and signal; notification icons stay visible. */
    private fun statusBarDemo(on: Boolean) {
        val demo="am broadcast -a com.android.systemui.demo -e command"
        if(!on) {device.executeShellCommand("$demo exit");return}
        device.executeShellCommand("settings put global sysui_demo_allowed 1")
        listOf("enter","clock -e hhmm 0941","battery -e level 100 -e plugged false","network -e wifi show -e level 4",
            "network -e mobile show -e datatype none -e level 4").forEach {device.executeShellCommand("$demo $it")}
    }

    /** One `screenrecord` at a time; each stopped clip is renamed with its wall-clock length. */
    private inner class Clips(private val flow: String) {
        private var index=0
        private var process: ParcelFileDescriptor?=null
        private var path=""
        private var started=0L
        init {
            // A rerun on the same emulator must not join an earlier recording of this flow.
            device.executeShellCommand("ls $CLIPS").lines().map {it.trim()}.filter {it.startsWith("$flow-")}
                .forEach {device.executeShellCommand("rm -f $CLIPS/$it")}
        }
        fun start(label: String) {
            check(process==null)
            index++
            path="$CLIPS/$flow-${index.toString().padStart(2,'0')}-$label"
            started=SystemClock.elapsedRealtime()
            process=instrumentation.uiAutomation.executeShellCommand("screenrecord --size 720x1280 --bit-rate 6000000 $path.mp4")
            beat(1200)
        }
        fun stop() {
            val running=process ?: return
            process=null
            val pid=device.executeShellCommand("pidof screenrecord").trim()
            if(pid.isNotEmpty()) device.executeShellCommand("kill -2 $pid")
            val deadline=SystemClock.elapsedRealtime()+10_000
            while(device.executeShellCommand("pidof screenrecord").isNotBlank()&&SystemClock.elapsedRealtime()<deadline) SystemClock.sleep(200)
            runCatching {running.close()}
            val ms=SystemClock.elapsedRealtime()-started
            device.executeShellCommand("mv $path.mp4 $path-${ms}ms.mp4")
        }
    }

    // ---- media fixtures ----

    /** Real speech from the smallest phone voice, muxed under a generated picture. */
    private suspend fun speakingVideo(runtime: PhoneRuntime, tts: com.voicestudio.mobile.local.PhoneModel, output: File) {
        val root=File(context.cacheDir,"fgs-speech").apply {deleteRecursively();mkdirs()}
        try {
            val speech=runtime.engine.synthesize(tts,SPEECH,language="en")
            val pcm=PcmFile(File(root,"speech.pcm"),speech.sampleRate).also {writePcm(speech,it.file)}
            val wave=File(root,"speech.wav");markSynthetic(pcm,wave)
            val picture=File(root,"picture.mp4")
            makeVideo(picture,640,360,pcm.duration+.5,1_500_000,noisy=false)
            val muxed=AndroidDubMedia().finish(picture,pcm,wave,File(root,"interview"),false) {}
            muxed.copyTo(output,overwrite=true)
        } finally {root.deleteRecursively()}
    }

    /** Publish under Movies/ so the system document picker lists it like any phone video. */
    private fun publishVideo(file: File, name: String) {
        val resolver=context.contentResolver
        val collection=MediaStore.Video.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
        resolver.delete(collection,"${MediaStore.MediaColumns.DISPLAY_NAME}=?",arrayOf(name))
        val values=ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME,name)
            put(MediaStore.MediaColumns.MIME_TYPE,"video/mp4")
            put(MediaStore.MediaColumns.RELATIVE_PATH,"${Environment.DIRECTORY_MOVIES}/VoiceStudio demo")
            put(MediaStore.MediaColumns.IS_PENDING,1)
        }
        val uri=checkNotNull(resolver.insert(collection,values))
        checkNotNull(resolver.openOutputStream(uri)).use {out -> file.inputStream().use {it.copyTo(out)}}
        resolver.update(uri,ContentValues().apply {put(MediaStore.MediaColumns.IS_PENDING,0)},null,null)
    }

    /** AVC video of a moving gradient; `noisy` adds grain so the file is large. */
    private fun makeVideo(file: File, width: Int, height: Int, seconds: Double, bitRate: Int, noisy: Boolean) {
        val fps=30
        val frames=ceil(seconds*fps).toInt()
        val noise=if(noisy) Random(7).nextBytes(width*height+8191) else null
        val row=ByteArray(width)
        val codec=MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
        val muxer=MediaMuxer(file.path,MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
        var codecStarted=false;var muxStarted=false
        try {
            val format=MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC,width,height)
            format.setInteger(MediaFormat.KEY_COLOR_FORMAT,MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420Flexible)
            format.setInteger(MediaFormat.KEY_FRAME_RATE,fps);format.setInteger(MediaFormat.KEY_BIT_RATE,bitRate);format.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL,1)
            codec.configure(format,null,null,MediaCodec.CONFIGURE_FLAG_ENCODE);codec.start();codecStarted=true
            var sent=0;var inputDone=false;var outputDone=false;var track=-1
            val info=MediaCodec.BufferInfo()
            fun luma(x: Int, y: Int, frame: Int): Byte {
                val base=40+((x+y+frame*6)%360).let {if(it>180) 360-it else it}
                val grain=noise?.let {it[(y*width+x+frame*8191)%it.size].toInt() shr 2} ?: 0
                return (base+grain).coerceIn(16,235).toByte()
            }
            while(!outputDone) {
                if(!inputDone) {
                    val index=codec.dequeueInputBuffer(10000)
                    if(index>=0) {
                        val pts=sent*1_000_000L/fps
                        if(sent==frames) {codec.queueInputBuffer(index,0,0,pts,MediaCodec.BUFFER_FLAG_END_OF_STREAM);inputDone=true}
                        else {
                            val image=codec.getInputImage(index)
                            if(image!=null) {
                                image.planes.forEachIndexed {plane,data ->
                                    val w=if(plane==0) width else width/2;val h=if(plane==0) height else height/2
                                    for(y in 0 until h) {
                                        if(plane==0) {
                                            for(x in 0 until w) row[x]=luma(x,y,sent)
                                            if(data.pixelStride==1) {data.buffer.position(y*data.rowStride);data.buffer.put(row,0,w)}
                                            else for(x in 0 until w) data.buffer.put(y*data.rowStride+x*data.pixelStride,row[x])
                                        } else {
                                            val value=(if(plane==1) 150 else 110).toByte()
                                            for(x in 0 until w) data.buffer.put(y*data.rowStride+x*data.pixelStride,value)
                                        }
                                    }
                                }
                                image.close()
                            } else {
                                val buffer=checkNotNull(codec.getInputBuffer(index));buffer.clear()
                                for(y in 0 until height) for(x in 0 until width) buffer.put(luma(x,y,sent))
                                repeat(width*height/4) {buffer.put(150.toByte())};repeat(width*height/4) {buffer.put(110.toByte())}
                            }
                            codec.queueInputBuffer(index,0,width*height*3/2,pts,0);sent++
                        }
                    }
                }
                when(val index=codec.dequeueOutputBuffer(info,10000)) {
                    MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {track=muxer.addTrack(codec.outputFormat);muxer.start();muxStarted=true}
                    else -> if(index>=0) {
                        try {
                            if(info.size>0&&info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG==0) {
                                val data=checkNotNull(codec.getOutputBuffer(index));data.position(info.offset);data.limit(info.offset+info.size);muxer.writeSampleData(track,data,info)
                            }
                            outputDone=info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM!=0
                        } finally {codec.releaseOutputBuffer(index,false)}
                    }
                }
            }
        } finally {try {if(codecStarted) codec.stop()} finally {codec.release();try {if(muxStarted) muxer.stop()} finally {muxer.release()}}}
    }

    /**
     * The paired computer's dub API, answered locally with the shapes the real
     * backend returns. Every request body is read at [bytesPerSecond], so the
     * phone's upload takes visible time.
     */
    private class FakeComputer(private val title: String): Dispatcher() {
        val server=MockWebServer()
        val requests: MutableList<String> =java.util.Collections.synchronizedList(mutableListOf())
        @Volatile var bytesPerSecond=256*1024L
        private val tasks=ConcurrentHashMap<String,Pair<Long,Long>>()
        private val ids=AtomicInteger()
        override fun peek(): MockResponse = MockResponse().throttleBody(bytesPerSecond/10,100,TimeUnit.MILLISECONDS)
        private fun json(body: String)=MockResponse().setHeader("Content-Type","application/json").setBody(body)
        private fun task(kind: String, millis: Long): String {
            val id="$kind-${ids.incrementAndGet()}"
            tasks[id]=SystemClock.elapsedRealtime() to millis
            return id
        }
        override fun dispatch(request: RecordedRequest): MockResponse {
            val url=checkNotNull(request.requestUrl)
            val path=url.encodedPath
            requests+="${request.method} ${request.path} (${request.bodySize} bytes)"
            Log.i(TAG,"fake computer: ${request.method} ${request.path}")
            val post=request.method=="POST"
            return when {
                path=="/health" -> json("""{"status":"ok","version":"0.6.0","device":"cuda"}""").setHeader("x-omnivoice-backend","voicestudio")
                path=="/profiles" -> json("""[{"id":"narrator","name":"Narrator","language":"en"}]""")
                path=="/engines" -> json("""{"tts":{"active":"omnivoice","backends":[{"id":"omnivoice","display_name":"OmniVoice","available":true,"supports_cloning":true}]}}""")
                path=="/engines/translation" -> json("""{"active":"argos","engines":[{"id":"argos","display_name":"Argos Translate","category":"offline","installed":true,"ready":true}]}""")
                path=="/history"||path=="/dub/history"||path=="/jobs" -> json("[]")
                post&&path=="/dub/upload" -> json("""{"job_id":"demo","task_id":"${task("prep",5_000)}","filename":${JsonPrimitive(title)}}""")
                post&&path.startsWith("/dub/transcribe/") -> json("""{"source_lang":"en","segments":[
                    {"id":0,"start":0.4,"end":4.6,"text":"Welcome to the product demo."},
                    {"id":1,"start":5.0,"end":11.2,"text":"Today we show how one video becomes many languages."}]}""")
                post&&path=="/dub/translate" -> {
                    val body=Json.parseToJsonElement(request.body.readUtf8()).jsonObject
                    val french=listOf("Bienvenue dans la démonstration du produit.","Aujourd'hui, nous montrons comment une vidéo devient multilingue.")
                    val translated=body.getValue("segments").jsonArray.mapIndexed {i,segment ->
                        buildJsonObject {put("id",segment.jsonObject.getValue("id"));put("text",french.getOrElse(i) {french.last()})}
                    }
                    json(buildJsonObject {put("translated",JsonArray(translated))}.toString())
                }
                post&&path.startsWith("/dub/generate/") -> json("""{"task_id":"${task("render",9_000)}"}""")
                post&&path.startsWith("/dub/abort/") -> json("{}")
                path.startsWith("/jobs/")&&path.endsWith("/events") -> {
                    val id=path.removePrefix("/jobs/").removeSuffix("/events")
                    val (start,length)=tasks[id] ?: return MockResponse().setResponseCode(404).setBody("""{"detail":"Unknown task"}""")
                    val after=url.queryParameter("after_seq")?.toIntOrNull() ?: 0
                    val progress=((SystemClock.elapsedRealtime()-start).toDouble()/length).coerceIn(0.0,1.0)
                    val status=if(progress>=1.0) "done" else "running"
                    val payload="data: "+buildJsonObject {put("type","progress");put("percent",progress)}
                    json(buildJsonObject {
                        putJsonObject("job") {put("id",id);put("status",status)}
                        putJsonArray("events") {addJsonObject {put("seq",after+1);put("payload",payload)}}
                    }.toString())
                }
                else -> MockResponse().setResponseCode(404).setHeader("Content-Type","application/json").setBody("""{"detail":"Not Found"}""")
            }
        }
    }

    companion object {
        private const val TAG="PlayFgsVideos"
        private const val CLIPS="/data/local/tmp/fgs-videos"
        private const val SPEECH="Welcome to our studio. Today we will show you how this video is dubbed into French, right here on the phone."
        private val STAGES=setOf("mobile.android.stage_transcribe","mobile.android.stage_translate","mobile.android.stage_render","mobile.simple.mixing","mobile.simple.exporting")
    }
}
