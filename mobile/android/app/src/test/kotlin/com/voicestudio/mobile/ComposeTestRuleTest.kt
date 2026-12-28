package com.voicestudio.mobile

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.unit.dp
import java.util.Collections
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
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

    /** What every screen does that loads a file: background work, then new state. */
    @Test fun aScreenThatLoadsInTheBackgroundIsDrawnOnTheTestThread() {
        val threads=Collections.synchronizedList(mutableListOf<Thread>())
        compose.setContent {
            var loaded by remember {mutableIntStateOf(0)}
            LaunchedEffect(Unit) {
                repeat(20) {
                    withContext(Dispatchers.IO) {Thread.sleep(5)}
                    threads+=Thread.currentThread()
                    loaded++
                }
            }
            BasicText("loaded $loaded")
            threads+=Thread.currentThread()
        }
        compose.waitUntil(15000) {compose.onAllNodesWithText("loaded 20").fetchSemanticsNodes().isNotEmpty()}
        assertEquals(1,threads.toSet().size)
    }

    @Test fun scrollingToAnItemEnds() {
        compose.setContent {
            Column(Modifier.height(100.dp).verticalScroll(rememberScrollState())) {
                repeat(20) {BasicText("row $it",Modifier.height(48.dp))}
            }
        }
        compose.onNodeWithText("row 19").performScrollTo().assertIsDisplayed()
    }
}
