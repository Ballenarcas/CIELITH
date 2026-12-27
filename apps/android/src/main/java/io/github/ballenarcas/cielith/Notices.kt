package io.github.ballenarcas.cielith

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent

/**
 * The server only sends the kind: no sender, subject or text reaches the locked screen. The same
 * kinds and pages are in the service worker of the page (apps/frontend/public/sw.js).
 */
object Notices {
    private const val CHANNEL = "waiting"
    private const val KIND = "kind"

    private fun textOf(kind: String?) = when (kind) {
        "reminder" -> R.string.notice_reminder
        "mail" -> R.string.notice_mail
        "approval" -> R.string.notice_approval
        "briefing" -> R.string.notice_briefing
        "event" -> R.string.notice_event
        "problem" -> R.string.notice_problem
        else -> R.string.notice_other
    }

    /** The page to open. Any app can start this one, so only these are possible. */
    fun pageOf(intent: Intent): String = when (intent.getStringExtra(KIND)) {
        "mail" -> "/mail"
        "approval" -> "/assistant"
        else -> "/"
    }

    fun show(context: Context, kind: String) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL, context.getString(R.string.notices), NotificationManager.IMPORTANCE_HIGH),
        )
        val text = textOf(kind)
        val open = PendingIntent.getActivity(
            context,
            text, // one for each kind, or they would share the page
            Intent(context, MainActivity::class.java).putExtra(KIND, kind),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        // Two of the same kind are one notification that sounds again.
        manager.notify(
            text,
            Notification.Builder(context, CHANNEL)
                .setSmallIcon(R.drawable.notice)
                .setColor(context.getColor(R.color.accent))
                .setContentTitle(context.getString(text))
                .setContentIntent(open)
                .setAutoCancel(true)
                .build(),
        )
    }
}
