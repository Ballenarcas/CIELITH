package io.github.ballenarcas.cielith

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationManager
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.graphics.Bitmap
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.webkit.CookieManager
import android.webkit.PermissionRequest
import android.webkit.RenderProcessGoneDetail
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import androidx.activity.result.contract.ActivityResultContracts.StartActivityForResult
import androidx.core.content.edit
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONObject

private const val ADDRESS = "address"
private const val ASKED = "asked"

/** Shows the pages of the owner's server. See ADR 0020. */
class MainActivity : ComponentActivity() {
    private val saved by lazy { getSharedPreferences("app", MODE_PRIVATE) }
    private lateinit var root: FrameLayout
    private var page: WebView? = null
    private var seen = false

    private var onPermission: (Boolean) -> Unit = {}
    private val permission = registerForActivityResult(RequestPermission()) { onPermission(it) }

    private var onFiles: ValueCallback<Array<Uri>>? = null
    private val files = registerForActivityResult(StartActivityForResult()) {
        onFiles?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(it.resultCode, it.data))
        onFiles = null
    }

    private val back = object : OnBackPressedCallback(false) {
        override fun handleOnBackPressed() {
            page?.goBack()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val dark = SystemBarStyle.dark(getColor(R.color.background))
        enableEdgeToEdge(dark, dark)
        volumeControlStream = AudioManager.STREAM_MUSIC // the volume keys, also before it speaks
        root = FrameLayout(this)
        ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or
                    WindowInsetsCompat.Type.displayCutout() or
                    WindowInsetsCompat.Type.ime(),
            )
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            WindowInsetsCompat.CONSUMED
        }
        setContentView(root)
        onBackPressedDispatcher.addCallback(this, back)

        val address = saved.getString(ADDRESS, null)
        if (address == null) askAddress() else open(address, Notices.pageOf(intent))
    }

    /**
     * A notice was touched. With the app open it only comes to the front: something may be half
     * written in it. But if Android had ended the app, it starts it again as it first was, and
     * only then says what was touched.
     */
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        val address = saved.getString(ADDRESS, null)
        if (!seen && address != null) open(address, Notices.pageOf(intent))
    }

    override fun onResume() {
        super.onResume()
        seen = true
    }

    override fun onPause() {
        super.onPause()
        CookieManager.getInstance().flush() // the session, in case Android ends the app
    }

    override fun onDestroy() {
        page?.destroy()
        super.onDestroy()
    }

    private fun show(view: View) {
        page?.let {
            root.removeView(it)
            it.destroy()
        }
        page = view as? WebView
        back.isEnabled = false
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        root.removeAllViews()
        root.addView(view, FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT)
        view.requestFocus() // without it a page cannot copy
    }

    // --- the owner's address -----------------------------------------------------------

    private fun askAddress() {
        val typed = EditText(this).apply {
            setText(saved.getString(ADDRESS, null))
            setHint(R.string.address_hint)
            contentDescription = getString(R.string.address_title)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            imeOptions = EditorInfo.IME_ACTION_GO
            isSingleLine = true
        }
        val go = {
            val address = originOf(typed.text.toString())
            if (address == null) {
                typed.error = getString(R.string.address_wrong)
            } else {
                saved.edit { putString(ADDRESS, address) }
                open(address)
            }
        }
        typed.setOnEditorActionListener { _, _, _ -> go(); true }
        show(message(R.string.address_title, getString(R.string.address_help), typed, button(R.string.open, go)))
    }

    private fun cannotOpen(address: String, path: String) = show(
        message(
            R.string.unreachable_title,
            getString(R.string.unreachable_help, address),
            button(R.string.retry) { open(address, path) },
            button(R.string.change_address) {
                Push.unsubscribe(this)
                askAddress()
            },
        ),
    )

    private fun button(text: Int, action: () -> Unit) = Button(this).apply {
        setText(text)
        isAllCaps = false
        setTextColor(getColor(R.color.background))
        backgroundTintList = ColorStateList.valueOf(getColor(R.color.accent))
        setOnClickListener { action() }
    }

    private fun message(title: Int, text: String, vararg more: View): View {
        val space = (24 * resources.displayMetrics.density).toInt()
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(space, space, space, space)
        }
        val heading = TextView(this).apply {
            setText(title)
            textSize = 22f
            setTextColor(getColor(android.R.color.white))
        }
        val body = TextView(this).apply {
            this.text = text
            textSize = 16f
            setPadding(0, space / 2, 0, space / 2)
        }
        column.addView(ImageView(this).apply { setImageResource(R.drawable.logo) }, 5 * space, 5 * space)
        for (view in listOf(heading, body, *more)) {
            column.addView(view, LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
        }
        return column
    }

    // --- the page ----------------------------------------------------------------------

    @SuppressLint("SetJavaScriptEnabled") // The page is the owner's own server.
    private fun open(address: String, path: String = "/") {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER) ||
            !WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)
        ) {
            return show(message(R.string.unreachable_title, getString(R.string.old_webview)))
        }
        val view = WebView(this)
        view.setBackgroundColor(getColor(R.color.background))
        view.settings.javaScriptEnabled = true
        view.settings.domStorageEnabled = true
        view.settings.mediaPlaybackRequiresUserGesture = false
        view.webViewClient = Pages(address, path)
        view.webChromeClient = Asks(address)
        // Only the pages of the owner's address can write to the app.
        val only = setOf(address)
        WebViewCompat.addWebMessageListener(view, "cielithApp", only) { _, message, _, isMain, reply ->
            if (isMain) message.data?.let { answer(JSONObject(it), reply) }
        }
        val script = assets.open("browser.js").bufferedReader().use { it.readText() }
        WebViewCompat.addDocumentStartJavaScript(view, script, only)
        show(view)
        view.loadUrl(address + path)
    }

    private inner class Pages(private val address: String, private val path: String) : WebViewClient() {
        private var ready = false

        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val url = request.url
            if (originOf(url.toString()) == address) return false
            if (url.scheme in setOf("https", "http", "mailto")) {
                try {
                    startActivity(Intent(Intent.ACTION_VIEW, url))
                } catch (_: ActivityNotFoundException) {
                    // No browser or email app: the link does nothing.
                }
            }
            return true
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String, isReload: Boolean) {
            back.isEnabled = view.canGoBack()
        }

        override fun onPageFinished(view: WebView, url: String) {
            ready = true
        }

        override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {
            window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            // The page can come from the copy its service worker keeps, and then its files fail.
            val needed = request.isForMainFrame || (!ready && request.url.path.orEmpty().startsWith("/assets/"))
            if (needed && view === page) cannotOpen(address, path)
        }

        /** Android took the memory of the page. Without this, it would also close the app. */
        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            if (view === page) open(address)
            return true
        }
    }

    private inner class Asks(private val address: String) : WebChromeClient() {
        override fun onPermissionRequest(request: PermissionRequest) {
            val microphone = arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE)
            if (originOf(request.origin.toString()) != address || !request.resources.contentEquals(microphone)) {
                return request.deny()
            }
            askFor(Manifest.permission.RECORD_AUDIO) { if (it) request.grant(microphone) else request.deny() }
        }

        override fun onShowFileChooser(
            view: WebView,
            done: ValueCallback<Array<Uri>>,
            params: FileChooserParams,
        ): Boolean {
            onFiles?.onReceiveValue(null)
            onFiles = done
            return try {
                files.launch(params.createIntent())
                true
            } catch (_: ActivityNotFoundException) {
                onFiles = null
                false
            }
        }
    }

    // --- what the page can ask for: assets/browser.js ----------------------------------

    private fun answer(asked: JSONObject, reply: JavaScriptReplyProxy) {
        val done = { value: Any? ->
            reply.postMessage(JSONObject().put("id", asked.getInt("id")).put("value", value).toString())
        }
        when (asked.getString("what")) {
            "permission" -> done(noticePermission())
            "requestPermission" -> askForNotices { done(noticePermission()) }
            "subscription" -> done(Push.subscription(this))
            "subscribe" -> Push.subscribe(this, asked.getString("value")) { runOnUiThread { done(it) } }
            "unsubscribe" -> {
                Push.unsubscribe(this)
                done(true)
            }
            "awake" -> {
                val flag = WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
                if (asked.getString("value") == "on") window.addFlags(flag) else window.clearFlags(flag)
                done(true)
            }
        }
    }

    /** As a browser says it. */
    private fun noticePermission(): String = when {
        getSystemService(NotificationManager::class.java).areNotificationsEnabled() -> "granted"
        Build.VERSION.SDK_INT >= 33 &&
            (!saved.getBoolean(ASKED, false) ||
                shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS)) -> "default"
        else -> "denied"
    }

    private fun askForNotices(done: () -> Unit) {
        if (Build.VERSION.SDK_INT < 33) return done()
        saved.edit { putBoolean(ASKED, true) }
        askFor(Manifest.permission.POST_NOTIFICATIONS) { done() }
    }

    private fun askFor(name: String, done: (Boolean) -> Unit) {
        if (checkSelfPermission(name) == PackageManager.PERMISSION_GRANTED) return done(true)
        onPermission = done
        permission.launch(name)
    }
}
