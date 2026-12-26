package io.github.ballenarcas.cielith

import android.content.Context
import androidx.core.content.edit
import org.json.JSONObject
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.PushService
import org.unifiedpush.android.connector.UnifiedPush
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage

/** The address where the owner's server writes to this phone: a Web Push subscription. */
object Push {
    private const val SAVED = "subscription"
    private const val KEY = "key"
    private var waiting: ((JSONObject?) -> Unit)? = null

    private fun store(context: Context) = context.getSharedPreferences("push", Context.MODE_PRIVATE)

    fun subscription(context: Context): JSONObject? =
        store(context).getString(SAVED, null)?.let(::JSONObject)

    /** `key`: the server's public key. Only what it signs reaches this phone. */
    fun subscribe(context: Context, key: String, done: (JSONObject?) -> Unit) {
        waiting?.invoke(null)
        waiting = done
        // Always the one inside this app: the server only writes to known push services.
        if (context.packageName !in UnifiedPush.getDistributors(context)) return finish(null)
        store(context).edit { putString(KEY, key) }
        try {
            UnifiedPush.saveDistributor(context, context.packageName)
            UnifiedPush.register(context, vapid = key)
        } catch (_: UnifiedPush.VapidNotValidException) {
            finish(null)
        }
    }

    fun unsubscribe(context: Context) {
        UnifiedPush.unregister(context)
        store(context).edit { clear() }
    }

    fun save(context: Context, endpoint: PushEndpoint) {
        val keys = endpoint.pubKeySet ?: return finish(null)
        val made = JSONObject()
            .put("endpoint", endpoint.url)
            .put("p256dh", keys.pubKey)
            .put("auth", keys.auth)
            .put("key", store(context).getString(KEY, null) ?: return finish(null))
        store(context).edit { putString(SAVED, made.toString()) }
        finish(made)
    }

    fun finish(made: JSONObject?) {
        waiting?.invoke(made)
        waiting = null
    }
}

/** Woken by the push service, also with the app closed. */
class PushReceiver : PushService() {
    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) = Push.save(this, endpoint)

    override fun onMessage(message: PushMessage, instance: String) {
        // Anything that this phone cannot decrypt was not written by the owner's server.
        if (message.decrypted) Notices.show(this, message.content.decodeToString())
    }

    override fun onRegistrationFailed(reason: FailedReason, instance: String) = Push.finish(null)

    override fun onUnregistered(instance: String) = Push.unsubscribe(this)
}
