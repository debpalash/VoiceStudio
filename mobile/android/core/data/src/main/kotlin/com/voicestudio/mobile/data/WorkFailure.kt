package com.voicestudio.mobile.data

import androidx.work.Data
import androidx.work.workDataOf
import com.voicestudio.mobile.network.ClientFailure
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/** What a failed background task leaves for the screen: the message key and the values its text names. */
fun failureOutput(error: Throwable,fallback: String): Data {
    val failure=ClientFailure.from(error,fallback)
    return workDataOf("error" to failure.key,"error_params" to Json.encodeToString(failure.params))
}
fun Data.clientFailure(): ClientFailure? = getString("error")?.let {key ->
    ClientFailure(key,runCatching {Json.decodeFromString<Map<String,String>>(getString("error_params") ?: "{}")}.getOrDefault(emptyMap()))
}
