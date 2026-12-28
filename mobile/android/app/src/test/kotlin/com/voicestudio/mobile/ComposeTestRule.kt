package com.voicestudio.mobile

import androidx.activity.ComponentActivity
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.junit4.AndroidComposeTestRule
import androidx.compose.ui.test.junit4.ComposeContentTestRule
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.espresso.IdlingRegistry
import androidx.test.espresso.IdlingResource
import androidx.test.ext.junit.rules.ActivityScenarioRule
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestDispatcher

/**
 * The rule every Compose test uses.
 *
 * Compose's default test dispatcher is unconfined: state written by a background
 * thread resumed the recomposer on that thread, which then touched the views and
 * failed with CalledFromWrongThreadException, only now and then. This one queues
 * the work until the test thread runs it, as a phone's main thread does.
 */
@OptIn(ExperimentalTestApi::class)
fun phoneComposeRule(): ComposeContentTestRule {
    val queue=StandardTestDispatcher().also(QueuedWork::follow)
    return createComposeRule(queue)
}

/** The same, for tests that need the activity itself. */
@OptIn(ExperimentalTestApi::class)
fun phoneActivityRule(): AndroidComposeTestRule<ActivityScenarioRule<ComponentActivity>,ComponentActivity> {
    val queue=StandardTestDispatcher().also(QueuedWork::follow)
    return createAndroidComposeRule<ComponentActivity>(queue)
}

/**
 * Compose's own idle check does not see queued coroutines: performScrollTo() asked
 * for the same scroll for ever, because the scroll was still in the queue. Espresso
 * asks this one before every step, so the queue has run by the time Compose looks.
 * (Robolectric skips resources registered with the Compose rule itself.)
 */
@OptIn(ExperimentalCoroutinesApi::class)
private object QueuedWork: IdlingResource {
    @Volatile private var queue: TestDispatcher?=null
    fun follow(next: TestDispatcher) {queue=next;IdlingRegistry.getInstance().register(this)}
    override fun getName()="queued coroutines"
    override fun isIdleNow(): Boolean {queue?.scheduler?.runCurrent();return true}
    override fun registerIdleTransitionCallback(callback: IdlingResource.ResourceCallback?) {}
}
