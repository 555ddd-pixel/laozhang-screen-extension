package com.secondscreen

import android.content.Context
import android.content.SharedPreferences
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.KeyEvent
import android.view.View
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import java.util.Locale
import java.util.concurrent.atomic.AtomicInteger

class MainActivity : AppCompatActivity(), RemoteClient.Listener {

    private lateinit var screenView: ScreenView
    private lateinit var statusText: TextView
    private lateinit var statsText: TextView
    private lateinit var hudDot: View
    private lateinit var connectPanel: LinearLayout
    private lateinit var editHost: EditText
    private lateinit var editToken: EditText
    private lateinit var kbInput: RemoteEditText
    private lateinit var btnKb: TextView
    private lateinit var btnDiscover: TextView
    private lateinit var discoverStatus: TextView
    private lateinit var discoverList: LinearLayout
    private val modButtons = ArrayList<TextView>()
    private var discovery: DiscoveryManager? = null
    private var discoverTimeout: Runnable? = null

    private lateinit var prefs: SharedPreferences
    private var client: RemoteClient? = null
    private val main = Handler(Looper.getMainLooper())
    private val frameCounter = AtomicInteger(0)
    private var fps = 0
    private var rttMs = -1
    private var kbVisible = false
    private var destroyed = false

    private val scanLauncher = registerForActivityResult(ScanContract()) { result ->
        val contents = result.contents
        if (!contents.isNullOrEmpty()) handleScanResult(contents)
    }

