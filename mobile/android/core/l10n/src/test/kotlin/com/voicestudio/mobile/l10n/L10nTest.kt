package com.voicestudio.mobile.l10n

import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test

class L10nTest {
    private fun obj(value:String)=Json.parseToJsonElement(value).jsonObject
    @Test fun nestedInterpolationPluralAndFallback() {
        val catalogs=mapOf("en" to obj("""{"greeting":"Hello {{name}}", "count_one":"{{count}} item", "count_other":"{{count}} items", "nested":{"label":"English"}}"""),"fr" to obj("""{"nested":{"label":"French"}}"""),"fr-CA" to obj("""{"greeting":"Bonjour {{name}}"}"""))
        val l=L10n(catalogs,"fr-CA")
        assertEquals("Bonjour Ada",l.t("greeting",mapOf("name" to "Ada")))
        assertEquals("French",l.t("nested.label"))
        assertEquals("1 item",l.t("count",mapOf("count" to 1)))
        assertEquals("3 items",l.t("count",mapOf("count" to 3)))
        assertEquals("missing.key",l.t("missing.key"))
        assertEquals("Hello Ada",L10n(catalogs,"de-DE").t("greeting",mapOf("name" to "Ada")))
    }
    @Test fun pluralCategoriesAndCaseInsensitiveLocale() {
        val l=L10n(mapOf("en" to obj("""{"count_one":"one","count_other":"other"}"""),"ru" to obj("""{"count_one":"one","count_few":"few","count_many":"many","count_other":"other"}""")),"ru-RU")
        assertEquals("few",l.t("count",mapOf("count" to 2)));assertEquals("many",l.t("count",mapOf("count" to 11)))
    }
    @Test fun chineseScriptsAndRegionsResolveBundledCatalogsBeforeEnglish() {
        val catalogs=mapOf("en" to obj("""{"label":"English"}"""),
            "zh-CN" to obj("""{"label":"Simplified"}"""), "zh-TW" to obj("""{"label":"Traditional"}"""))
        for(tag in listOf("zh", "zh-SG", "zh-Hans", "zh-Hans-CN", "zh_Hans_SG", "ZH-hans-cn"))
            assertEquals(tag,"Simplified",L10n(catalogs,tag).t("label"))
        for(tag in listOf("zh-Hant", "zh-Hant-TW", "zh-Hant-HK", "zh-HK", "zh-MO", "zh_HK"))
            assertEquals(tag,"Traditional",L10n(catalogs,tag).t("label"))
        assertEquals("Simplified",L10n(catalogs,"zh-CN").t("label"))
        assertEquals("Traditional",L10n(catalogs,"zh-TW").t("label"))
    }

    @Test fun legacySystemCodesUseTheCurrentCatalog() {
        val aliases=mapOf("tl_PH" to "fil", "no-NO" to "nb", "iw-IL" to "he", "in-ID" to "id")
        val catalogs=aliases.values.associateWith { obj("""{"label":"$it"}""") }
        for((tag,code) in aliases) assertEquals(tag,code,L10n(catalogs,tag).t("label"))
        for(tag in listOf("ar", "fa-IR", "he", "iw-IL", "ur_PK")) assertTrue(tag,L10n(catalogs,tag).rightToLeft)
        for(tag in listOf("en", "fi-FI", "no-NO")) assertFalse(tag,L10n(catalogs,tag).rightToLeft)
    }

    @Test fun additionalCardinalCategories() {
        val counts=obj("""{"n_one":"one","n_two":"two","n_few":"few","n_other":"other"}""")
        fun result(code:String,n:Int)=L10n(mapOf(code to counts),code).t("n",mapOf("count" to n))
        assertEquals("two",result("he",2))
        assertEquals("one",result("fa",0))
        assertEquals("few",result("hr",24))
        assertEquals("other",result("sr",12))
        assertEquals("few",result("sk",3))
        assertEquals("few",result("ro",0))
        assertEquals("one",result("fil",5))
        assertEquals("other",result("ms",1))
    }

    @Test fun loaderReadsOnlyFallbackCatalogsAndParsesEachOnce() {
        val reads=mutableListOf<String>()
        val loader=L10n.Companion.CatalogLoader(read={name ->
            reads.add(name)
            when(name) {
                "locales/fr.json" -> obj("""{"label":"French"}""")
                "locales/zh-TW.json" -> obj("""{"label":"Traditional"}""")
                "locales/en.json" -> obj("""{"label":"English","base":"Base"}""")
                "strings.mobile.en.json" -> obj("""{"mobile":{"label":"Shared"}}""")
                "strings.android-additions.en.json" -> obj("""{"mobile":{"label":"Android"}}""")
                else -> error("Unneeded catalog read: $name")
            }
        },additions=listOf("strings.mobile.en.json","strings.android-additions.en.json"),languages=listOf("en","fr","zh-TW","fil"))
        val french=loader.load("fr-CA")
        assertEquals(listOf("en","fr","zh-TW","fil"),french.languages)
        assertEquals("French",french.t("label"))
        assertEquals("Base",french.t("base"))
        assertEquals("Android",french.t("mobile.label"))
        assertEquals(listOf("locales/fr.json","locales/en.json","strings.mobile.en.json","strings.android-additions.en.json"),reads)
        assertSame(french,loader.load("fr_CA"))
        assertEquals("French",loader.load("fr-FR").t("label"))
        assertEquals("Traditional",loader.load("zh-Hant-HK").t("label"))
        assertSame(loader.load("zh-TW"),loader.load("zh-HK"))
        assertEquals(5,reads.size)
        assertEquals(reads.distinct(),reads)
    }

    @Test fun bundledCatalogsKeepRendererPrivacyAuthoritative() {
        val repository=generateSequence(java.io.File(System.getProperty("user.dir"))) { it.parentFile }
            .first { java.io.File(it,"mobile/contract/strings.mobile.en.json").isFile }
        fun readFile(path:String)=obj(java.io.File(repository,path).readText(Charsets.UTF_8))
        val english=readFile("electron/src/renderer/src/i18n/locales/en.json")
        val french=readFile("electron/src/renderer/src/i18n/locales/fr.json")
        fun privacy(catalog:JsonObject)=catalog.getValue("mobile").jsonObject
            .getValue("local").jsonObject.getValue("privacy").jsonPrimitive.content
        val shared=JsonObject(readFile("mobile/contract/strings.mobile.en.json").toMutableMap().apply {
            put("diagnostic_fixture_shared",JsonPrimitive("Shared fallback retained"))
        })
        val loader=L10n.Companion.CatalogLoader(read={name ->
            when(name) {
                "locales/en.json" -> english
                "locales/fr.json" -> french
                "strings.mobile.en.json" -> shared
                "strings.android-additions.en.json" -> obj("""{"mobile":{"local":{"privacy":"Obsolete platform privacy"}},"diagnostic_fixture_platform":"Platform fallback retained"}""")
                else -> error("Unexpected catalog read: $name")
            }
        },additions=listOf("strings.mobile.en.json","strings.android-additions.en.json"),languages=listOf("en","fr"))
        for(locale in listOf("en","en-US","zz-ZZ")) {
            val loaded=loader.load(locale)
            assertEquals(locale,privacy(english),loaded.t("mobile.local.privacy"))
            assertEquals("Shared fallback retained",loaded.t("diagnostic_fixture_shared"))
            assertEquals("Platform fallback retained",loaded.t("diagnostic_fixture_platform"))
        }
        assertEquals(privacy(french),loader.load("fr-CA").t("mobile.local.privacy"))
    }

}
