package io.github.ballenarcas.cielith

import java.net.URI

/**
 * The origin of what the owner typed (`https://host` or `https://host:port`), or null if it is
 * not an address over HTTPS. `local`: also this device, without HTTPS, to develop.
 */
fun originOf(typed: String, local: Boolean = BuildConfig.DEBUG): String? {
    val text = typed.trim()
    val uri = runCatching { URI(if ("://" in text) text else "https://$text") }.getOrNull()
    val host = uri?.host?.lowercase() ?: return null
    val scheme = uri.scheme.lowercase()
    if (uri.userInfo != null) return null
    if (scheme != "https" && !(local && scheme == "http" && host == "localhost")) return null
    val usual = if (scheme == "https") 443 else 80
    return if (uri.port == -1 || uri.port == usual) "$scheme://$host" else "$scheme://$host:${uri.port}"
}