    private val bgPickLauncher = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) onBgPicked(uri)
    }

    private val statsTicker = object : Runnable {
        override fun run() {
            if (destroyed) return
            fps = frameCounter.getAndSet(0)
            val c = client
            if (c != null && c.connected) {
                val rtt = if (rttMs >= 0) "  ${rttMs}ms" else ""
                statsText.text = "$fps fps$rtt"
            } else {
                statsText.text = ""
            }
            main.postDelayed(this, 1000)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        enterImmersive()
        DisplayUtils.applyMaxRefreshRate(this)

        prefs = getSharedPreferences("ss", Context.MODE_PRIVATE)

        screenView = findViewById(R.id.screen)
        statusText = findViewById(R.id.status)
        statsText = findViewById(R.id.stats)
        hudDot = findViewById(R.id.hudDot)
        connectPanel = findViewById(R.id.connectPanel)
        editHost = findViewById(R.id.editHost)
        editToken = findViewById(R.id.editToken)
        kbInput = findViewById(R.id.kbInput)
        btnKb = findViewById(R.id.btnKb)
        btnDiscover = findViewById(R.id.btnDiscover)
        discoverStatus = findViewById(R.id.discoverStatus)
        discoverList = findViewById(R.id.discoverList)

        val btnMenu: TextView = findViewById(R.id.btnMenu)
        val btnBg: TextView = findViewById(R.id.btnBg)
        val btnRight: TextView = findViewById(R.id.btnRight)
        val btnCtrl: TextView = findViewById(R.id.btnCtrl)
        val btnAlt: TextView = findViewById(R.id.btnAlt)
        val btnShift: TextView = findViewById(R.id.btnShift)
        val btnEsc: TextView = findViewById(R.id.btnEsc)
        val btnTab: TextView = findViewById(R.id.btnTab)
        val btnEnter: TextView = findViewById(R.id.btnEnter)
        val btnDisconnect: TextView = findViewById(R.id.btnDisconnect)
        val btnConnect: TextView = findViewById(R.id.btnConnect)
        val btnScan: TextView = findViewById(R.id.btnScan)
        val btnPanelClose: TextView = findViewById(R.id.btnPanelClose)
        val btnHelp: TextView = findViewById(R.id.btnHelp)
        modButtons.addAll(listOf(btnCtrl, btnAlt, btnShift))

        client = RemoteClient(this)
        screenView.client = client
        screenView.statusText = "正在连接电脑…"
        screenView.reloadBackground()

        // ---- 按钮 ----
        btnMenu.setOnClickListener { showPanel() }
        btnBg.setOnClickListener { showBgMenu() }
        btnPanelClose.setOnClickListener { connectPanel.visibility = View.GONE }
        btnHelp.setOnClickListener { showGuide() }
        btnConnect.setOnClickListener { doConnect() }
        btnScan.setOnClickListener { startScan() }
        btnDiscover.setOnClickListener { startDiscovery(autoConnect = false) }

        btnKb.setOnClickListener { toggleKeyboard(!kbVisible) }
        btnRight.setOnClickListener { screenView.rightClickAtLast() }

        modButtons.forEach { btn ->
            btn.setOnClickListener { v ->
                val on = !v.isSelected
                v.isSelected = on
                client?.mod(v.tag as String, on)
            }
        }

        btnEsc.setOnClickListener { client?.keyTap("esc") }
        btnTab.setOnClickListener { client?.keyTap("tab") }
        btnEnter.setOnClickListener { client?.keyTap("enter") }
        btnDisconnect.setOnClickListener {
            client?.disconnect()
            toggleKeyboard(false)
            modButtons.forEach { it.isSelected = false }
            setHud("已断开", "#F59E0B")
            screenView.clearFrame()
            screenView.statusText = "已断开\n点「连接」重新连接或扫码"
            connectPanel.visibility = View.VISIBLE
        }

        // ---- 输入法拦截 ----
        kbInput.onCommit = { text -> client?.text(text) }
        kbInput.onBackspace = { n -> repeat(n) { client?.keyTap("backspace") } }
        kbInput.onEditorKey = { code ->
            when (code) {
                KeyEvent.KEYCODE_ENTER -> client?.keyTap("enter")
                KeyEvent.KEYCODE_TAB -> client?.keyTap("tab")
                KeyEvent.KEYCODE_ESCAPE -> client?.keyTap("esc")
                KeyEvent.KEYCODE_DEL -> client?.keyTap("backspace")
                KeyEvent.KEYCODE_FORWARD_DEL -> client?.keyTap("delete")
                KeyEvent.KEYCODE_DPAD_UP -> client?.keyTap("up")
                KeyEvent.KEYCODE_DPAD_DOWN -> client?.keyTap("down")
                KeyEvent.KEYCODE_DPAD_LEFT -> client?.keyTap("left")
                KeyEvent.KEYCODE_DPAD_RIGHT -> client?.keyTap("right")
            }
        }

        // ---- 恢复上次连接信息 ----
        val savedHost = prefs.getString("host", "") ?: ""
        val savedToken = prefs.getString("token", "") ?: ""
        editHost.setText(savedHost)
        editToken.setText(savedToken)
        main.postDelayed(statsTicker, 1000)

        if (savedHost.isNotEmpty() && savedToken.isNotEmpty()) {
            doConnect()
        } else {
            setHud("未连接", "#9CA3AF")
            screenView.statusText = "正在搜索同一网络中的电脑…\n也可以扫描电脑端二维码，或点「连接」手动输入"
            connectPanel.visibility = View.VISIBLE
            main.post { startDiscovery(autoConnect = true) }
        }
    }

    // ------------------------------------------------------------ 沉浸式全屏
    private fun enterImmersive() {
        WindowCompat.setDecorFitsSystemWindows(window, false)
        val controller = WindowInsetsControllerCompat(window, window.decorView)
        controller.hide(WindowInsetsCompat.Type.systemBars())
        controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) {
            enterImmersive()
            DisplayUtils.applyMaxRefreshRate(this)
        }
    }

    // ------------------------------------------------------------ 同一局域网自动发现
    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    private fun cancelDiscoverTimeout() {
        discoverTimeout?.let { main.removeCallbacks(it) }
        discoverTimeout = null
    }

    private fun finishDiscovery() {
        discovery?.stop()
        discovery = null
        cancelDiscoverTimeout()
        if (::btnDiscover.isInitialized) btnDiscover.isEnabled = true
    }

    private fun startDiscovery(autoConnect: Boolean) {
        discovery?.stop()
        cancelDiscoverTimeout()
        discoverList.removeAllViews()
        btnDiscover.isEnabled = false
        discoverStatus.text = "正在搜索同一 Wi-Fi 下的电脑…"
        val dm = DiscoveryManager(this) { list ->
            if (!destroyed) renderDiscovered(list, autoConnect)
        }
        discovery = dm
        dm.start(8000)
        val t = Runnable {
            if (!destroyed && discoverList.childCount == 0) {
                discoverStatus.text = "未发现电脑：请确认电脑端已启动、连接同一 Wi-Fi、防火墙已放行"
            }
            btnDiscover.isEnabled = true
        }
        discoverTimeout = t
        main.postDelayed(t, 8500)
    }

    private fun renderDiscovered(list: List<DiscoveredPc>, autoConnect: Boolean) {
        if (destroyed) return
        discoverList.removeAllViews()
        if (list.isEmpty()) return
        val withToken = list.filter { it.token.isNotEmpty() }
        if (autoConnect && withToken.isNotEmpty() && client?.connected != true) {
            val d = withToken.first()
            discoverStatus.text = "已发现「${d.name}」，正在自动连接…"
            val hostText = if (d.port == 9471) d.host else "${d.host}:${d.port}"
            editHost.setText(hostText)
            editToken.setText(d.token)
            finishDiscovery()
            doConnect()
            return
        }
        discoverStatus.text = "发现 ${list.size} 台电脑，点一下即可连接"
        for (d in list.take(3)) {
            val tv = TextView(this)
            val mark = if (d.token.isNotEmpty()) "● " else "○ "
            tv.text = "$mark${d.name}  ${d.host}:${d.port}"
            tv.textSize = 13f
            tv.setTextColor(Color.parseColor("#E5E7EB"))
            tv.setPadding(dp(4), dp(8), dp(4), dp(8))
            tv.setOnClickListener {
                val hostText = if (d.port == 9471) d.host else "${d.host}:${d.port}"
                editHost.setText(hostText)
                if (d.token.isEmpty()) {
                    discoverStatus.text = "该电脑未开启免扫码，请扫码或手动输入口令"
                    toast("该电脑未开启免扫码，请在电脑控制台开启或扫码")
                } else {
                    editToken.setText(d.token)
                    finishDiscovery()
                    doConnect()
                }
            }
            discoverList.addView(tv)
        }
    }

    // ------------------------------------------------------------ 交互
    private fun setHud(text: String, colorHex: String) {
        statusText.text = text
        try {
            hudDot.background.setTint(Color.parseColor(colorHex))
        } catch (_: Throwable) {
        }
    }

    private fun showGuide() {
        val msg = "【同一 Wi-Fi：手机扫码连接】\n" +
            "1. 电脑端打开「老张的屏幕拓展工具」并保持窗口运行（窗口和二维码旁显示连接信息，口令见窗口 / 控制台右上角）。\n" +
            "2. 手机与电脑连同一个 Wi-Fi。\n" +
            "3. 点「扫码连接」扫电脑窗口或控制台「连接手机」页的二维码；也可直接填地址与口令后点「连接」。\n" +
            "4. 连上后直接用触控操作电脑鼠标；底部工具栏可发键盘、右键和 Ctrl/Alt/Shift/Esc/Tab/Enter；点「背景」可换背景图。\n\n" +
            "【不在同一 Wi-Fi：外网远程控制】\n" +
            "1. 在电脑窗口左侧边栏或控制台「远程访问」点开启（推荐保持「自动」，优先 Cloudflare 隧道）。\n" +
            "2. 点「扫码连接」扫电脑上显示的「远程访问」二维码，并确认手机可访问外网。\n" +
            "3. 用完后回到电脑端点「关闭远程访问」；远程地址含口令，请勿外传。\n\n" +
            "【常见问题】\n" +
            "· 扫码 / 连接失败：确认同一 Wi-Fi、电脑防火墙允许程序；或点「搜索同一网络中的电脑」自动发现。\n" +
            "· 口令错误：看电脑窗口 / 控制台右上角的 6 位口令（不区分大小写）。\n" +
            "· 画面卡顿：电脑控制台「画面与性能」调低输出宽度 / 帧率 / 画质。\n" +
            "· 断线：会自动回到连接面板并显示原因，重新扫码或点「连接」即可。\n" +
            "· USB 有线（可选）：手机开「USB 调试」连电脑，在电脑控制台「连接手机」页建立 USB 隧道后扫 USB 二维码。"
        AlertDialog.Builder(this)
            .setTitle("使用说明")
            .setMessage(msg)
            .setPositiveButton("我知道了", null)
            .show()
    }

    private fun showPanel() {
        val host = prefs.getString("host", "") ?: ""
        val token = prefs.getString("token", "") ?: ""
        if (editHost.text.isNullOrEmpty()) editHost.setText(host)
        if (editToken.text.isNullOrEmpty()) editToken.setText(token)
        connectPanel.visibility = View.VISIBLE
        if (client?.connected != true) startDiscovery(autoConnect = false)
    }

    // ------------------------------------------------------------ 背景图
    private fun showBgMenu() {
        val items = arrayOf(
            getString(R.string.bg_pick),
            getString(R.string.bg_reset),
            getString(R.string.bg_cancel)
        )
        AlertDialog.Builder(this)
            .setTitle(R.string.bg_title)
            .setItems(items) { _, which ->
                when (which) {
                    0 -> try {
                        bgPickLauncher.launch(arrayOf("image/*"))
                    } catch (t: Throwable) {
                        toast("无法打开图片选择器：${t.message}")
                    }
                    1 -> {
                        Backgrounds.reset(this)
                        screenView.reloadBackground()
                        toast(getString(R.string.bg_reset_done))
                    }
                }
            }
            .show()
    }

    private fun onBgPicked(uri: Uri) {
        val ok = Backgrounds.saveFromUri(this, uri)
        if (!ok) {
            toast(getString(R.string.bg_save_fail))
            return
        }
        screenView.reloadBackground()
        val anim = Backgrounds.isAnimated(this)
        toast(getString(if (anim) R.string.bg_saved_anim else R.string.bg_saved))
    }

    private fun startScan() {
        val options = ScanOptions()
            .setDesiredBarcodeFormats(ScanOptions.QR_CODE)
            .setPrompt("对准电脑屏幕上的二维码")
            .setBeepEnabled(false)
            .setOrientationLocked(false)
            .setBarcodeImageEnabled(false)
        try {
            scanLauncher.launch(options)
        } catch (t: Throwable) {
            toast("无法启动扫码：${t.message}")
        }
    }

    private fun handleScanResult(raw: String) {
        val text = raw.trim()
        if (!text.startsWith("http", true) && !text.startsWith("ws", true)) {
            toast("不是屏幕拓展二维码：$text")
            return
        }
        val uri = Uri.parse(text)
        val host = uri.host ?: ""
        val port = if (uri.port > 0) uri.port else 9471
        val token = (uri.getQueryParameter("token") ?: "").uppercase(Locale.ROOT)
        if (host.isEmpty() || token.isEmpty()) {
            toast("二维码缺少地址或口令")
            return
        }
        val hostText = if (port == 9471) host else "$host:$port"
        editHost.setText(hostText)
        editToken.setText(token)
        prefs.edit().putString("host", hostText).putString("token", token).apply()
        doConnect()
    }

    private fun doConnect() {
        val rawHost = editHost.text.toString().trim()
        val token = editToken.text.toString().trim().uppercase(Locale.ROOT)
        if (token.isEmpty()) {
            toast("请输入连接口令")
            return
        }
        if (rawHost.isEmpty()) {
            toast("请输入电脑地址")
            return
        }
        var host = rawHost.removePrefix("http://").removePrefix("https://")
            .removePrefix("ws://").removePrefix("wss://").trimEnd('/')
        var port = 9471
        if (!host.contains("://")) {
            val slash = host.indexOf('/')
            if (slash > 0) host = host.substring(0, slash)
            val colon = host.lastIndexOf(':')
            if (colon > 0) {
                val p = host.substring(colon + 1).toIntOrNull()
                if (p != null && p in 1..65535) {
                    port = p
                    host = host.substring(0, colon)
                }
            }
        }
        if (host.isEmpty()) {
            toast("地址格式不对")
            return
        }
        prefs.edit().putString("host", rawHost).putString("token", token).apply()
        editToken.setText(token)
        connectPanel.visibility = View.GONE
        finishDiscovery()
        toggleKeyboard(false)
        modButtons.forEach { it.isSelected = false }
        rttMs = -1
        setHud("连接中…", "#F59E0B")
        screenView.statusText = "正在连接 $host:$port …"
        val maxFps = DisplayUtils.maxRefreshRate(this)
        val devName = "${Build.MANUFACTURER} ${Build.MODEL}".trim()
        client?.connect(host, port, token, maxFps, devName)
    }

    private fun toggleKeyboard(show: Boolean) {
        val imm = getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
        kbVisible = show
        btnKb.isSelected = show
        if (show) {
            kbInput.requestFocus()
            kbInput.text?.clear()
            imm.showSoftInput(kbInput, InputMethodManager.SHOW_IMPLICIT)
        } else {
            imm.hideSoftInputFromWindow(kbInput.windowToken, 0)
            kbInput.clearFocus()
        }
    }

    private fun toast(msg: String) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (kbVisible) {
            toggleKeyboard(false)
            return
        }
        if (connectPanel.visibility == View.VISIBLE) {
            connectPanel.visibility = View.GONE
            return
        }
        super.onBackPressed()
    }

    // ------------------------------------------------------------ RemoteClient.Listener
    override fun onState(state: String, detail: String) {
        when (state) {
            "connecting" -> {
                setHud("连接中…", "#F59E0B")
                screenView.statusText = "正在连接…\n$detail"
            }

            "connected" -> {
                setHud("已连接", "#22C55E")
                screenView.statusText = ""
                finishDiscovery()
            }

            "disconnected" -> {
                setHud("已断开", "#F59E0B")
                screenView.clearFrame()
                screenView.statusText = "连接已断开\n点「连接」重新连接，或扫码重连"
                toggleKeyboard(false)
                modButtons.forEach { it.isSelected = false }
                connectPanel.visibility = View.VISIBLE
            }

            "failed" -> {
                setHud("连接失败：$detail", "#EF4444")
                screenView.clearFrame()
                screenView.statusText = "连接失败：$detail\n点「连接」重试，或扫描二维码"
                connectPanel.visibility = View.VISIBLE
            }
        }
    }

    override fun onFrame(jpeg: ByteArray) {
        frameCounter.incrementAndGet()
        screenView.submitFrame(jpeg)
    }

    override fun onMeta(w: Int, h: Int, inputEnabled: Boolean) {
        screenView.inputEnabled = inputEnabled
    }

    override fun onRtt(ms: Int) {
        rttMs = ms
    }

    // ------------------------------------------------------------ 生命周期
    override fun onDestroy() {
        destroyed = true
        finishDiscovery()
        main.removeCallbacksAndMessages(null)
        client?.disconnect()
        toggleKeyboard(false)
        screenView.shutdown()
        super.onDestroy()
    }
}
