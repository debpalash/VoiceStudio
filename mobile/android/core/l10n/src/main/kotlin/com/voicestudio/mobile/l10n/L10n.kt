package com.voicestudio.mobile.l10n

import android.content.Context
import android.content.res.AssetManager
import kotlinx.serialization.json.*
import java.util.Locale

class L10n(
    private val catalogs: Map<String, JsonObject>,
    val locale: String,
    val languages: List<String> = catalogs.keys.sorted()
) {
    val rightToLeft = normalizeLocale(locale).substringBefore('-') in setOf("ar", "fa", "he", "ur")
    fun t(key: String, params: Map<String, Any> = emptyMap()): String {
        val chain = fallbackChain(locale)
        val count = (params["count"] as? Number)?.toDouble()
        fun pluralFor(language: String): String? = if (count != null) {
            // Keep integer categories aligned with the Swift reader and i18next.
            val n = count.toLong(); val whole = n.toDouble() == count
            val mod10 = n % 10; val mod100 = n % 100
            when(language.substringBefore('-')) {
                "ar" -> when { count == 0.0 -> "zero"; count == 1.0 -> "one"; count == 2.0 -> "two"; whole && mod100 in 3..10 -> "few"; whole && mod100 in 11..99 -> "many"; else -> "other" }
                "ru", "uk" -> when { whole && mod10 == 1L && mod100 != 11L -> "one"; whole && mod10 in 2..4 && mod100 !in 12..14 -> "few"; whole && (mod10 == 0L || mod10 in 5..9 || mod100 in 11..14) -> "many"; else -> "other" }
                "pl" -> when { count == 1.0 -> "one"; whole && mod10 in 2..4 && mod100 !in 12..14 -> "few"; whole -> "many"; else -> "other" }
                "hr", "sr" -> when { mod10 == 1L && mod100 != 11L -> "one"; mod10 in 2..4 && mod100 !in 12..14 -> "few"; else -> "other" }
                "cs", "sk" -> when { !whole -> "many"; n == 1L -> "one"; n in 2..4 -> "few"; else -> "other" }
                "ro" -> when { count == 1.0 -> "one"; !whole || n == 0L || mod100 in 1..19 -> "few"; else -> "other" }
                "he" -> when { count == 1.0 || !whole && n == 0L -> "one"; count == 2.0 -> "two"; else -> "other" }
                "fil" -> if(mod10 == 4L || mod10 == 6L || mod10 == 9L) "other" else "one"
                "ca", "it", "es", "fr", "pt" -> when {
                    whole && n > 0 && n % 1_000_000 == 0L -> "many"
                    count == 1.0 || language.substringBefore('-') in setOf("fr", "pt") && n in 0..1 -> "one"
                    else -> "other"
                }
                "hi", "bn", "fa", "gu", "kn" -> if(n == 0L || count == 1.0) "one" else "other"
                "pa" -> if(count == 0.0 || count == 1.0) "one" else "other"
                "zh", "ja", "ko", "th", "vi", "id", "ms" -> "other"
                else -> if(count == 1.0) "one" else "other"
            }
        } else null
        val template = chain.firstNotNullOfOrNull { candidate ->
            val plural=pluralFor(candidate)
            val catalog = catalogs[candidate] ?: catalogs.entries.firstOrNull { it.key.equals(candidate, true) }?.value
            (if(plural != null) lookup(catalog, "${key}_$plural") ?: lookup(catalog, "${key}_other") else null) ?: lookup(catalog, key)
        } ?: key
        return PLACEHOLDER.replace(template) { match -> params[match.groupValues[1]]?.toString() ?: match.value }
    }
    fun has(key: String) = lookup(catalogs["en"], key) != null || lookup(catalogs["en"], "${key}_other") != null
    companion object {
        // Escape both braces: Android's ICU regex rejects a bare `}` that the
        // JVM (and so Robolectric) accepts, which crashed the app on launch.
        private val PLACEHOLDER = Regex("""\{\{\s*([^{}]+?)\s*\}\}""")
        private fun lookup(obj: JsonObject?, key: String): String? {
            var node: JsonElement? = obj
            for(part in key.split('.')) node = (node as? JsonObject)?.get(part) ?: return null
            return (node as? JsonPrimitive)?.contentOrNull
        }
        private fun merge(a: JsonObject, b: JsonObject): JsonObject = JsonObject(a.toMutableMap().apply {
            b.forEach { (key, value) -> this[key] = if(value is JsonObject && this[key] is JsonObject) merge(this[key] as JsonObject, value) else value }
        })
        internal fun normalizeLocale(locale: String): String {
            val parsed = Locale.forLanguageTag(locale.replace('_', '-'))
            // Older Android releases still use iw/in as the Java language codes.
            when(parsed.language) {
                "tl" -> return "fil"
                "no" -> return "nb"
                "iw" -> return "he"
                "in" -> return "id"
            }
            if(parsed.language == "zh") {
                if(parsed.script == "Hans") return "zh-CN"
                if(parsed.script == "Hant" || parsed.country in setOf("TW", "HK", "MO")) return "zh-TW"
                return "zh-CN"
            }
            return parsed.toLanguageTag()
        }
        internal fun fallbackChain(locale: String): List<String> {
            val tag = normalizeLocale(locale)
            return listOf(tag, tag.substringBefore('-'), "en").distinct()
        }
        // One loader per bundled asset set; lookups and worker progress share it.
        private val loaders = mutableMapOf<AssetManager, CatalogLoader>()
        @Synchronized fun load(context: Context, locale: String = Locale.getDefault().toLanguageTag()): L10n {
            val assets = context.assets
            return loaders.getOrPut(assets) {
                CatalogLoader(
                    languages = assets.list("locales").orEmpty().filter { it.endsWith(".json") }.map { it.removeSuffix(".json") }.sorted(),
                    read = { name -> assets.open(name).bufferedReader().use { Json.parseToJsonElement(it.readText()).jsonObject } },
                    additions = assets.list("").orEmpty().filter { it.startsWith("strings") && it.endsWith(".en.json") }
                        .sortedWith(compareBy<String> { when(it) { "strings.mobile.en.json" -> 0; "strings.android-additions.en.json" -> 2; else -> 1 } }.thenBy { it })
                )
            }.load(locale)
        }
        internal class CatalogLoader(private val read: (String) -> JsonObject, private val additions: List<String>, private val languages: List<String>) {
            private val parsed = mutableMapOf<String, JsonObject>()
            private val locales = mutableMapOf<String, L10n>()
            @Synchronized fun load(locale: String): L10n {
                val tag = normalizeLocale(locale)
                return locales.getOrPut(tag) {
                    val catalogs = fallbackChain(tag).mapNotNull { candidate ->
                        languages.firstOrNull { it.equals(candidate, true) }
                    }.associateWith { language ->
                        parsed.getOrPut(language) {
                            val renderer = read("locales/$language.json")
                            if(language == "en") {
                                var fallback = JsonObject(emptyMap())
                                for(name in additions) fallback = merge(fallback, read(name))
                                // Legacy additions only fill missing renderer keys.
                                merge(fallback, renderer)
                            } else renderer
                        }
                    }
                    L10n(catalogs, tag, languages)
                }
            }
        }
    }
}
