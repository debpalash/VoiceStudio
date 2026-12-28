package com.voicestudio.mobile

import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.ui.test.onNodeWithText
import kotlin.concurrent.thread
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[34])
class ComposeTestRuleTest {
    @get:Rule val compose=phoneComposeRule()

    @Test fun stateWrittenByABackgroundThreadIsDrawnOnTheTestThread() {
        val state=mutableIntStateOf(0)
        val threads=mutableListOf<Thread>()
        compose.setContent {
            BasicText("value ${state.intValue}")
            threads+=Thread.currentThread()
        }
        compose.waitForIdle()
        val main=threads.first()
        repeat(20) {
            thread {
                state.intValue++
                Snapshot.sendApplyNotifications()
            }.join()
            compose.waitForIdle()
        }
        compose.onNodeWithText("value 20").assertExists()
        assertEquals(setOf(main),threads.toSet())
    }
}
