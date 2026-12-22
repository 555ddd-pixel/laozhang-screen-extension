package com.secondscreen

import android.os.Handler
import android.os.Looper
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import org.json.JSONObject
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

/**
 * WebSocket 客户端：收二进制 JPEG 帧、发 JSON 输入事件。
 * 协议与电脑端 server.py / 网页端 app.js 完全一致。
 */
class RemoteClient(private val listener: Listener) {

    interface Listener {
        fun onState(state: String, detail: String)   // connecting / connected / disconnected / failed
        fun onFrame(jpeg: ByteArray)
        fun onMeta(w: Int, h: Int, inputEnabled: Boolean)
        fun onRtt(ms: Int)
    }

    private val main = Handler(Looper.getMainLooper())

    private val http = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .writeTimeout(10, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    @Volatile
    private var ws: WebSocket? = null

    @Volatile
    var connected: Boolean = false
        private set

    private var pingTask: Runnable? = null
    private var deviceMaxFps = 0
    private var deviceName = "Android"

    fun connect(host: String, port: Int, token: String, maxFps: Int = 0, deviceName: String = "Android") {
        disconnect()
        this.deviceMaxFps = maxFps
        this.deviceName = deviceName
        val url = buildUrl(host, port, token)
        main.post { listener.onState("connecting", url) }
        val request = Request.Builder().url(url).build()
        val socket = http.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                connected = true
                main.post { listener.onState("connected", url) }
                startPing()
                sendHello()
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                handleText(text)
            }

            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                listener.onFrame(bytes.toByteArray())
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                try {
                    webSocket.close(1000, null)
                } catch (_: Throwable) {
                }
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                connected = false
                stopPing()
                main.post { listener.onState("disconnected", "连接已断开") }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                connected = false
                stopPing()
                val detail = when (response?.code) {
                    403 -> "口令错误（403）"
                    404 -> "地址不对（404）"
                    else -> t.message?.take(60) ?: "连接失败"
                }
                main.post { listener.onState("failed", detail) }
            }
        })
        ws = socket
    }

    fun disconnect() {
        stopPing()
        val s = ws
        ws = null
        connected = false
        try {
            s?.close(1000, "bye")
        } catch (_: Throwable) {
        }
    }

    // ---------------- 发送 ----------------
    fun send(obj: JSONObject) {
        val s = ws ?: return
        if (!connected) return
        try {
            s.send(obj.toString())
        } catch (_: Throwable) {
        }
    }

    fun mouse(action: String, x: Float, y: Float, button: String = "left", delta: Float = 0f) {
        send(
            JSONObject()
                .put("t", "m").put("a", action)
                .put("x", x.toDouble()).put("y", y.toDouble())
                .put("b", button).put("d", delta.toDouble())
        )
    }

    fun keyTap(name: String) = send(JSONObject().put("t", "k").put("a", "tap").put("k", name))

    fun mod(name: String, down: Boolean) =
        send(JSONObject().put("t", "mod").put("name", name).put("down", down))

    fun text(s: String) {
        if (s.isNotEmpty()) send(JSONObject().put("t", "text").put("text", s))
    }

    // ---------------- 内部 ----------------
    private fun sendHello() {
        send(
            JSONObject()
                .put("t", "hello")
                .put("maxFps", deviceMaxFps)
                .put("device", deviceName)
        )
    }

    private fun handleText(text: String) {
        try {
            val m = JSONObject(text)
            when (m.optString("t")) {
                "meta" -> main.post {
                    listener.onMeta(m.optInt("w"), m.optInt("h"), m.optBoolean("input", true))
                }

                "pong" -> {
                    val ts = m.optLong("ts", 0L)
                    if (ts > 0) {
                        val rtt = (System.currentTimeMillis() - ts).toInt().coerceIn(0, 9999)
                        main.post { listener.onRtt(rtt) }
                    }
                }
            }
        } catch (_: Throwable) {
        }
    }

    private fun startPing() {
        stopPing()
        val task = object : Runnable {
            override fun run() {
                send(JSONObject().put("t", "ping").put("ts", System.currentTimeMillis()))
                main.postDelayed(this, 2000)
            }
        }
        pingTask = task
        main.postDelayed(task, 1500)
    }

    private fun stopPing() {
        pingTask?.let { main.removeCallbacks(it) }
        pingTask = null
    }

    companion object {
        fun buildUrl(host: String, port: Int, token: String): String {
            var h = host.trim()
            h = h.removePrefix("http://").removePrefix("https://")
                .removePrefix("ws://").removePrefix("wss://").trimEnd('/')
            val hp = if (h.contains(":")) h else "$h:$port"
            val t = URLEncoder.encode(token.trim().uppercase(), "UTF-8")
            return "ws://$hp/ws?token=$t"
        }
    }
}
