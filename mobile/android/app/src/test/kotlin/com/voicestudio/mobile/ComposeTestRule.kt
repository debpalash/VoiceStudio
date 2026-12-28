package com.voicestudio.mobile

import androidx.compose.ui.test.junit4.ComposeContentTestRule
import androidx.compose.ui.test.junit4.createComposeRule
import kotlinx.coroutines.test.StandardTestDispatcher

/**
 * The rule every Compose test uses.
 *
 * Compose's default test dispatcher is unconfined: state written by a background
 * thread resumed the recomposer on that thread, which then touched the views and
 * failed with CalledFromWrongThreadException, only now and then. This one queues
 * the work until the test thread runs it, as a phone's main thread does.
 */
fun phoneComposeRule(): ComposeContentTestRule = createComposeRule(StandardTestDispatcher())
