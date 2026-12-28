package com.voicestudio.mobile

import androidx.activity.ComponentActivity
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.junit4.AndroidComposeTestRule
import androidx.compose.ui.test.junit4.ComposeContentTestRule
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.ext.junit.rules.ActivityScenarioRule
import kotlinx.coroutines.test.StandardTestDispatcher

/**
 * The rule every Compose test uses.
 *
 * Compose's default test dispatcher is unconfined: state written by a background
 * thread resumed the recomposer on that thread, which then touched the views and
 * failed with CalledFromWrongThreadException, only now and then. This one queues
 * the work until the test thread runs it, as a phone's main thread does.
 */
@OptIn(ExperimentalTestApi::class)
fun phoneComposeRule(): ComposeContentTestRule = createComposeRule(StandardTestDispatcher())

/** The same, for tests that need the activity itself. */
@OptIn(ExperimentalTestApi::class)
fun phoneActivityRule(): AndroidComposeTestRule<ActivityScenarioRule<ComponentActivity>,ComponentActivity> =
    createAndroidComposeRule<ComponentActivity>(StandardTestDispatcher())
