package com.voicestudio.mobile

import android.content.Context
import android.content.ContextWrapper
import android.content.SharedPreferences
import androidx.test.core.app.ApplicationProvider
import com.voicestudio.mobile.data.SecretVault
import com.voicestudio.mobile.network.ClientFailure
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[34])
class SecretVaultTest {
    /** A full disk makes Android refuse the save; that must keep the storage advice. */
    @Test fun refusedSaveIsAStorageProblem() {
        val real=ApplicationProvider.getApplicationContext<Context>()
        val context=object:ContextWrapper(real) {
            override fun getSharedPreferences(name: String,mode: Int): SharedPreferences {
                val saved=super.getSharedPreferences(name,mode)
                return object:SharedPreferences by saved {
                    override fun edit(): SharedPreferences.Editor {
                        val edit=saved.edit()
                        return object:SharedPreferences.Editor by edit {
                            override fun remove(key: String)=apply {edit.remove(key)}
                            override fun commit()=false
                        }
                    }
                }
            }
        }
        val error=assertThrows(java.io.IOException::class.java) {SecretVault(context).write("http://10.0.0.1/",null)}
        assertEquals("storage",ClientFailure.from(error,"storage").key)
    }
}
